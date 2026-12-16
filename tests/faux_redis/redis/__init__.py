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
    hashes       {clé: {champ: valeur}} (compteurs, 4.54.0)
    streams      {clé: {"entrees": [[id, {champ: valeur}]], "groupes": {nom: {"last": id, "pel": {id: {"consumer": c,
                 "count": n, "time": ms}}}}}} ; un groupe peut aussi donner "pending" et "consumers" tout faits (status)
    expirations  {clé: secondes} demandées par SET … EX
    couper_apres coupe la connexion (ConnectionError) à la n-ième commande, une seule fois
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
                        ("streams", {}), ("connexions", []), ("commandes", []), ("fermetures", 0), ("expirations", {}), ("hashes", {})):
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

    @classmethod
    def from_url(cls, url, **autres):
        from urllib.parse import unquote, urlsplit
        a = urlsplit(url)
        return cls(host=a.hostname, port=a.port or 6379, db=int(a.path[1:] or 0), username=unquote(a.username or "") or None,
                   password=unquote(a.password or "") or None, ssl=a.scheme == "rediss", **autres)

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
        if etat.get("couper_apres") and len(etat["commandes"]) >= etat["couper_apres"]:
            etat["couper_apres"] = None
            self.connecte = False
            _ecrire(etat)
            raise ConnectionError("Connection closed by server.")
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
        return [{"name": g, "consumers": v.get("consumers", len({x["consumer"] for x in v.get("pel", {}).values()})),
                 "pending": v.get("pending", len(v.get("pel", {}))),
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

    # --------------------------------------------------------------------------------------- streams (4.53.0)
    def set(self, nom, valeur, ex=None):
        etat = self._commande("set", nom, valeur, *(["EX", ex] if ex else []), cles=(nom,))
        etat["chaines"][nom] = valeur
        if ex:
            etat["expirations"][nom] = ex
        _ecrire(etat)
        return True

    def delete(self, *noms):
        etat = self._commande("del", *noms, cles=noms)
        n = sum(1 for x in noms if etat["chaines"].pop(x, None) is not None or etat["streams"].pop(x, None) is not None
                or etat["hashes"].pop(x, None) is not None)
        for x in noms:
            etat["expirations"].pop(x, None)
        _ecrire(etat)
        return n

    def xadd(self, nom, champs, id="*", maxlen=None, approximate=True):
        etat = self._commande("xadd", nom, *(["MAXLEN", "~" if approximate else "=", maxlen] if maxlen else []), id,
                              *[x for kv in champs.items() for x in kv], cles=(nom,))
        flux = etat["streams"].setdefault(nom, {"entrees": [], "groupes": {}})
        dernier = max([_cle(e[0]) for e in flux["entrees"]] + [_cle(etat.get("dernier_id", "0-0"))])
        nouvel = f"{dernier[0] + 1}-0"
        etat["dernier_id"] = nouvel
        flux["entrees"].append([nouvel, {str(k): str(v) for k, v in champs.items()}])
        _ecrire(etat)
        return nouvel

    def xrange(self, nom, min="-", max="+", count=None):
        etat = self._commande("xrange", nom, min, max, cles=(nom,))
        entrees = [(i, c) for i, c in etat["streams"].get(nom, {}).get("entrees", [])]
        return entrees[:count] if count else entrees

    def xreadgroup(self, groupname, consumername, streams, count=None, block=None, noack=False):
        import time as _time
        etat = self._commande("xreadgroup", groupname, consumername, *(["BLOCK", block] if block is not None else []),
                              *streams, *streams.values(), cles=tuple(streams))
        reponse = []
        maintenant = int(_time.time() * 1000)
        for cle, depart in streams.items():
            flux = etat["streams"].get(cle)
            if flux is None or groupname not in flux.get("groupes", {}):
                raise ResponseError(f"NOGROUP No such key '{cle}' or consumer group '{groupname}' in XREADGROUP with GROUP option")
            groupe = flux["groupes"][groupname]
            pel = groupe.setdefault("pel", {})
            entrees = dict((i, c) for i, c in flux["entrees"])
            if depart == ">":
                choisis = [i for i, _ in flux["entrees"] if _cle(i) > _cle(groupe.get("last", "0-0"))][:count]
                for i in choisis:
                    pel[i] = {"consumer": consumername, "count": 1, "time": maintenant}
                    groupe["last"] = i
                messages = [(i, entrees[i]) for i in choisis]
            else:
                choisis = sorted((i for i, x in pel.items() if x["consumer"] == consumername and _cle(i) > _cle(depart)),
                                 key=_cle)[:count]
                for i in choisis:
                    pel[i]["count"] += 1
                    pel[i]["time"] = maintenant
                messages = [(i, entrees.get(i)) for i in choisis]
            if messages:
                reponse.append([cle, messages])
        _ecrire(etat)
        if not reponse and block:
            _time.sleep(min(block, 200) / 1000)
        return reponse

    def xack(self, nom, groupname, *ids):
        etat = self._commande("xack", nom, groupname, *ids, cles=(nom,))
        pel = etat["streams"].get(nom, {}).get("groupes", {}).get(groupname, {}).get("pel", {})
        n = sum(1 for i in ids if pel.pop(i, None) is not None)
        _ecrire(etat)
        return n

    def xdel(self, nom, *ids):
        etat = self._commande("xdel", nom, *ids, cles=(nom,))
        flux = etat["streams"].get(nom, {"entrees": []})
        avant = len(flux["entrees"])
        flux["entrees"] = [e for e in flux["entrees"] if e[0] not in ids]
        _ecrire(etat)
        return avant - len(flux["entrees"])

    def xpending_range(self, name, groupname, min, max, count, consumername=None, idle=None):
        etat = self._commande("xpending", name, groupname, min, max, count, cles=(name,))
        pel = etat["streams"].get(name, {}).get("groupes", {}).get(groupname, {}).get("pel", {})
        bas, haut = _cle("0-0" if min == "-" else min), _cle("99999999999999-0" if max == "+" else max)
        return [{"message_id": i, "consumer": x["consumer"], "time_since_delivered": 0, "times_delivered": x["count"]}
                for i, x in sorted(pel.items(), key=lambda kv: _cle(kv[0])) if bas <= _cle(i) <= haut][:count]

    def xautoclaim(self, name, groupname, consumername, min_idle_time, start_id="0-0", count=None, justid=False):
        import time as _time
        etat = self._commande("xautoclaim", name, groupname, consumername, min_idle_time, start_id, cles=(name,))
        flux = etat["streams"].get(name, {"entrees": [], "groupes": {}})
        pel = flux.get("groupes", {}).get(groupname, {}).get("pel", {})
        maintenant = int(_time.time() * 1000)
        entrees = dict((i, c) for i, c in flux["entrees"])
        pris = [i for i, x in sorted(pel.items(), key=lambda kv: _cle(kv[0]))
                if _cle(i) >= _cle(start_id) and maintenant - x["time"] >= min_idle_time][:count]
        for i in pris:
            pel[i].update(consumer=consumername, count=pel[i]["count"] + 1, time=maintenant)
        _ecrire(etat)
        return ["0-0", [(i, entrees.get(i)) for i in pris], []]



    # --------------------------------------------------------------------------------------- hashes, transactions (4.54.0)
    def hset(self, nom, key=None, value=None, mapping=None):
        champs = dict(mapping or {})
        if key is not None:
            champs[key] = value
        etat = self._commande("hset", nom, *[x for kv in champs.items() for x in kv], cles=(nom,))
        etat["hashes"].setdefault(nom, {}).update({str(k): str(v) for k, v in champs.items()})
        _ecrire(etat)
        return len(champs)

    def hget(self, nom, champ):
        etat = self._commande("hget", nom, champ, cles=(nom,))
        return etat["hashes"].get(nom, {}).get(champ)

    def hgetall(self, nom):
        etat = self._commande("hgetall", nom, cles=(nom,))
        return dict(etat["hashes"].get(nom, {}))

    def scan_iter(self, match=None, count=None):
        import fnmatch
        etat = self._commande("scan", "0", *(["MATCH", match] if match else []))
        cles = list(etat["chaines"]) + list(etat["streams"]) + list(etat["hashes"])
        return [c for c in cles if match is None or fnmatch.fnmatchcase(c, match.replace("\\*", "[*]"))]

    # --------------------------------------------------------------------------------------- compteurs (4.57.0)
    def incr(self, nom, quantite=1):
        etat = self._commande("incr", nom, cles=(nom,))
        valeur = int(etat["chaines"].get(nom, 0)) + quantite
        etat["chaines"][nom] = str(valeur)
        _ecrire(etat)
        return valeur

    def expire(self, nom, secondes, nx=False, xx=False, gt=False, lt=False):
        etat = self._commande("expire", nom, secondes, *(["NX"] if nx else []), cles=(nom,))
        if nom not in etat["chaines"] or (nx and nom in etat["expirations"]):
            return False
        etat["expirations"][nom] = int(secondes)
        _ecrire(etat)
        return True

    def ttl(self, nom):
        etat = self._commande("ttl", nom, cles=(nom,))
        if nom not in etat["chaines"]:
            return -2
        return etat["expirations"].get(nom, -1)

    def pipeline(self, transaction=True):
        return _Pipeline(self, transaction)



class _Pipeline:
    """MULTI … EXEC : les commandes sont gardées puis jouées d'un bloc ; `multi` et `exec` sont notés dans les commandes."""

    def __init__(self, client, transaction):
        self.client, self.transaction, self.appels = client, transaction, []

    def __getattr__(self, nom):
        def differer(*args, **kwargs):
            self.appels.append((nom, args, kwargs))
            return self
        return differer

    def execute(self):
        if self.transaction:
            self.client._commande("multi")
        resultats = [getattr(self.client, nom)(*args, **kwargs) for nom, args, kwargs in self.appels]
        if self.transaction:
            self.client._commande("exec")
        return resultats


def _cle(ident):
    a, _, b = str(ident).partition("-")
    return (int(a), int(b or 0))
