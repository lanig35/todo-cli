"""Faux broker MQTT (5 et 3.1.1) pour les tests : accepte des connexions, note CONNECT, PUBLISH et SUBSCRIBE, répond CONNACK,
PUBACK et SUBACK, transmet les messages aux abonnés et répond aux PINGREQ. Il gère aussi les sessions persistantes (messages
QoS 1 gardés pour un client absent, renvoi avec DUP de ceux qu'il n'avait pas acquittés), le testament (publié quand un client
disparaît sans DISCONNECT) et l'option d'abonnement « retain as published ».

Il décode les paquets lui-même, sans importer le code du programme (voir `outils.py`) : il vérifie donc, de l'extérieur,
que ce que todo envoie est du MQTT valide. Il garde aussi les messages retenus comme un vrai broker (une charge vide efface
le topic), pour vérifier ce qu'un abonné verrait.
"""
import socket
import threading
import time

# Propriétés MQTT 5 que le faux broker sait lire : identifiant → (nom, type)
PROPRIETES = {0x01: ("payload_format_indicator", "o"), 0x02: ("message_expiry_interval", "4"), 0x03: ("content_type", "s"),
              0x08: ("response_topic", "s"), 0x09: ("correlation_data", "b"), 0x0B: ("subscription_identifier", "v"),
              0x11: ("session_expiry_interval", "4"), 0x13: ("server_keep_alive", "2"), 0x17: ("request_problem_information", "o"), 0x18: ("will_delay_interval", "4"),
              0x19: ("request_response_information", "o"), 0x1F: ("reason_string", "s"), 0x21: ("receive_maximum", "2"),
              0x22: ("topic_alias_maximum", "2"), 0x23: ("topic_alias", "2"), 0x24: ("maximum_qos", "o"),
              0x25: ("retain_available", "o"), 0x26: ("user_property", "p"), 0x27: ("maximum_packet_size", "4")}
CODES_V5 = {4: 0x86, 5: 0x87}      # refus de CONNACK 3.1.1 → code de raison MQTT 5 équivalent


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
    donnees = texte.encode("utf-8") if isinstance(texte, str) else texte
    return len(donnees).to_bytes(2, "big") + donnees


def _longueur(n):
    octets = bytearray()
    while True:
        octet, n = n % 128, n // 128
        octets.append(octet | (0x80 if n else 0))
        if not n:
            return bytes(octets)


def _varint(donnees, pos):
    valeur, mult = 0, 1
    while True:
        octet = donnees[pos]
        pos += 1
        valeur += (octet & 0x7F) * mult
        if not octet & 0x80:
            return valeur, pos
        mult *= 128


def lire_proprietes(donnees, pos):
    """Bloc de propriétés MQTT 5 → (dict, octets bruts du bloc, position suivante)."""
    debut = pos
    longueur, pos = _varint(donnees, pos)
    fin = pos + longueur
    proprietes = {}
    while pos < fin:
        ident, pos = _varint(donnees, pos)
        nom, type_ = PROPRIETES[ident]
        if type_ == "o":
            valeur, pos = donnees[pos], pos + 1
        elif type_ == "2":
            valeur, pos = int.from_bytes(donnees[pos:pos + 2], "big"), pos + 2
        elif type_ == "4":
            valeur, pos = int.from_bytes(donnees[pos:pos + 4], "big"), pos + 4
        elif type_ == "v":
            valeur, pos = _varint(donnees, pos)
        elif type_ in "sb":
            n = int.from_bytes(donnees[pos:pos + 2], "big")
            brut = bytes(donnees[pos + 2:pos + 2 + n])
            valeur, pos = (brut.decode("utf-8") if type_ == "s" else brut), pos + 2 + n
        else:
            n = int.from_bytes(donnees[pos:pos + 2], "big")
            cle = donnees[pos + 2:pos + 2 + n].decode("utf-8")
            pos += 2 + n
            n = int.from_bytes(donnees[pos:pos + 2], "big")
            proprietes.setdefault(nom, []).append((cle, donnees[pos + 2:pos + 2 + n].decode("utf-8")))
            pos += 2 + n
            continue
        proprietes[nom] = valeur
    return proprietes, bytes(donnees[debut:fin]), fin


def proprietes(**valeurs):
    """Bloc de propriétés MQTT 5 encodé (pour CONNACK ou un message transmis) : proprietes(receive_maximum=2, …)."""
    noms = {nom: (ident, type_) for ident, (nom, type_) in PROPRIETES.items()}
    corps = b""
    for nom, valeur in valeurs.items():
        ident, type_ = noms[nom]
        if type_ == "p":
            for cle, v in valeur:
                corps += _longueur(ident) + _chaine(cle) + _chaine(v)
            continue
        corps += _longueur(ident)
        if type_ == "o":
            corps += bytes([valeur])
        elif type_ == "2":
            corps += valeur.to_bytes(2, "big")
        elif type_ == "4":
            corps += valeur.to_bytes(4, "big")
        elif type_ == "v":
            corps += _longueur(valeur)
        else:
            corps += _chaine(valeur)
    return _longueur(len(corps)) + corps


def _publish(topic, charge, retain, v5, brut_proprietes=b"\x00", qos=0, identifiant=1, dup=False):
    corps = _chaine(topic)
    if qos:
        corps += identifiant.to_bytes(2, "big")
    if v5:
        corps += brut_proprietes or b"\x00"
    corps += charge.encode("utf-8") if isinstance(charge, str) else charge
    return bytes([0x30 | (0x08 if dup else 0) | (qos << 1) | (1 if retain else 0)]) + _longueur(len(corps)) + corps


class _Session:
    """Ce que le broker sait d'un identifiant de client : abonnements, messages QoS 1 en vol (envoyés, pas acquittés) et en
    attente (arrivés pendant son absence). Une session persistante (clean start à 0) survit à la déconnexion."""

    def __init__(self, client_id, persistante, v5):
        self.client_id, self.persistante, self.v5 = client_id, persistante, v5
        self.connexion = None
        self.filtres = {}              # filtre -> octet d'options (QoS dans les bits 0-1, retain as published bit 3…)
        self.en_vol = {}               # identifiant -> (topic, charge, retain, brut)
        self.attente = []              # (topic, charge, retain, brut) reçus pendant l'absence
        self.prochain = 0
        self.minuteur = None           # testament différé (will delay)

    def identifiant(self):
        self.prochain = self.prochain % 0xFFFF + 1
        return self.prochain


class Broker:
    def __init__(self, code_connack=0, code_suback=None, code_puback=0, sans_puback=False, v311_seulement=False,
                 proprietes_connack=b"", nom_comme_identifiant=False):
        self.nom_comme_identifiant = nom_comme_identifiant  # comme `use_username_as_clientid true` dans Mosquitto
        self.code_connack = code_connack           # 0 = accepté ; 4 = mauvais identifiants ; 5 = non autorisé (traduit en MQTT 5)
        self.code_suback = code_suback             # None = QoS demandée accordée ; 0x80 (ou 0x87…) = abonnement refusé
        self.code_puback = code_puback             # code de raison des PUBACK (MQTT 5) : 0 = succès, 0x87 = non autorisé…
        self.sans_puback = sans_puback             # True : ne jamais acquitter un PUBLISH QoS 1 (accusé perdu)
        self.v311_seulement = v311_seulement       # True : broker qui ne connaît pas MQTT 5 (CONNACK 3.1.1 code 1)
        self.proprietes_connack = proprietes_connack  # bloc de propriétés brut ajouté au CONNACK MQTT 5
        self.connexions = []                       # une entrée par CONNECT : dict (protocole, niveau, drapeaux, client_id…)
        self.publications = []                     # (topic, charge, retain, qos) dans l'ordre d'arrivée
        self.details = []                          # même ordre : dict (topic, qos, dup, identifiant, proprietes)
        self.retenus = {}                          # topic -> charge, comme un vrai broker
        self._retenus_proprietes = {}              # topic -> bloc de propriétés brut (MQTT 5)
        self.deconnexions = 0
        self.abonnements = []                      # (identifiant de paquet, [(filtre, options)]) par SUBSCRIBE
        self.pubacks_recus = 0                     # PUBACK envoyés par un abonné pour un message QoS 1
        self.pings = 0
        self.testaments = []                       # (topic, charge) publiés pour un client disparu sans DISCONNECT
        self._sessions = {}                        # identifiant de client -> _Session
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

    def publier(self, topic, charge, retain=False, qos=0, brut_proprietes=b"\x00"):
        """Publie comme un autre client : retenu si demandé, transmis aux abonnés (RETAIN à 0, sauf « retain as published »)."""
        with self._verrou:
            if retain:
                if charge:
                    self.retenus[topic] = charge
                    self._retenus_proprietes[topic] = brut_proprietes
                else:
                    self.retenus.pop(topic, None)
        self._transmettre(topic, charge, qos, brut_proprietes, retain)

    def _transmettre(self, topic, charge, qos, brut_proprietes, retain=False, sauf=None):
        """Remet un message à chaque session abonnée : en direct si le client est là, sinon en attente (QoS 1, session persistante)."""
        envois = []
        with self._verrou:
            for session in self._sessions.values():
                if sauf is not None and session.connexion is sauf:
                    continue
                options = [o for f, o in session.filtres.items() if correspond(f, topic)]
                if not options:
                    continue
                q = min(qos, max(o & 3 for o in options))
                garde = retain and any(o & 0x08 for o in options) and session.v5
                if session.connexion is None:
                    if q:
                        session.attente.append((topic, charge, garde, brut_proprietes))
                    continue
                ident = session.identifiant()
                if q:
                    session.en_vol[ident] = (topic, charge, garde, brut_proprietes)
                envois.append((session.connexion, _publish(topic, charge, garde, session.v5, brut_proprietes, q, ident)))
        for connexion, donnees in envois:
            try:
                connexion.sendall(donnees)
            except OSError:
                pass

    @property
    def _abonnes(self):
        """Connexions ouvertes avec au moins un abonnement."""
        return [(s.connexion, s) for s in self._sessions.values() if s.connexion is not None and s.filtres]

    def session(self, client_id):
        return self._sessions.get(client_id)

    def couper(self):
        """Ferme brutalement la connexion des abonnés (panne du broker)."""
        with self._verrou:
            abonnes = list(self._abonnes)
        for connexion, _ in abonnes:
            try:
                connexion.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def expulser(self, code=0x8E, raison=""):
        """MQTT 5 : envoie DISCONNECT aux abonnés (code de raison, raison lisible facultative), puis ferme."""
        with self._verrou:
            abonnes = list(self._abonnes)
        corps = bytes([code]) + (proprietes(reason_string=raison) if raison else b"\x00")
        for connexion, _ in abonnes:
            try:
                connexion.sendall(bytes([0xE0]) + _longueur(len(corps)) + corps)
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
            pos += 4
            v5 = niveau == 5
            props = {}
            if v5:
                props, _, pos = lire_proprietes(corps, pos)
            client_id, pos = self._chaine(corps, pos)
            testament = None
            if drapeaux & 0x04:                       # testament : [propriétés], topic, charge (binaire)
                will_props = {}
                if v5:
                    will_props, _, pos = lire_proprietes(corps, pos)
                will_topic, pos = self._chaine(corps, pos)
                n = int.from_bytes(corps[pos:pos + 2], "big")
                testament = {"topic": will_topic, "charge": corps[pos + 2:pos + 2 + n].decode("utf-8"), "qos": (drapeaux >> 3) & 3,
                             "retain": bool(drapeaux & 0x20), "delai": will_props.get("will_delay_interval", 0),
                             "proprietes": will_props}
                pos += 2 + n
            utilisateur = mot_de_passe = None
            if drapeaux & 0x80:
                utilisateur, pos = self._chaine(corps, pos)
            if drapeaux & 0x40:
                mot_de_passe, pos = self._chaine(corps, pos)
            with self._verrou:
                self.connexions.append({"protocole": protocole, "niveau": niveau, "session_propre": bool(drapeaux & 0x02),
                                        "keepalive": keepalive, "client_id": client_id, "utilisateur": utilisateur,
                                        "mot_de_passe": mot_de_passe, "proprietes": props, "testament": testament})
            if v5 and self.v311_seulement:
                connexion.sendall(bytes([0x20, 2, 0, 1]))      # réponse 3.1.1 : « version du protocole refusée »
                return
            if self.code_connack:
                code = CODES_V5.get(self.code_connack, self.code_connack) if v5 else self.code_connack
                connexion.sendall(bytes([0x20, 3, 0, code, 0]) if v5 else bytes([0x20, 2, 0, code]))
                return
            if self.nom_comme_identifiant and utilisateur:
                client_id = utilisateur                # l'identifiant annoncé est ignoré : c'est le compte qui compte
            with self._verrou:
                session = self._sessions.get(client_id)
                ancienne = session.connexion if session else None
                ancienne_v5 = session.v5 if session else False
                presente = bool(session) and not (drapeaux & 0x02) and session.persistante
                if session and session.minuteur:
                    session.minuteur.cancel()         # revenu avant la fin du « will delay » : pas de testament
                if not presente:
                    session = self._sessions[client_id] = _Session(client_id, not (drapeaux & 0x02), v5)
                session.connexion, session.v5, session.persistante = connexion, v5, not (drapeaux & 0x02)
                self.connexions[-1]["session_presente"] = presente
                renvois = [(i, m, True) for i, m in session.en_vol.items()]
                for m in session.attente:
                    ident = session.identifiant()
                    session.en_vol[ident] = m
                    renvois.append((ident, m, False))
                session.attente = []
            if ancienne is not None:                  # même identifiant déjà connecté : l'ancienne connexion est chassée
                try:
                    if ancienne_v5:
                        ancienne.sendall(bytes([0xE0, 2, 0x8E, 0]))
                    ancienne.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            if v5:
                corps_ack = bytes([1 if presente else 0, 0]) + (self.proprietes_connack or b"\x00")
                connexion.sendall(bytes([0x20]) + _longueur(len(corps_ack)) + corps_ack)
            else:
                connexion.sendall(bytes([0x20, 2, 1 if presente else 0, 0]))
            for ident, (topic, charge, garde, brut), dup in renvois:   # session reprise : messages en attente, aussitôt
                connexion.sendall(_publish(topic, charge, garde, v5, brut, 1, ident, dup))
            deconnecte = False
            while True:
                type_, drapeaux, corps = self._paquet(connexion)
                if type_ == 3:
                    topic, pos = self._chaine(corps, 0)
                    qos, retain, dup = (drapeaux >> 1) & 3, bool(drapeaux & 1), bool(drapeaux & 8)
                    identifiant = None
                    if qos:
                        identifiant, pos = int.from_bytes(corps[pos:pos + 2], "big"), pos + 2
                    props, brut, pos = lire_proprietes(corps, pos) if v5 else ({}, b"\x00", pos)
                    charge = corps[pos:].decode("utf-8")
                    with self._verrou:
                        self.publications.append((topic, charge, retain, qos))
                        self.details.append({"topic": topic, "qos": qos, "dup": dup, "identifiant": identifiant,
                                             "proprietes": props, "v5": v5})
                        if retain:
                            if charge:
                                self.retenus[topic] = charge
                                self._retenus_proprietes[topic] = brut
                            else:
                                self.retenus.pop(topic, None)
                    if qos and not self.sans_puback:
                        if v5 and self.code_puback:
                            connexion.sendall(bytes([0x40, 4]) + identifiant.to_bytes(2, "big") + bytes([self.code_puback, 0]))
                        else:
                            connexion.sendall(bytes([0x40, 2]) + identifiant.to_bytes(2, "big"))
                    if not (v5 and self.code_puback >= 0x80):
                        self._transmettre(topic, charge, qos, brut, retain, sauf=connexion)
                elif type_ == 4:                      # PUBACK d'un abonné (message QoS 1 transmis)
                    with self._verrou:
                        self.pubacks_recus += 1
                        session.en_vol.pop(int.from_bytes(corps[:2], "big"), None)
                elif type_ == 8:                      # SUBSCRIBE : drapeaux 0010 imposés
                    if drapeaux != 0x02:
                        self.erreurs.append(f"SUBSCRIBE avec les drapeaux {drapeaux:04b} au lieu de 0010")
                    identifiant, pos, demandes = int.from_bytes(corps[:2], "big"), 2, []
                    if v5:
                        _, _, pos = lire_proprietes(corps, pos)
                    while pos < len(corps):
                        filtre, pos = self._chaine(corps, pos)
                        demandes.append((filtre, corps[pos]))
                        pos += 1
                    codes = [self.code_suback if self.code_suback is not None else (options & 3) for _, options in demandes]
                    reponse = identifiant.to_bytes(2, "big") + (b"\x00" if v5 else b"") + bytes(codes)
                    connexion.sendall(bytes([0x90]) + _longueur(len(reponse)) + reponse)
                    retenir = [f for (f, options), code in zip(demandes, codes) if code < 0x80 and not (v5 and (options >> 4) & 3 == 2)]
                    with self._verrou:
                        self.abonnements.append((identifiant, demandes))
                        retenus = [(t, c, self._retenus_proprietes.get(t, b"\x00")) for t, c in self.retenus.items()
                                   if any(correspond(f, t) for f in retenir)]
                    for topic, charge, brut in retenus:     # les messages retenus d'abord, avec RETAIN à 1
                        connexion.sendall(_publish(topic, charge, True, v5, brut))
                    with self._verrou:
                        for (f, options), code in zip(demandes, codes):
                            if code < 0x80:
                                session.filtres[f] = (options & ~3) | code
                elif type_ == 12:                     # PINGREQ → PINGRESP
                    with self._verrou:
                        self.pings += 1
                    connexion.sendall(bytes([0xD0, 0]))
                elif type_ == 14:
                    with self._verrou:
                        self.deconnexions += 1
                    deconnecte = True
                    return
                else:
                    self.erreurs.append(f"paquet inattendu de type {type_}")
                    return
        except (EOFError, OSError):
            pass
        except Exception as e:                        # paquet mal formé : noté, pour que le test échoue clairement
            self.erreurs.append(f"paquet illisible : {e!r}")
        finally:
            self._fin_de_connexion(connexion, locals().get("session"), locals().get("testament"), locals().get("deconnecte", True))
            connexion.close()

    def _fin_de_connexion(self, connexion, session, testament, deconnecte):
        """Connexion fermée : la session persiste ou disparaît ; sans DISCONNECT, le testament est publié (après son délai)."""
        if session is None or session.connexion is not connexion:
            return
        with self._verrou:
            session.connexion = None
            if not session.persistante and self._sessions.get(session.client_id) is session:
                self._sessions.pop(session.client_id, None)
        if testament and not deconnecte:
            def publier_testament():
                with self._verrou:
                    self.testaments.append((testament["topic"], testament["charge"]))
                self.publier(testament["topic"], testament["charge"], retain=testament["retain"], qos=testament["qos"])
            if testament["delai"]:
                session.minuteur = threading.Timer(testament["delai"], publier_testament)
                session.minuteur.daemon = True
                session.minuteur.start()
            else:
                publier_testament()
