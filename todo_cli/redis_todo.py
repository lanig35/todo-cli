"""Redis : connecteur optionnel, et groupe de commandes `todo redis` (4.52.0).

Ce module est le seul qui importe `redis` (redis-py, `pip install 'todo-cli[redis]'`), et seulement quand une commande en a
besoin : sans redis-py, le reste de todo fonctionne. Le module ne s'appelle pas `redis.py`, qui masquerait la bibliothèque.
Le connecteur est **désactivé** par défaut (`[redis] enabled = false`) ; toute commande `todo redis …` le signale, sauf
`setup --dry-run`, qui n'a besoin ni de redis-py ni du serveur.

Connexion : `[redis] url` (`redis://utilisateur:mot_de_passe@hote:6379/0`, ou `rediss://…` en TLS), sinon `host` et `port`.
`username` et `password` (ou TODO_REDIS_PASSWORD), s'ils sont remplis, l'emportent sur ceux de l'URL. Un seul essai, sans
nouvelle tentative : `[redis] timeout` secondes au plus pour se connecter, puis pour chaque commande. Une commande du CLI ne doit
jamais attendre Redis plus longtemps.

Clés (toutes sous `[redis] prefix`, `todo:` par défaut) :

    todo:inbox:<projet>      stream   entrée de tâches du projet, lue par le groupe de consommateurs `todo` (4.53.0)
    todo:rejets              stream   messages refusés, avec la raison (4.53.0)
    todo:listener:status     chaîne   présence de `todo redis listen`, avec expiration (4.53.0)

Cette première version pose le connecteur : réglages, `todo redis ping`, `status` et `setup` (groupes de consommateurs créés
d'avance, règles ACL à coller), `admin doctor`, `admin status`. Redis 8.0 ou plus récent est attendu ; une version plus ancienne
est signalée, pas refusée.

Version du serveur : lue par `HELLO` sans argument (permis à tout utilisateur, ne change pas de protocole), car `INFO` fait partie
de la catégorie @dangerous des ACL et peut être refusée ; la mémoire utilisée, elle, vient d'`INFO memory` quand c'est permis.
"""
import json
import sys
import time
import urllib.parse
from typing import NamedTuple

from . import config, couleurs, journal, reglages
from .formats import imprimer_plain, tableau

PORT = 6379
VERSION_MINIMALE = (8, 0)
GROUPE = "todo"                        # groupe de consommateurs des streams d'entrée
INSTALLER = "pip install 'todo-cli[redis]' (ou sudo apt install python3-redis)"


class ErreurRedis(Exception):
    """Problème de configuration ou de connexion : `code` pour le journal, le message pour l'utilisateur."""

    def __init__(self, message, code="redis_unreachable"):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------------------------- réglages et noms des clés
def actif():
    return bool(reglages.obtenir("redis", "enabled"))


def prefixe():
    """Début de toutes les clés ; `todo:` s'il est vide ou contient un espace (un nom de clé Redis peut tout contenir, mais un
    espace rendrait les règles ACL illisibles). `admin doctor` signale une valeur refusée."""
    valeur = reglages.obtenir("redis", "prefix")
    if not valeur or any(c.isspace() for c in valeur):
        return "todo:"
    return valeur


def cle_entree(projet):
    return f"{prefixe()}inbox:{projet}"


def cle_rejets():
    return f"{prefixe()}rejets"


def cle_ecouteur():
    return f"{prefixe()}listener:status"


class Cible(NamedTuple):
    hote: str
    port: int
    base: int
    utilisateur: str
    mot_de_passe: str
    tls: bool

    def adresse(self):
        return f"{self.hote}:{self.port}" + (f"/{self.base}" if self.base else "")


def cible():
    """Où se connecter, d'après `[redis] url` ou, à défaut, `host` et `port` ; ErreurRedis si l'adresse est invalide."""
    url = reglages.obtenir("redis", "url").strip()
    utilisateur, mot_de_passe = reglages.obtenir("redis", "username"), reglages.obtenir("redis", "password")
    if url:
        a = urllib.parse.urlsplit(url)
        if a.scheme not in ("redis", "rediss") or not a.hostname:
            raise ErreurRedis(f"[redis] url invalide : {masquer_url(url)} (attendu : redis://utilisateur:mot_de_passe@hote:6379/0)",
                              "invalid_redis_url")
        try:
            port = a.port
            base = int(a.path[1:]) if len(a.path) > 1 else 0
        except ValueError:
            raise ErreurRedis(f"[redis] url : port ou numéro de base invalide dans {masquer_url(url)}", "invalid_redis_url") from None
        return Cible(a.hostname, port or PORT, base, utilisateur or urllib.parse.unquote(a.username or ""),
                     mot_de_passe or urllib.parse.unquote(a.password or ""), a.scheme == "rediss")
    hote = reglages.obtenir("redis", "host").strip() or "localhost"
    return Cible(hote, reglages.obtenir("redis", "port"), 0, utilisateur, mot_de_passe, False)


def masquer_url(url):
    from .etat_systeme import masquer_url as masquer
    return masquer(url)


def description():
    """Adresse affichable (sans mot de passe), pour `admin status` ; chaîne vide si l'URL est invalide."""
    try:
        c = cible()
    except ErreurRedis:
        return masquer_url(reglages.obtenir("redis", "url"))
    return c.adresse() + (" (TLS)" if c.tls else "")


def avertir(message):
    rouge, raz = couleurs._couleurs_erreur()
    print(f" {rouge}⚠️{raz} Redis : {message}", file=sys.stderr)
    journal.avertir("redis", detail=message)


# ---------------------------------------------------------------------------------------------- connexion
def redis_():
    """Le module redis (redis-py), ou ErreurRedis avec la commande pour l'installer."""
    try:
        import redis
    except ImportError:
        raise ErreurRedis(f"la bibliothèque redis-py manque : {INSTALLER}", "redis_py_missing") from None
    return redis


def _sans_nouvel_essai(redis):
    """Politique « aucun nouvel essai » : redis-py 6 et plus en font trois par défaut, avec attente croissante."""
    try:
        from redis.backoff import NoBackoff
        from redis.retry import Retry
    except ImportError:              # redis-py très ancien : pas de nouvel essai par défaut
        return {}
    return {"retry": Retry(NoBackoff(), 0)}


def _texte(valeur):
    return valeur.decode("utf-8", "replace") if isinstance(valeur, bytes) else (str(valeur) if valeur is not None else "")


class Connexion:
    """Un client redis-py qui a répondu à PING : `client`, `cible`, `version` (texte), `latence` (ms)."""

    def __init__(self, redis, client, c, latence):
        self.redis, self.client, self.cible, self.latence = redis, client, c, latence
        self.version = "?"
        try:
            bonjour = client.execute_command("HELLO")
            if isinstance(bonjour, dict):
                self.version = _texte(bonjour.get("version") or bonjour.get(b"version")) or "?"
            elif isinstance(bonjour, (list, tuple)):          # RESP2 : clé, valeur, clé, valeur…
                paires = dict(zip(map(_texte, bonjour[::2]), bonjour[1::2]))
                self.version = _texte(paires.get("version")) or "?"
        except redis.exceptions.RedisError:
            pass

    def version_suffisante(self):
        try:
            return tuple(int(x) for x in self.version.split(".")[:2]) >= VERSION_MINIMALE
        except ValueError:
            return True                   # version illisible : on ne juge pas

    def fermer(self):
        try:
            self.client.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.fermer()


def connecter():
    """Se connecte et envoie PING (un seul essai, `[redis] timeout` secondes au plus) ; ErreurRedis avec une raison lisible."""
    redis = redis_()
    c = cible()
    delai = reglages.obtenir("redis", "timeout")
    client = redis.Redis(host=c.hote, port=c.port, db=c.base, username=c.utilisateur or None, password=c.mot_de_passe or None,
                         ssl=c.tls, socket_timeout=delai, socket_connect_timeout=delai, decode_responses=True,
                         **_sans_nouvel_essai(redis))
    debut = time.perf_counter()
    try:
        client.ping()
    except redis.exceptions.AuthenticationError:
        client.close()
        if not c.mot_de_passe:
            raise ErreurRedis(f"{c.adresse()} demande un mot de passe : réglage redis.password (ou TODO_REDIS_PASSWORD)",
                              "redis_auth") from None
        raise ErreurRedis(f"identifiants refusés par {c.adresse()} (utilisateur « {c.utilisateur or 'default'} »)", "redis_auth") from None
    except redis.exceptions.NoPermissionError as e:
        client.close()
        raise ErreurRedis(f"droits insuffisants pour « {c.utilisateur or 'default'} » : {e} (la règle ACL doit permettre "
                          "+@connection ; voir `todo redis setup --dry-run`)", "redis_no_permission") from None
    except redis.exceptions.ResponseError as e:
        client.close()
        if "NOAUTH" in str(e) or "AUTH" in str(e).upper():
            raise ErreurRedis(f"{c.adresse()} demande un mot de passe : réglage redis.password (ou TODO_REDIS_PASSWORD)",
                              "redis_auth") from None
        raise ErreurRedis(f"réponse inattendue de {c.adresse()} : {e}", "redis_refused") from None
    except (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError, OSError) as e:
        client.close()
        raise ErreurRedis(f"serveur injoignable ({c.adresse()}{', TLS' if c.tls else ''}) : {_raison(e)}") from None
    return Connexion(redis, client, c, (time.perf_counter() - debut) * 1000)


def _raison(e):
    """Raison courte d'un échec de connexion redis-py (sans l'adresse, déjà affichée)."""
    texte = f"{type(e).__name__} {e}"
    for connue, lisible in (("Connection refused", "connexion refusée"), ("Timeout", "délai dépassé"),
                            ("timed out", "délai dépassé"), ("Name or service not known", "nom d'hôte inconnu"),
                            ("nodename nor servname", "nom d'hôte inconnu"), ("No address associated", "nom d'hôte inconnu"),
                            ("Temporary failure in name resolution", "nom d'hôte introuvable (DNS)"),
                            ("CERTIFICATE_VERIFY_FAILED", "certificat du serveur refusé"),
                            ("WRONG_VERSION_NUMBER", "le port ne parle pas TLS"),
                            ("Connection reset", "connexion coupée"), ("Connection closed", "connexion coupée")):
        if connue in texte:
            return lisible
    return str(e) or type(e).__name__


def _commande(conn, action, defaut=None):
    """Une commande dont un refus (droits ACL, clé absente) ne doit pas faire échouer l'affichage : sa valeur, ou `defaut`."""
    try:
        return action(conn.client)
    except conn.redis.exceptions.ResponseError:
        return defaut


# ---------------------------------------------------------------------------------------------- commandes `todo redis …`
def _erreur(message, code):
    journal.echec(code, detail=message)
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Redis : {message}", file=sys.stderr)
    return False


def _prerequis():
    """Vérifie que le connecteur est activé ; False (message affiché) sinon."""
    if actif():
        return True
    return _erreur("le connecteur est désactivé : todo config set redis.enabled true (ou TODO_REDIS_ENABLED=1)", "redis_disabled")


def _description_cible(c):
    return c.adresse() + (" (TLS)" if c.tls else "") + (f", utilisateur « {c.utilisateur} »" if c.utilisateur else "")


def _avertissement_version(conn):
    return (f"Redis {conn.version} : todo attend Redis {'.'.join(map(str, VERSION_MINIMALE))} ou plus récent ; "
            "les commandes utilisées existent depuis Redis 6.2, mais seules les versions 8 sont testées.")


def commande_ping(fmt="text"):
    """`redis ping` : connexion, PING, latence et version. Seule commande où une panne de Redis donne le code 1."""
    if not _prerequis():
        if fmt == "json":
            print(json.dumps({"ok": False, "error": "connecteur désactivé", "code": "redis_disabled"}, indent=2, ensure_ascii=False))
        return False
    try:
        with connecter() as conn:
            c, latence, version, suffisante = conn.cible, conn.latence, conn.version, conn.version_suffisante()
            avertissement = None if suffisante else _avertissement_version(conn)
    except ErreurRedis as e:
        if fmt == "json":
            print(json.dumps({"ok": False, "error": str(e), "code": e.code}, indent=2, ensure_ascii=False))
        return _erreur(str(e), e.code)
    journal.informer("redis_ping", serveur=c.adresse(), version=version, latence_ms=round(latence, 1))
    if fmt == "json":
        print(json.dumps({"ok": True, "server": c.adresse(), "tls": c.tls, "username": c.utilisateur or None,
                          "version": version, "supported": suffisante, "latency_ms": round(latence, 2), "error": None},
                         indent=2, ensure_ascii=False))
        return True
    if fmt == "plain":
        imprimer_plain([["ok", c.adresse(), version, f"{latence:.1f}"]])
        return True
    print(f" ✅ Redis répond : {_description_cible(c)}, en {_ms(latence)}.")
    print(f"    Serveur : {couleurs.CLR_BOLD}Redis {version}{couleurs.CLR_RESET}")
    if avertissement:
        print(f"    {couleurs.CLR_DEL}⚠️  {avertissement}{couleurs.CLR_RESET}")
    return True


def _ms(valeur):
    return f"{valeur:.1f} ms".replace(".", ",")


def _groupe(groupes):
    """Le groupe `todo` dans la réponse de XINFO GROUPS, ou None."""
    for g in groupes or []:
        g = {_texte(k): v for k, v in (g.items() if isinstance(g, dict) else zip(g[::2], g[1::2]))}
        if _texte(g.get("name")) == GROUPE:
            return g
    return None


def _ecouteur(valeur):
    """Contenu de la clé de présence de l'écouteur : dictionnaire, ou None si la clé est absente (écouteur arrêté)."""
    if valeur is None:
        return None
    try:
        lu = json.loads(valeur)
        return lu if isinstance(lu, dict) else {"etat": str(lu)}
    except ValueError:
        return {"etat": str(valeur)}


def collecter_etat(conn, projets=None):
    """Ce que montre `redis status` (dictionnaire sérialisable)."""
    client = conn.client
    memoire = _commande(conn, lambda r: r.info("memory"), {}) or {}
    flux = []
    for projet in (config.projets() if projets is None else projets):
        cle = cle_entree(projet)
        existe = bool(_commande(conn, lambda r, cle=cle: r.exists(cle), 0))
        longueur = _commande(conn, lambda r, cle=cle: r.xlen(cle), 0) if existe else 0
        groupe = _groupe(_commande(conn, lambda r, cle=cle: r.xinfo_groups(cle), [])) if existe else None
        flux.append({"project": projet, "key": cle, "exists": existe, "length": longueur, "group": groupe is not None,
                     "pending": int(groupe.get("pending", 0)) if groupe else None,
                     "consumers": int(groupe.get("consumers", 0)) if groupe else None})
    rejets = cle_rejets()
    return {
        "server": conn.cible.adresse(), "tls": conn.cible.tls, "version": conn.version, "supported": conn.version_suffisante(),
        "username": _texte(_commande(conn, lambda r: r.acl_whoami(), None)) or None,
        "memory": _texte(memoire.get("used_memory_human")) or None,
        "latency_ms": round(conn.latence, 2), "prefix": prefixe(), "streams": flux,
        "rejects": {"key": rejets, "length": _commande(conn, lambda r: r.xlen(rejets), 0) or 0},
        "listener": _ecouteur(_commande(conn, lambda r: client.get(cle_ecouteur()), None)),
    }


def commande_etat(fmt="text"):
    """`redis status` : serveur, utilisateur ACL, mémoire, streams d'entrée par projet, rejets, présence de l'écouteur."""
    if not _prerequis():
        return False
    try:
        with connecter() as conn:
            etat = collecter_etat(conn)
            avertissement = None if conn.version_suffisante() else _avertissement_version(conn)
    except ErreurRedis as e:
        return _erreur(str(e), e.code)
    except Exception as e:                       # coupure en pleine lecture (redis-py lève ConnectionError, TimeoutError…)
        return _erreur(f"connexion perdue pendant la lecture : {_raison(e)}", "redis_unreachable")
    if fmt == "json":
        print(json.dumps(etat, indent=2, ensure_ascii=False))
        return True
    if fmt == "plain":
        imprimer_plain([[f["key"], f["length"], f["pending"] if f["group"] else "-", f["consumers"] if f["group"] else "-"]
                        for f in etat["streams"]])
        return True
    print(f" Redis {etat['version']} sur {etat['server']}{' (TLS)' if etat['tls'] else ''}, utilisateur "
          f"« {etat['username'] or '?'} », mémoire utilisée {etat['memory'] or '? (INFO refusé)'}, réponse en {_ms(etat['latency_ms'])}.")
    if avertissement:
        print(f" {couleurs.CLR_DEL}⚠️  {avertissement}{couleurs.CLR_RESET}")
    print()
    print(tableau(["Stream", "Messages", "En attente", "Consommateurs"],
                  [[f["key"], str(f["length"]) if f["exists"] else "absent",
                    str(f["pending"]) if f["group"] else "-", str(f["consumers"]) if f["group"] else "-"] for f in etat["streams"]]))
    print(f"\n Rejets ({etat['rejects']['key']}) : {etat['rejects']['length']} message(s).")
    e = etat["listener"]
    print(" Écouteur : " + (f"présent ({', '.join(f'{k} {v}' for k, v in e.items())})" if e
                           else f"absent (pas de clé {cle_ecouteur()} : `todo redis listen` arrive en 4.53.0)"))
    if any(not f["group"] for f in etat["streams"]):
        print(f"\n {couleurs.CLR_DIM}Groupes absents : `todo redis setup` les crée.{couleurs.CLR_RESET}")
    return True


# ---------------------------------------------------------------------------------------------- setup
def regles_acl():
    """Règles ACL proposées, compte par compte : [(compte, rôle, règle)]. todo ne les applique jamais lui-même."""
    p = prefixe()
    base = "+@connection -@dangerous"
    projets = config.projets()
    exemple = projets[0] if projets else "perso"
    principal = reglages.obtenir("redis", "username") or "todo"
    return [
        ("admin", "administration (redis-cli, ACL LOAD) : tous les droits, à garder quand default est désactivé",
         "user admin on >MOT_DE_PASSE ~* &* +@all"),
        (principal, "CLI et web : toutes les clés de todo",
         f"user {principal} on >MOT_DE_PASSE ~{p}* +@read +@write {base} +info +acl|whoami"),
        ("todo-listen", "`todo redis listen` (4.53.0) : streams d'entrée, rejets et présence",
         f"user todo-listen on >MOT_DE_PASSE ~{p}inbox:* ~{p}rejets ~{p}listener:* {base} +xreadgroup +xack +xdel "
         "+xautoclaim +xpending +xadd +xlen +set +get +xgroup|create +xinfo|groups"),
        ("domotique", f"un producteur, limité au projet « {exemple} »",
         f"user domotique on >MOT_DE_PASSE ~{p}inbox:{exemple} {base} +xadd"),
        ("lecteur", "lecture seule du miroir et des compteurs (4.54.0)",
         f"user lecteur on >MOT_DE_PASSE ~{p}tasks:* ~{p}stats:* +@read {base}"),
    ]


def commande_installer(simulation=False, fmt="text"):
    """`redis setup` : crée le groupe `todo` de chaque stream d'entrée (idempotent) et montre les règles ACL à coller.
    `--dry-run` : montre ce qui serait créé, sans redis-py ni serveur."""
    projets = config.projets()
    if simulation:
        resultats = [(projet, cle_entree(projet), "à créer", None) for projet in projets]
    else:
        if not _prerequis():
            return False
        resultats = []
        try:
            with connecter() as conn:
                for projet in projets:
                    cle = cle_entree(projet)
                    try:
                        conn.client.xgroup_create(cle, GROUPE, id="0", mkstream=True)
                        resultats.append((projet, cle, "créé", None))
                    except conn.redis.exceptions.ResponseError as e:
                        if "BUSYGROUP" in str(e):
                            resultats.append((projet, cle, "existant", None))
                        else:
                            resultats.append((projet, cle, "refusé", str(e)))
        except ErreurRedis as e:
            return _erreur(str(e), e.code)
        refus = [r for r in resultats if r[3]]
        if refus:
            journal.echec("redis_setup", detail=f"{len(refus)} refus", cles=[r[1] for r in refus])
        else:
            journal.informer("redis_setup", crees=sum(1 for r in resultats if r[2] == "créé"), total=len(resultats))
    _afficher_installation(resultats, fmt, simulation)
    return not any(r[3] for r in resultats)


def _afficher_installation(resultats, fmt, simulation):
    regles = regles_acl()
    if fmt == "json":
        print(json.dumps({"groups": [{"project": projet, "key": cle, "group": GROUPE,
                                      "result": {"à créer": "planned", "créé": "created", "existant": "existing",
                                                 "refusé": "refused"}[resultat], "error": erreur}
                                     for projet, cle, resultat, erreur in resultats],
                          "acl": [{"user": compte, "role": role, "rule": regle} for compte, role, regle in regles]},
                         indent=2, ensure_ascii=False))
        return
    if fmt == "plain":
        imprimer_plain([[projet, cle, GROUPE, resultat] for projet, cle, resultat, _ in resultats])
        return
    print(tableau(["Projet", "Stream", "Groupe", "Résultat"], [[projet, cle, GROUPE, resultat] for projet, cle, resultat, _ in resultats]))
    for _, cle, _, erreur in resultats:
        if erreur:
            print(f"   {couleurs.CLR_DEL}•{couleurs.CLR_RESET} {cle} : {erreur}")
    if simulation:
        print(f"\n {couleurs.CLR_DIM}Simulation : rien n'a été envoyé. Sans --dry-run, `todo redis setup` crée ces groupes "
              f"(XGROUP CREATE … MKSTREAM).{couleurs.CLR_RESET}")
    else:
        crees = sum(1 for r in resultats if r[2] == "créé")
        refus = sum(1 for r in resultats if r[3])
        print(f"\n {'❌' if refus else '✅'} {crees} groupe(s) créé(s), {refus} refus, sur {len(resultats)}.")
    print("\n Comptes proposés (todo n'applique jamais les ACL lui-même) :")
    for compte, role, _ in regles:
        print(f"   {compte:<12} {role}")
    # Seulement des lignes `user …` : un fichier ACL n'accepte ni commentaire ni ligne d'une autre forme (Redis refuse de
    # démarrer sur une ligne qui commence par #).
    print("\n Lignes à copier dans users.acl (MOT_DE_PASSE remplacé, ou >MOT_DE_PASSE remplacé par #<empreinte SHA-256>) :\n")
    for _, _, regle in regles:
        print(f"{regle}")
    print("user default off")
    print(f"\n {couleurs.CLR_DIM}Aucun commentaire dans users.acl : Redis refuse de démarrer sur une ligne qui ne commence pas "
          f"par « user ». Puis : aclfile dans redis.conf et redémarrage, ou redis-cli ACL LOAD.{couleurs.CLR_RESET}")


# ---------------------------------------------------------------------------------------------- diagnostic
def constats_diagnostic():
    """Problèmes de configuration visibles sans se connecter : [(code, message)] ; rien si le connecteur est désactivé.
    `todo redis ping` se connecte, lui."""
    if not actif():
        return []
    resultats = []
    try:
        redis_()
    except ErreurRedis as e:
        resultats.append((e.code, str(e)))
    try:
        cible()
    except ErreurRedis as e:
        resultats.append((e.code, str(e)))
    valeur = reglages.obtenir("redis", "prefix")
    if not valeur or any(c.isspace() for c in valeur):
        resultats.append(("invalid_redis_prefix", f"[redis] prefix « {valeur} » invalide (vide ou avec un espace) ; « todo: » est utilisé"))
    return resultats
