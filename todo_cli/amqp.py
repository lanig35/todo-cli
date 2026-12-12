"""RabbitMQ (AMQP 0-9-1) : connecteur optionnel, et groupe de commandes `todo amqp`.

Ce module est le seul qui importe `pika` (`pip install 'todo-cli[amqp]'`), et seulement quand une commande en a besoin : sans
pika, le reste de todo fonctionne. Le connecteur est **désactivé** par défaut (`[amqp] enabled = false`) ; toute commande
`todo amqp …` le signale, sauf `setup --dry-run`, qui n'a besoin ni de pika ni du broker.

Connexion : `[amqp] url` (`amqp://utilisateur:mot_de_passe@hote:5672/vhost`, ou `amqps://…` en TLS), sinon les champs
`host`, `port`, `vhost`, `username`, `password`, `tls`, `ca_file`. Un seul essai, borné par `[amqp] timeout` secondes.

Topologie (déclarée par `todo amqp setup`, idempotent) : pour l'entrée de tâches, un exchange `topic` `<préfixe>.taches` dont la
clé de routage est le nom du projet, une file **quorum** par projet `<préfixe>.taches.<projet>`, et deux files de service :

    <préfixe>.taches           exchange topic   alternate-exchange = <préfixe>.inconnu
    <préfixe>.taches.<projet>  file quorum      liée à la clé <projet> ; rejets vers <préfixe>.rejets, x-delivery-limit = 5
    <préfixe>.inconnu          exchange fanout  + file du même nom : messages adressés à un projet qui n'existe pas
    <préfixe>.rejets           exchange fanout  + file du même nom : messages refusés, ou en échec trop souvent

Un exchange et une file peuvent porter le même nom (ce sont deux espaces de noms distincts) ; les files de service ne sont pas
sous `<préfixe>.taches.` pour qu'aucun nom de projet (`rejets`, `inconnu`) ne puisse les heurter.

Pourquoi `BlockingConnection` : l'adaptateur synchrone de pika, présent de pika 1.0 à 1.5, suffit à des commandes courtes et
à un consommateur à un seul fil. Pika 1.5 l'annonce comme obsolète au profit de `pika.Connection` (un fil d'arrière-plan),
qui n'existe pas dans les versions plus anciennes des distributions ; l'avertissement est donc tu ici.
"""
import json
import os
import socket
import ssl
import sys
import urllib.parse
import warnings
from typing import NamedTuple

from . import __version__, config, couleurs, journal, reglages
from .formats import imprimer_plain, tableau

PORT, PORT_TLS = 5672, 5671
VERSION_MINIMALE = (3, 8)              # files quorum, x-delivery-limit
LIMITE_LIVRAISONS = 5                  # x-delivery-limit des files d'entrée
INSTALLER = "pip install 'todo-cli[amqp]' (ou sudo apt install python3-pika)"


class ErreurAmqp(Exception):
    """Problème de configuration ou de connexion : `code` pour le journal, le message pour l'utilisateur."""

    def __init__(self, message, code="amqp_unreachable"):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------------------------- réglages
def actif():
    return bool(reglages.obtenir("amqp", "enabled"))


def prefixe():
    """Préfixe des exchanges et des files : lettres minuscules, chiffres, `-` et `_` ; `todo` s'il est vide ou invalide."""
    valeur = reglages.obtenir("amqp", "prefix").strip()
    if not valeur or not all(c.isascii() and (c.islower() or c.isdigit() or c in "-_") for c in valeur):
        if valeur:
            avertir(f"prefix « {valeur} » invalide (minuscules, chiffres, - et _) ; « todo » est utilisé")
        return "todo"
    return valeur


class Cible(NamedTuple):
    hote: str
    port: int
    vhost: str
    utilisateur: str
    mot_de_passe: str
    tls: bool

    def adresse(self):
        return f"{self.hote}:{self.port}"


def cible():
    """Où se connecter, d'après `[amqp] url` ou, à défaut, les champs séparés ; ErreurAmqp si rien n'est configuré."""
    url = reglages.obtenir("amqp", "url").strip()
    if url:
        a = urllib.parse.urlsplit(url)
        if a.scheme not in ("amqp", "amqps") or not a.hostname:
            raise ErreurAmqp(f"[amqp] url invalide : {masquer_url(url)} (attendu : amqp://utilisateur:mot_de_passe@hote:5672/vhost)",
                             "invalid_amqp_url")
        try:
            port = a.port
        except ValueError:
            raise ErreurAmqp(f"[amqp] url : port invalide dans {masquer_url(url)}", "invalid_amqp_url") from None
        tls = a.scheme == "amqps"
        vhost = urllib.parse.unquote(a.path[1:]) if len(a.path) > 1 else reglages.obtenir("amqp", "vhost")
        return Cible(a.hostname, port or (PORT_TLS if tls else PORT), vhost or "/",
                     urllib.parse.unquote(a.username or ""), urllib.parse.unquote(a.password or ""), tls)
    hote = reglages.obtenir("amqp", "host").strip()
    if not hote:
        raise ErreurAmqp("aucun broker configuré : réglage amqp.url (ou amqp.host), variable TODO_AMQP_URL", "amqp_not_configured")
    tls = reglages.obtenir("amqp", "tls")
    return Cible(hote, reglages.obtenir("amqp", "port") or (PORT_TLS if tls else PORT), reglages.obtenir("amqp", "vhost") or "/",
                 reglages.obtenir("amqp", "username"), reglages.obtenir("amqp", "password"), tls)


def masquer_url(url):
    """L'adresse sans son mot de passe (pour l'afficher) : amqp://todo:****@serveur/todo."""
    try:
        a = urllib.parse.urlsplit(url)
        if a.password is None:
            return url
        netloc = a.netloc.rsplit("@", 1)
        return urllib.parse.urlunsplit(a._replace(netloc=f"{a.username}:****@{netloc[1]}"))
    except ValueError:
        return url


def avertir(message):
    rouge, raz = couleurs._couleurs_erreur()
    print(f" {rouge}⚠️{raz} RabbitMQ : {message}", file=sys.stderr)
    journal.avertir("amqp", detail=message)


# ---------------------------------------------------------------------------------------------- connexion
def pika_():
    """Le module pika, ou ErreurAmqp avec la commande pour l'installer."""
    try:
        import pika
    except ImportError:
        raise ErreurAmqp(f"la bibliothèque pika manque : {INSTALLER}", "amqp_pika_missing") from None
    return pika


def _parametres(pika, c, nom):
    delai = reglages.obtenir("amqp", "timeout")
    options = {}
    if c.tls:
        ca = reglages.obtenir("amqp", "ca_file").strip()
        try:
            contexte = ssl.create_default_context(cafile=os.path.expanduser(ca) if ca else None)
        except (OSError, ssl.SSLError) as e:
            raise ErreurAmqp(f"[amqp] ca_file illisible ({ca}) : {getattr(e, 'strerror', None) or e}", "amqp_tls") from None
        options["ssl_options"] = pika.SSLOptions(contexte, server_hostname=c.hote)
    if c.utilisateur:
        options["credentials"] = pika.PlainCredentials(c.utilisateur, c.mot_de_passe)
    # Le nom de connexion apparaît dans l'interface de gestion (onglet Connections) : on voit qui est connecté
    proprietes = {"connection_name": f"todo {nom} ({socket.gethostname()})", "product": "todo-cli", "version": __version__}
    return pika.ConnectionParameters(host=c.hote, port=c.port, virtual_host=c.vhost, connection_attempts=1, socket_timeout=delai,
                                     stack_timeout=delai * 2, blocked_connection_timeout=delai * 2,
                                     client_properties=proprietes, **options)


class Connexion:
    """Une connexion ouverte : `canal()` donne un canal neuf (un refus du broker ferme le canal qui l'a reçu)."""

    def __init__(self, pika, brute, c):
        self.pika, self.brute, self.cible = pika, brute, c
        proprietes = getattr(getattr(brute, "_impl", None), "server_properties", None) or {}
        self.produit = _texte(proprietes.get("product")) or "?"
        self.version = _texte(proprietes.get("version")) or "?"
        self._canal = None

    def canal(self, neuf=False):
        if neuf or self._canal is None or not self._canal.is_open:
            self._canal = self.brute.channel()
        return self._canal

    def version_suffisante(self):
        try:
            return tuple(int(x) for x in self.version.split(".")[:2]) >= VERSION_MINIMALE
        except ValueError:
            return True                   # version illisible : on ne juge pas

    def fermer(self):
        try:
            if self.brute.is_open:
                self.brute.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.fermer()


def _texte(valeur):
    return valeur.decode("utf-8", "replace") if isinstance(valeur, bytes) else (str(valeur) if valeur is not None else "")


def connecter(nom="check"):
    """Ouvre une connexion (un seul essai, `[amqp] timeout` secondes au plus) ; ErreurAmqp avec une raison lisible sinon."""
    pika = pika_()
    c = cible()
    parametres = _parametres(pika, c, nom)
    exceptions = pika.exceptions
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            brute = pika.BlockingConnection(parametres)
    except exceptions.ProbableAuthenticationError:
        raise ErreurAmqp(f"identifiants refusés par {c.adresse()} (utilisateur « {c.utilisateur or 'guest'} »)"
                         + ("" if c.utilisateur else " : le compte guest n'est accepté que depuis le serveur lui-même ; réglez amqp.username"),
                         "amqp_auth") from None
    except exceptions.ProbableAccessDeniedError:
        raise ErreurAmqp(f"accès au vhost « {c.vhost} » refusé : vhost absent, ou aucun droit pour « {c.utilisateur or 'guest'} » "
                         "(rabbitmqctl set_permissions)", "amqp_vhost") from None
    except exceptions.IncompatibleProtocolError:
        raise ErreurAmqp(f"{c.adresse()} ne parle pas AMQP 0-9-1 (mauvais port ?)", "amqp_protocol") from None
    except exceptions.AMQPConnectionError as e:
        raise ErreurAmqp(f"broker injoignable ({c.adresse()}{', TLS' if c.tls else ''}) : {_raison(e)}") from None
    except (OSError, ssl.SSLError) as e:
        raise ErreurAmqp(f"broker injoignable ({c.adresse()}{', TLS' if c.tls else ''}) : {_raison(e)}") from None
    return Connexion(pika, brute, c)


def _raison(e):
    """Raison courte d'un échec de connexion pika (la première exception enveloppée, sans l'adresse répétée)."""
    texte = f"{e!r} {e}"
    for connue, lisible in (("ConnectionRefusedError", "connexion refusée"), ("timeout", "délai dépassé"),
                            ("TimeoutError", "délai dépassé"), ("gaierror", "nom d'hôte inconnu"),
                            ("Name or service not known", "nom d'hôte inconnu"), ("nodename nor servname", "nom d'hôte inconnu"),
                            ("No address associated", "nom d'hôte inconnu"), ("Errno -3", "nom d'hôte introuvable (DNS)"),
                            ("CERTIFICATE_VERIFY_FAILED", "certificat du broker refusé (amqp.ca_file ?)"),
                            ("WRONG_VERSION_NUMBER", "le port ne parle pas TLS"), ("StreamLostError", "connexion coupée")):
        if connue in texte:
            return lisible
    return str(e).split(" (host=")[0] or type(e).__name__


# ---------------------------------------------------------------------------------------------- topologie
class Element(NamedTuple):
    """Un élément à déclarer : exchange, file ou liaison (file ← exchange, avec une clé de routage)."""
    genre: str                  # "exchange", "file", "liaison"
    nom: str                    # exchange ou file ; pour une liaison, la file
    type: str                   # exchange : topic, fanout… ; file : quorum, classic ; liaison : l'exchange source
    arguments: dict = None      # exchange, file : arguments ; liaison : None
    cle: str = ""               # liaison : clé de routage
    role: str = ""              # à quoi il sert (affichage)


def topologie(projets=None):
    """Éléments à déclarer, dans l'ordre (un exchange avant ce qui le cite, une file avant sa liaison)."""
    p = prefixe()
    taches, inconnu, rejets = f"{p}.taches", f"{p}.inconnu", f"{p}.rejets"
    elements = [
        Element("exchange", rejets, "fanout", {}, role="reçoit les messages refusés (dead-letter)"),
        Element("file", rejets, "classic", {}, role="messages refusés, ou en échec trop souvent"),
        Element("liaison", rejets, rejets),
        Element("exchange", inconnu, "fanout", {}, role="reçoit les messages sans file (alternate-exchange)"),
        Element("file", inconnu, "classic", {}, role="messages adressés à un projet qui n'existe pas"),
        Element("liaison", inconnu, inconnu),
        Element("exchange", taches, "topic", {"alternate-exchange": inconnu}, role="entrée de tâches (clé = projet)"),
    ]
    for projet in (config.projets() if projets is None else projets):
        file = f"{taches}.{projet}"
        elements.append(Element("file", file, "quorum", {"x-queue-type": "quorum", "x-dead-letter-exchange": rejets,
                                                         "x-delivery-limit": LIMITE_LIVRAISONS}, role=f"tâches du projet {projet}"))
        elements.append(Element("liaison", file, taches, cle=projet))
    return elements


def _detail(e):
    """Description courte d'un élément, pour l'affichage."""
    if e.genre == "liaison":
        return f"{e.type} → {e.nom}" + (f" (clé « {e.cle} »)" if e.cle else "")
    args = ", ".join(f"{k} = {v}" for k, v in (e.arguments or {}).items() if k != "x-queue-type")
    return e.type + (f" ; {args}" if args else "")


def _code(e):
    """Code de réponse AMQP d'un refus du broker (404 absent, 403 droits, 406 arguments différents), ou None."""
    if e.args and isinstance(e.args[0], int):
        return e.args[0]
    return getattr(e, "reply_code", None)


def _message(e):
    return str(e.args[1]) if len(e.args) > 1 else str(e)


def existe(conn, e):
    """Vérifie un exchange ou une file sans rien créer (déclaration passive) : (True, info) ou (False, raison)."""
    canal = conn.canal()
    try:
        if e.genre == "exchange":
            canal.exchange_declare(e.nom, passive=True)
            return True, None
        r = canal.queue_declare(e.nom, passive=True)
        return True, (r.method.message_count, r.method.consumer_count)
    except conn.pika.exceptions.ChannelClosedByBroker as erreur:
        conn.canal(neuf=True)
        return False, (_code(erreur), _message(erreur))


def declarer(conn, e):
    """Déclare un élément : « existant », « créé », « lié », ou ErreurAmqp (refus du broker, avec sa raison)."""
    if e.genre == "liaison":
        _appeler(conn, lambda c: c.queue_bind(e.nom, e.type, routing_key=e.cle))
        return "lié"
    present, _ = existe(conn, e)
    if e.genre == "exchange":
        _appeler(conn, lambda c: c.exchange_declare(e.nom, exchange_type=e.type, durable=True, arguments=e.arguments or None))
    else:
        _appeler(conn, lambda c: c.queue_declare(e.nom, durable=True, arguments=e.arguments or None))
    return "existant" if present else "créé"


def _appeler(conn, action):
    try:
        action(conn.canal())
    except conn.pika.exceptions.ChannelClosedByBroker as erreur:
        conn.canal(neuf=True)
        code = _code(erreur)
        if code == 406:
            raise ErreurAmqp(f"existe déjà avec d'autres réglages ({_message(erreur)}) ; à supprimer dans l'interface de gestion "
                             "s'il est vide, puis relancer setup", "amqp_conflict") from None
        if code == 403:
            raise ErreurAmqp(f"droits insuffisants ({_message(erreur)})", "amqp_access_refused") from None
        raise ErreurAmqp(_message(erreur), "amqp_refused") from None


# ---------------------------------------------------------------------------------------------- commandes `todo amqp …`
def _erreur(message, code):
    journal.echec(code, detail=message)
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} RabbitMQ : {message}", file=sys.stderr)
    return False


def _prerequis():
    """Vérifie que le connecteur est activé ; False (message affiché) sinon."""
    if actif():
        return True
    return _erreur("le connecteur est désactivé : todo config set amqp.enabled true (ou TODO_AMQP_ENABLED=1)", "amqp_disabled")


def _description_cible(c):
    return (f"{c.adresse()}, vhost « {c.vhost} »" + (" (TLS)" if c.tls else "")
            + (f", utilisateur « {c.utilisateur} »" if c.utilisateur else ""))


def commande_verifier(fmt="text"):
    """`amqp check` : connexion, version du broker, et présence de la topologie (déclarations passives, rien n'est créé)."""
    if not _prerequis():
        return False
    try:
        with connecter("check") as conn:
            elements = [e for e in topologie() if e.genre != "liaison"]
            manquants = [f"{e.genre} {e.nom}" for e in elements if not existe(conn, e)[0]]
            c, produit, version, suffisante = conn.cible, conn.produit, conn.version, conn.version_suffisante()
    except ErreurAmqp as e:
        if fmt == "json":
            print(json.dumps({"ok": False, "error": str(e), "code": e.code}, indent=2, ensure_ascii=False))
        return _erreur(str(e), e.code)
    journal.informer("amqp_check", broker=c.adresse(), vhost=c.vhost, version=version)
    if fmt == "json":
        print(json.dumps({"ok": True, "broker": c.adresse(), "vhost": c.vhost, "tls": c.tls, "username": c.utilisateur or None,
                          "server": {"product": produit, "version": version, "supported": suffisante},
                          "topology": {"declared": len(elements) - len(manquants), "total": len(elements), "missing": manquants},
                          "error": None}, indent=2, ensure_ascii=False))
        return True
    if fmt == "plain":
        imprimer_plain([["ok", c.adresse(), c.vhost, f"{produit} {version}", f"{len(elements) - len(manquants)}/{len(elements)}"]])
        return True
    print(f" ✅ Connexion acceptée par {_description_cible(c)}.")
    print(f"    Serveur : {couleurs.CLR_BOLD}{produit} {version}{couleurs.CLR_RESET}")
    if not suffisante:
        print(f"    {couleurs.CLR_DEL}⚠️  Version antérieure à 3.8 : les files quorum n'existent pas ; todo ne pourra pas déclarer "
              f"ses files d'entrée.{couleurs.CLR_RESET}")
    if manquants:
        print(f"    Topologie : {len(elements) - len(manquants)}/{len(elements)} éléments présents ; manquants : "
              f"{', '.join(manquants)}\n    {couleurs.CLR_DIM}`todo amqp setup` les déclare.{couleurs.CLR_RESET}")
    else:
        print(f"    Topologie : les {len(elements)} exchanges et files sont présents.")
    return True


def commande_installer(simulation=False, fmt="text"):
    """`amqp setup` : déclare exchanges, files et liaisons (idempotent). `--dry-run` : les montre, sans pika ni broker."""
    elements = topologie()
    if simulation:
        _afficher_installation([(e, "à déclarer", None) for e in elements], fmt, simulation=True)
        return True
    if not _prerequis():
        return False
    resultats = []
    try:
        with connecter("setup") as conn:
            if not conn.version_suffisante():
                return _erreur(f"{conn.produit} {conn.version} : les files quorum demandent RabbitMQ 3.8 ou plus récent", "amqp_version")
            for e in elements:
                try:
                    resultats.append((e, declarer(conn, e), None))
                except ErreurAmqp as erreur:
                    resultats.append((e, "refusé", str(erreur)))
    except ErreurAmqp as e:
        return _erreur(str(e), e.code)
    refus = [r for r in resultats if r[2]]
    crees = [r for r in resultats if r[1] == "créé"]
    if refus:
        journal.echec("amqp_setup", detail=f"{len(refus)} refus", elements=[e.nom for e, _, _ in refus])
    else:
        journal.informer("amqp_setup", crees=len(crees), total=len(resultats))
    _afficher_installation(resultats, fmt)
    return not refus


def _afficher_installation(resultats, fmt, simulation=False):
    if fmt == "json":
        print(json.dumps([{"kind": {"exchange": "exchange", "file": "queue", "liaison": "binding"}[e.genre], "name": e.nom,
                           "type": e.type if e.genre != "liaison" else None, "exchange": e.type if e.genre == "liaison" else None,
                           "routing_key": e.cle if e.genre == "liaison" else None, "arguments": e.arguments if e.genre != "liaison" else None,
                           "result": {"à déclarer": "planned", "créé": "created", "existant": "existing", "lié": "bound",
                                      "refusé": "refused"}[resultat], "error": erreur}
                          for e, resultat, erreur in resultats], indent=2, ensure_ascii=False))
        return
    if fmt == "plain":
        imprimer_plain([[e.genre, e.nom, e.type, e.cle, resultat] for e, resultat, _ in resultats])
        return
    print(tableau(["Élément", "Nom", "Détail", "Résultat"], [[e.genre, e.nom, _detail(e), resultat] for e, resultat, _ in resultats]))
    for e, _, erreur in resultats:
        if erreur:
            print(f"   {couleurs.CLR_DEL}•{couleurs.CLR_RESET} {e.genre} {e.nom} : {erreur}")
    if simulation:
        print(f"\n {couleurs.CLR_DIM}Simulation : rien n'a été envoyé. Sans --dry-run, `todo amqp setup` déclare ces éléments.{couleurs.CLR_RESET}")
    else:
        crees = sum(1 for _, r, _ in resultats if r == "créé")
        refus = sum(1 for _, _, erreur in resultats if erreur)
        print(f"\n {'❌' if refus else '✅'} {crees} élément(s) créé(s), {refus} refus, sur {len(resultats)}.")


def commande_etat(fmt="text"):
    """`amqp status` : pour chaque file de la topologie, messages en attente et consommateurs (ou « absente »)."""
    if not _prerequis():
        return False
    lignes = []
    try:
        with connecter("status") as conn:
            for e in topologie():
                if e.genre != "file":
                    continue
                present, info = existe(conn, e)
                lignes.append((e, info if present else None))
    except ErreurAmqp as e:
        return _erreur(str(e), e.code)
    if fmt == "json":
        print(json.dumps([{"queue": e.nom, "type": e.type, "role": e.role, "exists": info is not None,
                           "messages": info[0] if info else None, "consumers": info[1] if info else None}
                          for e, info in lignes], indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain([[e.nom, e.type, info[0] if info else "-", info[1] if info else "-"] for e, info in lignes])
    else:
        print(tableau(["File", "Type", "Messages", "Consommateurs", "Rôle"],
                      [[e.nom, e.type, str(info[0]) if info else "absente", str(info[1]) if info else "-", e.role]
                       for e, info in lignes]))
        if any(info is None for _, info in lignes):
            print(f"\n {couleurs.CLR_DIM}Files absentes : `todo amqp setup` les déclare.{couleurs.CLR_RESET}")
    return True


# ---------------------------------------------------------------------------------------------- diagnostic
def constats_diagnostic():
    """Problèmes de configuration visibles sans se connecter : [(code, message)] ; rien si le connecteur est désactivé."""
    if not actif():
        return []
    resultats = []
    try:
        pika_()
    except ErreurAmqp as e:
        resultats.append((e.code, str(e)))
    try:
        c = cible()
        if c.tls and reglages.obtenir("amqp", "ca_file").strip():
            chemin = os.path.expanduser(reglages.obtenir("amqp", "ca_file").strip())
            if not os.path.isfile(chemin):
                resultats.append(("amqp_ca_file_missing", f"[amqp] ca_file introuvable : {chemin}"))
    except ErreurAmqp as e:
        resultats.append((e.code, str(e)))
    return resultats


# ================================================================================================ entrée de tâches (4.30.0)
# `todo amqp consume` lit la file de chaque projet et crée les tâches **par la CLI**, dans un sous-processus, comme
# `todo mqtt listen` : `todo inbox add -` pour un message texte (saisie rapide, une ligne = une tâche), `todo add` pour un
# message JSON (mêmes champs que POST /api/v1/tasks). Le texte reçu n'est qu'une donnée ; l'historique note `via amqp`.
# Le message n'est acquitté qu'après la création : un consommateur arrêté avant rend le message au broker.
MAX_OCTETS = 10_000
MAX_TACHES = 20
ATTENTES = (1, 2, 5, 10, 30, 60, 120, 300)          # délais avant de se reconnecter (secondes), puis 300 s
PAUSE_ECHEC = 2                                      # secondes avant de rendre un message en échec passager (pas de boucle folle)
JSON_TYPE = "application/json"
REGISTRE = "amqp_recus.json"
MAX_REGISTRE = 10_000                                # message_id gardés au plus par projet


class Issue(NamedTuple):
    """Ce qu'est devenu un message : `cree` (tâches), `doublon` (déjà traité), `refus` (définitif) ou `passager` (à réessayer)."""
    sorte: str
    taches: list = []
    raison: str = ""


def _programme_cli():
    racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return f"import sys; sys.path.insert(0, {racine!r}); sys.argv[0] = 'todo'; from todo_cli.cli import executer; executer()"


def executer_cli(argv, entree=None, delai=60):
    """Lance `todo argv` (sortie JSON) avec TODO_VIA=amqp : (code, résultat JSON ou None, stderr) ; code None si le délai expire."""
    import subprocess
    env = {k: v for k, v in os.environ.items() if k not in ("TODO_FORMAT", "TODO_PROJECT", "TODO_IN_HOOK")}
    env.update(NO_COLOR="1", TODO_VIA="amqp")
    try:
        fin = argv.index("--") if "--" in argv else len(argv)   # les options avant `--` : après, ce sont des données
        argv = [*argv[:fin], "--format=json", "--color=never", *argv[fin:]]
        r = subprocess.run([sys.executable, "-c", _programme_cli(), *argv], input=entree or "",
                           capture_output=True, text=True, timeout=delai, env=env)
    except subprocess.TimeoutExpired:
        return None, None, f"la commande a dépassé {delai} s"
    try:
        resultat = json.loads(r.stdout)
    except ValueError:
        resultat = None
    return r.returncode, resultat if isinstance(resultat, dict) else None, r.stderr


def _derniere_ligne(texte):
    lignes = [l.strip() for l in (texte or "").strip().splitlines() if l.strip()]
    return lignes[-1].replace("❌ Erreur :", "").strip() if lignes else ""


def _issue_cli(code, resultat, erreur):
    """Issue d'un appel à la CLI : tâches créées, doublon (rien créé sans erreur), refus, ou passager (verrou, délai)."""
    if code is None:
        return Issue("passager", raison=erreur)
    if code == 0 and resultat is not None:
        taches = [{"id": t["id"], "titre": t.get("titre", "")} for t in resultat.get("tasks", [])]
        return Issue("cree", taches) if taches else Issue("doublon", raison="déjà dans la boîte (doublon ignoré)")
    raisons = (resultat or {}).get("errors") or []
    message = _derniere_ligne(erreur) or (raisons[0] if raisons else f"code {code}")
    if "db_locked" in raisons or "verrou" in (erreur or "").lower():
        return Issue("passager", raison=message)
    return Issue("refus", raison=message)


def est_json(proprietes, corps):
    """Le message est-il du JSON ? Son content_type le dit ; sans content_type, un corps qui commence par `{`."""
    type_ = (getattr(proprietes, "content_type", None) or "").split(";")[0].strip().lower()
    return type_ == JSON_TYPE or (not type_ and corps.lstrip().startswith("{"))


def creer_taches(projet, corps, json_):
    """Crée les tâches d'un message (texte déjà décodé) dans la boîte de `projet` ; retourne une Issue."""
    if not corps.strip():
        return Issue("refus", raison="message vide")
    if not json_:
        argv = ["inbox", "add", "-", f"--project={projet}", "--max", str(MAX_TACHES)]
        return _issue_cli(*executer_cli(argv, entree=corps))
    from .serveur import ErreurApi, options_ajout     # mêmes champs, mêmes contrôles que POST /api/v1/tasks
    try:
        donnees = json.loads(corps)
    except ValueError as e:
        return Issue("refus", raison=f"JSON invalide ({e})")
    if not isinstance(donnees, dict):
        return Issue("refus", raison="le JSON doit être un objet : {\"titre\": …}")
    tags = donnees.get("tags") or []
    if isinstance(tags, str):
        tags = [t for t in tags.split(",") if t.strip()]
    donnees = {**donnees, "tags": tags + ([] if "inbox" in tags else ["inbox"])} if isinstance(tags, list) else donnees
    try:
        titre, options = options_ajout(donnees)
    except ErreurApi as e:
        return Issue("refus", raison=e.message)
    return _issue_cli(*executer_cli(["add", f"--project={projet}", *options, "--", titre]))


# ---------------------------------------------------------------------------------------------- registre des messages traités
def _chemin_registre():
    return os.path.join(config.dossier(), REGISTRE)


def _lire_registre():
    try:
        with open(_chemin_registre(), encoding="utf-8") as f:
            donnees = json.load(f)
        return donnees if isinstance(donnees, dict) else {}
    except (OSError, ValueError):
        return {}


def identifiant_message(projet, proprietes, octets):
    """message_id du producteur, sinon empreinte du contenu (un renvoi du même message garde la même)."""
    import hashlib
    mid = getattr(proprietes, "message_id", None)
    if mid:
        return str(mid)[:200]
    return "sha256:" + hashlib.sha256(projet.encode() + b"\0" + octets).hexdigest()[:32]


def deja_traite(projet, mid):
    return mid in _lire_registre().get(projet, {})


def noter_traite(projet, mid):
    """Ajoute le message au registre (purgé : `[amqp] retention` jours, MAX_REGISTRE par projet). N'échoue jamais."""
    from datetime import datetime, timedelta
    try:
        registre = _lire_registre()
        maintenant = datetime.now()
        limite = (maintenant - timedelta(days=reglages.obtenir("amqp", "retention"))).isoformat(timespec="seconds")
        recus = {k: v for k, v in registre.get(projet, {}).items() if isinstance(v, str) and v >= limite}
        recus[mid] = maintenant.isoformat(timespec="seconds")
        registre[projet] = dict(sorted(recus.items(), key=lambda kv: kv[1])[-MAX_REGISTRE:])
        chemin = _chemin_registre()
        temporaire = chemin + ".tmp"
        with open(temporaire, "w", encoding="utf-8") as f:
            json.dump(registre, f, ensure_ascii=False)
        os.replace(temporaire, chemin)
    except OSError as e:
        journal.avertir("amqp_registry", detail=str(e))


# ---------------------------------------------------------------------------------------------- noms
def nom_exchange_taches():
    return f"{prefixe()}.taches"


def nom_file(projet):
    return f"{prefixe()}.taches.{projet}"


def nom_rejets():
    return f"{prefixe()}.rejets"


def nom_inconnu():
    return f"{prefixe()}.inconnu"


def _elements_projet(projet):
    return [e for e in topologie([projet]) if e.nom == nom_file(projet)]


# ---------------------------------------------------------------------------------------------- `todo amqp consume`
class _Arret(BaseException):
    """SIGTERM reçu (arrêt du service) : on sort proprement, comme avec Ctrl+C (BaseException : jamais pris pour une panne)."""


class _Journal:
    """Lignes du consommateur : texte horodaté (journalctl les garde), ou une ligne JSON par événement (`--format json`)."""

    def __init__(self, fmt):
        self.fmt = "json" if fmt == "json" else "text"

    def __call__(self, evenement, texte, **champs):
        from datetime import datetime
        if self.fmt == "json":
            ligne = json.dumps({"time": datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"), "event": evenement, **champs},
                               ensure_ascii=False)
        else:
            ligne = f"{couleurs.CLR_DIM}{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}{couleurs.CLR_RESET}  {texte}"
        sys.stdout.write(ligne + "\n")              # une seule écriture : un SIGTERM ne coupe pas une ligne en deux
        sys.stdout.flush()


def _entetes_rejet(projet, file, cle, raison):
    return {"x-todo-reason": raison[:500], "x-todo-project": projet, "x-todo-queue": file, "x-todo-routing-key": cle or projet}


def rejeter(conn, canal, methode, proprietes, octets, projet, raison):
    """Refus définitif : une copie part vers <préfixe>.rejets avec la raison (en-têtes x-todo-*), confirmée par le broker,
    puis l'original est acquitté. Sans confirmation, le message est rendu tel quel (basic_reject → dead-letter)."""
    pika = conn.pika
    entetes = dict(getattr(proprietes, "headers", None) or {})
    entetes.update(_entetes_rejet(projet, nom_file(projet), methode.routing_key, raison))
    copie = pika.BasicProperties(content_type=getattr(proprietes, "content_type", None), message_id=getattr(proprietes, "message_id", None),
                                 app_id=getattr(proprietes, "app_id", None), timestamp=getattr(proprietes, "timestamp", None),
                                 headers=entetes, delivery_mode=2)
    try:
        canal.basic_publish(nom_rejets(), methode.routing_key or projet, octets, properties=copie)
    except (pika.exceptions.NackError, pika.exceptions.UnroutableError):
        canal.basic_reject(methode.delivery_tag, requeue=False)   # copie refusée : dead-letter classique, sans la raison
        return
    canal.basic_ack(methode.delivery_tag)


def commande_consommer(nombre=None, secondes=None, fmt="text"):
    """`amqp consume` : consommateur permanent des files d'entrée (voir plus haut). Ctrl+C ou SIGTERM : arrêt propre, code 0 ;
    `--count` et `--seconds` pour un essai. Le broker injoignable n'arrête pas le consommateur : il réessaie."""
    import signal
    import time
    if not _prerequis():
        return False
    try:
        pika_()
        cible()
    except ErreurAmqp as e:
        return _erreur(str(e), e.code)
    noter = _Journal(fmt)
    stats = {"messages": 0, "taches": 0, "refus": 0, "max": nombre}

    def arreter(*_):
        raise _Arret()
    precedent = signal.signal(signal.SIGTERM, arreter)
    fin = None if secondes is None else time.monotonic() + secondes
    essai, conn = 0, None
    noter("start", f"👂 Consommation des files {nom_file('<projet>')} sur {cible().adresse()}, vhost « {cible().vhost} »",
          broker=cible().adresse(), vhost=cible().vhost)
    try:
        while (nombre is None or stats["messages"] < nombre) and (fin is None or time.monotonic() < fin):
            try:
                conn = connecter("consume")
                _boucle(conn, noter, stats, nombre, fin)
                conn.fermer()
                conn = None
                break
            except Exception as e:
                if not isinstance(e, ErreurAmqp) and not (conn is not None and isinstance(e, conn.pika.exceptions.AMQPError)):
                    raise                                   # une vraie erreur du programme : pas une panne de réseau
                if conn is not None:
                    conn.fermer()
                    conn = None
                attente = ATTENTES[min(essai, len(ATTENTES) - 1)]
                essai += 1
                raison = str(e) if isinstance(e, ErreurAmqp) else f"connexion perdue ({type(e).__name__})"
                noter("disconnected", f"❌ {raison} ; nouvelle tentative dans {attente} s", error=raison, retry_in=attente)
                journal.avertir("amqp_consume_disconnected", detail=raison)
                if fin is not None:
                    attente = min(attente, max(0, fin - time.monotonic()))
                time.sleep(attente)
    except (KeyboardInterrupt, _Arret):
        if conn is not None:
            conn.fermer()
        if fmt != "json":
            print()
    finally:
        signal.signal(signal.SIGTERM, precedent)
    noter("stop", f"👋 Arrêt : {stats['messages']} message(s) traité(s), {stats['taches']} tâche(s) créée(s), "
                  f"{stats['refus']} refus.", messages=stats["messages"], created=stats["taches"], rejected=stats["refus"])
    journal.informer("amqp_consume_stop", messages=stats["messages"], created=stats["taches"], rejected=stats["refus"])
    return True


def _boucle(conn, noter, stats, nombre, fin):
    """Une connexion : abonnements aux files des projets, puis traitement des messages jusqu'à la fin demandée."""
    import time
    canal = conn.canal()
    canal.confirm_delivery()                            # les copies vers les rejets sont confirmées par le broker
    prefetch = reglages.obtenir("amqp", "prefetch")
    if nombre is not None:
        prefetch = max(1, min(prefetch, nombre - stats["messages"]))    # --count : ne pas se faire confier plus que nécessaire
    canal.basic_qos(prefetch_count=prefetch)
    abonnes = {}                                        # projet → consumer_tag

    def traiter(ch, methode, proprietes, octets):
        projet = next((p for p, tag in abonnes.items() if tag == methode.consumer_tag), methode.routing_key)
        if nombre is not None and stats["messages"] + 1 >= nombre:
            for tag in list(abonnes.values()):          # dernier message de --count : plus aucune livraison ensuite
                ch.basic_cancel(tag)
            abonnes.clear()
        _traiter(conn, ch, methode, proprietes, octets, projet, noter, stats)

    def synchroniser():
        projets = set(config.projets())
        for projet in sorted(projets - set(abonnes)):
            for e in _elements_projet(projet):
                declarer(conn, e)
            abonnes[projet] = canal.basic_consume(nom_file(projet), traiter, consumer_tag=f"todo-{projet}")
        for projet in sorted(set(abonnes) - projets):
            canal.basic_cancel(abonnes.pop(projet))
            noter("unsubscribed", f"·  projet {projet} supprimé : file {nom_file(projet)} abandonnée", project=projet)
        return projets

    present, _ = existe(conn, Element("exchange", nom_exchange_taches(), "topic"))
    if not present:
        raise ErreurAmqp(f"exchange {nom_exchange_taches()} absent : lancez `todo amqp setup`", "amqp_not_setup")
    projets = synchroniser()
    noter("connected", f"✅ Connecté à {conn.cible.adresse()} ({conn.produit} {conn.version}) ; {len(projets)} file(s) : "
                       + ", ".join(nom_file(p) for p in sorted(projets)), broker=conn.cible.adresse(), queues=[nom_file(p) for p in sorted(projets)])
    journal.informer("amqp_consume_connected", broker=conn.cible.adresse(), queues=len(projets))
    prochaine = time.monotonic() + reglages.obtenir("amqp", "refresh")
    while nombre is None or stats["messages"] < nombre:
        if fin is not None and time.monotonic() >= fin:
            break
        attente = 1.0 if fin is None else max(0.0, min(1.0, fin - time.monotonic()))
        conn.brute.process_data_events(time_limit=attente)
        if time.monotonic() >= prochaine:
            synchroniser()
            prochaine = time.monotonic() + reglages.obtenir("amqp", "refresh")


def _traiter(conn, canal, methode, proprietes, octets, projet, noter, stats):
    """Un message reçu → tâches créées, doublon, refus (vers les rejets avec la raison) ou échec passager (rendu au broker)."""
    import time
    if stats["max"] is not None and stats["messages"] >= stats["max"]:
        canal.basic_nack(methode.delivery_tag, requeue=True)    # déjà livré mais au-delà de --count : rendu tel quel
        return
    stats["messages"] += 1
    mid = identifiant_message(projet, proprietes, octets)
    livraison = " — nouvelle livraison" if getattr(methode, "redelivered", False) else ""
    if deja_traite(projet, mid):
        canal.basic_ack(methode.delivery_tag)
        noter("duplicate", f"·  {projet} : message {mid[:20]} déjà traité (ignoré){livraison}", project=projet, message_id=mid)
        return
    issue = None
    if len(octets) > MAX_OCTETS:
        issue = Issue("refus", raison=f"message trop long ({len(octets)} octets ; {MAX_OCTETS} au plus)")
    else:
        try:
            texte = octets.decode("utf-8")
        except UnicodeDecodeError:
            issue = Issue("refus", raison="message illisible (UTF-8 attendu)")
        else:
            if not config.existe(projet):
                issue = Issue("refus", raison=f"projet inconnu : « {projet} »")
            else:
                issue = creer_taches(projet, texte, est_json(proprietes, texte))
    if issue.sorte in ("cree", "doublon"):
        canal.basic_ack(methode.delivery_tag)
        noter_traite(projet, mid)
        if issue.sorte == "cree":
            stats["taches"] += len(issue.taches)
            noms = ", ".join(f"« {t['titre']} » ({t['id'][:8]})" for t in issue.taches)
            noter("created", f"📥 {projet} : {noms}{livraison}", project=projet, message_id=mid, tasks=issue.taches)
            journal.informer("amqp_task_created", project=projet, count=len(issue.taches))
        else:
            noter("duplicate", f"·  {projet} : {issue.raison}", project=projet, message_id=mid)
    elif issue.sorte == "refus":
        stats["refus"] += 1
        rejeter(conn, canal, methode, proprietes, octets, projet, issue.raison)
        noter("rejected", f"⚠️  {projet} : {issue.raison} → {nom_rejets()}", project=projet, message_id=mid, error=issue.raison)
        journal.avertir("amqp_message_rejected", project=projet, detail=issue.raison)
    else:
        time.sleep(PAUSE_ECHEC)
        canal.basic_nack(methode.delivery_tag, requeue=True)    # la file quorum compte : au-delà de x-delivery-limit, rejets
        noter("retry", f"↻  {projet} : {issue.raison} ; message rendu au broker", project=projet, message_id=mid, error=issue.raison)
        journal.avertir("amqp_message_retry", project=projet, detail=issue.raison)


# ---------------------------------------------------------------------------------------------- `todo amqp send`
def commande_envoyer(projet, textes, json_=False, fmt="text"):
    """`amqp send` : publie un message sur <préfixe>.taches avec la clé <projet> (texte en saisie rapide, ou JSON avec --json),
    persistant, avec un message_id, et attend la confirmation du broker (publisher confirms)."""
    import time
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
    mid = str(uuid.uuid4())
    try:
        with connecter("send") as conn:
            canal = conn.canal()
            canal.confirm_delivery()
            proprietes = conn.pika.BasicProperties(content_type=JSON_TYPE if json_ else "text/plain; charset=utf-8",
                                                   message_id=mid, app_id="todo-cli", timestamp=int(time.time()), delivery_mode=2,
                                                   user_id=conn.cible.utilisateur or None)
            try:
                canal.basic_publish(nom_exchange_taches(), projet, texte.encode(), properties=proprietes)
            except conn.pika.exceptions.ChannelClosedByBroker as e:
                raise ErreurAmqp(f"publication refusée : {_message(e)}", "amqp_refused") from None
            except conn.pika.exceptions.AMQPChannelError as e:
                raise ErreurAmqp(f"publication non confirmée par le broker ({type(e).__name__})", "amqp_nack") from None
    except ErreurAmqp as e:
        return _erreur(str(e), e.code)
    journal.informer("amqp_send", project=projet, message_id=mid)
    if fmt == "json":
        print(json.dumps({"ok": True, "exchange": nom_exchange_taches(), "routing_key": projet, "message_id": mid,
                          "content_type": JSON_TYPE if json_ else "text/plain"}, indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain([[nom_exchange_taches(), projet, mid]])
    else:
        print(f" 📤 Envoyé sur {nom_exchange_taches()} (clé « {projet} »), confirmé par le broker. message_id {mid}")
    return True


# ---------------------------------------------------------------------------------------------- `todo amqp rejects`
def _raison_rejet(proprietes, file):
    entetes = getattr(proprietes, "headers", None) or {}
    if entetes.get("x-todo-reason"):
        return _texte(entetes["x-todo-reason"])
    morts = entetes.get("x-death") or []
    if morts:
        m = morts[0]
        raison = _texte(m.get("reason"))
        return {"delivery_limit": "échecs répétés (x-delivery-limit atteint)", "rejected": "refusé par le consommateur",
                "expired": "expiré (TTL)", "maxlen": "file pleine"}.get(raison, raison) + f" ({_texte(m.get('queue'))})"
    if file == nom_inconnu():
        return "aucune file pour cette clé : projet inconnu du broker"
    return ""


def _projet_rejet(proprietes, methode):
    entetes = getattr(proprietes, "headers", None) or {}
    if entetes.get("x-todo-project"):
        return _texte(entetes["x-todo-project"])
    morts = entetes.get("x-death") or []
    if morts and morts[0].get("routing-keys"):
        return _texte(morts[0]["routing-keys"][0])
    return methode.routing_key


def commande_rejets(remettre=False, supprimer=False, fmt="text"):
    """`amqp rejects` : liste les messages de <préfixe>.rejets et <préfixe>.inconnu (sans les retirer) ; `--requeue` les republie
    sur <préfixe>.taches avec leur clé d'origine ; `--drop` les supprime."""
    if not _prerequis():
        return False
    lignes, actions = [], {"remis": 0, "supprimes": 0}
    try:
        with connecter("rejects") as conn:
            for file in (nom_rejets(), nom_inconnu()):
                if not existe(conn, Element("file", file, "classic"))[0]:
                    continue
                canal = conn.canal(neuf=True)
                if remettre:
                    canal.confirm_delivery()
                recus = []
                while True:
                    methode, proprietes, octets = canal.basic_get(file, auto_ack=False)
                    if methode is None:
                        break
                    recus.append((methode, proprietes, octets))
                for methode, proprietes, octets in recus:
                    projet = _projet_rejet(proprietes, methode)
                    lignes.append({"queue": file, "project": projet, "reason": _raison_rejet(proprietes, file),
                                   "message_id": _texte(getattr(proprietes, "message_id", None)) or None,
                                   "content_type": _texte(getattr(proprietes, "content_type", None)) or None,
                                   "body": octets.decode("utf-8", "replace")})
                    if remettre:
                        entetes = {k: v for k, v in (getattr(proprietes, "headers", None) or {}).items()
                                   if not str(k).startswith(("x-death", "x-todo-", "x-first-death", "x-last-death"))}
                        copie = conn.pika.BasicProperties(content_type=getattr(proprietes, "content_type", None),
                                                          message_id=getattr(proprietes, "message_id", None),
                                                          app_id=getattr(proprietes, "app_id", None), headers=entetes or None,
                                                          delivery_mode=2)
                        canal.basic_publish(nom_exchange_taches(), projet, octets, properties=copie)
                        canal.basic_ack(methode.delivery_tag)
                        actions["remis"] += 1
                    elif supprimer:
                        canal.basic_ack(methode.delivery_tag)
                        actions["supprimes"] += 1
                    else:
                        canal.basic_nack(methode.delivery_tag, requeue=True)
    except ErreurAmqp as e:
        return _erreur(str(e), e.code)
    journal.informer("amqp_rejects", count=len(lignes), requeued=actions["remis"], dropped=actions["supprimes"])
    if fmt == "json":
        print(json.dumps({"messages": lignes, "requeued": actions["remis"], "dropped": actions["supprimes"]}, indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain([[l["queue"], l["project"], l["reason"], l["body"].splitlines()[0][:80] if l["body"] else ""] for l in lignes])
    elif not lignes:
        print(f" ✅ Aucun message dans {nom_rejets()} ni dans {nom_inconnu()}.")
    else:
        print(tableau(["File", "Projet", "Raison", "Message"],
                      [[l["queue"], l["project"], l["reason"], (l["body"].splitlines() or [""])[0][:60]] for l in lignes]))
        if remettre:
            print(f"\n ↻ {actions['remis']} message(s) republié(s) sur {nom_exchange_taches()}.")
        elif supprimer:
            print(f"\n 🗑️  {actions['supprimes']} message(s) supprimé(s).")
        else:
            print(f"\n {couleurs.CLR_DIM}--requeue : les republier (après correction) ; --drop : les supprimer.{couleurs.CLR_RESET}")
    return True


# ---------------------------------------------------------------------------------------------- projets créés, renommés, supprimés
def apres_projet(ancien=None, nouveau=None):
    """`project create`, `rename`, `delete` : déclare la file du nouveau projet ; supprime celle de l'ancien si elle est vide
    (sinon : avertissement, ses messages restent). Rien si le connecteur est désactivé ; jamais d'échec de la commande."""
    if not actif():
        return
    try:
        with connecter("project") as conn:
            if nouveau:
                if existe(conn, Element("exchange", nom_exchange_taches(), "topic"))[0]:
                    for e in _elements_projet(nouveau):
                        declarer(conn, e)
            if ancien:
                file = Element("file", nom_file(ancien), "quorum")
                present, info = existe(conn, file)
                if present and info[0]:
                    avertir(f"la file {file.nom} contient encore {info[0]} message(s) : elle est gardée (à vider ou supprimer "
                            "depuis l'interface de gestion)")
                elif present:
                    conn.canal().queue_delete(file.nom, if_empty=True)
    except ErreurAmqp as e:
        avertir(f"{e} ; `todo amqp setup` mettra les files à jour")
    except Exception as e:                              # jamais d'échec de la commande de projet
        avertir(f"erreur pendant la mise à jour des files ({type(e).__name__} : {e})")
