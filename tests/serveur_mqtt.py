"""Faux broker MQTT 3.1.1 pour les tests : accepte des connexions, note CONNECT et PUBLISH, répond CONNACK.

Il décode les paquets lui-même, sans importer le code du programme (voir `outils.py`) : il vérifie donc, de l'extérieur,
que ce que todo envoie est du MQTT valide. Il garde aussi les messages retenus comme un vrai broker (une charge vide efface
le topic), pour vérifier ce qu'un abonné verrait.
"""
import socket
import threading


class Broker:
    def __init__(self, code_connack=0):
        self.code_connack = code_connack           # 0 = accepté ; 4 = mauvais identifiants ; 5 = non autorisé
        self.connexions = []                       # une entrée par CONNECT : dict (protocole, niveau, drapeaux, client_id…)
        self.publications = []                     # (topic, charge, retain, qos) dans l'ordre d'arrivée
        self.retenus = {}                          # topic -> charge, comme un vrai broker
        self.deconnexions = 0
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
        connexion.settimeout(10)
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
            connexion.close()
