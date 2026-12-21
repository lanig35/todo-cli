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

4.52.0 pose le connecteur : réglages, `todo redis ping`, `status` et `setup` (groupes de consommateurs créés d'avance, règles
ACL à coller), `admin doctor`, `admin status`. 4.53.0 ajoute l'entrée de tâches : `todo redis listen`, `send` et `rejects`
(voir plus bas). Redis 8.0 ou plus récent est attendu ; une version plus ancienne est signalée, pas refusée.

Version du serveur : lue par `HELLO` sans argument (permis à tout utilisateur, ne change pas de protocole), car `INFO` fait partie
de la catégorie @dangerous des ACL et peut être refusée ; la mémoire utilisée, elle, vient d'`INFO memory` quand c'est permis.
"""
import json
import sys
import time
import urllib.parse
from typing import NamedTuple

from . import __version__, compteurs, config, couleurs, journal, reglages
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


def cle_compteurs(projet):
    return f"{prefixe()}stats:{projet}"


class Cible(NamedTuple):
    hote: str
    port: int
    base: int
    utilisateur: str
    mot_de_passe: str
    tls: bool

    def adresse(self):
        return f"{self.hote}:{self.port}" + (f"/{self.base}" if self.base else "")


def cible(compte="todo"):
    """Où se connecter, d'après `[redis] url` ou, à défaut, `host` et `port` ; ErreurRedis si l'adresse est invalide.
    `compte="listener"` : identifiants de `todo redis listen` (`listener_username`, `listener_password`), à défaut les autres."""
    url = reglages.obtenir("redis", "url").strip()
    utilisateur, mot_de_passe = reglages.obtenir("redis", "username"), reglages.obtenir("redis", "password")
    if compte == "listener":
        utilisateur = reglages.obtenir("redis", "listener_username") or utilisateur
        mot_de_passe = reglages.obtenir("redis", "listener_password") or mot_de_passe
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


def connecter(compte="todo", attente=0, delai=None):
    """Se connecte et envoie PING (un seul essai, `[redis] timeout` secondes au plus) ; ErreurRedis avec une raison lisible.
    `attente` : secondes de plus permises à chaque commande (lecture bloquante de `listen`, XREADGROUP … BLOCK) ; `delai` :
    à la place de `[redis] timeout` (compteurs après une écriture : 0,5 s)."""
    redis = redis_()
    c = cible(compte)
    delai = reglages.obtenir("redis", "timeout") if delai is None else delai
    client = redis.Redis(host=c.hote, port=c.port, db=c.base, username=c.utilisateur or None, password=c.mot_de_passe or None,
                         ssl=c.tls, socket_timeout=delai + attente, socket_connect_timeout=delai, decode_responses=True,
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
        compteurs = (_texte(_commande(conn, lambda r, projet=projet: r.hget(cle_compteurs(projet), "maj"), None)) or None
                     if reglages.obtenir("redis", "stats") else None)
        flux.append({"project": projet, "key": cle, "exists": existe, "length": longueur, "group": groupe is not None,
                     "pending": int(groupe.get("pending", 0)) if groupe else None,
                     "consumers": int(groupe.get("consumers", 0)) if groupe else None, "stats_updated": compteurs})
    rejets = cle_rejets()
    return {
        "server": conn.cible.adresse(), "tls": conn.cible.tls, "version": conn.version, "supported": conn.version_suffisante(),
        "username": _texte(_commande(conn, lambda r: r.acl_whoami(), None)) or None,
        "memory": _texte(memoire.get("used_memory_human")) or None,
        "latency_ms": round(conn.latence, 2), "prefix": prefixe(), "streams": flux,
        "rejects": {"key": rejets, "length": _commande(conn, lambda r: r.xlen(rejets), 0) or 0},
        "listener": _ecouteur(_commande(conn, lambda r: client.get(cle_ecouteur()), None)),
        "stats": bool(reglages.obtenir("redis", "stats")), "stats_paused": _en_pause(),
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
    compteurs = etat["stats"]
    print(tableau(["Stream", "Messages", "En attente", "Consommateurs"] + (["Compteurs (maj)"] if compteurs else []),
                  [[f["key"], str(f["length"]) if f["exists"] else "absent",
                    str(f["pending"]) if f["group"] else "-", str(f["consumers"]) if f["group"] else "-"]
                   + ([(f["stats_updated"] or "absents")[:19].replace("T", " ")] if compteurs else []) for f in etat["streams"]]))
    if etat["stats_paused"]:
        print(f"\n {couleurs.CLR_DEL}⚠️  Compteurs en pause après un échec : {etat['stats_paused']}{couleurs.CLR_RESET}")
    print(f"\n Rejets ({etat['rejects']['key']}) : {etat['rejects']['length']} message(s).")
    e = etat["listener"]
    print(" Écouteur : " + (f"présent ({', '.join(f'{k} {v}' for k, v in e.items())})" if e
                           else f"absent (pas de clé {cle_ecouteur()} : `todo redis listen` ne tourne pas)"))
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
    ecouteur = reglages.obtenir("redis", "listener_username") or "todo-listen"
    return [
        ("admin", "administration (redis-cli, ACL LOAD) : tous les droits, à garder quand default est désactivé",
         "user admin on >MOT_DE_PASSE ~* &* +@all"),
        (principal, "CLI et web : toutes les clés de todo",
         f"user {principal} on >MOT_DE_PASSE ~{p}* +@read +@write {base} +info +acl|whoami +multi +exec"),
        (ecouteur, "`todo redis listen` : streams d'entrée, rejets, présence et compteurs",
         f"user {ecouteur} on >MOT_DE_PASSE ~{p}inbox:* ~{p}rejets ~{p}listener:* ~{p}stats:* {base} +xreadgroup +xack "
         "+xdel +xautoclaim +xpending +xadd +xlen +set +get +del +hset +multi +exec +scan +xgroup|create +xinfo|groups"),
        ("domotique", f"un producteur, limité au projet « {exemple} »",
         f"user domotique on >MOT_DE_PASSE ~{p}inbox:{exemple} {base} +xadd"),
        ("lecteur", "lecture seule des compteurs ([redis] stats)",
         f"user lecteur on >MOT_DE_PASSE ~{p}stats:* +@read {base}"),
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


# ================================================================================================ entrée de tâches (4.53.0)
# Un producteur ajoute un message au stream du projet :
#
#     XADD todo:inbox:<projet> * task '{"titre": "Rappeler le garage", "date_echeance": "2026-12-16"}' id 'domotique-4812'
#     XADD todo:inbox:<projet> * text 'Acheter du pain demain #courses'
#
# `task` : un objet JSON aux champs de POST /api/v1/tasks (titre, description, priorite, date_echeance, tags, etapes…) ;
# `text` : de la saisie rapide (une ligne = une tâche) ; `id` (facultatif) : l'identifiant du producteur, qui sert à reconnaître
# un renvoi (à défaut, l'identifiant du message dans le stream).
#
# `todo redis listen` lit chaque stream dans le groupe `todo` (XREADGROUP … BLOCK), crée les tâches dans la boîte **par la
# CLI**, dans un sous-processus, comme `amqp consume` (historique `via redis`), puis acquitte et supprime le message (XACK puis
# XDEL : XACKDEL demande Redis 8.2). Tant qu'il n'est pas acquitté, un message reste « en attente » dans le groupe : arrêté en
# pleine création, l'écouteur le reprend au démarrage (les siens par XREADGROUP … 0, ceux d'un autre consommateur inactif depuis
# une minute par XAUTOCLAIM). Chaque reprise compte une livraison de plus ; au-delà de `[redis] max_deliveries`, le message part
# dans <préfixe>rejets. Un refus définitif (JSON invalide, champ manquant) y part tout de suite. Le registre redis_recus.json
# évite de créer deux fois les tâches d'un message dont l'accusé s'est perdu.
#
# Présence : toutes les 30 s, SET <préfixe>listener:status <json> EX 90 ; la clé disparaît d'elle-même si l'écouteur s'arrête
# sans prévenir (l'équivalent du testament MQTT), et `todo redis status` le montre absent.
MAX_OCTETS = 10_000
ATTENTES = (1, 2, 5, 10, 30, 60, 120, 300)          # délais avant de se reconnecter (secondes), puis 300 s
BLOC_MS = 5_000                                      # attente au plus d'une lecture bloquante
PERIODE = 30                                         # secondes entre deux reprises / mises à jour de la présence
DUREE_PRESENCE = 90                                  # expiration de la clé de présence
INACTIF_MS = 60_000                                  # message d'un autre consommateur repris après une minute sans accusé
LOT = 10                                             # messages lus à la fois
PAUSE_ECHEC = 2                                      # secondes après un échec passager (pas de boucle folle)
REGISTRE = "redis_recus.json"
RETENTION_JOURS = 7
MAX_REGISTRE = 10_000
MAX_REJETS = 10_000                                  # longueur approximative maximale de <préfixe>rejets


def consommateur():
    """Nom du consommateur dans le groupe : la machine (un écouteur par machine), pour reprendre ses messages au redémarrage."""
    import socket
    return f"todo-{socket.gethostname()}"


def _entrees(reponse):
    """[(clé, identifiant, champs)] d'une réponse de XREADGROUP (liste en RESP2, dictionnaire en RESP3) ou de XAUTOCLAIM."""
    if not reponse:
        return []
    paires = reponse.items() if isinstance(reponse, dict) else reponse
    resultat = []
    for cle, messages in paires:
        if messages and isinstance(messages[0], list) and messages and len(messages) == 1 and isinstance(messages[0][0], list):
            messages = messages[0]                       # RESP3 : [[messages]]
        for message in messages or []:
            ident, champs = message[0], message[1]
            if champs is None:                           # message supprimé entre-temps (XDEL) : rien à lire
                continue
            if isinstance(champs, (list, tuple)):
                champs = dict(zip(champs[::2], champs[1::2]))
            resultat.append((_texte(cle), _texte(ident), {_texte(k): _texte(v) for k, v in champs.items()}))
    return resultat


# ---------------------------------------------------------------------------------------------- registre des messages traités
def _chemin_registre():
    import os
    return os.path.join(config.dossier(), REGISTRE)


def _lire_registre():
    try:
        with open(_chemin_registre(), encoding="utf-8") as f:
            donnees = json.load(f)
        return donnees if isinstance(donnees, dict) else {}
    except (OSError, ValueError):
        return {}


def deja_traite(projet, ident):
    return ident in _lire_registre().get(projet, {})


def noter_traite(projet, ident):
    """Ajoute le message au registre (gardé RETENTION_JOURS jours, MAX_REGISTRE par projet). N'échoue jamais."""
    import os
    from datetime import datetime, timedelta
    try:
        registre = _lire_registre()
        maintenant = datetime.now()
        limite = (maintenant - timedelta(days=RETENTION_JOURS)).isoformat(timespec="seconds")
        recus = {k: v for k, v in registre.get(projet, {}).items() if isinstance(v, str) and v >= limite}
        recus[ident] = maintenant.isoformat(timespec="seconds")
        registre[projet] = dict(sorted(recus.items(), key=lambda kv: kv[1])[-MAX_REGISTRE:])
        chemin = _chemin_registre()
        with open(chemin + ".tmp", "w", encoding="utf-8") as f:
            json.dump(registre, f, ensure_ascii=False)
        os.replace(chemin + ".tmp", chemin)
    except OSError as e:
        journal.avertir("redis_registry", detail=str(e))


# ---------------------------------------------------------------------------------------------- un message
def issue_message(projet, champs):
    """Ce que deviennent les champs d'un message : une Issue d'`amqp` (cree, doublon, refus, passager), sans rien acquitter."""
    from .amqp import Issue, creer_taches
    taille = sum(len(k.encode()) + len(v.encode()) for k, v in champs.items())
    if taille > MAX_OCTETS:
        return Issue("refus", raison=f"message trop long ({taille} octets ; {MAX_OCTETS} au plus)")
    if not config.existe(projet):
        return Issue("refus", raison=f"projet inconnu : « {projet} »")
    if "task" in champs:
        return creer_taches(projet, champs["task"], True, via="redis")
    if "text" in champs:
        return creer_taches(projet, champs["text"], False, via="redis")
    return Issue("refus", raison="champ task (objet JSON) ou text (saisie rapide) attendu ; reçu : " + ", ".join(sorted(champs)))


def _livraisons(conn, cle, ident):
    """Nombre de livraisons d'un message en attente (XPENDING) ; 1 si Redis ne le dit pas."""
    try:
        for p in conn.client.xpending_range(cle, GROUPE, min=ident, max=ident, count=1) or []:
            return int(p.get("times_delivered", 1) if isinstance(p, dict) else p[3])
    except conn.redis.exceptions.ResponseError:
        pass
    return 1


def _acquitter(conn, cle, ident):
    conn.client.xack(cle, GROUPE, ident)
    conn.client.xdel(cle, ident)


def rejeter(conn, cle, projet, ident, champs, raison):
    """Refus définitif : une copie part dans <préfixe>rejets (projet, stream, identifiant, raison, contenu), puis l'original est
    acquitté et supprimé."""
    from datetime import datetime
    conn.client.xadd(cle_rejets(), {"project": projet, "stream": cle, "id": ident, "reason": raison[:500],
                                    "payload": json.dumps(champs, ensure_ascii=False),
                                    "time": datetime.now().astimezone().isoformat(timespec="seconds")},
                     maxlen=MAX_REJETS, approximate=True)
    _acquitter(conn, cle, ident)


def traiter(conn, cle, projet, ident, champs, livraisons, noter, stats):
    """Un message lu → tâches créées, doublon, refus (vers les rejets) ou échec passager (laissé en attente, repris plus tard)."""
    import time
    stats["messages"] += 1
    reconnu = champs.get("id") or ident
    nouvelle = f" — livraison {livraisons}" if livraisons > 1 else ""
    if deja_traite(projet, reconnu):
        _acquitter(conn, cle, ident)
        noter("duplicate", f"·  {projet} : message {reconnu[:24]} déjà traité (ignoré){nouvelle}", project=projet, id=ident,
              message_id=reconnu)
        return
    maximum = reglages.obtenir("redis", "max_deliveries")
    if livraisons > maximum:
        from .amqp import Issue
        issue = Issue("refus", raison=f"échecs répétés ({livraisons} livraisons ; [redis] max_deliveries = {maximum})")
    else:
        issue = issue_message(projet, champs)
    if issue.sorte in ("cree", "doublon"):
        noter_traite(projet, reconnu)
        _acquitter(conn, cle, ident)
        if issue.sorte == "cree":
            stats["taches"] += len(issue.taches)
            noms = ", ".join(f"« {t['titre']} » ({t['id'][:8]})" for t in issue.taches)
            noter("created", f"📥 {projet} : {noms}{nouvelle}", project=projet, id=ident, message_id=reconnu, tasks=issue.taches)
            journal.informer("redis_task_created", project=projet, count=len(issue.taches))
        else:
            noter("duplicate", f"·  {projet} : {issue.raison}", project=projet, id=ident, message_id=reconnu)
    elif issue.sorte == "refus":
        stats["refus"] += 1
        rejeter(conn, cle, projet, ident, champs, issue.raison)
        noter("rejected", f"⚠️  {projet} : {issue.raison} → {cle_rejets()}", project=projet, id=ident, message_id=reconnu,
              error=issue.raison)
        journal.avertir("redis_message_rejected", project=projet, detail=issue.raison)
    else:
        time.sleep(PAUSE_ECHEC)
        noter("retry", f"↻  {projet} : {issue.raison} ; message laissé en attente (repris dans {PERIODE} s au plus)",
              project=projet, id=ident, message_id=reconnu, error=issue.raison)
        journal.avertir("redis_message_retry", project=projet, detail=issue.raison)


# ---------------------------------------------------------------------------------------------- `todo redis listen`
class _Arret(BaseException):
    """SIGTERM reçu (arrêt du service) : sortie propre, comme avec Ctrl+C."""


class _Fin(Exception):
    """--count atteint."""


def commande_ecouter(nombre=None, secondes=None, fmt="text"):
    """`redis listen` : écouteur permanent des streams d'entrée. Ctrl+C ou SIGTERM : arrêt propre, code 0 ; `--count` et
    `--seconds` pour un essai. Redis injoignable n'arrête pas l'écouteur : il réessaie. Droits ACL insuffisants : code 1."""
    import signal
    import time
    from .amqp import _Journal
    if not _prerequis():
        return False
    try:
        redis_()
        c = cible("listener")
    except ErreurRedis as e:
        return _erreur(str(e), e.code)
    noter = compteurs.Suivi("redis_listen", _Journal(fmt))
    stats = {"messages": 0, "taches": 0, "refus": 0, "max": nombre}

    def arreter(*_):
        raise _Arret()
    precedent = signal.signal(signal.SIGTERM, arreter)
    fin = None if secondes is None else time.monotonic() + secondes
    essai, conn, succes = 0, None, True
    noter("start", f"👂 Écoute des streams {cle_entree('<projet>')} sur {c.adresse()}, groupe « {GROUPE} », consommateur "
                   f"« {consommateur()} »", server=c.adresse(), group=GROUPE, consumer=consommateur())
    try:
        while (nombre is None or stats["messages"] < nombre) and (fin is None or time.monotonic() < fin):
            try:
                conn = connecter("listener", attente=BLOC_MS / 1000)
                essai = 0
                _boucle(conn, noter, stats, nombre, fin)
                break
            except _Fin:
                break
            except Exception as e:
                exceptions = conn.redis.exceptions if conn is not None else None
                if (exceptions is not None and isinstance(e, exceptions.ResponseError)) or (
                        isinstance(e, ErreurRedis) and e.code == "redis_no_permission"):
                    # droits ACL insuffisants (NOPERM) ou refus du serveur : réessayer n'y changerait rien
                    succes = _erreur(f"refusé par Redis pour le compte de l'écouteur : {e} (règle ACL : `todo redis setup "
                                     "--dry-run`)", "redis_no_permission")
                    break
                if not isinstance(e, ErreurRedis) and not (exceptions is not None and isinstance(
                        e, (exceptions.ConnectionError, exceptions.TimeoutError))):
                    raise                                   # une vraie erreur du programme : pas une panne de réseau
                if conn is not None:
                    conn.fermer()
                    conn = None
                attente = ATTENTES[min(essai, len(ATTENTES) - 1)]
                essai += 1
                raison = str(e) if isinstance(e, ErreurRedis) else f"connexion perdue ({_raison(e)})"
                noter("disconnected", f"❌ {raison} ; nouvelle tentative dans {attente} s", error=raison, retry_in=attente)
                journal.avertir("redis_listen_disconnected", detail=raison)
                if fin is not None:
                    attente = min(attente, max(0, fin - time.monotonic()))
                compteurs.dormir(noter, attente)
    except (KeyboardInterrupt, _Arret):
        if fmt != "json":
            print()
    finally:
        signal.signal(signal.SIGTERM, precedent)
        if conn is not None:
            try:
                conn.client.delete(cle_ecouteur())          # arrêt propre : plus de présence (sinon elle expire seule)
            except Exception:
                pass
            conn.fermer()
    noter("stop", f"👋 Arrêt : {stats['messages']} message(s) traité(s), {stats['taches']} tâche(s) créée(s), "
                  f"{stats['refus']} refus.", messages=stats["messages"], created=stats["taches"], rejected=stats["refus"])
    journal.informer("redis_listen_stop", messages=stats["messages"], created=stats["taches"], rejected=stats["refus"])
    return succes


def _boucle(conn, noter, stats, nombre, fin):
    """Une connexion : groupes créés au besoin, reprise des messages en attente, puis lecture bloquante jusqu'à la fin."""
    import os
    import time
    from datetime import datetime
    nom = consommateur()
    depuis = datetime.now().astimezone().isoformat(timespec="seconds")
    projets = []

    def synchroniser():
        actuels = config.projets()
        for projet in actuels:
            try:
                conn.client.xgroup_create(cle_entree(projet), GROUPE, id="0", mkstream=True)
                if projets:
                    noter("subscribed", f"·  nouveau projet {projet} : stream {cle_entree(projet)}", project=projet)
            except conn.redis.exceptions.ResponseError as e:
                if "BUSYGROUP" not in str(e):
                    raise
        for projet in set(projets) - set(actuels):
            noter("unsubscribed", f"·  projet {projet} supprimé : stream {cle_entree(projet)} abandonné", project=projet)
        projets[:] = actuels

    def presence():
        conn.client.set(cle_ecouteur(), json.dumps({"machine": nom, "pid": os.getpid(), "depuis": depuis, "version": __version__,
                                                    "projets": len(projets)}, ensure_ascii=False), ex=DUREE_PRESENCE)

    def traiter_lot(entrees, livraisons_connues):
        for cle, ident, champs in entrees:
            if nombre is not None and stats["messages"] >= nombre:
                raise _Fin()
            projet = cle[len(cle_entree("")):]
            livraisons = 1 if livraisons_connues else _livraisons(conn, cle, ident)
            traiter(conn, cle, projet, ident, champs, livraisons, noter, stats)
        if nombre is not None and stats["messages"] >= nombre:
            raise _Fin()

    def reprendre():
        """Messages restés en attente : les siens (XREADGROUP … 0), puis ceux d'un consommateur inactif (XAUTOCLAIM)."""
        for projet in list(projets):
            cle = cle_entree(projet)
            traiter_lot(_entrees(conn.client.xreadgroup(GROUPE, nom, {cle: "0"}, count=LOT)), False)
            reponse = conn.client.xautoclaim(cle, GROUPE, nom, min_idle_time=INACTIF_MS, start_id="0-0", count=LOT)
            traiter_lot(_entrees([(cle, reponse[1] if reponse and len(reponse) > 1 else [])]), False)

    def rattraper_compteurs():
        """Compteurs recalculés toutes les PERIODE secondes ([redis] stats) : rattrape une panne, fait avancer les dates."""
        if not reglages.obtenir("redis", "stats"):
            return
        reussi, raison = resync_par_sous_processus()
        if not reussi and etat_compteurs.get("ok", True):
            noter("stats_failed", f"⚠️  compteurs non recalculés : {raison}", error=raison)
            journal.avertir("redis_stats_resync", detail=raison)
        elif reussi and not etat_compteurs.get("ok", True):
            noter("stats_ok", "·  compteurs de nouveau à jour")
        etat_compteurs["ok"] = reussi

    etat_compteurs = {}
    synchroniser()
    presence()
    noter("connected", f"✅ Connecté à {conn.cible.adresse()} (Redis {conn.version}) ; {len(projets)} stream(s) : "
                       + ", ".join(cle_entree(p) for p in projets), server=conn.cible.adresse(),
          streams=[cle_entree(p) for p in projets])
    journal.informer("redis_listen_connected", server=conn.cible.adresse(), streams=len(projets))
    reprendre()
    rattraper_compteurs()
    prochaine = time.monotonic() + PERIODE
    while nombre is None or stats["messages"] < nombre:
        if fin is not None and time.monotonic() >= fin:
            break
        if time.monotonic() >= prochaine:
            synchroniser()
            presence()
            reprendre()
            rattraper_compteurs()
            prochaine = time.monotonic() + PERIODE
        bloc = BLOC_MS if fin is None else max(1, min(BLOC_MS, int((fin - time.monotonic()) * 1000)))
        bloc = max(1, min(bloc, int((prochaine - time.monotonic()) * 1000) or 1))
        compteurs.battre(noter)
        if not projets:
            time.sleep(bloc / 1000)
            continue
        reponse = conn.client.xreadgroup(GROUPE, nom, {cle_entree(p): ">" for p in projets}, count=LOT, block=bloc)
        traiter_lot(_entrees(reponse), True)


# ---------------------------------------------------------------------------------------------- `todo redis send`
def commande_envoyer(projet, textes, json_=False, fmt="text"):
    """`redis send` : ajoute un message au stream du projet (texte en saisie rapide, ou JSON avec --json), avec un `id`."""
    import uuid
    if not _prerequis():
        return False
    texte = "\n".join(textes) if textes and textes != ["-"] else sys.stdin.read()
    if not texte.strip():
        return _erreur("rien à envoyer (texte vide)", "no_input")
    if json_:
        try:
            if not isinstance(json.loads(texte), dict):
                raise ValueError("un objet est attendu")
        except ValueError as e:
            return _erreur(f"JSON invalide : {e}", "invalid_json")
    if len(texte.encode()) > MAX_OCTETS:
        return _erreur(f"message trop long ({len(texte.encode())} octets ; {MAX_OCTETS} au plus)", "message_too_long")
    ident = str(uuid.uuid4())
    cle = cle_entree(projet)
    try:
        with connecter() as conn:
            try:
                entree = conn.client.xadd(cle, {"task" if json_ else "text": texte, "id": ident, "source": "todo-cli"})
            except conn.redis.exceptions.ResponseError as e:
                raise ErreurRedis(f"ajout refusé : {e}", "redis_refused") from None
            groupe = _groupe(_commande(conn, lambda r: r.xinfo_groups(cle), [])) is not None
    except ErreurRedis as e:
        return _erreur(str(e), e.code)
    journal.informer("redis_send", project=projet, id=_texte(entree))
    if fmt == "json":
        print(json.dumps({"ok": True, "stream": cle, "id": _texte(entree), "message_id": ident, "field": "task" if json_ else "text",
                          "group": groupe}, indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain([[cle, _texte(entree), ident]])
    else:
        print(f" 📤 Ajouté à {cle} (identifiant {_texte(entree)}, id {ident}).")
        if not groupe:
            print(f" {couleurs.CLR_DEL}⚠️  Pas de groupe « {GROUPE} » sur ce stream : aucun écouteur ne le lit encore "
                  f"(`todo redis setup` sur la machine de l'écouteur, et le projet doit y exister).{couleurs.CLR_RESET}")
    return True


# ---------------------------------------------------------------------------------------------- `todo redis rejects`
def _court(texte, n):
    texte = " ".join(texte.split())
    return texte if len(texte) <= n else texte[:n - 1] + "…"


def commande_rejets(ident=None, reessayer=False, supprimer=False, fmt="text"):
    """`redis rejects` : liste <préfixe>rejets ; `--retry` remet les messages visés dans leur stream d'origine (avec un compteur
    de livraisons neuf), `--purge` les supprime ; `--id` ne vise que les rejets dont l'identifiant (du rejet, du message
    d'origine ou du producteur) commence ainsi."""
    if not _prerequis():
        return False
    lignes, faits = [], 0
    try:
        with connecter() as conn:
            entrees = _entrees([(cle_rejets(), conn.client.xrange(cle_rejets(), count=MAX_REJETS) or [])])
            for _, rid, champs in entrees:
                try:
                    contenu = json.loads(champs.get("payload") or "{}")
                    contenu = contenu if isinstance(contenu, dict) else {}
                except ValueError:
                    contenu = {}
                ids = (rid, champs.get("id", ""), contenu.get("id", ""))
                if ident and not any(i.startswith(ident) for i in ids if i):
                    continue
                ligne = {"id": rid, "project": champs.get("project", ""), "stream": champs.get("stream", ""),
                         "message_id": contenu.get("id") or champs.get("id", ""), "reason": champs.get("reason", ""),
                         "time": champs.get("time", ""), "payload": contenu, "action": None}
                if reessayer and ligne["stream"] and contenu:
                    conn.client.xadd(ligne["stream"], {k: str(v) for k, v in contenu.items()})
                    conn.client.xdel(cle_rejets(), rid)
                    ligne["action"] = "retried"
                    faits += 1
                elif supprimer:
                    conn.client.xdel(cle_rejets(), rid)
                    ligne["action"] = "purged"
                    faits += 1
                elif reessayer:
                    ligne["action"] = "skipped"            # stream ou contenu illisible : laissé là
                lignes.append(ligne)
    except ErreurRedis as e:
        return _erreur(str(e), e.code)
    if reessayer or supprimer:
        journal.informer("redis_rejects", action="retry" if reessayer else "purge", count=faits)
    if fmt == "json":
        print(json.dumps(lignes, indent=2, ensure_ascii=False))
        return True
    if fmt == "plain":
        imprimer_plain([[l["id"], l["project"], l["reason"], l["action"] or ""] for l in lignes])
        return True
    if not lignes:
        print(f" Aucun rejet{' pour --id ' + ident if ident else ''} dans {cle_rejets()}.")
        return True
    contenu = lambda l: _court(l["payload"].get("task") or l["payload"].get("text") or json.dumps(l["payload"], ensure_ascii=False), 40)  # noqa: E731
    print(tableau(["Rejet", "Projet", "Raison", "Contenu"] + (["Action"] if reessayer or supprimer else []),
                  [[l["id"], l["project"], _court(l["reason"], 50), contenu(l)]
                   + ([{"retried": "remis", "purged": "supprimé", "skipped": "laissé"}.get(l["action"], "")] if reessayer or supprimer else [])
                   for l in lignes]))
    if reessayer:
        print(f"\n ↻ {faits} message(s) remis dans leur stream (compteur de livraisons neuf).")
    elif supprimer:
        print(f"\n 🗑  {faits} rejet(s) supprimé(s).")
    else:
        print(f"\n {couleurs.CLR_DIM}--retry : remettre dans le stream d'origine ; --purge : supprimer ; --id : n'en viser "
              f"qu'un.{couleurs.CLR_RESET}")
    return True


# ================================================================================================ compteurs (4.54.0)
# Avec `[redis] stats = true`, Redis tient pour chaque projet un hash <préfixe>stats:<projet> : les mêmes compteurs que l'état
# retenu sur MQTT (même calcul : `mqtt_etat.calculer_etat`), à lire par n'importe quel programme sans jeton ni CLI :
#
#     HGET todo:stats:maison en_retard          → 3
#     HGETALL todo:stats:maison
#
# Champs : a_faire, en_retard, aujourdhui, en_cours, a_trier, masquees, terminees_aujourdhui, prochaine_id, prochaine_titre,
# prochaine_echeance, active (JSON, vide s'il n'y en a pas), projet, maj.
#
# Mis à jour à la fin de chaque commande qui modifie des tâches (`hooks.declencher`, au même endroit que MQTT) : un seul
# envoi atomique (MULTI : DEL puis HSET), par `envoyer_direct`, sans importer redis-py. Redis injoignable : un avertissement, jamais une commande en échec ; le délai est
# court (DELAI_COMPTEURS) et, après un échec, plus d'essai pendant PAUSE_COMPTEURS secondes (fichier redis_pause.json), pour
# qu'une panne de Redis ne ralentisse pas chaque commande. `todo redis resync` recalcule tout ; `todo redis listen` le lance
# toutes les 30 s, ce qui rattrape une panne et fait avancer en_retard / aujourdhui quand rien n'est modifié (passage à minuit).
DELAI_COMPTEURS = 0.5
PAUSE_COMPTEURS = 60
FICHIER_PAUSE = "redis_pause.json"


# --- envoi direct, sans redis-py : importer redis-py coûte ≈ 140 ms sur un PC (≈ 0,5 s sur le Pi), à chaque commande qui
# modifie des tâches. Pour ces quelques commandes (AUTH, SELECT, MULTI, DEL, HSET, EXEC), quelques lignes de protocole RESP
# suffisent, comme le client MQTT écrit à la main. `resync`, `listen` et les autres commandes gardent redis-py.
def _resp(mots):
    morceaux = [str(m).encode("utf-8") for m in mots]
    return b"*%d\r\n" % len(morceaux) + b"".join(b"$%d\r\n%s\r\n" % (len(m), m) for m in morceaux)


def _lire_resp(lecteur):
    """Une réponse RESP2 ; une erreur (-ERR, -NOPERM, -WRONGPASS…) lève ErreurRedis."""
    ligne = lecteur.readline()
    if not ligne:
        raise ErreurRedis("connexion fermée par le serveur", "redis_unreachable")
    type_, reste = ligne[:1], ligne[1:].rstrip(b"\r\n").decode("utf-8", "replace")
    if type_ == b"-":
        code = "redis_auth" if reste.startswith(("WRONGPASS", "NOAUTH")) else (
            "redis_no_permission" if reste.startswith("NOPERM") else "redis_refused")
        raise ErreurRedis(f"refus de Redis : {reste}", code)
    if type_ in (b"+", b":"):
        return reste
    if type_ == b"$":
        return None if reste == "-1" else lecteur.read(int(reste) + 2)[:-2].decode("utf-8", "replace")
    if type_ == b"*":
        return None if reste == "-1" else [_lire_resp(lecteur) for _ in range(int(reste))]
    raise ErreurRedis(f"réponse illisible : {ligne[:40]!r}", "redis_refused")


def envoyer_direct(commandes, delai=None):
    """Envoie `commandes` (listes de mots) en une transaction MULTI / EXEC, sur une connexion ouverte pour l'occasion avec
    le compte de todo ; ErreurRedis en cas d'échec. Délai : `delai` secondes pour la connexion et la réponse."""
    import socket
    c = cible()
    delai = reglages.obtenir("redis", "timeout") if delai is None else delai
    try:
        sock = socket.create_connection((c.hote, c.port), timeout=delai)
    except OSError as e:
        raise ErreurRedis(f"serveur injoignable ({c.adresse()}) : {_raison(e)}") from None
    try:
        if c.tls:
            import ssl
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=c.hote)
        tout = []
        if c.mot_de_passe:
            tout.append(["AUTH", c.utilisateur, c.mot_de_passe] if c.utilisateur else ["AUTH", c.mot_de_passe])
        if c.base:
            tout.append(["SELECT", c.base])
        tout += [["MULTI"], *commandes, ["EXEC"]]
        sock.sendall(b"".join(_resp(m) for m in tout))
        lecteur = sock.makefile("rb")
        for _ in tout[:-1]:
            _lire_resp(lecteur)
        resultat = _lire_resp(lecteur)
        if resultat is None:
            raise ErreurRedis("transaction annulée par Redis (EXEC)", "redis_refused")
        return resultat
    except OSError as e:
        raise ErreurRedis(f"échange interrompu avec {c.adresse()} : {_raison(e)}") from None
    finally:
        sock.close()


def _commandes_compteurs(tous):
    commandes = []
    for projet, champs in tous.items():
        commandes.append(["DEL", cle_compteurs(projet)])
        commandes.append(["HSET", cle_compteurs(projet), *[x for kv in champs.items() for x in kv]])
    return commandes


def compteurs_actifs():
    return actif() and bool(reglages.obtenir("redis", "stats"))


def champs_compteurs(projet, maintenant=None):
    """Hash des compteurs d'un projet (valeurs en texte), calculés comme l'état MQTT ; la base est lue en lecture seule."""
    from .mqtt_etat import COMPTEURS, _taches, calculer_etat
    etat = calculer_etat(_taches(projet), maintenant)
    champs = {cle: str(etat[cle]) for cle in COMPTEURS}
    champs.update({f"prochaine_{cle}": str(valeur or "") for cle, valeur in etat["prochaine"].items()})
    champs["active"] = json.dumps(etat["active"], ensure_ascii=False) if etat["active"] else ""
    champs.update(projet=projet, maj=etat["maj"])
    return champs


def ecrire_compteurs(conn, tous):
    """Écrit {projet: champs} en un seul envoi atomique (DEL puis HSET par projet)."""
    pipe = conn.client.pipeline(transaction=True)
    for projet, champs in tous.items():
        pipe.delete(cle_compteurs(projet))
        pipe.hset(cle_compteurs(projet), mapping=champs)
    pipe.execute()


def _chemin_pause():
    import os
    return os.path.join(config.dossier(), FICHIER_PAUSE)


def _en_pause():
    """Raison de la pause en cours (échec récent), ou None."""
    try:
        with open(_chemin_pause(), encoding="utf-8") as f:
            pause = json.load(f)
        return pause.get("raison", "?") if time.time() < float(pause.get("jusqua", 0)) else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _noter_pause(raison):
    import os
    try:
        chemin = _chemin_pause()
        with open(chemin + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"jusqua": time.time() + PAUSE_COMPTEURS, "raison": raison}, f, ensure_ascii=False)
        os.replace(chemin + ".tmp", chemin)
    except OSError:
        pass


def _lever_pause():
    import os
    try:
        os.remove(_chemin_pause())
    except OSError:
        pass


def apres_modification(bilan):
    """Compteurs du projet modifié (et du projet de destination d'un `task move`). Ne lève jamais, n'échoue jamais.

    Appelé par `hooks.declencher` à la fin d'une commande qui a modifié quelque chose, avant MQTT : les compteurs sont
    calculés tant que le verrou de la base est tenu, et l'envoi (DELAI_COMPTEURS au plus) se fait sans le relâcher, pour que
    MQTT puisse encore lire la base après."""
    try:
        if not (bilan.get("modifie") and bilan.get("commande")) or not compteurs_actifs():
            return
        if bilan["commande"].startswith("view_") or bilan["commande"] in ("project_delete", "project_rename"):
            return                                       # les vues ne changent pas les tâches ; projets : `apres_projet`
        raison = _en_pause()
        if raison:
            journal.avertir("redis_stats_paused", detail=raison)
            return
        courant = config.projet()
        projets = [courant]
        destination = (bilan.get("champs") or {}).get("to")
        if destination and destination != courant:
            projets.append(destination)
        tous = {p: champs_compteurs(p) for p in projets if config.existe(p)}
        envoyer_direct(_commandes_compteurs(tous), delai=DELAI_COMPTEURS)
    except Exception as e:
        raison = str(e) if isinstance(e, ErreurRedis) else f"{type(e).__name__} : {_raison(e)}"
        _noter_pause(raison)
        avertir(f"compteurs non mis à jour ({raison}) ; nouvel essai dans {PAUSE_COMPTEURS} s au plus tôt, rattrapage par "
                "`todo redis resync` ou par `todo redis listen`")


def apres_projet(ancien, nouveau=None):
    """Projet supprimé (`nouveau` None) ou renommé : retire la clé de l'ancien nom, écrit celle du nouveau. Ne lève jamais."""
    try:
        if not compteurs_actifs() or _en_pause():
            return
        nouveaux = {nouveau: champs_compteurs(nouveau)} if nouveau and config.existe(nouveau) else {}
        envoyer_direct([["DEL", cle_compteurs(ancien)], *_commandes_compteurs(nouveaux)], delai=DELAI_COMPTEURS)
    except Exception as e:
        _noter_pause(str(e))
        avertir(f"compteurs du projet « {ancien} » non mis à jour ({e}) ; `todo redis resync` rattrapera")


def commande_resync(fmt="text"):
    """`redis resync` : recalcule les compteurs de tous les projets, et retire ceux des projets qui n'existent plus."""
    if not _prerequis():
        return False
    if not reglages.obtenir("redis", "stats"):
        return _erreur("les compteurs sont désactivés : todo config set redis.stats true", "redis_stats_disabled")
    projets = config.projets()
    try:
        tous = {p: champs_compteurs(p) for p in projets}
    except Exception as e:                               # base illisible : rien n'est envoyé
        return _erreur(f"lecture de la base impossible : {e}", "db_error")
    from . import verrou
    verrou.liberer()
    retires = []
    try:
        with connecter() as conn:
            ecrire_compteurs(conn, tous)
            debut = cle_compteurs("")
            for cle in conn.client.scan_iter(match=debut.replace("*", r"\*") + "*", count=100):
                cle = _texte(cle)
                if cle[len(debut):] not in tous:
                    conn.client.delete(cle)
                    retires.append(cle)
    except ErreurRedis as e:
        return _erreur(str(e), e.code)
    except Exception as e:
        exceptions = getattr(sys.modules.get("redis"), "exceptions", None)
        if exceptions is not None and isinstance(e, exceptions.RedisError):
            return _erreur(f"écriture refusée ou interrompue : {_raison(e)}", "redis_refused")
        raise
    _lever_pause()
    journal.informer("redis_resync", projets=len(tous), retires=len(retires))
    if fmt == "json":
        print(json.dumps({"ok": True, "projects": {p: {"key": cle_compteurs(p), **c} for p, c in tous.items()}, "removed": retires},
                         indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain([[cle_compteurs(p), c["a_faire"], c["en_retard"], c["aujourdhui"], c["a_trier"]] for p, c in tous.items()])
    else:
        print(tableau(["Clé", "À faire", "En retard", "Aujourd'hui", "À trier", "Prochaine"],
                      [[cle_compteurs(p), c["a_faire"], c["en_retard"], c["aujourdhui"], c["a_trier"], _court(c["prochaine_titre"], 30)]
                       for p, c in tous.items()]))
        print(f"\n ✅ Compteurs de {len(tous)} projet(s) écrits" + (f" ; {len(retires)} clé(s) de projets disparus retirée(s)."
                                                                    if retires else "."))
    return True


def resync_par_sous_processus():
    """Pour `todo redis listen` : `todo redis resync` dans un sous-processus (il prend le verrou de la base en lecture, comme
    toute commande), avec le compte de l'écouteur. (succès, message)."""
    import os
    import subprocess
    c = cible("listener")
    env = dict(os.environ, NO_COLOR="1", TODO_REDIS_USERNAME=c.utilisateur, TODO_REDIS_PASSWORD=c.mot_de_passe)
    try:
        from .amqp import _programme_cli
        r = subprocess.run([sys.executable, "-c", _programme_cli(), "redis", "resync", "--format=json", "--color=never"],
                           capture_output=True, text=True, env=env, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    if r.returncode == 0:
        return True, ""
    return False, (r.stderr.strip().splitlines() or ["échec"])[-1]


# ================================================================================================ tentatives de connexion (4.57.0)
# `todo serve` compte les échecs d'authentification par adresse IP dans <préfixe>login:<ip> (fenêtre fixe) :
#
#   - avant de comparer le jeton : GET ; au-delà de `[redis] login_limit`, 429 + Retry-After (TTL de la clé), sans comparer
#     le jeton (sinon un bon jeton passerait et l'attaquant verrait la différence) ;
#   - jeton faux : MULTI, INCR, EXPIRE <login_window> NX, EXEC (la fenêtre part du premier échec ; la clé disparaît seule) ;
#   - jeton bon : DEL, seulement si un compteur existait (pas d'écriture à chaque requête de l'API).
#
# `todo serve` est un processus durable : redis-py est importé une fois, au démarrage, et le client garde ses connexions
# (≈ 0,2 ms par vérification en local). Redis injoignable : pas de limitation (on ne bloque jamais le propriétaire hors de son
# interface), un avertissement dans le journal, puis plus d'essai pendant PAUSE_LIMITEUR secondes.
DELAI_LIMITEUR = 0.3
PAUSE_LIMITEUR = 60


def cle_connexion(ip):
    return f"{prefixe()}login:{ip}"


class Limiteur:
    """Compteur d'échecs d'authentification par IP (thread-safe : redis-py partage un pool de connexions)."""

    def __init__(self, client, redis, limite, fenetre):
        self.client, self.redis, self.limite, self.fenetre = client, redis, limite, fenetre
        self._pause_jusqua = 0.0
        self._bloquees = None                            # (instant, nombre) : `bloquees()` gardé 30 s en cache

    def _possible(self):
        return time.monotonic() >= self._pause_jusqua

    def _panne(self, e):
        self._pause_jusqua = time.monotonic() + PAUSE_LIMITEUR
        journal.avertir("redis_login_unavailable", detail=f"{type(e).__name__} : {_raison(e)} ; limitation suspendue {PAUSE_LIMITEUR} s")

    def etat(self, ip):
        """(échecs, secondes de blocage restantes) ; (0, 0) si Redis ne répond pas (pas de limitation)."""
        if not self._possible():
            return 0, 0
        try:
            valeur = self.client.get(cle_connexion(ip))
            echecs = int(valeur or 0)
            if echecs < self.limite:
                return echecs, 0
            reste = self.client.ttl(cle_connexion(ip))
            return echecs, max(1, int(reste) if reste and int(reste) > 0 else self.fenetre)
        except (self.redis.exceptions.RedisError, OSError, ValueError) as e:
            self._panne(e)
            return 0, 0

    def echec(self, ip):
        """Un échec de plus ; retourne le nombre d'échecs dans la fenêtre (0 si Redis ne répond pas)."""
        if not self._possible():
            return 0
        try:
            pipe = self.client.pipeline(transaction=True)
            pipe.incr(cle_connexion(ip))
            pipe.expire(cle_connexion(ip), self.fenetre, nx=True)
            echecs = int(pipe.execute()[0])
        except (self.redis.exceptions.RedisError, OSError, ValueError) as e:
            self._panne(e)
            return 0
        if echecs == self.limite:
            journal.avertir("login_blocked", ip=ip, detail=f"{echecs} échecs ; bloquée {self.fenetre} s")
        return echecs

    def bloquees(self):
        """Nombre d'adresses bloquées en ce moment (SCAN des clés `login:*`), pour `/api/v1/metrics` ; gardé 30 s en cache.
        None si Redis ne répond pas (la jauge est alors omise)."""
        maintenant = time.monotonic()
        if self._bloquees and maintenant - self._bloquees[0] < 30:
            return self._bloquees[1]
        if not self._possible():
            return None
        try:
            n = 0
            for cle in self.client.scan_iter(match=cle_connexion("*"), count=200):
                valeur = self.client.get(cle)
                if valeur is not None and int(valeur) >= self.limite:
                    n += 1
        except (self.redis.exceptions.RedisError, OSError, ValueError) as e:
            self._panne(e)
            return None
        self._bloquees = (maintenant, n)
        return n

    def succes(self, ip):
        try:
            self.client.delete(cle_connexion(ip))
        except (self.redis.exceptions.RedisError, OSError) as e:
            self._panne(e)


def limiteur_connexions():
    """Le Limiteur de `todo serve`, ou None : connecteur désactivé, `login_limit` à 0, redis-py absent, adresse invalide.
    Ne se connecte pas encore (la première vérification le fera) ; n'échoue jamais."""
    if not actif() or reglages.obtenir("redis", "login_limit") <= 0:
        return None
    try:
        redis = redis_()
        c = cible()
    except ErreurRedis as e:
        journal.avertir("redis_login_disabled", detail=str(e))
        print(f" ⚠️  Redis : limitation des tentatives de connexion désactivée ({e})", file=sys.stderr)
        return None
    client = redis.Redis(host=c.hote, port=c.port, db=c.base, username=c.utilisateur or None, password=c.mot_de_passe or None,
                         ssl=c.tls, socket_timeout=DELAI_LIMITEUR, socket_connect_timeout=DELAI_LIMITEUR, decode_responses=True,
                         **_sans_nouvel_essai(redis))
    return Limiteur(client, redis, reglages.obtenir("redis", "login_limit"), reglages.obtenir("redis", "login_window"))


def commande_connexions(debloquer=None, tout=False, fmt="text"):
    """`redis logins` : adresses suivies (échecs, temps restant, bloquée ou non) ; `--unblock IP` / `--unblock-all`."""
    if not _prerequis():
        return False
    limite = reglages.obtenir("redis", "login_limit")
    debut = cle_connexion("")
    lignes, retirees = [], []
    try:
        with connecter() as conn:
            if debloquer:
                if conn.client.delete(cle_connexion(debloquer)):
                    retirees.append(debloquer)
            for cle in conn.client.scan_iter(match=debut.replace("*", r"\*") + "*", count=100):
                cle = _texte(cle)
                ip = cle[len(debut):]
                if tout:
                    conn.client.delete(cle)
                    retirees.append(ip)
                    continue
                echecs = int(_commande(conn, lambda r, cle=cle: r.get(cle), 0) or 0)
                reste = int(_commande(conn, lambda r, cle=cle: r.ttl(cle), -1) or -1)
                lignes.append({"ip": ip, "failures": echecs, "expires_in": reste if reste > 0 else None,
                               "blocked": bool(limite) and echecs >= limite})
    except ErreurRedis as e:
        return _erreur(str(e), e.code)
    if retirees:
        journal.informer("redis_logins_unblocked", ips=retirees)
    lignes.sort(key=lambda l: (-l["failures"], l["ip"]))
    if fmt == "json":
        print(json.dumps({"limit": limite, "window": reglages.obtenir("redis", "login_window"), "addresses": lignes,
                          "unblocked": retirees}, indent=2, ensure_ascii=False))
        return True
    if fmt == "plain":
        imprimer_plain([[l["ip"], l["failures"], l["expires_in"] or "", "blocked" if l["blocked"] else ""] for l in lignes])
        return True
    if debloquer and not retirees:
        print(f" Aucun compteur pour {debloquer}.")
    for ip in retirees:
        print(f" 🔓 {ip} débloquée.")
    if lignes:
        print(tableau(["Adresse", "Échecs", "Expire dans", "État"],
                      [[l["ip"], f"{l['failures']} / {limite}", f"{l['expires_in']} s" if l["expires_in"] else "-",
                        "bloquée" if l["blocked"] else "suivie"] for l in lignes]))
    elif not retirees:
        print(f" Aucune adresse suivie ({debut}*) : aucun échec de connexion dans les {reglages.obtenir('redis', 'login_window')} "
              "dernières secondes.")
    if not limite:
        print(f" {couleurs.CLR_DIM}Limitation désactivée ([redis] login_limit = 0).{couleurs.CLR_RESET}")
    return True
