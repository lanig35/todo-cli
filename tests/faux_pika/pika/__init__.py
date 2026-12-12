"""Faux `pika` pour les tests : se substitue au vrai (PYTHONPATH) dans le processus `todo` lancé par un test.

Pas de réseau : un « broker » imaginaire vit dans un fichier JSON (variable FAUX_PIKA), relu et réécrit à chaque appel, que le
test prépare puis inspecte. Il connaît exchanges, files et liaisons, répond comme RabbitMQ aux déclarations (passive : 404 si
absent ; active : 406 si l'élément existe avec d'autres réglages ; 403 pour un nom que l'on a interdit), et note chaque
connexion (hôte, port, vhost, identifiants, TLS, propriétés du client).

Il est écrit sans rien importer du programme (voir `outils.py`) : il vérifie de l'extérieur ce que todo demande au broker.

État (clés du fichier) :
    mode         "ok" (défaut), "injoignable", "auth" (identifiants refusés), "vhost" (vhost refusé)
    version      version annoncée par le serveur (défaut "3.8.0")
    interdits    noms auxquels l'utilisateur n'a pas droit (403)
    exchanges    {nom: {"type", "durable", "arguments"}}
    files        {nom: {"durable", "arguments", "messages", "consommateurs"}}
    liaisons     [[file, exchange, clé]]
    connexions   [{"hote", "port", "vhost", "utilisateur", "mot_de_passe", "tls", "nom_serveur", "client"}]
    fermetures   nombre de connexions fermées proprement
    publications [{"exchange", "cle", "corps", "proprietes"}] : tout ce qui a été publié par todo
    qos          dernier prefetch_count demandé
    couper_apres coupe la connexion (StreamLostError) après ce nombre de messages livrés (une fois)

Messages : files[nom]["contenu"] = [{"corps", "proprietes", "cle", "exchange", "retours"}]. Le routage suit RabbitMQ :
exchange par défaut (clé = nom de la file), `fanout`, `topic` (jokers * et #), `alternate-exchange` quand rien ne correspond ;
un refus (basic_reject sans requeue) ou trop de retours (`x-delivery-limit` d'une file quorum) part vers le
`x-dead-letter-exchange` de la file, avec l'en-tête `x-death`. Les messages livrés et non acquittés reviennent dans leur file
(en tête, `redelivered`) quand la connexion se ferme ou se coupe.
"""
import json
import os

from . import exceptions

if os.environ.get("FAUX_PIKA_ABSENT"):
    raise ImportError("No module named 'pika' (faux pika : absent)")

__version__ = "1.5.1-faux"


def _lire():
    with open(os.environ["FAUX_PIKA"], encoding="utf-8") as f:
        etat = json.load(f)
    for cle, defaut in (("mode", "ok"), ("version", "3.8.0"), ("interdits", []), ("exchanges", {}), ("files", {}),
                        ("liaisons", []), ("connexions", []), ("fermetures", 0), ("publications", []), ("livres", 0)):
        etat.setdefault(cle, defaut)
    return etat


def _ecrire(etat):
    with open(os.environ["FAUX_PIKA"], "w", encoding="utf-8") as f:
        json.dump(etat, f, ensure_ascii=False, indent=1)


class PlainCredentials:
    def __init__(self, username, password, erase_on_connect=False):
        self.username, self.password = username, password


class SSLOptions:
    def __init__(self, context, server_hostname=None):
        self.context, self.server_hostname = context, server_hostname


class ConnectionParameters:
    def __init__(self, host="localhost", port=5672, virtual_host="/", credentials=None, ssl_options=None, client_properties=None,
                 **autres):
        self.host, self.port, self.virtual_host = host, port, virtual_host
        self.credentials = credentials or PlainCredentials("guest", "guest")
        self.ssl_options, self.client_properties, self.autres = ssl_options, client_properties, autres


class BasicProperties:
    CHAMPS = ("content_type", "content_encoding", "headers", "delivery_mode", "priority", "correlation_id", "reply_to",
              "expiration", "message_id", "timestamp", "type", "user_id", "app_id", "cluster_id")

    def __init__(self, **valeurs):
        for champ in self.CHAMPS:
            setattr(self, champ, valeurs.get(champ))

    def en_dict(self):
        return {c: getattr(self, c) for c in self.CHAMPS if getattr(self, c) is not None}


class _Methode:
    def __init__(self, **valeurs):
        self.__dict__.update(valeurs)


class _Reponse:
    def __init__(self, **valeurs):
        self.method = _Methode(**valeurs)


class _Impl:
    def __init__(self, version):
        self.server_properties = {"product": b"RabbitMQ", "version": version.encode()}


def _correspond(motif, cle):
    """Clé de routage et motif d'une liaison topic (* = un mot, # = zéro ou plusieurs), écrit sans rien emprunter au programme."""
    m, c = motif.split("."), cle.split(".")

    def suite(i, j):
        if i == len(m):
            return j == len(c)
        if m[i] == "#":
            return any(suite(i + 1, k) for k in range(j, len(c) + 1))
        return j < len(c) and (m[i] == "*" or m[i] == c[j]) and suite(i + 1, j + 1)
    return suite(0, 0)


def _router(etat, exchange, cle, message, vus=()):
    """Dépose `message` dans les files que désigne (exchange, clé) ; retourne leurs noms."""
    if exchange == "":
        cibles = [cle] if cle in etat["files"] else []
    else:
        ex = etat["exchanges"][exchange]
        liees = [(f, c) for f, e, c in etat["liaisons"] if e == exchange]
        if ex["type"] == "fanout":
            cibles = [f for f, _ in liees]
        elif ex["type"] == "topic":
            cibles = [f for f, c in liees if _correspond(c, cle)]
        else:
            cibles = [f for f, c in liees if c == cle]
        secours = ex.get("arguments", {}).get("alternate-exchange")
        if not cibles and secours and secours in etat["exchanges"] and secours not in vus:
            return _router(etat, secours, cle, message, vus + (exchange,))
    import time
    for f in dict.fromkeys(cibles):
        etat["files"][f].setdefault("contenu", []).append({**message, "cle": cle, "exchange": exchange, "retours": 0,
                                                           "publie_a": time.time()})
    return cibles


def _expire(message):
    """Propriété `expiration` (ms, en texte) dépassée : le message ne sera jamais livré (RabbitMQ le retire en tête de file)."""
    import time
    expiration = (message.get("proprietes") or {}).get("expiration")
    return bool(expiration) and "publie_a" in message and time.time() > message["publie_a"] + int(expiration) / 1000


def _premier(contenu):
    """Retire de la tête de file les messages expirés, puis retourne le premier (ou None)."""
    while contenu and _expire(contenu[0]):
        contenu.pop(0)
    return contenu.pop(0) if contenu else None


def _mort(etat, file, message, raison):
    """Dead-lettering : vers le x-dead-letter-exchange de la file (s'il existe), avec l'en-tête x-death."""
    dlx = etat["files"].get(file, {}).get("arguments", {}).get("x-dead-letter-exchange")
    if dlx is None or dlx not in etat["exchanges"]:
        return
    proprietes = dict(message.get("proprietes") or {})
    entetes = dict(proprietes.get("headers") or {})
    entetes["x-death"] = [{"reason": raison, "queue": file, "count": 1, "exchange": message.get("exchange", ""),
                           "routing-keys": [message.get("cle", "")]}] + list(entetes.get("x-death") or [])
    proprietes["headers"] = entetes
    _router(etat, dlx, message.get("cle", ""), {"corps": message["corps"], "proprietes": proprietes})


def _props(d):
    return BasicProperties(**(d or {}))


class BlockingConnection:
    def __init__(self, parameters):
        etat = _lire()
        p = parameters
        etat["connexions"].append({"hote": p.host, "port": p.port, "vhost": p.virtual_host, "utilisateur": p.credentials.username,
                                   "mot_de_passe": p.credentials.password, "tls": p.ssl_options is not None,
                                   "nom_serveur": p.ssl_options.server_hostname if p.ssl_options else None,
                                   "client": p.client_properties, "delais": {k: v for k, v in p.autres.items() if "timeout" in k},
                                   "essais": p.autres.get("connection_attempts")})
        _ecrire(etat)
        adresse = f"(host='{p.host}', port={p.port})"
        if etat["mode"] == "injoignable":
            raise exceptions.AMQPConnectionError(f"AMQPConnectorSocketConnectError: ConnectionRefusedError(111, 'Connection refused') {adresse}")
        if etat["mode"] == "auth":
            raise exceptions.ProbableAuthenticationError(f"ConnectionClosedByBroker: (403) 'ACCESS_REFUSED' {adresse}")
        if etat["mode"] == "vhost":
            raise exceptions.ProbableAccessDeniedError(f"ConnectionClosedByBroker: (530) 'NOT_ALLOWED - vhost not found' {adresse}")
        self._impl = _Impl(etat["version"])
        self.is_open = True
        self.consommateurs = {}          # tag → (canal, file, callback)
        self.en_cours = {}               # delivery_tag → (file, message)
        self.compteur = 0
        self.exclusives = []             # files exclusives : supprimées à la fermeture de la connexion

    def channel(self):
        if not self.is_open:
            raise exceptions.ConnectionWrongStateError("connexion fermée")
        return _Canal(self)

    def _rendre(self, etat):
        """Messages livrés et non acquittés : de retour en tête de leur file, marqués `redelivered`."""
        for tag in sorted(self.en_cours, reverse=True):
            file, message = self.en_cours.pop(tag)
            if file in etat["files"]:
                etat["files"][file].setdefault("contenu", []).insert(0, {**message, "redelivered": True})

    def process_data_events(self, time_limit=0):
        import time
        if not self.is_open:
            raise exceptions.ConnectionWrongStateError("connexion fermée")
        livre = False
        for tag, (canal, file, rappel) in list(self.consommateurs.items()):
            while tag in self.consommateurs:
                etat = _lire()
                coupure = etat.get("couper_apres")
                if coupure is not None and etat["livres"] >= coupure:
                    etat.pop("couper_apres")
                    self._rendre(etat)
                    _ecrire(etat)
                    self.is_open = False
                    raise exceptions.StreamLostError("Stream connection lost: ConnectionResetError(104, 'Connection reset by peer')")
                contenu = etat["files"].get(file, {}).get("contenu") or []
                message = _premier(contenu)
                if message is None:
                    _ecrire(etat)
                    break
                etat["livres"] += 1
                _ecrire(etat)
                self.compteur += 1
                self.en_cours[self.compteur] = (file, message)
                methode = _Methode(delivery_tag=self.compteur, routing_key=message.get("cle", ""), exchange=message.get("exchange", ""),
                                   redelivered=bool(message.get("redelivered")), consumer_tag=tag)
                rappel(canal, methode, _props(message.get("proprietes")), message["corps"].encode("utf-8"))
                livre = True
        if not livre:
            time.sleep(min(time_limit or 0, 0.05))

    def close(self):
        self.is_open = False
        etat = _lire()
        self._rendre(etat)
        for file in self.exclusives:
            etat["files"].pop(file, None)
            etat["liaisons"] = [l for l in etat["liaisons"] if l[0] != file]
        etat["fermetures"] += 1
        _ecrire(etat)


class _Canal:
    def __init__(self, connexion):
        self.connexion = connexion
        self.is_open = True
        self.confirme = False

    def _refus(self, code, texte):
        self.is_open = False
        raise exceptions.ChannelClosedByBroker(code, texte)

    def _verifier(self, etat, nom):
        if not self.is_open:
            raise exceptions.ChannelWrongStateError("canal fermé")
        if nom in etat["interdits"]:
            self._refus(403, f"ACCESS_REFUSED - configure access to '{nom}' refused")

    def exchange_declare(self, exchange, exchange_type="direct", passive=False, durable=False, auto_delete=False, internal=False,
                         arguments=None):
        etat = _lire()
        self._verifier(etat, exchange)
        existant = etat["exchanges"].get(exchange)
        if passive:
            if existant is None:
                self._refus(404, f"NOT_FOUND - no exchange '{exchange}' in vhost 'todo'")
            return _Reponse()
        voulu = {"type": str(getattr(exchange_type, "value", exchange_type)), "durable": durable, "arguments": arguments or {}}
        if existant is not None and existant != voulu:
            self._refus(406, f"PRECONDITION_FAILED - inequivalent arg for exchange '{exchange}'")
        etat["exchanges"][exchange] = voulu
        _ecrire(etat)
        return _Reponse()

    def queue_declare(self, queue, passive=False, durable=False, exclusive=False, auto_delete=False, arguments=None):
        etat = _lire()
        self._verifier(etat, queue)
        existante = etat["files"].get(queue)
        if passive:
            if existante is None:
                self._refus(404, f"NOT_FOUND - no queue '{queue}' in vhost 'todo'")
            return _Reponse(queue=queue, message_count=existante.get("messages", 0) + len(existante.get("contenu") or []),
                            consumer_count=existante.get("consommateurs", 0))
        if (arguments or {}).get("x-queue-type") == "quorum" and not durable:
            self._refus(406, f"PRECONDITION_FAILED - invalid property 'non-durable' for queue '{queue}'")
        if existante is not None and (existante["durable"], existante["arguments"]) != (durable, arguments or {}):
            self._refus(406, f"PRECONDITION_FAILED - inequivalent arg for queue '{queue}'")
        if existante is None:
            etat["files"][queue] = {"durable": durable, "arguments": arguments or {}, "messages": 0, "consommateurs": 0}
            if exclusive:
                etat["files"][queue]["exclusive"] = True
                self.connexion.exclusives.append(queue)
            _ecrire(etat)
        f = etat["files"][queue]
        return _Reponse(queue=queue, message_count=f.get("messages", 0) + len(f.get("contenu") or []),
                        consumer_count=f.get("consommateurs", 0))

    def queue_bind(self, queue, exchange, routing_key=None, arguments=None):
        etat = _lire()
        self._verifier(etat, queue)
        if queue not in etat["files"]:
            self._refus(404, f"NOT_FOUND - no queue '{queue}'")
        if exchange not in etat["exchanges"]:
            self._refus(404, f"NOT_FOUND - no exchange '{exchange}'")
        liaison = [queue, exchange, routing_key or ""]
        if liaison not in etat["liaisons"]:
            etat["liaisons"].append(liaison)
            _ecrire(etat)
        return _Reponse()

    def queue_delete(self, queue, if_unused=False, if_empty=False):
        etat = _lire()
        self._verifier(etat, queue)
        f = etat["files"].get(queue)
        if f is None:
            return _Reponse(message_count=0)
        if if_empty and (f.get("contenu") or f.get("messages")):
            self._refus(406, f"PRECONDITION_FAILED - queue '{queue}' in vhost 'todo' not empty")
        del etat["files"][queue]
        etat["liaisons"] = [l for l in etat["liaisons"] if l[0] != queue]
        _ecrire(etat)
        return _Reponse(message_count=len(f.get("contenu") or []))

    # ------------------------------------------------------------------ publication
    def confirm_delivery(self):
        self.confirme = True

    def basic_publish(self, exchange, routing_key, body, properties=None, mandatory=False):
        etat = _lire()
        if not self.is_open:
            raise exceptions.ChannelWrongStateError("canal fermé")
        if exchange and exchange not in etat["exchanges"]:
            self._refus(404, f"NOT_FOUND - no exchange '{exchange}' in vhost 'todo'")
        corps = body.decode("utf-8") if isinstance(body, bytes) else body
        proprietes = properties.en_dict() if properties is not None else {}
        etat["publications"].append({"exchange": exchange, "cle": routing_key, "corps": corps, "proprietes": proprietes,
                                     "confirme": self.confirme})
        cibles = _router(etat, exchange, routing_key, {"corps": corps, "proprietes": proprietes})
        _ecrire(etat)
        if mandatory and not cibles:
            raise exceptions.UnroutableError([])

    # ------------------------------------------------------------------ consommation
    def basic_qos(self, prefetch_size=0, prefetch_count=0, global_qos=False):
        etat = _lire()
        etat["qos"] = prefetch_count
        _ecrire(etat)

    def basic_consume(self, queue, on_message_callback, auto_ack=False, exclusive=False, consumer_tag=None, arguments=None):
        etat = _lire()
        self._verifier(etat, queue)
        if queue not in etat["files"]:
            self._refus(404, f"NOT_FOUND - no queue '{queue}' in vhost 'todo'")
        tag = consumer_tag or f"ctag-{len(self.connexion.consommateurs) + 1}"
        self.connexion.consommateurs[tag] = (self, queue, on_message_callback)
        return tag

    def basic_cancel(self, consumer_tag):
        self.connexion.consommateurs.pop(consumer_tag, None)

    def _message(self, delivery_tag):
        if delivery_tag not in self.connexion.en_cours:
            self._refus(406, f"PRECONDITION_FAILED - unknown delivery tag {delivery_tag}")
        return self.connexion.en_cours.pop(delivery_tag)

    def basic_ack(self, delivery_tag=0, multiple=False):
        self._message(delivery_tag)

    def basic_reject(self, delivery_tag, requeue=True):
        self.basic_nack(delivery_tag, requeue=requeue)

    def basic_nack(self, delivery_tag=0, multiple=False, requeue=True):
        file, message = self._message(delivery_tag)
        etat = _lire()
        if file not in etat["files"]:
            return
        if not requeue:
            _mort(etat, file, message, "rejected")
        else:
            arguments = etat["files"][file].get("arguments", {})
            limite = arguments.get("x-delivery-limit")
            message = {**message, "retours": message.get("retours", 0) + 1, "redelivered": True}
            if arguments.get("x-queue-type") == "quorum" and limite is not None and message["retours"] >= limite:
                _mort(etat, file, message, "delivery_limit")
            else:
                etat["files"][file].setdefault("contenu", []).insert(0, message)
        _ecrire(etat)

    def basic_get(self, queue, auto_ack=False):
        etat = _lire()
        self._verifier(etat, queue)
        if queue not in etat["files"]:
            self._refus(404, f"NOT_FOUND - no queue '{queue}'")
        contenu = etat["files"][queue].get("contenu") or []
        message = _premier(contenu)
        if message is None:
            _ecrire(etat)
            return None, None, None
        _ecrire(etat)
        self.connexion.compteur += 1
        if not auto_ack:
            self.connexion.en_cours[self.connexion.compteur] = (queue, message)
        methode = _Methode(delivery_tag=self.connexion.compteur, routing_key=message.get("cle", ""), exchange=message.get("exchange", ""),
                           redelivered=bool(message.get("redelivered")), message_count=len(contenu))
        return methode, _props(message.get("proprietes")), message["corps"].encode("utf-8")

    def close(self):
        self.is_open = False
