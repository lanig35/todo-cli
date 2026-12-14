"""Client MQTT 5 et 3.1.1 minimal, écrit à la main avec `socket` et `ssl` : se connecter, publier (QoS 0 et 1), s'abonner.

Ce module ne dépend d'aucun autre module du paquet : il n'encode que ce dont todo-cli a besoin, et se lit comme une
introduction au protocole (spécifications OASIS MQTT 5.0, https://docs.oasis-open.org/mqtt/mqtt/v5.0/mqtt-v5.0.html, et 3.1.1).

Un échange MQTT est une suite de **paquets** binaires. Chaque paquet commence par un en-tête fixe :

    octet 1        : type du paquet (4 bits de poids fort) + drapeaux (4 bits de poids faible)
    octets 2 à 5   : « longueur restante » (taille de ce qui suit), en entier de longueur variable (1 à 4 octets)

puis, selon le type, un en-tête variable et une charge utile. todo-cli utilise ces types :

    CONNECT (1)     client → broker : version du protocole, identifiant du client, identifiants de connexion
    CONNACK (2)     broker → client : connexion acceptée (code 0) ou refusée
    PUBLISH (3)     dans les deux sens : un message (topic + charge utile), avec les drapeaux DUP, QoS et RETAIN
    PUBACK (4)      accusé de réception d'un PUBLISH en QoS 1
    SUBSCRIBE (8)   client → broker : filtres de topics (avec les jokers + et #) et options pour chacun
    SUBACK (9)      broker → client : QoS accordée pour chaque filtre, ou un code de refus (0x80 et au-delà)
    PINGREQ (12)    client → broker : « je suis toujours là » (keepalive), quand rien d'autre n'est envoyé
    PINGRESP (13)   broker → client : réponse à PINGREQ
    DISCONNECT (14) fin de la session ; en MQTT 5, le broker peut aussi l'envoyer, avec un code de raison

**MQTT 5** (niveau de protocole 5, contre 4 pour 3.1.1) ajoute à presque tous les paquets un bloc de **propriétés** : sa
longueur (entier de longueur variable), puis des couples (identifiant, valeur). Exemples : durée de vie d'un message (0x02),
type de contenu (0x03), propriétés libres « utilisateur » (0x26). Les réponses portent des **codes de raison** détaillés
(0x87 : non autorisé, 0x10 : aucun abonné…) au lieu des cinq codes de MQTT 3.1.1.

**QoS 0** (« au plus une fois ») : le message part sans accusé de réception. **QoS 1** (« au moins une fois ») : le PUBLISH
porte un identifiant de paquet, et le broker répond PUBACK avec ce même identifiant ; sans PUBACK, le message est considéré
comme non livré (todo le garde alors en file d'attente et le renvoie plus tard, avec le drapeau DUP : « peut-être un doublon »).

Exemple :

    with Client("raspberrypi.local", utilisateur="todo", mot_de_passe="…") as client:
        client.publier("todo/perso/stats/a_faire", "12", retain=True)
        client.publier("todo/perso/alerts/en_retard", "3 tâches en retard", qos=1,
                       proprietes={"message_expiry_interval": 3600})

    with Client("raspberrypi.local") as client:
        client.abonner(["todo/+/stats/#"])
        while (message := client.recevoir(attente=10)) is not False:
            if message:                       # None : rien reçu pendant `attente` secondes
                print(message.topic, message.texte(), message.retain, message.proprietes)
"""
import os
import select
import time
from typing import NamedTuple

PORT = 1883                    # port standard sans TLS
PORT_TLS = 8883                # port standard avec TLS
MQTT5, MQTT311 = 5, 4          # niveau de protocole annoncé dans CONNECT

# Types de paquets (4 bits de poids fort du premier octet)
CONNECT, CONNACK, PUBLISH, PUBACK, SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT, AUTH = 1, 2, 3, 4, 8, 9, 12, 13, 14, 15
NOMS = {1: "CONNECT", 2: "CONNACK", 3: "PUBLISH", 4: "PUBACK", 8: "SUBSCRIBE", 9: "SUBACK", 12: "PINGREQ", 13: "PINGRESP",
        14: "DISCONNECT", 15: "AUTH"}

# Codes de retour de CONNACK en MQTT 3.1.1 (§ 3.2.2.3)
REFUS_CONNACK = {
    1: "version du protocole refusée par le broker",
    2: "identifiant de client refusé",
    3: "service MQTT indisponible sur le broker",
    4: "nom d'utilisateur ou mot de passe incorrect",
    5: "connexion non autorisée (droits insuffisants)",
}

# Codes de raison de MQTT 5 (§ 2.4) : en dessous de 0x80 un succès, à partir de 0x80 un échec
RAISONS = {
    0x00: "succès", 0x01: "QoS 1 accordée", 0x02: "QoS 2 accordée", 0x04: "déconnexion avec message de testament",
    0x10: "aucun abonné ne correspond", 0x11: "aucun abonnement", 0x18: "poursuivre l'authentification",
    0x80: "erreur non précisée", 0x81: "paquet mal formé", 0x82: "erreur de protocole", 0x83: "erreur propre au broker",
    0x84: "version du protocole non prise en charge", 0x85: "identifiant de client refusé",
    0x86: "nom d'utilisateur ou mot de passe incorrect", 0x87: "non autorisé (droits insuffisants)",
    0x88: "service indisponible", 0x89: "broker surchargé", 0x8A: "client banni", 0x8B: "arrêt du broker",
    0x8C: "méthode d'authentification inconnue", 0x8D: "keepalive dépassé", 0x8E: "session reprise par une autre connexion",
    0x8F: "filtre de topic invalide", 0x90: "nom de topic invalide", 0x91: "identifiant de paquet déjà utilisé",
    0x93: "maximum de réception dépassé", 0x94: "alias de topic invalide", 0x95: "paquet trop gros",
    0x96: "trop de messages", 0x97: "quota dépassé", 0x98: "action d'administration", 0x99: "format de charge invalide",
    0x9A: "messages retenus non pris en charge", 0x9B: "QoS non prise en charge", 0x9C: "utiliser un autre broker",
    0x9D: "broker déplacé", 0x9E: "abonnements partagés non pris en charge", 0x9F: "trop de connexions",
    0xA0: "durée de connexion maximale atteinte", 0xA1: "identifiants d'abonnement non pris en charge",
    0xA2: "jokers non pris en charge",
}

# Propriétés de MQTT 5 (§ 2.2.2.2) : identifiant → (nom, type de valeur)
PROPRIETES = {
    0x01: ("payload_format_indicator", "octet"),         # 1 : la charge est du texte UTF-8
    0x02: ("message_expiry_interval", "entier4"),        # durée de vie du message, en secondes
    0x03: ("content_type", "chaine"),                    # ex. application/json
    0x08: ("response_topic", "chaine"),
    0x09: ("correlation_data", "binaire"),
    0x0B: ("subscription_identifier", "varint"),
    0x11: ("session_expiry_interval", "entier4"),
    0x12: ("assigned_client_identifier", "chaine"),      # identifiant choisi par le broker (identifiant vide dans CONNECT)
    0x13: ("server_keep_alive", "entier2"),              # keepalive imposé par le broker
    0x15: ("authentication_method", "chaine"),
    0x16: ("authentication_data", "binaire"),
    0x17: ("request_problem_information", "octet"),
    0x18: ("will_delay_interval", "entier4"),
    0x19: ("request_response_information", "octet"),
    0x1A: ("response_information", "chaine"),
    0x1C: ("server_reference", "chaine"),
    0x1F: ("reason_string", "chaine"),                   # explication lisible d'un code de raison
    0x21: ("receive_maximum", "entier2"),                # messages QoS 1/2 en vol au plus
    0x22: ("topic_alias_maximum", "entier2"),
    0x23: ("topic_alias", "entier2"),
    0x24: ("maximum_qos", "octet"),
    0x25: ("retain_available", "octet"),
    0x26: ("user_property", "paire"),                    # couples libres (nom, valeur), répétables
    0x27: ("maximum_packet_size", "entier4"),
    0x28: ("wildcard_subscription_available", "octet"),
    0x29: ("subscription_identifier_available", "octet"),
    0x2A: ("shared_subscription_available", "octet"),
}
IDENTIFIANTS = {nom: (ident, type_) for ident, (nom, type_) in PROPRIETES.items()}

LONGUEUR_MAX = 268_435_455     # plus grande longueur restante encodable sur 4 octets (2^28 - 1)


class ErreurMQTT(Exception):
    """Échec d'un échange MQTT : connexion impossible, refus du broker, réponse inattendue."""


class RefusMQTT(ErreurMQTT):
    """Refus explicite et définitif d'un message par le broker (PUBACK avec un code de raison ≥ 0x80) : inutile de réessayer."""

    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def raison(code):
    return f"{RAISONS.get(code, 'code inconnu')} (0x{code:02x})"


# --------------------------------------------------------------------------------------- types de base
def encoder_longueur(n):
    """Entier de longueur variable (§ 1.5.5) : 7 bits par octet, bit de poids fort à 1 s'il reste un octet à lire.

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


def _varint(donnees, pos):
    """Entier de longueur variable lu dans `donnees` à partir de `pos` → (valeur, position suivante)."""
    curseur = [pos]

    def lire():
        if curseur[0] >= len(donnees):
            raise ErreurMQTT("paquet tronqué")
        curseur[0] += 1
        return donnees[curseur[0] - 1]
    return decoder_longueur(lire), curseur[0]


def encoder_chaine(texte):
    """Chaîne UTF-8 MQTT (§ 1.5.4) : longueur sur 2 octets (gros-boutiste), puis les octets UTF-8."""
    donnees = texte.encode("utf-8") if isinstance(texte, str) else bytes(texte)
    if len(donnees) > 0xFFFF:
        raise ValueError("chaîne MQTT trop longue (65 535 octets au plus)")
    return len(donnees).to_bytes(2, "big") + donnees


def _chaine(donnees, pos, binaire=False):
    n = int.from_bytes(donnees[pos:pos + 2], "big")
    brut = bytes(donnees[pos + 2:pos + 2 + n])
    if len(brut) != n:
        raise ErreurMQTT("paquet tronqué")
    return (brut if binaire else brut.decode("utf-8", errors="replace")), pos + 2 + n


def paquet(type_, drapeaux, corps=b""):
    """Assemble un paquet : en-tête fixe (type, drapeaux, longueur restante) + corps."""
    return bytes([(type_ << 4) | (drapeaux & 0x0F)]) + encoder_longueur(len(corps)) + corps


# --------------------------------------------------------------------------------------- propriétés (MQTT 5)
def encoder_proprietes(proprietes=None):
    """Bloc de propriétés : longueur (entier variable) puis, pour chacune, son identifiant (entier variable) et sa valeur.

    `proprietes` : {"message_expiry_interval": 3600, "content_type": "application/json", "user_property": [("k", "v")]}.
    Aucune propriété → 00 (un bloc vide n'est pas absent : il occupe un octet).
    """
    corps = b""
    for nom, valeur in (proprietes or {}).items():
        if valeur is None:
            continue
        ident, type_ = IDENTIFIANTS[nom]
        valeurs = valeur if type_ == "paire" else [valeur]
        for v in valeurs:
            corps += encoder_longueur(ident)
            if type_ == "octet":
                corps += bytes([int(v)])
            elif type_ == "entier2":
                corps += int(v).to_bytes(2, "big")
            elif type_ == "entier4":
                corps += int(v).to_bytes(4, "big")
            elif type_ == "varint":
                corps += encoder_longueur(int(v))
            elif type_ == "chaine" or type_ == "binaire":
                corps += encoder_chaine(v)
            elif type_ == "paire":
                corps += encoder_chaine(v[0]) + encoder_chaine(v[1])
    return encoder_longueur(len(corps)) + corps


def decoder_proprietes(donnees, pos):
    """Bloc de propriétés lu à partir de `pos` → (dictionnaire, position après le bloc). `user_property` : liste de couples."""
    longueur, pos = _varint(donnees, pos)
    fin = pos + longueur
    if fin > len(donnees):
        raise ErreurMQTT("propriétés tronquées")
    proprietes = {}
    while pos < fin:
        ident, pos = _varint(donnees, pos)
        if ident not in PROPRIETES:
            raise ErreurMQTT(f"propriété inconnue 0x{ident:02x}")
        nom, type_ = PROPRIETES[ident]
        if type_ == "octet":
            valeur, pos = donnees[pos], pos + 1
        elif type_ == "entier2":
            valeur, pos = int.from_bytes(donnees[pos:pos + 2], "big"), pos + 2
        elif type_ == "entier4":
            valeur, pos = int.from_bytes(donnees[pos:pos + 4], "big"), pos + 4
        elif type_ == "varint":
            valeur, pos = _varint(donnees, pos)
        elif type_ == "binaire":
            valeur, pos = _chaine(donnees, pos, binaire=True)
        elif type_ == "chaine":
            valeur, pos = _chaine(donnees, pos)
        else:
            cle, pos = _chaine(donnees, pos)
            v, pos = _chaine(donnees, pos)
            proprietes.setdefault(nom, []).append((cle, v))
            continue
        proprietes[nom] = valeur
    return proprietes, fin


# --------------------------------------------------------------------------------------- paquets
class Testament(NamedTuple):
    """« Last Will » : message que le broker publie lui-même si le client disparaît sans DISCONNECT (coupure, plantage).
    `delai` (MQTT 5, will delay interval) : secondes d'attente avant de le publier, pour laisser au client le temps de revenir."""
    topic: str
    charge: str
    retain: bool = True
    qos: int = 1
    delai: int = 0


def paquet_connect(client_id, utilisateur="", mot_de_passe="", keepalive=60, session_propre=True, protocole=MQTT5,
                   proprietes=None, testament=None):
    """CONNECT (§ 3.1) : en-tête variable (nom et niveau du protocole, drapeaux, keepalive [, propriétés]) + charge utile
    (identifiant du client, [testament : propriétés, topic, charge], [utilisateur], [mot de passe])."""
    drapeaux = 0
    if utilisateur:
        drapeaux |= 0x80                       # bit 7 : un nom d'utilisateur suit
    if mot_de_passe and (utilisateur or protocole == MQTT5):
        drapeaux |= 0x40                       # bit 6 : un mot de passe suit (MQTT 5 l'admet sans nom d'utilisateur)
    if session_propre:
        drapeaux |= 0x02                       # bit 1 : « clean session » (3.1.1), « clean start » (5) : on repart de zéro
    if testament:
        drapeaux |= 0x04 | (testament.qos << 3) | (0x20 if testament.retain else 0)   # bit 2 : testament ; 3-4 : sa QoS ; 5 : retenu
    entete = encoder_chaine("MQTT") + bytes([protocole, drapeaux]) + keepalive.to_bytes(2, "big")
    if protocole == MQTT5:
        entete += encoder_proprietes(proprietes)
    charge = encoder_chaine(client_id)
    if testament:
        if protocole == MQTT5:
            charge += encoder_proprietes({"will_delay_interval": testament.delai or None, "payload_format_indicator": 1})
        charge += encoder_chaine(valider_topic(testament.topic)) + encoder_chaine(testament.charge.encode("utf-8"))
    if drapeaux & 0x80:
        charge += encoder_chaine(utilisateur)
    if drapeaux & 0x40:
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


def paquet_publish(topic, charge, retain=False, qos=0, identifiant=None, dup=False, protocole=MQTT311, proprietes=None):
    """PUBLISH (§ 3.3) : drapeaux DUP, QoS (2 bits), RETAIN ; topic ; identifiant de paquet (QoS 1 et 2 seulement) ;
    propriétés (MQTT 5) ; charge brute.

    Une charge vide avec RETAIN efface le message retenu de ce topic chez le broker.
    """
    valider_topic(topic)
    donnees = charge.encode("utf-8") if isinstance(charge, str) else bytes(charge)
    drapeaux = (0x08 if dup else 0) | (qos << 1) | (0x01 if retain else 0)
    corps = encoder_chaine(topic)
    if qos:
        corps += identifiant.to_bytes(2, "big")
    if protocole == MQTT5:
        corps += encoder_proprietes(proprietes)
    return paquet(PUBLISH, drapeaux, corps + donnees)


PAQUET_DISCONNECT = paquet(DISCONNECT, 0)      # e0 00 : pas de corps (en MQTT 5 : code de raison 0, « déconnexion normale »)
PAQUET_PINGREQ = paquet(PINGREQ, 0)            # c0 00


def valider_filtre(filtre):
    """Filtre d'abonnement valide (§ 4.7.1) : `+` occupe un niveau entier, `#` seulement le dernier niveau, entier lui aussi.

    `todo/#`, `todo/+/stats/#`, `+/+/etat`, `#` sont valides ; `todo/a#`, `todo/#/stats`, `todo/st+` ne le sont pas.
    """
    if not filtre:
        raise ValueError("filtre vide")
    if "\x00" in filtre:
        raise ValueError("filtre avec un caractère nul")
    niveaux = filtre.split("/")
    for i, niveau in enumerate(niveaux):
        if "#" in niveau and (niveau != "#" or i != len(niveaux) - 1):
            raise ValueError(f"filtre « {filtre} » : # doit occuper tout le dernier niveau (todo/#)")
        if "+" in niveau and niveau != "+":
            raise ValueError(f"filtre « {filtre} » : + doit occuper tout un niveau (todo/+/etat)")
    return filtre


def paquet_subscribe(identifiant, filtres, qos=0, protocole=MQTT311, retain_handling=0, retain_as_published=False):
    """SUBSCRIBE (§ 3.8) : drapeaux 0010 imposés ; identifiant de paquet ; [propriétés] ; pour chaque filtre, la chaîne et
    un octet d'options. En 3.1.1 cet octet ne porte que la QoS ; en MQTT 5 il porte aussi le « retain as published » (bit 3 :
    garder le drapeau RETAIN des messages transmis, que le broker remet sinon à 0) et le « retain handling » (bits 4-5) :
    0 = envoyer les messages retenus à l'abonnement, 1 = seulement pour un nouvel abonnement, 2 = jamais."""
    corps = identifiant.to_bytes(2, "big")
    if protocole == MQTT5:
        corps += encoder_proprietes()
    options = qos | (((retain_handling << 4) | (0x08 if retain_as_published else 0)) if protocole == MQTT5 else 0)
    for filtre in filtres:
        corps += encoder_chaine(valider_filtre(filtre)) + bytes([options])
    return paquet(SUBSCRIBE, 0x02, corps)


class Message(NamedTuple):
    """Un PUBLISH reçu. `retain` vrai : message retenu, envoyé par le broker parce qu'on vient de s'abonner (pas un nouveau).
    `proprietes` (MQTT 5) : par ex. `message_expiry_interval` = durée de vie **restante**, recalculée par le broker."""
    topic: str
    charge: bytes
    qos: int
    retain: bool
    proprietes: dict = {}
    identifiant: int = None        # identifiant de paquet (QoS 1 et 2) : à rappeler dans le PUBACK
    dup: bool = False              # drapeau DUP : le broker l'a peut-être déjà envoyé (session reprise)

    def texte(self):
        return self.charge.decode("utf-8", errors="replace")


def decoder_publish(drapeaux, corps, protocole=MQTT311):
    """PUBLISH reçu → (Message, identifiant de paquet ou None). En QoS 1 et 2, un identifiant suit le topic ; en MQTT 5,
    les propriétés viennent ensuite."""
    topic, pos = _chaine(corps, 0)
    qos, retain = (drapeaux >> 1) & 0x03, bool(drapeaux & 0x01)
    identifiant = None
    if qos:
        identifiant, pos = int.from_bytes(corps[pos:pos + 2], "big"), pos + 2
    proprietes = {}
    if protocole == MQTT5:
        proprietes, pos = decoder_proprietes(corps, pos)
    return Message(topic, bytes(corps[pos:]), qos, retain, proprietes, identifiant, bool(drapeaux & 0x08)), identifiant


def identifiant_client(prefixe="todo"):
    """Identifiant unique par processus : deux `todo` lancés en même temps ne doivent pas se déconnecter l'un l'autre
    (le broker ferme l'ancienne connexion quand un même identifiant se reconnecte). 23 caractères au plus (§ 3.1.3.1).
    Toujours fourni : certains brokers (Mosquitto 1.6) refusent l'identifiant vide en MQTT 5 au lieu d'en attribuer un."""
    return f"{prefixe}-{os.getpid()}-{os.urandom(3).hex()}"[:23]


# --------------------------------------------------------------------------------------- client
class Client:
    """Connexion à un broker MQTT.

    `protocole` : MQTT5 (5) ou MQTT311 (4). `tls=True` chiffre la connexion et vérifie le certificat du broker (autorité `ca` si
    elle est donnée, sinon celles du système). Toutes les opérations réseau ont un délai (`delai`, en secondes) : un broker
    injoignable ne bloque pas todo. Après la connexion, `serveur` contient les propriétés annoncées par le broker (MQTT 5).
    """

    def __init__(self, hote, port=None, client_id=None, utilisateur="", mot_de_passe="", tls=False, ca=None, delai=5,
                 keepalive=60, protocole=MQTT5, session_propre=True, expiration_session=None, testament=None):
        self.hote = hote
        self.port = port or (PORT_TLS if tls else PORT)
        self.client_id = client_id or identifiant_client()
        self.utilisateur, self.mot_de_passe = utilisateur, mot_de_passe
        self.tls, self.ca, self.delai, self.keepalive = tls, ca, delai, keepalive
        self.protocole = protocole
        # Session persistante : session_propre=False et, en MQTT 5, une durée de vie de session (expiration_session, en s).
        # Le broker garde alors les abonnements et les messages QoS 1 qui arrivent pendant l'absence du client.
        self.session_propre, self.expiration_session, self.testament = session_propre, expiration_session, testament
        self.session_presente = False  # CONNACK : le broker avait gardé une session pour cet identifiant
        self.serveur = {}              # propriétés du CONNACK (MQTT 5) : capacités et limites du broker
        self.trace = None              # fonction (sens, octets) appelée pour chaque paquet : « → » envoyé, « ← » reçu
        self._socket = None
        self._identifiant = 0          # dernier identifiant de paquet (SUBSCRIBE, PUBLISH QoS 1)
        self._dernier_envoi = 0.0      # pour le keepalive : PINGREQ si rien n'a été envoyé depuis un moment
        self._ping_en_attente = None   # instant d'envoi d'un PINGREQ resté sans PINGRESP
        self._reserve = []             # PUBLISH reçus pendant l'attente d'un PUBACK ou d'un SUBACK, rendus ensuite par recevoir()

    @property
    def version(self):
        return "5" if self.protocole == MQTT5 else "3.1.1"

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
        corps = self._lire(longueur)
        if self.trace:
            self.trace("←", bytes([premier]) + encoder_longueur(longueur) + corps)
        return premier >> 4, premier & 0x0F, corps

    def _envoyer(self, donnees):
        if self.trace:
            self.trace("→", donnees)
        self._socket.sendall(donnees)
        self._dernier_envoi = time.monotonic()

    def _prochain_identifiant(self):
        self._identifiant = self._identifiant % 0xFFFF + 1          # 1 à 65 535 ; 0 est interdit
        return self._identifiant

    def _deconnexion_broker(self, corps):
        """DISCONNECT envoyé par le broker (MQTT 5) → ErreurMQTT avec la raison."""
        code = corps[0] if corps else 0
        detail = ""
        if len(corps) > 1:
            try:
                detail = decoder_proprietes(corps, 1)[0].get("reason_string", "")
            except ErreurMQTT:
                pass
        return ErreurMQTT(f"le broker a fermé la session : {raison(code)}" + (f" — {detail}" if detail else ""))

    # ------------------------------------------------------------------ session
    def connecter(self):
        """Ouvre la connexion TCP (et TLS), envoie CONNECT et attend CONNACK. Lève ErreurMQTT en cas d'échec."""
        import socket                       # importés ici (4.50.0) : coûteux, et inutiles aux commandes qui ne publient rien
        import ssl
        try:
            brut = socket.create_connection((self.hote, self.port), timeout=self.delai)
        except OSError as e:
            raise ErreurMQTT(f"connexion impossible à {self.hote}:{self.port} : {getattr(e, 'strerror', None) or e}") from None
        try:
            if self.tls:
                contexte = ssl.create_default_context(cafile=self.ca or None)
                brut = contexte.wrap_socket(brut, server_hostname=self.hote)
            self._socket = brut
            self._envoyer(paquet_connect(self.client_id, self.utilisateur, self.mot_de_passe, self.keepalive, self.session_propre,
                                         self.protocole, {"session_expiry_interval": self.expiration_session or None},
                                         self.testament))
            type_, _, corps = self._lire_paquet()
        except ErreurMQTT as e:
            self.fermer()
            if self.protocole == MQTT5 and "fermé la connexion" in str(e):
                raise ErreurMQTT(f"{e} sans répondre au CONNECT MQTT 5 (broker limité à MQTT 3.1.1 ? "
                                 "`todo config set mqtt.protocol 3.1.1`)") from None
            raise
        except (OSError, ssl.SSLError, ValueError) as e:      # délai dépassé, certificat refusé…
            self.fermer()
            raise ErreurMQTT(f"échange impossible avec {self.hote}:{self.port} : {e}") from None
        if type_ != CONNACK or len(corps) < 2:
            self.fermer()
            raise ErreurMQTT(f"réponse inattendue du broker ({NOMS.get(type_, type_)} au lieu de CONNACK)")
        code = corps[1]                         # corps[0] : « session present », sans objet avec une session propre
        if self.protocole == MQTT5 and len(corps) == 2 and code == 1:
            self.fermer()                       # réponse au format 3.1.1 : le broker ne connaît pas MQTT 5
            raise ErreurMQTT("le broker ne prend pas en charge MQTT 5 (`todo config set mqtt.protocol 3.1.1`)")
        if self.protocole == MQTT5:
            try:
                self.serveur = decoder_proprietes(corps, 2)[0] if len(corps) > 2 else {}
            except ErreurMQTT as e:
                self.fermer()
                raise ErreurMQTT(f"CONNACK illisible : {e}") from None
        if code:
            self.fermer()
            if self.protocole == MQTT5:
                detail = self.serveur.get("reason_string")
                raise ErreurMQTT(f"connexion refusée par le broker : {raison(code)}" + (f" — {detail}" if detail else ""))
            raise ErreurMQTT(f"connexion refusée par le broker : {REFUS_CONNACK.get(code, f'code {code}')}")
        self.session_presente = bool(corps[0] & 0x01)
        if self.serveur.get("server_keep_alive") is not None:
            self.keepalive = self.serveur["server_keep_alive"]      # le broker impose son keepalive (MQTT 5)

    def publier(self, topic, charge, retain=False, qos=0, proprietes=None, dup=False):
        """Publie un message. QoS 0 : il part sans accusé de réception. QoS 1 : attend le PUBACK du broker et retourne son code
        de raison (0 ou 0x10 « aucun abonné » sont des succès) ; lève RefusMQTT si le broker refuse le message (≥ 0x80),
        ErreurMQTT si le PUBACK n'arrive pas.

        En 3.1.1 les propriétés sont ignorées. Si le broker annonce `maximum_qos = 0`, la QoS 1 est ramenée à 0 (§ 3.2.2.3.4).
        """
        if self._socket is None:
            raise ErreurMQTT("pas de connexion (appeler connecter() d'abord)")
        if retain and self.serveur.get("retain_available", 1) == 0:
            raise RefusMQTT("le broker n'accepte pas les messages retenus (retain_available = 0)", 0x9A)
        qos = min(qos, self.serveur.get("maximum_qos", 2))
        identifiant = self._prochain_identifiant() if qos else None
        try:
            self._envoyer(paquet_publish(topic, charge, retain, qos, identifiant, dup, self.protocole, proprietes))
        except OSError as e:
            raise ErreurMQTT(f"envoi impossible vers {self.hote}:{self.port} : {e}") from None
        if not qos:
            return 0
        return self._attendre_puback(identifiant)

    def _attendre_puback(self, identifiant):
        fin = time.monotonic() + self.delai
        while True:
            reste = fin - time.monotonic()
            try:
                if reste <= 0 or not self._donnees_en_attente(reste):
                    raise ErreurMQTT(f"pas d'accusé de réception (PUBACK) du broker en {self.delai} s")
                type_, drapeaux, corps = self._lire_paquet()
            except (OSError, ValueError) as e:
                raise ErreurMQTT(f"connexion perdue en attendant PUBACK : {e}") from None
            if type_ == DISCONNECT:
                raise self._deconnexion_broker(corps)
            if type_ == PUBLISH:                                   # session reprise : le broker livre déjà les messages en attente
                self._reserve.append(decoder_publish(drapeaux, corps, self.protocole)[0])
                continue
            if type_ != PUBACK or int.from_bytes(corps[:2], "big") != identifiant:
                continue                                           # autre paquet : sans objet ici
            code = corps[2] if len(corps) > 2 else 0               # MQTT 5 : code omis quand c'est 0 (succès)
            if code >= 0x80:
                detail = ""
                if len(corps) > 3:
                    detail = decoder_proprietes(corps, 3)[0].get("reason_string", "")
                raise RefusMQTT(f"message refusé par le broker : {raison(code)}" + (f" — {detail}" if detail else ""), code)
            return code

    def abonner(self, filtres, qos=0, retain_handling=0, retain_as_published=False):
        """SUBSCRIBE puis SUBACK : retourne la QoS accordée pour chaque filtre ; lève ErreurMQTT si un filtre est refusé.

        Les messages retenus des topics concernés arrivent juste après (drapeau RETAIN à 1), puis les nouveaux (RETAIN à 0).
        `retain_handling=2` (MQTT 5) : le broker n'envoie pas les messages retenus.
        """
        if self._socket is None:
            raise ErreurMQTT("pas de connexion (appeler connecter() d'abord)")
        identifiant = self._prochain_identifiant()
        try:
            self._envoyer(paquet_subscribe(identifiant, filtres, qos, self.protocole, retain_handling, retain_as_published))
            while True:
                type_, drapeaux, corps = self._lire_paquet()
                if type_ == SUBACK:
                    break
                if type_ == DISCONNECT:
                    raise self._deconnexion_broker(corps)
                if type_ == PUBLISH:                                 # permis avant SUBACK : gardé pour recevoir()
                    self._reserve.append(decoder_publish(drapeaux, corps, self.protocole)[0])
                    continue
                raise ErreurMQTT(f"réponse inattendue du broker ({NOMS.get(type_, type_)} au lieu de SUBACK)")
        except OSError as e:
            raise ErreurMQTT(f"abonnement impossible : {e}") from None
        if int.from_bytes(corps[:2], "big") != identifiant:
            raise ErreurMQTT("SUBACK ne correspond pas à l'abonnement demandé")
        pos = 2
        if self.protocole == MQTT5:
            _, pos = decoder_proprietes(corps, pos)
        codes = list(corps[pos:])
        refuses = [f"{f} ({raison(code) if self.protocole == MQTT5 else 'refus'})" for f, code in zip(filtres, codes) if code >= 0x80]
        if refuses:
            raise ErreurMQTT(f"abonnement refusé par le broker : {', '.join(refuses)}")
        return codes

    def _donnees_en_attente(self, attente):
        """Vrai si un paquet commence à arriver dans les `attente` secondes. TLS : des octets déjà déchiffrés comptent aussi."""
        if self.tls and self._socket.pending():
            return True
        pret, _, _ = select.select([self._socket], [], [], max(0.0, attente))
        return bool(pret)

    def acquitter(self, message):
        """PUBACK d'un message QoS 1 reçu avec `recevoir(acquitter=False)` : à appeler une fois le message traité. Si le client
        disparaît avant, le broker le renverra (session persistante) : « au moins une fois »."""
        if message.qos == 1 and message.identifiant is not None:
            try:
                self._envoyer(paquet(PUBACK, 0, message.identifiant.to_bytes(2, "big")))
            except OSError as e:
                raise ErreurMQTT(f"connexion perdue : {e}") from None

    def recevoir(self, attente=None, acquitter=True):
        """Attend le prochain message : Message, None si rien n'est arrivé pendant `attente` secondes (None = sans limite).

        Entretient la connexion : un PINGREQ part quand rien n'a été envoyé depuis la moitié du keepalive ; sans PINGRESP
        dans le délai, la connexion est considérée comme perdue (ErreurMQTT). Un broker qui ne reçoit rien pendant 1,5 fois
        le keepalive coupe la connexion : c'est ce que le PINGREQ évite.
        """
        if self._reserve:                                          # messages arrivés pendant une autre attente
            message = self._reserve.pop(0)
            if acquitter:
                self.acquitter(message)
            return message
        fin = None if attente is None else time.monotonic() + attente
        while True:
            maintenant = time.monotonic()
            if self._ping_en_attente and maintenant - self._ping_en_attente > self.delai:
                raise ErreurMQTT("le broker ne répond plus (PINGREQ sans PINGRESP) : connexion perdue")
            prochain_ping = self._dernier_envoi + self.keepalive / 2 if self.keepalive else float("inf")
            if maintenant >= prochain_ping and not self._ping_en_attente:
                try:
                    self._envoyer(PAQUET_PINGREQ)
                except OSError as e:
                    raise ErreurMQTT(f"connexion perdue : {e}") from None
                self._ping_en_attente = maintenant
                prochain_ping = maintenant + self.keepalive / 2
            limites = [prochain_ping - maintenant]
            if self._ping_en_attente:
                limites.append(self._ping_en_attente + self.delai - maintenant)
            if fin is not None:
                if maintenant >= fin:
                    return None
                limites.append(fin - maintenant)
            try:
                if not self._donnees_en_attente(min(limites)):
                    continue
                type_, drapeaux, corps = self._lire_paquet()
            except (OSError, ValueError, ErreurMQTT) as e:
                raise ErreurMQTT(f"connexion perdue : {e}") from None
            if type_ == PINGRESP:
                self._ping_en_attente = None
            elif type_ == DISCONNECT:
                raise self._deconnexion_broker(corps)
            elif type_ == PUBLISH:
                message, _ = decoder_publish(drapeaux, corps, self.protocole)
                if acquitter:                                          # accusé de réception (si le broker accorde QoS 1)
                    self.acquitter(message)
                return message
            # autre paquet (PUBACK, SUBACK tardif…) : ignoré

    def deconnecter(self):
        """DISCONNECT, puis attend que le broker ferme la connexion : il a alors lu tout ce qui précède.

        En QoS 0, fermer la connexion trop tôt pourrait perdre les derniers messages encore en transit ; attendre la
        fermeture côté broker (fin de flux) garantit qu'il les a reçus, sans accusé de réception propre à chaque message.
        """
        if self._socket is None:
            return
        try:
            self._envoyer(PAQUET_DISCONNECT)
            if not self.tls:
                import socket
                self._socket.shutdown(socket.SHUT_WR)
            self._socket.settimeout(self.delai)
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
