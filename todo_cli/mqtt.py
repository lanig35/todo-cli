"""Client MQTT 3.1.1 minimal, écrit à la main avec `socket` et `ssl` : se connecter, publier (QoS 0), se déconnecter.

Ce module ne dépend d'aucun autre module du paquet : il n'encode que ce dont todo-cli a besoin, et se lit comme une
introduction au protocole (spécification OASIS MQTT 3.1.1, https://docs.oasis-open.org/mqtt/mqtt/v3.1.1/mqtt-v3.1.1.html).

Un échange MQTT est une suite de **paquets** binaires. Chaque paquet commence par un en-tête fixe :

    octet 1        : type du paquet (4 bits de poids fort) + drapeaux (4 bits de poids faible)
    octets 2 à 5   : « longueur restante » (taille de ce qui suit), en entier de longueur variable (1 à 4 octets)

puis, selon le type, un en-tête variable et une charge utile. todo-cli n'utilise que quatre types :

    CONNECT (1)     client → broker : version du protocole, identifiant du client, identifiants de connexion
    CONNACK (2)     broker → client : connexion acceptée (code 0) ou refusée (codes 1 à 5)
    PUBLISH (3)     client → broker : un message (topic + charge utile), avec les drapeaux QoS et RETAIN
    DISCONNECT (14) client → broker : fin propre de la session

QoS 0 (« au plus une fois ») : aucun accusé de réception, le message part et le client ne sait pas s'il est arrivé.
Les QoS 1 et 2 (PUBACK, PUBREC…) viendront avec une étape ultérieure.

Exemple :

    with Client("raspberrypi.local", utilisateur="todo", mot_de_passe="…") as client:
        client.publier("todo/perso/stats/a_faire", "12", retain=True)
"""
import os
import socket
import ssl

PORT = 1883                    # port standard sans TLS
PORT_TLS = 8883                # port standard avec TLS

# Types de paquets (4 bits de poids fort du premier octet)
CONNECT, CONNACK, PUBLISH, DISCONNECT = 1, 2, 3, 14

# Codes de retour de CONNACK (MQTT 3.1.1, § 3.2.2.3)
REFUS_CONNACK = {
    1: "version du protocole refusée par le broker",
    2: "identifiant de client refusé",
    3: "service MQTT indisponible sur le broker",
    4: "nom d'utilisateur ou mot de passe incorrect",
    5: "connexion non autorisée (droits insuffisants)",
}

LONGUEUR_MAX = 268_435_455     # plus grande longueur restante encodable sur 4 octets (2^28 - 1)


class ErreurMQTT(Exception):
    """Échec d'un échange MQTT : connexion impossible, refus du broker, réponse inattendue."""


# --------------------------------------------------------------------------------------- encodage des paquets
def encoder_longueur(n):
    """Entier de longueur variable (§ 2.2.3) : 7 bits par octet, bit de poids fort à 1 s'il reste un octet à lire.

    0 → 00 ; 127 → 7f ; 128 → 80 01 ; 16 383 → ff 7f ; 16 384 → 80 80 01 ; 268 435 455 → ff ff ff 7f.
    """
    if not 0 <= n <= LONGUEUR_MAX:
        raise ValueError(f"longueur hors limites : {n} (0 à {LONGUEUR_MAX})")
    octets = bytearray()
    while True:
        octet, n = n % 128, n // 128
        if n:
            octet |= 0x80                      # « continuation » : un autre octet suit
        octets.append(octet)
        if not n:
            return bytes(octets)


def decoder_longueur(lire_octet):
    """Inverse d'`encoder_longueur` ; `lire_octet()` renvoie l'octet suivant (un entier). Quatre octets au plus."""
    valeur, multiplicateur = 0, 1
    for _ in range(4):
        octet = lire_octet()
        valeur += (octet & 0x7F) * multiplicateur
        if not octet & 0x80:
            return valeur
        multiplicateur *= 128
    raise ErreurMQTT("longueur restante mal formée (plus de 4 octets)")


def encoder_chaine(texte):
    """Chaîne UTF-8 MQTT (§ 1.5.3) : longueur sur 2 octets (gros-boutiste), puis les octets UTF-8."""
    donnees = texte.encode("utf-8") if isinstance(texte, str) else bytes(texte)
    if len(donnees) > 0xFFFF:
        raise ValueError("chaîne MQTT trop longue (65 535 octets au plus)")
    return len(donnees).to_bytes(2, "big") + donnees


def paquet(type_, drapeaux, corps=b""):
    """Assemble un paquet : en-tête fixe (type, drapeaux, longueur restante) + corps."""
    return bytes([(type_ << 4) | (drapeaux & 0x0F)]) + encoder_longueur(len(corps)) + corps


def paquet_connect(client_id, utilisateur="", mot_de_passe="", keepalive=60, session_propre=True):
    """CONNECT (§ 3.1) : en-tête variable (nom et niveau du protocole, drapeaux, keepalive) + charge utile."""
    drapeaux = 0
    if utilisateur:
        drapeaux |= 0x80                       # bit 7 : un nom d'utilisateur suit
        if mot_de_passe:
            drapeaux |= 0x40                   # bit 6 : un mot de passe suit (jamais sans nom d'utilisateur en 3.1.1)
    if session_propre:
        drapeaux |= 0x02                       # bit 1 : « clean session », le broker ne garde rien après la déconnexion
    entete = encoder_chaine("MQTT") + bytes([4, drapeaux]) + keepalive.to_bytes(2, "big")   # niveau 4 = MQTT 3.1.1
    charge = encoder_chaine(client_id)
    if utilisateur:
        charge += encoder_chaine(utilisateur)
        if mot_de_passe:
            charge += encoder_chaine(mot_de_passe)
    return paquet(CONNECT, 0, entete + charge)


def valider_topic(topic):
    """Topic de publication valide (§ 4.7) : non vide, sans joker (+ #) ni caractère nul. Retourne le topic ou lève ValueError."""
    if not topic:
        raise ValueError("topic vide")
    if "+" in topic or "#" in topic:
        raise ValueError(f"topic « {topic} » : les jokers + et # servent à s'abonner, pas à publier")
    if "\x00" in topic:
        raise ValueError("topic avec un caractère nul")
    return topic


def paquet_publish(topic, charge, retain=False):
    """PUBLISH en QoS 0 (§ 3.3) : drapeaux DUP=0, QoS=00, RETAIN ; topic ; pas d'identifiant de paquet en QoS 0 ; charge brute.

    Une charge vide avec RETAIN efface le message retenu de ce topic chez le broker (§ 3.3.1.3).
    """
    valider_topic(topic)
    donnees = charge.encode("utf-8") if isinstance(charge, str) else bytes(charge)
    return paquet(PUBLISH, 0x01 if retain else 0x00, encoder_chaine(topic) + donnees)


PAQUET_DISCONNECT = paquet(DISCONNECT, 0)      # e0 00 : pas de corps


def identifiant_client(prefixe="todo"):
    """Identifiant unique par processus : deux `todo` lancés en même temps ne doivent pas se déconnecter l'un l'autre
    (le broker ferme l'ancienne connexion quand un même identifiant se reconnecte). 23 caractères au plus (§ 3.1.3.1)."""
    return f"{prefixe}-{os.getpid()}-{os.urandom(3).hex()}"[:23]


# --------------------------------------------------------------------------------------- client
class Client:
    """Connexion à un broker MQTT, le temps de publier quelques messages.

    `tls=True` chiffre la connexion et vérifie le certificat du broker (autorité `ca` si elle est donnée, sinon celles du
    système). Toutes les opérations réseau ont un délai (`delai`, en secondes) : un broker injoignable ne bloque pas todo.
    """

    def __init__(self, hote, port=None, client_id=None, utilisateur="", mot_de_passe="", tls=False, ca=None, delai=5,
                 keepalive=60):
        self.hote = hote
        self.port = port or (PORT_TLS if tls else PORT)
        self.client_id = client_id or identifiant_client()
        self.utilisateur, self.mot_de_passe = utilisateur, mot_de_passe
        self.tls, self.ca, self.delai, self.keepalive = tls, ca, delai, keepalive
        self._socket = None

    # ------------------------------------------------------------------ bas niveau
    def _lire(self, n):
        """Exactement n octets (un paquet peut arriver en plusieurs morceaux TCP)."""
        donnees = b""
        while len(donnees) < n:
            morceau = self._socket.recv(n - len(donnees))
            if not morceau:
                raise ErreurMQTT("le broker a fermé la connexion")
            donnees += morceau
        return donnees

    def _lire_paquet(self):
        """(type, drapeaux, corps) du paquet suivant envoyé par le broker."""
        premier = self._lire(1)[0]
        longueur = decoder_longueur(lambda: self._lire(1)[0])
        return premier >> 4, premier & 0x0F, self._lire(longueur)

    # ------------------------------------------------------------------ session
    def connecter(self):
        """Ouvre la connexion TCP (et TLS), envoie CONNECT et attend CONNACK. Lève ErreurMQTT en cas d'échec."""
        try:
            brut = socket.create_connection((self.hote, self.port), timeout=self.delai)
        except OSError as e:
            raise ErreurMQTT(f"connexion impossible à {self.hote}:{self.port} : {getattr(e, 'strerror', None) or e}") from None
        try:
            if self.tls:
                contexte = ssl.create_default_context(cafile=self.ca or None)
                brut = contexte.wrap_socket(brut, server_hostname=self.hote)
            self._socket = brut
            self._socket.sendall(paquet_connect(self.client_id, self.utilisateur, self.mot_de_passe, self.keepalive))
            type_, _, corps = self._lire_paquet()
        except ErreurMQTT:
            self.fermer()
            raise
        except (OSError, ssl.SSLError, ValueError) as e:      # délai dépassé, certificat refusé…
            self.fermer()
            raise ErreurMQTT(f"échange impossible avec {self.hote}:{self.port} : {e}") from None
        if type_ != CONNACK or len(corps) != 2:
            self.fermer()
            raise ErreurMQTT(f"réponse inattendue du broker (paquet de type {type_} au lieu de CONNACK)")
        code = corps[1]                         # corps[0] : « session present », sans objet avec une session propre
        if code:
            self.fermer()
            raise ErreurMQTT(f"connexion refusée par le broker : {REFUS_CONNACK.get(code, f'code {code}')}")

    def publier(self, topic, charge, retain=False):
        """Publie un message en QoS 0 : il part sans accusé de réception."""
        if self._socket is None:
            raise ErreurMQTT("pas de connexion (appeler connecter() d'abord)")
        try:
            self._socket.sendall(paquet_publish(topic, charge, retain))
        except OSError as e:
            raise ErreurMQTT(f"envoi impossible vers {self.hote}:{self.port} : {e}") from None

    def deconnecter(self):
        """DISCONNECT, puis attend que le broker ferme la connexion : il a alors lu tout ce qui précède.

        En QoS 0, fermer la connexion trop tôt pourrait perdre les derniers messages encore en transit ; attendre la
        fermeture côté broker (fin de flux) garantit qu'il les a reçus, sans accusé de réception propre à chaque message.
        """
        if self._socket is None:
            return
        try:
            self._socket.sendall(PAQUET_DISCONNECT)
            if not self.tls:
                self._socket.shutdown(socket.SHUT_WR)
            while self._socket.recv(1024):
                pass
        except OSError:
            pass
        finally:
            self.fermer()

    def fermer(self):
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None

    def __enter__(self):
        self.connecter()
        return self

    def __exit__(self, *exc):
        if exc[0] is None:
            self.deconnecter()
        else:
            self.fermer()
        return False
