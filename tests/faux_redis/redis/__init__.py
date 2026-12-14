"""Faux `redis` (redis-py) pour les tests : se substitue au vrai (PYTHONPATH) dans le processus `todo` lancé par un test.

Pas de réseau : un « serveur » imaginaire vit dans un fichier JSON (variable FAUX_REDIS), relu et réécrit à chaque commande,
que le test prépare puis inspecte. Comme le faux pika, il est écrit sans rien importer du programme.

État (clés du fichier) :
    mode         "ok" (défaut), "injoignable", "delai" (TimeoutError), "auth" (identifiants refusés), "noauth" (mot de
                 passe attendu), "sans_ping" (PING refusé par les ACL)
    version      version annoncée par HELLO et INFO (défaut "8.0.2")
    utilisateur  réponse d'ACL WHOAMI (défaut : l'utilisateur de la connexion, sinon "default")
    refuses      commandes refusées par les ACL (NoPermissionError), en minuscules : ["info", "acl whoami", …]
    interdites   clés interdites (NoPermissionError à toute commande qui les touche)
    chaines      {clé: valeur}
    streams      {clé: {"entrees": [[id, {champ: valeur}]], "groupes": {nom: {"pending": n, "consumers": n, "last": id}}}}
    connexions   [{"host", "port", "db", "username", "password", "ssl", "socket_timeout", "socket_connect_timeout",
                   "decode_responses", "retries"}]
    commandes    [[commande, arguments…]] : tout ce que todo a envoyé
    fermetures   nombre de clients fermés
"""
import json
import os

from . import backoff, exceptions, retry  # noqa: F401 (sous-modules importés par `from redis.retry import Retry`)
from .exceptions import (AuthenticationError, ConnectionError, NoPermissionError, RedisError,  # noqa: F401
                         ResponseError, TimeoutError)

if os.environ.get("FAUX_REDIS_ABSENT"):
    raise ImportError("No module named 'redis' (faux redis : absent)")

__version__ = "8.2.1-faux"


def _lire():
    with open(os.environ["FAUX_REDIS"], encoding="utf-8") as f:
        etat = json.load(f)
    for cle, defaut in (("mode", "ok"), ("version", "8.0.2"), ("refuses", []), ("interdites", []), ("chaines", {}),
                        ("streams", {}), ("connexions", []), ("commandes", []), ("fermetures", 0)):
        etat.setdefault(cle, defaut)
    return etat


def _ecrire(etat):
    with open(os.environ["FAUX_REDIS"], "w", encoding="utf-8") as f:
        json.dump(etat, f, ensure_ascii=False, indent=1)


class Redis:
    def __init__(self, host="localhost", port=6379, db=0, username=None, password=None, ssl=False, socket_timeout=None,
                 socket_connect_timeout=None, decode_responses=False, retry=None, **autres):
        self.parametres = {"host": host, "port": port, "db": db, "username": username, "password": password, "ssl": ssl,
                           "socket_timeout": socket_timeout, "socket_connect_timeout": socket_connect_timeout,
                           "decode_responses": decode_responses, "retries": None if retry is None else retry.retries}
        self.connecte = False

    # --------------------------------------------------------------------------------------- mécanique
    def _commande(self, nom, *args, cles=()):
        etat = _lire()
        if not self.connecte:
            etat["connexions"].append(self.parametres)
            mode = etat["mode"]
            if mode == "injoignable":
                _ecrire(etat)
                raise ConnectionError(f"Error 111 connecting to {self.parametres['host']}:{self.parametres['port']}. Connection refused.")
            if mode == "delai":
                _ecrire(etat)
                raise TimeoutError("Timeout connecting to server")
            if mode == "auth":
                _ecrire(etat)
                raise AuthenticationError("invalid username-password pair or user is disabled.")
            self.connecte = True
        etat["commandes"].append([nom, *[str(a) for a in args]])
        _ecrire(etat)
        if etat["mode"] == "noauth":
            raise AuthenticationError("Authentication required.") if nom == "ping" else ResponseError("NOAUTH Authentication required.")
        if nom in etat["refuses"] or (nom == "ping" and etat["mode"] == "sans_ping"):
            raise NoPermissionError(f"this user has no permissions to run the '{nom.replace(' ', '|')}' command")
        if any(c in etat["interdites"] for c in cles):
            raise NoPermissionError("this user has no permissions to access one of the keys used as arguments")
        return etat

    def close(self):
        etat = _lire()
        etat["fermetures"] += 1
        _ecrire(etat)

    # --------------------------------------------------------------------------------------- commandes
    def ping(self):
        self._commande("ping")
        return True

    def execute_command(self, *args):
        nom = str(args[0]).lower()
        etat = self._commande(nom, *args[1:])
        if nom == "hello":
            return {"server": "redis", "version": etat["version"], "proto": 3, "id": 7, "mode": "standalone", "role": "master",
                    "modules": []}
        raise ResponseError(f"ERR unknown command '{args[0]}' (faux redis)")

    def info(self, section=None):
        etat = self._commande("info", *([section] if section else []))
        return {"redis_version": etat["version"], "used_memory_human": "1.21M", "used_memory": 1268736}

    def acl_whoami(self):
        etat = self._commande("acl whoami")
        return etat.get("utilisateur") or self.parametres["username"] or "default"

    def exists(self, *noms):
        etat = self._commande("exists", *noms, cles=noms)
        return sum(1 for n in noms if n in etat["streams"] or n in etat["chaines"])

    def get(self, nom):
        etat = self._commande("get", nom, cles=(nom,))
        return etat["chaines"].get(nom)

    def xlen(self, nom):
        etat = self._commande("xlen", nom, cles=(nom,))
        return len(etat["streams"].get(nom, {}).get("entrees", []))

    def xinfo_groups(self, nom):
        etat = self._commande("xinfo groups", nom, cles=(nom,))
        if nom not in etat["streams"]:
            raise ResponseError("no such key")
        return [{"name": g, "consumers": v.get("consumers", 0), "pending": v.get("pending", 0),
                 "last-delivered-id": v.get("last", "0-0"), "entries-read": None, "lag": 0}
                for g, v in etat["streams"][nom].get("groupes", {}).items()]

    def xgroup_create(self, name, groupname, id="$", mkstream=False, entries_read=None):
        etat = self._commande("xgroup create", name, groupname, id, *(["MKSTREAM"] if mkstream else []), cles=(name,))
        if name not in etat["streams"]:
            if not mkstream:
                raise ResponseError("ERR The XGROUP subcommand requires the key to exist.")
            etat["streams"][name] = {"entrees": [], "groupes": {}}
        groupes = etat["streams"][name].setdefault("groupes", {})
        if groupname in groupes:
            raise ResponseError("BUSYGROUP Consumer Group name already exists")
        groupes[groupname] = {"pending": 0, "consumers": 0, "last": id}
        _ecrire(etat)
        return True
