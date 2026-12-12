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
                        ("liaisons", []), ("connexions", []), ("fermetures", 0)):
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


class _Methode:
    def __init__(self, **valeurs):
        self.__dict__.update(valeurs)


class _Reponse:
    def __init__(self, **valeurs):
        self.method = _Methode(**valeurs)


class _Impl:
    def __init__(self, version):
        self.server_properties = {"product": b"RabbitMQ", "version": version.encode()}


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

    def channel(self):
        if not self.is_open:
            raise exceptions.ConnectionWrongStateError("connexion fermée")
        return _Canal()

    def close(self):
        self.is_open = False
        etat = _lire()
        etat["fermetures"] += 1
        _ecrire(etat)


class _Canal:
    def __init__(self):
        self.is_open = True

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
            return _Reponse(queue=queue, message_count=existante.get("messages", 0), consumer_count=existante.get("consommateurs", 0))
        if (arguments or {}).get("x-queue-type") == "quorum" and not durable:
            self._refus(406, f"PRECONDITION_FAILED - invalid property 'non-durable' for queue '{queue}'")
        if existante is not None and (existante["durable"], existante["arguments"]) != (durable, arguments or {}):
            self._refus(406, f"PRECONDITION_FAILED - inequivalent arg for queue '{queue}'")
        if existante is None:
            etat["files"][queue] = {"durable": durable, "arguments": arguments or {}, "messages": 0, "consommateurs": 0}
            _ecrire(etat)
        f = etat["files"][queue]
        return _Reponse(queue=queue, message_count=f["messages"], consumer_count=f["consommateurs"])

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

    def close(self):
        self.is_open = False
