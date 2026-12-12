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
