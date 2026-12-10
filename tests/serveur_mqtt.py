"""Faux broker MQTT 3.1.1 pour les tests : accepte des connexions, note CONNECT, PUBLISH et SUBSCRIBE, répond CONNACK et SUBACK,
transmet les messages aux abonnés et répond aux PINGREQ.

Il décode les paquets lui-même, sans importer le code du programme (voir `outils.py`) : il vérifie donc, de l'extérieur,
que ce que todo envoie est du MQTT valide. Il garde aussi les messages retenus comme un vrai broker (une charge vide efface
le topic), pour vérifier ce qu'un abonné verrait.
"""
import socket
import threading
import time


def correspond(filtre, topic):
    """Le topic correspond-il au filtre (jokers + et #) ? Écrit ici sans rien emprunter au programme."""
    f, t = filtre.split("/"), topic.split("/")
    for i, niveau in enumerate(f):
        if niveau == "#":
            return True
        if i >= len(t) or (niveau != "+" and niveau != t[i]):
            return False
    return len(f) == len(t)


def _chaine(texte):
    donnees = texte.encode("utf-8")
    return len(donnees).to_bytes(2, "big") + donnees


def _longueur(n):
    octets = bytearray()
    while True:
        octet, n = n % 128, n // 128
        octets.append(octet | (0x80 if n else 0))
        if not n:
            return bytes(octets)


def _publish(topic, charge, retain):
    corps = _chaine(topic) + charge.encode("utf-8")
    return bytes([0x30 | (1 if retain else 0)]) + _longueur(len(corps)) + corps


class Broker:
    def __init__(self, code_connack=0, code_suback=None):
        self.code_connack = code_connack           # 0 = accepté ; 4 = mauvais identifiants ; 5 = non autorisé
        self.code_suback = code_suback             # None = QoS 0 accordée ; 0x80 = abonnement refusé
        self.connexions = []                       # une entrée par CONNECT : dict (protocole, niveau, drapeaux, client_id…)
        self.publications = []                     # (topic, charge, retain, qos) dans l'ordre d'arrivée
        self.retenus = {}                          # topic -> charge, comme un vrai broker
        self.deconnexions = 0
        self.abonnements = []                      # (identifiant de paquet, [(filtre, qos demandée)]) par SUBSCRIBE
        self.pings = 0
        self._abonnes = []                         # (connexion, [filtres]) des clients abonnés
        self.erreurs = []
        self._verrou = threading.Lock()
        self._ecoute = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._ecoute.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._ecoute.bind(("127.0.0.1", 0))
        self._ecoute.listen(16)
        self.port = self._ecoute.getsockname()[1]
        self._actif = True
        threading.Thread(target=self._accepter, daemon=True).start()

    def env(self, **autres):
        """Variables d'environnement qui dirigent todo vers ce broker (TODO_MQTT_HOST, TODO_MQTT_PORT, autres réglages)."""
        return {"TODO_MQTT_HOST": "127.0.0.1", "TODO_MQTT_PORT": str(self.port),
                **{f"TODO_MQTT_{k.upper()}": str(v) for k, v in autres.items()}}

    def publier(self, topic, charge, retain=False):
        """Publie comme un autre client : retenu si demandé, transmis aux abonnés avec RETAIN à 0 (message nouveau)."""
        with self._verrou:
            if retain:
                if charge:
                    self.retenus[topic] = charge
                else:
                    self.retenus.pop(topic, None)
            abonnes = list(self._abonnes)
        for connexion, filtres in abonnes:
            if any(correspond(f, topic) for f in filtres):
                try:
                    connexion.sendall(_publish(topic, charge, False))
                except OSError:
                    pass

    def couper(self):
        """Ferme brutalement la connexion des abonnés (panne du broker)."""
        with self._verrou:
            abonnes = list(self._abonnes)
        for connexion, _ in abonnes:
            try:
                connexion.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def attendre_abonnement(self, delai=10):
        """Attend qu'un client se soit abonné (et ait reçu les messages retenus)."""
        fin = time.time() + delai
        while time.time() < fin:
            with self._verrou:
                if self._abonnes:
                    return True
            time.sleep(0.02)
        raise AssertionError("aucun abonnement reçu")

    def fermer(self):
        self._actif = False
        try:
            self._ecoute.shutdown(socket.SHUT_RDWR)     # réveille accept() : close() seul laisserait le port écouter
        except OSError:
            pass
        try:
            self._ecoute.close()
        except OSError:
            pass

    # ------------------------------------------------------------------ réception
    def _accepter(self):
        while self._actif:
            try:
                connexion, _ = self._ecoute.accept()
            except OSError:
                return
            threading.Thread(target=self._servir, args=(connexion,), daemon=True).start()

    @staticmethod
    def _lire(connexion, n):
        donnees = b""
        while len(donnees) < n:
            morceau = connexion.recv(n - len(donnees))
            if not morceau:
                raise EOFError
            donnees += morceau
        return donnees

    def _paquet(self, connexion):
        premier = self._lire(connexion, 1)[0]
        longueur, multiplicateur = 0, 1
        for _ in range(4):
            octet = self._lire(connexion, 1)[0]
            longueur += (octet & 0x7F) * multiplicateur
            if not octet & 0x80:
                break
            multiplicateur *= 128
        return premier >> 4, premier & 0x0F, self._lire(connexion, longueur)

    @staticmethod
    def _chaine(corps, pos):
        n = int.from_bytes(corps[pos:pos + 2], "big")
        return corps[pos + 2:pos + 2 + n].decode("utf-8"), pos + 2 + n

    def _servir(self, connexion):
        connexion.settimeout(60)        # un abonné peut rester longtemps silencieux
        try:
            type_, _, corps = self._paquet(connexion)
            if type_ != 1:
                self.erreurs.append(f"premier paquet de type {type_}, CONNECT attendu")
                return
            protocole, pos = self._chaine(corps, 0)
            niveau, drapeaux = corps[pos], corps[pos + 1]
            keepalive = int.from_bytes(corps[pos + 2:pos + 4], "big")
            client_id, pos = self._chaine(corps, pos + 4)
            utilisateur = mot_de_passe = None
            if drapeaux & 0x80:
                utilisateur, pos = self._chaine(corps, pos)
            if drapeaux & 0x40:
                mot_de_passe, pos = self._chaine(corps, pos)
            with self._verrou:
                self.connexions.append({"protocole": protocole, "niveau": niveau, "session_propre": bool(drapeaux & 0x02),
                                        "keepalive": keepalive, "client_id": client_id, "utilisateur": utilisateur,
                                        "mot_de_passe": mot_de_passe})
            connexion.sendall(bytes([0x20, 2, 0, self.code_connack]))
            if self.code_connack:
                return
            while True:
                type_, drapeaux, corps = self._paquet(connexion)
                if type_ == 3:
                    topic, pos = self._chaine(corps, 0)
                    qos, retain = (drapeaux >> 1) & 3, bool(drapeaux & 1)
                    if qos:
                        pos += 2                      # identifiant de paquet (QoS 1 et 2)
                    charge = corps[pos:].decode("utf-8")
                    with self._verrou:
                        self.publications.append((topic, charge, retain, qos))
                        if retain:
                            if charge:
                                self.retenus[topic] = charge
                            else:
                                self.retenus.pop(topic, None)
                elif type_ == 8:                      # SUBSCRIBE : drapeaux 0010 imposés
                    if drapeaux != 0x02:
                        self.erreurs.append(f"SUBSCRIBE avec les drapeaux {drapeaux:04b} au lieu de 0010")
                    identifiant, pos, demandes = int.from_bytes(corps[:2], "big"), 2, []
                    while pos < len(corps):
                        filtre, pos = self._chaine(corps, pos)
                        demandes.append((filtre, corps[pos]))
                        pos += 1
                    codes = [self.code_suback if self.code_suback is not None else 0 for _ in demandes]
                    connexion.sendall(bytes([0x90]) + _longueur(2 + len(codes)) + identifiant.to_bytes(2, "big") + bytes(codes))
                    filtres = [f for (f, _), code in zip(demandes, codes) if code != 0x80]
                    with self._verrou:
                        self.abonnements.append((identifiant, demandes))
                        retenus = [(t, c) for t, c in self.retenus.items() if any(correspond(f, t) for f in filtres)]
                    for topic, charge in retenus:     # les messages retenus d'abord, avec RETAIN à 1
                        connexion.sendall(_publish(topic, charge, True))
                    with self._verrou:
                        self._abonnes.append((connexion, filtres))
                elif type_ == 12:                     # PINGREQ → PINGRESP
                    with self._verrou:
                        self.pings += 1
                    connexion.sendall(bytes([0xD0, 0]))
                elif type_ == 14:
                    with self._verrou:
                        self.deconnexions += 1
                    return
                else:
                    self.erreurs.append(f"paquet inattendu de type {type_}")
                    return
        except (EOFError, OSError):
            pass
        finally:
            with self._verrou:
                self._abonnes = [(c, f) for c, f in self._abonnes if c is not connexion]
            connexion.close()
