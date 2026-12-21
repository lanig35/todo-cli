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

from . import __version__, compteurs, config, couleurs, journal, reglages, revision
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
    if reglages.obtenir("ai", "via") == "amqp":
        elements += [
            Element("exchange", f"{p}.ia", "fanout", {}, role="demandes d'enrichissement IA, pour les workers"),
            Element("file", f"{p}.ia", "quorum", _ARGS_QUORUM(rejets), role="demandes IA, partagées par les workers"),
            Element("liaison", f"{p}.ia", f"{p}.ia"),
            Element("exchange", f"{p}.ia.resultats", "fanout", {}, role="propositions des workers IA"),
            Element("file", f"{p}.ia.resultats", "quorum", _ARGS_QUORUM(rejets), role="propositions IA, lues par consume"),
            Element("liaison", f"{p}.ia.resultats", f"{p}.ia.resultats"),
        ]
    if reglages.obtenir("amqp", "events"):
        elements.append(Element("exchange", f"{p}.events", "topic", {},
                                role="événements : chaque modification (clé = <projet>.<commande>)"))
    etapes = reglages.obtenir("amqp", "steps")
    if etapes:
        elements += [
            Element("exchange", f"{p}.etapes", "topic", {"alternate-exchange": inconnu},
                    role="étapes confiées aux workers (clé = <projet>.<catégorie>)"),
            Element("exchange", f"{p}.resultats", "fanout", {}, role="résultats des workers"),
            Element("file", f"{p}.resultats", "quorum", _ARGS_QUORUM(rejets), role="résultats des workers, lus par consume"),
            Element("liaison", f"{p}.resultats", f"{p}.resultats"),
        ]
    for projet in (config.projets() if projets is None else projets):
        file = f"{taches}.{projet}"
        elements.append(Element("file", file, "quorum", _ARGS_QUORUM(rejets), role=f"tâches du projet {projet}"))
        elements.append(Element("liaison", file, taches, cle=projet))
        if etapes:
            elements.append(Element("file", f"{p}.etapes.{projet}", "quorum", _ARGS_QUORUM(rejets),
                                    role=f"étapes du projet {projet}, pour les workers"))
            elements.append(Element("liaison", f"{p}.etapes.{projet}", f"{p}.etapes", cle=f"{projet}.#"))
    return elements


def _ARGS_QUORUM(rejets):
    return {"x-queue-type": "quorum", "x-dead-letter-exchange": rejets, "x-delivery-limit": LIMITE_LIVRAISONS}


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


def executer_cli(argv, entree=None, delai=60, via="amqp"):
    """Lance `todo argv` (sortie JSON) avec TODO_VIA=<via> : (code, résultat JSON ou None, stderr) ; code None si le délai expire.
    Sert aussi à `todo redis listen` (via = redis)."""
    import subprocess
    env = {k: v for k, v in os.environ.items() if k not in ("TODO_FORMAT", "TODO_PROJECT", "TODO_IN_HOOK")}
    env.update(NO_COLOR="1", TODO_VIA=via)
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


def creer_taches(projet, corps, json_, via="amqp"):
    """Crée les tâches d'un message (texte déjà décodé) dans la boîte de `projet` ; retourne une Issue. `via` : ce que note
    l'historique (amqp, redis)."""
    if not corps.strip():
        return Issue("refus", raison="message vide")
    if not json_:
        argv = ["inbox", "add", "-", f"--project={projet}", "--max", str(MAX_TACHES)]
        return _issue_cli(*executer_cli(argv, entree=corps, via=via))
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
    return _issue_cli(*executer_cli(["add", f"--project={projet}", *options, "--", titre], via=via))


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


def nom_exchange_etapes():
    return f"{prefixe()}.etapes"


def nom_file_etapes(projet):
    return f"{prefixe()}.etapes.{projet}"


def nom_resultats():
    return f"{prefixe()}.resultats"


def _elements_projet(projet):
    """La file d'entrée du projet (et sa file d'étapes si elles sont activées), avec leurs liaisons."""
    return [e for e in topologie([projet]) if e.nom in (nom_file(projet), nom_file_etapes(projet))]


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


def rejeter(conn, canal, methode, proprietes, octets, projet, raison, file=None):
    """Refus définitif : une copie part vers <préfixe>.rejets avec la raison (en-têtes x-todo-*), confirmée par le broker,
    puis l'original est acquitté. Sans confirmation, le message est rendu tel quel (basic_reject → dead-letter)."""
    pika = conn.pika
    entetes = dict(getattr(proprietes, "headers", None) or {})
    entetes.update(_entetes_rejet(projet, file or nom_file(projet), methode.routing_key, raison))
    copie = pika.BasicProperties(**{c: getattr(proprietes, c, None) for c in ("content_type", "message_id", "app_id", "timestamp",
                                                                              "correlation_id", "reply_to")},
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
    noter = compteurs.Suivi("amqp_consume", _Journal(fmt))
    stats = {"messages": 0, "taches": 0, "refus": 0, "etapes": 0, "ia": 0, "max": nombre}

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
                compteurs.dormir(noter, attente)
    except (KeyboardInterrupt, _Arret):
        if conn is not None:
            conn.fermer()
        if fmt != "json":
            print()
    finally:
        signal.signal(signal.SIGTERM, precedent)
    etapes = (f", {stats['etapes']} étape(s) cochée(s)" if stats["etapes"] else "") + \
        (f", {stats['ia']} tâche(s) enrichie(s)" if stats["ia"] else "")
    noter("stop", f"👋 Arrêt : {stats['messages']} message(s) traité(s), {stats['taches']} tâche(s) créée(s){etapes}, "
                  f"{stats['refus']} refus.", messages=stats["messages"], created=stats["taches"], rejected=stats["refus"],
          steps_done=stats["etapes"])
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
    ch_resultats = {}

    def traiter(ch, methode, proprietes, octets):
        projet = next((p for p, tag in abonnes.items() if tag == methode.consumer_tag), methode.routing_key)
        if nombre is not None and stats["messages"] + 1 >= nombre:
            for tag in list(abonnes.values()) + [t for t in (ch_resultats.get("tag"), ch_resultats.get("ia")) if t]:
                ch.basic_cancel(tag)                    # dernier message de --count : plus aucune livraison ensuite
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

    etapes = reglages.obtenir("amqp", "steps")
    ia_ = reglages.obtenir("ai", "via") == "amqp"
    for nom in ([nom_exchange_taches()] + ([nom_exchange_etapes(), nom_resultats()] if etapes else [])
                + ([nom_ia(), nom_ia_resultats()] if ia_ else [])):
        if not existe(conn, Element("exchange", nom, "topic"))[0]:
            raise ErreurAmqp(f"exchange {nom} absent : lancez `todo amqp setup`", "amqp_not_setup")
    projets = synchroniser()
    files = [nom_file(p) for p in sorted(projets)]
    if etapes:
        if not existe(conn, Element("file", nom_resultats(), "quorum"))[0]:
            raise ErreurAmqp(f"file {nom_resultats()} absente : lancez `todo amqp setup`", "amqp_not_setup")

        def resultat(ch, methode, proprietes, octets):
            if nombre is not None and stats["messages"] + 1 >= nombre:
                for tag in list(abonnes.values()) + [t for t in (ch_resultats.get("tag"), ch_resultats.get("ia")) if t]:
                    ch.basic_cancel(tag)
                abonnes.clear()
            _traiter_resultat(conn, ch, methode, proprietes, octets, noter, stats)
        ch_resultats["tag"] = canal.basic_consume(nom_resultats(), resultat, consumer_tag="todo-resultats")
        files.append(nom_resultats())
    if reglages.obtenir("ai", "via") == "amqp":
        if not existe(conn, Element("file", nom_ia_resultats(), "quorum"))[0]:
            raise ErreurAmqp(f"file {nom_ia_resultats()} absente : lancez `todo amqp setup`", "amqp_not_setup")

        def resultat_ia(ch, methode, proprietes, octets):
            if nombre is not None and stats["messages"] + 1 >= nombre:
                for tag in list(abonnes.values()) + [t for t in (ch_resultats.get("tag"), ch_resultats.get("ia")) if t]:
                    ch.basic_cancel(tag)
                abonnes.clear()
            _traiter_resultat_ia(conn, ch, methode, proprietes, octets, noter, stats)
        ch_resultats["ia"] = canal.basic_consume(nom_ia_resultats(), resultat_ia, consumer_tag="todo-ia-resultats")
        files.append(nom_ia_resultats())
    noter("connected", f"✅ Connecté à {conn.cible.adresse()} ({conn.produit} {conn.version}) ; {len(files)} file(s) : "
                       + ", ".join(files), broker=conn.cible.adresse(), queues=files)
    journal.informer("amqp_consume_connected", broker=conn.cible.adresse(), queues=len(projets))
    prochaine = time.monotonic() + reglages.obtenir("amqp", "refresh")
    while nombre is None or stats["messages"] < nombre:
        if fin is not None and time.monotonic() >= fin:
            break
        attente = 1.0 if fin is None else max(0.0, min(1.0, fin - time.monotonic()))
        conn.brute.process_data_events(time_limit=attente)
        compteurs.battre(noter)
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


def _origine(proprietes, methode, file):
    """(exchange, clé) où republier un message mis de côté : celui de sa file d'origine (tâches, étapes ou résultats)."""
    entetes = getattr(proprietes, "headers", None) or {}
    morts = entetes.get("x-death") or []
    origine = _texte(entetes.get("x-todo-queue")) or (_texte(morts[0].get("queue")) if morts else "")
    cle = _texte(entetes.get("x-todo-routing-key")) or (_texte(morts[0]["routing-keys"][0]) if morts and morts[0].get("routing-keys")
                                                         else methode.routing_key)
    if origine == nom_resultats():
        return nom_resultats(), ""
    if origine.startswith(nom_exchange_etapes() + "."):
        return nom_exchange_etapes(), cle
    return nom_exchange_taches(), _projet_rejet(proprietes, methode) if file != nom_inconnu() else methode.routing_key


def _court(texte, n):
    return texte if len(texte) <= n else texte[:n - 1] + "…"


def _editer(octets, json_):
    """Ouvre le message dans l'éditeur ($VISUAL, $EDITOR, sinon vi) ; retourne le texte modifié, ou None s'il est inchangé."""
    import shlex
    import subprocess
    import tempfile
    editeur = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    with tempfile.NamedTemporaryFile("w", suffix=".json" if json_ else ".txt", delete=False, encoding="utf-8") as f:
        f.write(octets.decode("utf-8", "replace"))
        chemin = f.name
    try:
        subprocess.run([*shlex.split(editeur), chemin], check=True)
        with open(chemin, encoding="utf-8") as f:
            texte = f.read()
    except (OSError, subprocess.CalledProcessError, ValueError) as e:
        raise ErreurAmqp(f"éditeur « {editeur} » : {e}", "editor_failed") from None
    finally:
        os.remove(chemin)
    if texte.strip() == octets.decode("utf-8", "replace").strip() or not texte.strip():
        return None
    if json_:
        try:
            if not isinstance(json.loads(texte), dict):
                raise ValueError("un objet est attendu")
        except ValueError as e:
            raise ErreurAmqp(f"JSON invalide après modification ({e}) : message laissé tel quel", "invalid_json") from None
    return texte


def commande_rejets(remettre=False, supprimer=False, fmt="text", ident=None, editer=False):
    """`amqp rejects` : liste les messages de <préfixe>.rejets et <préfixe>.inconnu (sans les retirer).

    `--requeue` les republie dans leur file d'origine (tâches, étapes ou résultats), `--drop` les supprime ; `--id` ne vise que
    les messages dont le message_id commence ainsi ; `--edit` (avec `--id`, un seul message) l'ouvre dans l'éditeur, republie la
    version corrigée et retire l'original.
    """
    if not _prerequis():
        return False
    if editer and not ident:
        return _erreur("--edit vise un seul message : précisez --id MESSAGE_ID (voir `todo amqp rejects`)", "missing_id")
    lignes, actions = [], {"remis": 0, "supprimes": 0, "modifies": 0}
    try:
        with connecter("rejects") as conn:
            lus = []                                     # (canal, file, méthode, propriétés, octets)
            for file in (nom_rejets(), nom_inconnu()):
                if not existe(conn, Element("file", file, "classic"))[0]:
                    continue
                canal = conn.canal(neuf=True)
                canal.confirm_delivery()
                while True:
                    methode, proprietes, octets = canal.basic_get(file, auto_ack=False)
                    if methode is None:
                        break
                    lus.append((canal, file, methode, proprietes, octets))
            vises = [m for m in lus if not ident or _texte(getattr(m[3], "message_id", None)).startswith(ident)]
            if editer and len(vises) != 1:
                for canal, _, methode, _, _ in lus:
                    canal.basic_nack(methode.delivery_tag, requeue=True)
                raise ErreurAmqp(f"--id « {ident} » désigne {len(vises)} message(s) ; --edit en veut exactement un", "ambiguous_id")
            for canal, file, methode, proprietes, octets in lus:
                if (canal, file, methode, proprietes, octets) not in vises:
                    canal.basic_nack(methode.delivery_tag, requeue=True)
                    continue
                exchange, cle = _origine(proprietes, methode, file)
                ligne = {"queue": file, "project": _projet_rejet(proprietes, methode), "reason": _raison_rejet(proprietes, file),
                         "message_id": _texte(getattr(proprietes, "message_id", None)) or None,
                         "content_type": _texte(getattr(proprietes, "content_type", None)) or None,
                         "body": octets.decode("utf-8", "replace"), "requeue_to": {"exchange": exchange, "routing_key": cle}}
                lignes.append(ligne)
                corps = octets
                if editer:
                    try:
                        texte = _editer(octets, est_json(proprietes, octets.decode("utf-8", "replace")))
                    except ErreurAmqp:
                        canal.basic_nack(methode.delivery_tag, requeue=True)
                        raise
                    if texte is None:
                        canal.basic_nack(methode.delivery_tag, requeue=True)
                        ligne["edited"] = False
                        continue
                    corps, ligne["body"], ligne["edited"] = texte.encode("utf-8"), texte, True
                if remettre or editer:
                    entetes = {k: v for k, v in (getattr(proprietes, "headers", None) or {}).items()
                               if not str(k).startswith(("x-death", "x-todo-", "x-first-death", "x-last-death"))}
                    copie = conn.pika.BasicProperties(**{c: getattr(proprietes, c, None) for c in
                                                         ("content_type", "message_id", "correlation_id", "reply_to", "app_id")},
                                                      headers=entetes or None, delivery_mode=2)
                    canal.basic_publish(exchange, cle, corps, properties=copie)
                    canal.basic_ack(methode.delivery_tag)
                    actions["modifies" if editer else "remis"] += 1
                elif supprimer:
                    canal.basic_ack(methode.delivery_tag)
                    actions["supprimes"] += 1
                else:
                    canal.basic_nack(methode.delivery_tag, requeue=True)
    except ErreurAmqp as e:
        return _erreur(str(e), e.code)
    journal.informer("amqp_rejects", count=len(lignes), requeued=actions["remis"], dropped=actions["supprimes"],
                     edited=actions["modifies"])
    if fmt == "json":
        print(json.dumps({"messages": lignes, "requeued": actions["remis"], "dropped": actions["supprimes"],
                          "edited": actions["modifies"]}, indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain([[l["queue"], l["project"], l["message_id"] or "-", l["reason"],
                         l["body"].splitlines()[0][:80] if l["body"] else ""] for l in lignes])
    elif not lignes:
        print(f" ✅ Aucun message dans {nom_rejets()} ni dans {nom_inconnu()}" + (f" pour --id {ident}." if ident else "."))
    elif editer:
        l = lignes[0]
        if l.get("edited"):
            print(f" ✏️  Message {l['message_id']} corrigé et republié sur {l['requeue_to']['exchange']} "
                  f"(clé « {l['requeue_to']['routing_key']} ») ; l'original est retiré.")
        else:
            print(" Message inchangé : rien n'a été republié.")
    else:
        print(tableau(["File", "Projet", "message_id", "Raison", "Message"],
                      [[l["queue"], l["project"], (l["message_id"] or "-")[:13], _court(l["reason"], 60),
                        _court((l["body"].splitlines() or [""])[0], 50)]
                       for l in lignes]))
        if remettre:
            print(f"\n ↻ {actions['remis']} message(s) republié(s) dans leur file d'origine.")
        elif supprimer:
            print(f"\n 🗑️  {actions['supprimes']} message(s) supprimé(s).")
        else:
            print(f"\n {couleurs.CLR_DIM}--requeue : les republier ; --drop : les supprimer ; --id MESSAGE_ID : un seul ; "
                  f"--id … --edit : le corriger dans l'éditeur.{couleurs.CLR_RESET}")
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
                        try:
                            declarer(conn, e)
                        except ErreurAmqp as erreur:
                            avertir(f"{e.genre} {e.nom} : {erreur} ; `todo amqp setup` la déclarera")
            if ancien:
                for nom in (nom_file(ancien), nom_file_etapes(ancien)):
                    file = Element("file", nom, "quorum")
                    present, info = existe(conn, file)
                    if present and info[0]:
                        avertir(f"la file {file.nom} contient encore {info[0]} message(s) : elle est gardée (à vider ou "
                                "supprimer depuis l'interface de gestion)")
                    elif present:
                        conn.canal().queue_delete(file.nom, if_empty=True)
    except ErreurAmqp as e:
        avertir(f"{e} ; `todo amqp setup` mettra les files à jour")
    except Exception as e:                              # jamais d'échec de la commande de projet
        avertir(f"erreur pendant la mise à jour des files ({type(e).__name__} : {e})")


# ================================================================================================ étapes confiées à des workers (4.31.0)
# Une tâche qui porte le tag `[amqp] steps_tag` (« worker ») envoie ses étapes ouvertes dans la file de travail
# <préfixe>.etapes.<projet> (exchange topic <préfixe>.etapes, clé <projet>.<catégorie>) : en mode `sequential`, une seule à la
# fois (la suivante part quand la précédente est cochée, par un worker ou à la main) ; en mode `parallel`, toutes d'un coup.
# Le worker répond sur l'exchange <préfixe>.resultats avec le même correlation_id (<projet>/<tâche>/<étape>) ; `todo amqp
# consume` lit la file <préfixe>.resultats et coche l'étape (`todo step done`) ou note l'échec (`todo note add`).
# Les étapes envoyées et pas encore cochées sont notées dans `amqp_etapes.json` : rien n'est envoyé deux fois sans raison.
REGISTRE_ETAPES = "amqp_etapes.json"
SORTIE = "amqp_outbox.json"
MAX_SORTIE = 1000
STATUTS = ("fait", "echec")


def _lire_json(nom, defaut):
    try:
        with open(os.path.join(config.dossier(), nom), encoding="utf-8") as f:
            donnees = json.load(f)
        return donnees if isinstance(donnees, type(defaut)) else defaut
    except (OSError, ValueError):
        return defaut


def _ecrire_json(nom, donnees):
    chemin = os.path.join(config.dossier(), nom)
    try:
        if not donnees:
            if os.path.exists(chemin):
                os.remove(chemin)
            return
        temporaire = chemin + ".tmp"
        with open(temporaire, "w", encoding="utf-8") as f:
            json.dump(donnees, f, ensure_ascii=False, indent=1)
        os.replace(temporaire, chemin)
    except OSError as e:
        journal.avertir("amqp_state", detail=f"{nom} : {e}")


def etapes_actives():
    return actif() and bool(reglages.obtenir("amqp", "steps"))


def _tag_worker():
    return reglages.obtenir("amqp", "steps_tag").strip().lstrip("#").lower() or "worker"


def _categorie(tache):
    """Deuxième mot de la clé de routage : le premier tag autre que celui des workers et `inbox`, sinon `general`."""
    for tag in tache.get("tags") or []:
        tag = str(tag).lower()
        if tag not in (_tag_worker(), "inbox") and tag.replace("-", "").replace("_", "").isalnum():
            return tag
    return "general"


def message_etape(projet, tache, etape, rang, total, envoi):
    """(clé de routage, corps JSON, propriétés) du message d'une étape."""
    import time
    correlation = f"{projet}/{tache['id']}/{etape['id']}"
    corps = {"projet": projet, "tache": {"id": tache["id"], "titre": tache.get("titre", ""), "tags": tache.get("tags") or []},
             "etape": {"id": etape["id"], "texte": etape["texte"], "rang": rang, "total": total},
             "mode": reglages.obtenir("amqp", "steps_mode")}
    proprietes = {"content_type": JSON_TYPE, "message_id": f"{correlation}/{envoi}", "correlation_id": correlation,
                  "reply_to": nom_resultats(), "delivery_mode": 2, "app_id": "todo-cli", "timestamp": int(time.time())}
    return f"{projet}.{_categorie(tache)}", json.dumps(corps, ensure_ascii=False), proprietes


def etapes_a_envoyer(tache, en_cours, mode, echecs=()):
    """Étapes à envoyer maintenant : [(étape, rang)] parmi les étapes ouvertes qui ne sont ni parties ni en échec.

    Une étape en échec n'est jamais renvoyée d'elle-même (sinon un worker qui échoue toujours tournerait en boucle) : en mode
    séquentiel elle bloque la suite ; `push-steps` ou une étape cochée à la main débloque.
    """
    etapes = tache.get("etapes") or []
    ouvertes = [(e, rang) for rang, e in enumerate(etapes, 1) if not e.get("fait")]
    if mode == "parallel":
        return [(e, rang) for e, rang in ouvertes if e["id"] not in en_cours and e["id"] not in echecs]
    if any(e["id"] in en_cours or e["id"] in echecs for e, _ in ouvertes[:1]) or any(e["id"] in en_cours for e, _ in ouvertes):
        return []                                       # une étape est chez un worker, ou la première ouverte a échoué
    return ouvertes[:1]


def planifier(projet, taches, forcer=()):
    """Met à jour le registre pour ces tâches et retourne les messages à publier : [(clé, corps, propriétés)].

    `taches` : {id complet: tâche ou None (supprimée, déplacée)}. `forcer` : ids dont on oublie les envois en cours (push-steps).
    """
    registre = _lire_json(REGISTRE_ETAPES, {})
    mode = reglages.obtenir("amqp", "steps_mode")
    messages = []
    for tid, tache in taches.items():
        entree = registre.get(tid, {"projet": projet, "en_cours": {}})
        if tid in forcer:
            entree["en_cours"], entree["echecs"] = {}, []
        actives = (tache is not None and tache.get("statut") != config.STATUT_TERMINE
                   and _tag_worker() in [str(t).lower() for t in tache.get("tags") or []])
        if not actives:
            registre.pop(tid, None)
            continue
        ouvertes = {e["id"] for e in tache.get("etapes") or [] if not e.get("fait")}
        entree["en_cours"] = {sid: n for sid, n in entree["en_cours"].items() if sid in ouvertes}   # cochées ou retirées
        entree["echecs"] = [sid for sid in entree.get("echecs", []) if sid in ouvertes]
        envois = entree.setdefault("envois", {})
        total = len(tache.get("etapes") or [])
        for etape, rang in etapes_a_envoyer(tache, entree["en_cours"], mode, entree["echecs"]):
            envois[etape["id"]] = envois.get(etape["id"], 0) + 1
            entree["en_cours"][etape["id"]] = envois[etape["id"]]
            messages.append(message_etape(projet, {**tache, "id": tid}, etape, rang, total, envois[etape["id"]]))
        entree["projet"] = projet
        if entree["en_cours"] or envois:
            registre[tid] = entree
        else:
            registre.pop(tid, None)
    _ecrire_json(REGISTRE_ETAPES, registre)
    return messages


def marquer_echec(tid, sid):
    """Un worker a échoué : l'étape n'est plus « en cours » mais « en échec » ; seul `push-steps` la renverra."""
    registre = _lire_json(REGISTRE_ETAPES, {})
    if tid in registre:
        registre[tid].get("en_cours", {}).pop(sid, None)
        if sid not in registre[tid].setdefault("echecs", []):
            registre[tid]["echecs"].append(sid)
        _ecrire_json(REGISTRE_ETAPES, registre)


def _taches_par_id(projet, ids):
    """{id complet: tâche ou None} pour ces identifiants (complets ou préfixes), lus sans verrou dans la liste du projet."""
    from .mqtt_etat import _taches
    try:
        toutes = {t["id"]: t for t in _taches(projet)} if config.existe(projet) else {}
    except Exception:
        toutes = {}
    resultat = {}
    for i in ids:
        trouves = [k for k in toutes if k.startswith(i)]
        resultat[trouves[0] if len(trouves) == 1 else i] = toutes.get(trouves[0]) if len(trouves) == 1 else None
    return resultat


def publier(messages, exchange=None, nom="steps"):
    """Publie des messages (clé, corps, propriétés) avec confirmation ; ce qui ne part pas va dans la file de sortie locale.

    Commence par renvoyer la file de sortie. Retourne (envoyés, en file, erreur ou None). Ne lève jamais.
    """
    exchange = exchange or nom_exchange_etapes()
    sortie = _lire_json(SORTIE, [])
    a_faire = sortie + [{"exchange": m[0], "cle": m[1], "corps": m[2], "proprietes": m[3]} if len(m) == 4 else
                        {"exchange": exchange, "cle": m[0], "corps": m[1], "proprietes": m[2]} for m in messages]
    if not a_faire:
        return 0, 0, None
    envoyes, erreur = 0, None
    try:
        with connecter(nom) as conn:
            canal = conn.canal()
            canal.confirm_delivery()
            for m in a_faire:
                canal.basic_publish(m["exchange"], m["cle"], m["corps"].encode("utf-8"),
                                    properties=conn.pika.BasicProperties(**m["proprietes"]))
                envoyes += 1
    except ErreurAmqp as e:
        erreur = str(e)
    except Exception as e:
        erreur = f"publication interrompue ({type(e).__name__} : {e})"
    reste = a_faire[envoyes:][-MAX_SORTIE:]
    _ecrire_json(SORTIE, reste)
    return envoyes, len(reste), erreur


def apres_modification(bilan):
    """Appelé par `hooks.declencher` après une commande qui a modifié quelque chose : publie l'événement (`[amqp] events`) et
    envoie les étapes à envoyer (`[amqp] steps`). Ne lève jamais : un broker absent ne fait jamais échouer la commande."""
    try:
        if not actif() or not (bilan.get("modifie") and bilan.get("commande")):
            return
        commande = bilan["commande"]
        if commande.startswith(("view_", "amqp_", "mqtt_")):
            return
        projet = config.projet()
        ids = bilan.get("ids_complets") if len(bilan.get("ids_complets") or []) == len(bilan.get("ids") or []) else bilan.get("ids")
        ids = ids or []
        taches = _taches_par_id(projet, ids) if ids and not commande.startswith("project_") else {}
        messages = []
        if evenements_actifs():
            messages.append(message_evenement(commande, projet, ids, taches, bilan.get("titres") or []))
        if etapes_actives() and taches:
            messages += planifier(projet, taches)
        if not messages and not os.path.exists(os.path.join(config.dossier(), SORTIE)):
            return
        from . import verrou
        verrou.liberer()                                 # le réseau ne doit pas retenir le verrou de la base
        envoyes, en_file, erreur = publier(messages, nom="hook")
        if erreur:
            avertir(f"{erreur} ; {en_file} message(s) en file d'attente (`todo amqp flush` pour réessayer)")
        elif messages:
            journal.informer("amqp_published", project=projet, count=len(messages))
    except Exception as e:                               # un bug ici ne doit jamais faire échouer la commande
        avertir(f"erreur interne ({type(e).__name__} : {e})")


# ---------------------------------------------------------------------------------------------- résultats des workers
def _traiter_resultat(conn, canal, methode, proprietes, octets, noter, stats):
    """Un résultat de worker → étape cochée (et note), ou échec noté ; jamais de tâche créée."""
    import time
    if stats["max"] is not None and stats["messages"] >= stats["max"]:
        canal.basic_nack(methode.delivery_tag, requeue=True)
        return
    stats["messages"] += 1
    correlation = _texte(getattr(proprietes, "correlation_id", None))
    worker = _texte(getattr(proprietes, "app_id", None)) or "worker"
    morceaux = correlation.split("/")
    issue, projet = None, morceaux[0] if morceaux else "?"
    try:
        donnees = json.loads(octets.decode("utf-8"))
        statut = donnees.get("statut") if isinstance(donnees, dict) else None
        note = str(donnees.get("note") or "").strip()[:400] if isinstance(donnees, dict) else ""
    except (UnicodeDecodeError, ValueError):
        statut, note = None, ""
    if len(morceaux) != 3 or not all(morceaux):
        issue = Issue("refus", raison="correlation_id manquant ou invalide (attendu : <projet>/<tâche>/<étape>)")
    elif statut not in STATUTS:
        issue = Issue("refus", raison=f"statut attendu : {' ou '.join(STATUTS)} (corps JSON {{\"statut\": …, \"note\": …}})")
    if issue is None:
        projet, tid, sid = morceaux
        issue = _appliquer_resultat(projet, tid, sid, statut, note, worker)
    if issue.sorte == "passager":
        time.sleep(PAUSE_ECHEC)
        canal.basic_nack(methode.delivery_tag, requeue=True)
        noter("retry", f"↻  {projet} : {issue.raison} ; résultat rendu au broker", project=projet, error=issue.raison)
        return
    if issue.sorte == "refus":
        stats["refus"] += 1
        rejeter(conn, canal, methode, proprietes, octets, projet, issue.raison, file=nom_resultats())
        noter("rejected", f"⚠️  résultat refusé : {issue.raison} → {nom_rejets()}", project=projet, error=issue.raison)
        journal.avertir("amqp_result_rejected", project=projet, detail=issue.raison)
        return
    canal.basic_ack(methode.delivery_tag)
    if issue.sorte == "fait":
        stats["etapes"] += 1
    noter("step_" + issue.sorte, f"{issue.raison}", project=projet, correlation_id=correlation, worker=worker)
    journal.informer("amqp_step_result", project=projet, result=issue.sorte)


def _appliquer_resultat(projet, tid, sid, statut, note, worker):
    """Issue : `fait` (étape cochée), `echec` (noté), `ignore` (tâche ou étape disparue, déjà cochée), `refus`, `passager`."""
    if not config.existe(projet):
        return Issue("ignore", raison=f"·  {projet} : projet disparu, résultat ignoré")
    code, tache, erreur = executer_cli(["show", tid, f"--project={projet}"])
    if code is None or (code != 0 and "verrou" in (erreur or "").lower()):
        return Issue("passager", raison=_derniere_ligne(erreur) or "délai dépassé")
    if code != 0 or not tache:
        return Issue("ignore", raison=f"·  {projet} : tâche {tid[:8]} disparue, résultat ignoré")
    etapes = tache.get("etapes") or []
    position = next((i for i, e in enumerate(etapes, 1) if e.get("id") == sid), None)
    if position is None:
        return Issue("ignore", raison=f"·  {projet} : étape {sid} de {tid[:8]} disparue, résultat ignoré")
    texte = etapes[position - 1]["texte"]
    if statut == "echec":
        marquer_echec(tid, sid)
        _issue = _issue_cli(*executer_cli(["note", "add", tid, f"--project={projet}", "--",
                                           f"Étape « {texte} » : échec ({worker})" + (f" — {note}" if note else "")]))
        if _issue.sorte == "passager":
            return _issue
        journal.avertir("amqp_step_failed", project=projet, task=tid[:8], step=sid)
        return Issue("echec", raison=f"✖️  {projet} : étape « {texte} » en échec ({worker})" + (f" : {note}" if note else ""))
    if etapes[position - 1].get("fait"):
        return Issue("ignore", raison=f"·  {projet} : étape « {texte} » déjà cochée")
    if note:
        n = _issue_cli(*executer_cli(["note", "add", tid, f"--project={projet}", "--", f"Étape « {texte} » ({worker}) : {note}"]))
        if n.sorte == "passager":
            return n
    code, resultat, erreur = executer_cli(["step", "done", tid, str(position), f"--project={projet}"])
    if code is None or (code != 0 and ("db_locked" in ((resultat or {}).get("errors") or []) or "verrou" in (erreur or "").lower())):
        return Issue("passager", raison=_derniere_ligne(erreur) or "délai dépassé")
    if code != 0:
        return Issue("refus", raison=_derniere_ligne(erreur) or f"step done : code {code}")
    return Issue("fait", raison=f"✔️  {projet} : étape « {texte} » faite ({worker})")


# ---------------------------------------------------------------------------------------------- `todo amqp push-steps`, `flush`
def commande_pousser_etapes(identifiant, fmt="text"):
    """`amqp push-steps ID` : (r)envoie les étapes ouvertes d'une tâche, en oubliant les envois en cours (worker perdu…)."""
    if not _prerequis():
        return False
    if not reglages.obtenir("amqp", "steps"):
        return _erreur("les étapes pour workers sont désactivées : todo config set amqp.steps true", "amqp_steps_disabled")
    projet = config.projet()
    taches = _taches_par_id(projet, [identifiant])
    tid, tache = next(iter(taches.items()))
    if tache is None:
        return _erreur(f"tâche introuvable (ou préfixe ambigu) dans {projet} : {identifiant}", "task_not_found")
    if _tag_worker() not in [str(t).lower() for t in tache.get("tags") or []]:
        return _erreur(f"la tâche n'a pas le tag #{_tag_worker()} : todo task edit {tid[:8]} --add-tag {_tag_worker()}", "not_a_worker_task")
    messages = planifier(projet, {tid: tache}, forcer={tid})
    envoyes, en_file, erreur = publier(messages, nom="push-steps")
    if erreur:
        return _erreur(f"{erreur} ; {en_file} message(s) en file d'attente (`todo amqp flush`)", "amqp_unreachable")
    journal.informer("amqp_steps_sent", project=projet, count=len(messages))
    etapes = [json.loads(corps)["etape"] for _, corps, _ in messages]
    if fmt == "json":
        print(json.dumps({"task": tid, "sent": etapes, "routing_key": messages[0][0] if messages else None}, indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain([[tid, e["id"], e["texte"]] for e in etapes])
    elif not etapes:
        print(" ✅ Aucune étape ouverte à envoyer.")
    else:
        for e in etapes:
            print(f" 📤 Étape {e['rang']}/{e['total']} « {e['texte']} » envoyée sur {nom_exchange_etapes()} (clé « {messages[0][0]} »).")
    return True


def commande_vider_sortie(fmt="text"):
    """`amqp flush` : renvoie les messages restés dans la file de sortie locale (broker injoignable au moment de l'envoi)."""
    if not _prerequis():
        return False
    avant = len(_lire_json(SORTIE, []))
    envoyes, reste, erreur = publier([], nom="flush")
    if fmt == "json":
        print(json.dumps({"sent": envoyes, "queued": reste, "error": erreur}, indent=2, ensure_ascii=False))
    elif erreur:
        pass
    elif avant == 0:
        print(" ✅ File de sortie vide : rien à renvoyer.")
    else:
        print(f" 📤 {envoyes} message(s) renvoyé(s), {reste} en attente.")
    if erreur:
        return _erreur(f"{erreur} ; {reste} message(s) toujours en file d'attente", "amqp_unreachable")
    return True


# ================================================================================================ `todo amqp watch` (4.32.0)
# Regarder passer les messages : `watch` déclare SA propre file, la lie à l'exchange choisi avec les motifs donnés, et reçoit
# une COPIE de chaque message routé (publish/subscribe) : consume et les workers reçoivent toujours le leur. File temporaire
# (exclusive, supprimée à la déconnexion) par défaut ; `--durable NOM` : file gardée entre deux lancements, qui accumule ce
# qui passe pendant l'absence. La file est nommée par todo (<préfixe>.watch.…) et non par le broker (amq.gen-…) : les droits
# `^<préfixe>\..*` du compte suffisent.
EXCHANGES_CONNUS = ("taches", "etapes", "resultats", "rejets", "inconnu", "events", "ia", "ia.resultats")
MAX_WATCH = 10_000                      # messages gardés au plus dans une file --durable (les plus anciens partent)


def _nom_exchange(court):
    """`taches` → <préfixe>.taches ; un nom qui contient un point est pris tel quel."""
    return f"{prefixe()}.{court}" if court in EXCHANGES_CONNUS or "." not in court else court


def _valider_nom_watch(nom):
    if not nom or len(nom) > 64 or not all(c.isascii() and (c.islower() or c.isdigit() or c in "-_") for c in nom):
        raise ErreurAmqp(f"--durable « {nom} » : minuscules, chiffres, - et _ (64 caractères au plus)", "invalid_name")
    return nom


def _corps_lisible(octets, proprietes):
    texte = octets.decode("utf-8", "replace")
    if est_json(proprietes, texte):
        try:
            return json.loads(texte)
        except ValueError:
            pass
    return texte


_PROPRIETES_WATCH = ("message_id", "correlation_id", "reply_to", "app_id", "user_id", "type", "content_type", "delivery_mode",
                     "timestamp", "expiration")


def _afficher_reception(exchange, methode, proprietes, octets, fmt, complet):
    from datetime import datetime
    heure = datetime.now().strftime("%H:%M:%S")
    props = {c: _texte(getattr(proprietes, c)) if isinstance(getattr(proprietes, c, None), (bytes, str)) else getattr(proprietes, c, None)
             for c in _PROPRIETES_WATCH if getattr(proprietes, c, None) is not None}
    entetes = {str(k): v for k, v in (getattr(proprietes, "headers", None) or {}).items()}
    corps = _corps_lisible(octets, proprietes)
    if fmt == "json":
        print(json.dumps({"time": datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"), "exchange": methode.exchange or exchange,
                          "routing_key": methode.routing_key, "redelivered": bool(methode.redelivered), "properties": props,
                          "headers": entetes, "body": corps}, ensure_ascii=False, default=_texte), flush=True)
        return
    texte = corps if isinstance(corps, str) else json.dumps(corps, ensure_ascii=False)
    if fmt == "plain":
        print("\t".join((heure, methode.exchange or exchange, methode.routing_key or "", props.get("message_id") or "",
                         texte.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n"))), flush=True)
        return
    if not complet:
        premiere = (texte.splitlines() or [""])[0]
        texte = premiere[:160] + ("…" if len(premiere) > 160 or len(texte.splitlines()) > 1 else "")
    details = [f"{c}={props[c]}" for c in ("message_id", "correlation_id", "reply_to", "app_id") if c in props]
    raison = _texte(entetes.get("x-todo-reason")) or (_texte((entetes.get("x-death") or [{}])[0].get("reason")) if entetes.get("x-death") else "")
    if raison:
        details.append(f"raison={raison}")
    if props.get("expiration"):
        details.append(f"durée de vie {int(props['expiration']) // 1000} s" if str(props["expiration"]).isdigit()
                       else f"expiration={props['expiration']}")
    cle = methode.routing_key or "—"
    print(f"  {couleurs.CLR_DIM}{heure}{couleurs.CLR_RESET}  {methode.exchange or exchange} → {couleurs.CLR_CYAN}{cle}{couleurs.CLR_RESET}"
          f"  {couleurs.CLR_BOLD}{texte}{couleurs.CLR_RESET}"
          + (f"\n            {couleurs.CLR_DIM}{' · '.join(details)}{couleurs.CLR_RESET}" if details else ""), flush=True)


def commande_regarder(exchange="taches", motifs=None, durable=None, nombre=None, secondes=None, fmt="text", complet=False):
    """`amqp watch` : affiche une copie des messages qui passent par un exchange, jusqu'à Ctrl+C (ou --count, --seconds)."""
    import signal
    import time
    if not _prerequis():
        return False
    fmt = "text" if fmt == "table" else fmt
    nom_ex = _nom_exchange(exchange)
    recus = 0
    try:
        if durable is not None:
            _valider_nom_watch(durable)
        with connecter("watch") as conn:
            canal = conn.canal()
            if not existe(conn, Element("exchange", nom_ex, "topic"))[0]:
                conseil = {"events": " : todo config set amqp.events true, puis todo amqp setup",
                           "ia": " : todo config set ai.via amqp, puis todo amqp setup",
                           "ia.resultats": " : todo config set ai.via amqp, puis todo amqp setup"}.get(exchange, " ; `todo amqp setup` ?")
                raise ErreurAmqp(f"exchange {nom_ex} absent{conseil}", "amqp_unknown_exchange")
            canal = conn.canal()
            if durable:
                file = f"{prefixe()}.watch.{durable}"
                _appeler(conn, lambda c: c.queue_declare(file, durable=True, arguments={"x-max-length": MAX_WATCH}))
            else:
                file = f"{prefixe()}.watch.{socket.gethostname().split('.')[0].lower()}-{os.getpid()}"
                file = "".join(ch if ch.isalnum() or ch in ".-_" else "-" for ch in file)
                _appeler(conn, lambda c: c.queue_declare(file, exclusive=True, auto_delete=True))
            motifs = motifs or ["#"]
            for motif in motifs:
                _appeler(conn, lambda c, motif=motif: c.queue_bind(file, nom_ex, routing_key=motif))
            canal = conn.canal()
            attente = existe(conn, Element("file", file, "classic"))[1][0] if durable else 0
            _info(f"\n {couleurs.CLR_CYAN}─── 👀 {nom_ex} · motif(s) {', '.join(motifs)} · {conn.cible.adresse()} ───{couleurs.CLR_RESET}"
                  f"\n  {couleurs.CLR_DIM}File {file} ({'durable, ' + str(attente) + ' message(s) en attente' if durable else 'temporaire'})"
                  f" : une copie de chaque message, les autres consommateurs ne perdent rien. Ctrl+C pour arrêter.{couleurs.CLR_RESET}", fmt)
            journal.informer("amqp_watch_start", exchange=nom_ex, queue=file, durable=bool(durable))
            canal = conn.canal()
            fin = None if secondes is None else time.monotonic() + secondes

            def recevoir(ch, methode, proprietes, octets):
                nonlocal recus
                if nombre is not None and recus >= nombre:
                    ch.basic_nack(methode.delivery_tag, requeue=True)
                    return
                _afficher_reception(nom_ex, methode, proprietes, octets, fmt, complet)
                ch.basic_ack(methode.delivery_tag)          # affiché : retiré de la file de watch (jamais des autres)
                recus += 1
                if nombre is not None and recus >= nombre:
                    ch.basic_cancel(etiquette)

            canal.basic_qos(prefetch_count=1 if nombre is not None else 50)
            etiquette = canal.basic_consume(file, recevoir)

            def arreter(*_):
                raise _Arret()
            precedent = signal.signal(signal.SIGTERM, arreter)
            try:
                while (nombre is None or recus < nombre) and (fin is None or time.monotonic() < fin):
                    reste = 1.0 if fin is None else max(0.0, min(1.0, fin - time.monotonic()))
                    conn.brute.process_data_events(time_limit=reste)
            except (KeyboardInterrupt, _Arret):
                if fmt == "text":
                    print()
            finally:
                signal.signal(signal.SIGTERM, precedent)
    except ErreurAmqp as e:
        return _erreur(str(e), e.code)
    except Exception as e:
        if type(e).__module__.startswith("pika"):
            return _erreur(f"connexion perdue ({type(e).__name__})", "amqp_disconnected")
        raise
    journal.informer("amqp_watch", exchange=nom_ex, received=recus)
    _info(f"\n  {recus} message(s) reçu(s).\n" if fmt == "text" else f"{recus} message(s) reçu(s).", fmt)
    return True


def _info(texte, fmt):
    """Messages d'état : sur stdout en texte, sur stderr sinon (stdout ne garde que les messages reçus, pour un pipe)."""
    print(texte, file=sys.stdout if fmt == "text" else sys.stderr, flush=True)


# ================================================================================================ événements (4.33.0)
# `[amqp] events` : après chaque commande qui modifie quelque chose, un événement part sur l'exchange topic <préfixe>.events,
# clé <projet>.<commande> (maison.add, perso.done, travail.step_done…). Le corps est celui du webhook (event, project, count,
# ids, tasks, version, time, delivery) ; `delivery` sert aussi de message_id. Personne n'est abonné par défaut : chaque abonné
# lie SA file (`todo amqp watch -e events`, ou un programme) et reçoit sa copie. `[amqp] events_ttl` borne la durée de vie
# d'un événement dans ces files (propriété `expiration`), pour qu'un abonné disparu ne les accumule pas sans fin.
MAX_TACHES_EVENEMENT = 20


def evenements_actifs():
    return actif() and bool(reglages.obtenir("amqp", "events"))


def nom_exchange_evenements():
    return f"{prefixe()}.events"


def proprietes_evenement(evenement, delivery, projet):
    import time
    proprietes = {"content_type": JSON_TYPE, "message_id": delivery, "type": evenement, "app_id": "todo-cli",
                  "timestamp": int(time.time()), "delivery_mode": 2, "headers": {"x-todo-project": projet}}
    duree = reglages.obtenir("amqp", "events_ttl")
    if duree:
        proprietes["expiration"] = str(duree * 1000)       # en millisecondes, et en texte : c'est ainsi qu'AMQP le veut
    return proprietes


def message_evenement(evenement, projet, ids, taches=None, titres=()):
    """(exchange, clé, corps, propriétés) de l'événement d'une commande. `taches` : {id: tâche ou None}."""
    import time
    import uuid
    delivery = uuid.uuid4().hex
    complet = reglages.obtenir("amqp", "events_payload") == "full"
    liste = [{**t, "id": i} for i, t in (taches or {}).items() if t is not None]
    corps = {"event": evenement, "project": projet, "count": len(ids), "ids": list(ids), "version": __version__,
             "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "delivery": delivery}
    if complet:
        if len(ids) <= MAX_TACHES_EVENEMENT:
            corps["tasks"] = liste
        if titres and len(titres) == len(ids):
            corps["titles"] = list(titres)
    return (nom_exchange_evenements(), f"{projet}.{evenement}", json.dumps(corps, ensure_ascii=False),
            proprietes_evenement(evenement, delivery, projet))


def commande_publier(tous=False, simulation=False, fmt="text"):
    """`amqp publish` : publie un événement `resync` par projet (le projet courant, ou tous) avec ses tâches, pour qu'un abonné
    qui arrive (ou qui a perdu le fil) reparte d'un état complet. `--dry-run` : montre l'événement, sans pika ni broker."""
    from .mqtt_etat import _taches
    projets = config.projets() if tous else [config.projet()]
    messages = []
    for projet in projets:
        liste = _taches(projet) if config.existe(projet) else []
        messages.append(message_evenement("resync", projet, [t["id"] for t in liste], {t["id"]: t for t in liste}))
    if simulation:
        if fmt == "json":
            print(json.dumps([{"exchange": ex, "routing_key": cle, "body": json.loads(corps), "properties": pr}
                              for ex, cle, corps, pr in messages], indent=2, ensure_ascii=False))
        else:
            for ex, cle, corps, pr in messages:
                d = json.loads(corps)
                print(f" {ex} → {cle} : {d['count']} tâche(s)" + (f", durée de vie {int(pr['expiration']) // 1000} s"
                                                                   if "expiration" in pr else ", sans durée de vie"))
            print(f"\n {couleurs.CLR_DIM}Simulation : rien n'a été envoyé.{couleurs.CLR_RESET}")
        return True
    if not _prerequis():
        return False
    if not reglages.obtenir("amqp", "events"):
        return _erreur("les événements sont désactivés : todo config set amqp.events true", "amqp_events_disabled")
    envoyes, en_file, erreur = publier(messages, nom="publish")
    if erreur:
        return _erreur(f"{erreur} ; {en_file} message(s) en file d'attente (`todo amqp flush`)", "amqp_unreachable")
    journal.informer("amqp_publish", projects=len(projets))
    if fmt == "json":
        print(json.dumps({"published": [cle for _, cle, _, _ in messages], "sent": envoyes}, indent=2, ensure_ascii=False))
    else:
        for _, cle, corps, _ in messages:
            print(f" 📤 {nom_exchange_evenements()} → {cle} ({json.loads(corps)['count']} tâche(s))")
    return True


# ================================================================================================ enrichissement IA réparti (4.34.0)
# `[ai] via = amqp` (ou `inbox enrich --via amqp`) : au lieu d'appeler l'IA, `inbox enrich` dépose une demande par courriel dans
# la file <préfixe>.ia (exchange fanout du même nom). Des workers (`todo amqp ai-worker`, ou examples/amqp/ia_worker.py) se les
# partagent, appellent l'API avec LEUR clé et renvoient la réponse sur <préfixe>.ia.resultats ; `todo amqp consume` la valide
# et l'applique par la CLI (`todo inbox enrich --apply -`), comme un enrichissement direct : une version, annulable.
# La demande contient tout ce qu'il faut pour appeler l'API (modèle, consignes, message) : un worker n'a besoin ni de la base,
# ni de la configuration de todo. Elle expire après `[ai] amqp_ttl` secondes si aucun worker ne l'a prise.
REGISTRE_IA = "amqp_ia.json"


def nom_ia():
    return f"{prefixe()}.ia"


def nom_ia_resultats():
    return f"{prefixe()}.ia.resultats"


def confier_ia(taches, forcer=False):
    """Publie une demande par tâche (lue sous verrou par `ia.enrichir`) ; ([confiées], [ignorées]). ErreurConfig si impossible."""
    import time
    import uuid
    from . import ia
    if not actif():
        raise ia.ErreurConfig("[ai] via = amqp, mais le connecteur RabbitMQ est désactivé : todo config set amqp.enabled true")
    projet = config.projet()
    registre = _lire_json(REGISTRE_IA, {})
    maintenant = time.time()
    duree = reglages.obtenir("ai", "amqp_ttl")
    registre = {k: v for k, v in registre.items() if isinstance(v, dict) and v.get("jusqua", 0) > maintenant}
    confiees, ignorees, messages = [], [], []
    for t in taches:
        if t["id"] in registre and not forcer:
            ignorees.append({"id": t["id"], "titre": t["titre"], "raison": "déjà confiée à un worker (en attente de son résultat)"})
            continue
        rev = revision.lire(t)[0]
        correlation = f"{projet}/{t['id']}/{rev}"
        corps = {"projet": projet, "tache": {"id": t["id"], "titre": t["titre"], "rev": rev}, "modele": reglages.obtenir("ai", "model"),
                 "systeme": ia.SYSTEME, "message": ia.message_pour(t), "max_tokens": 1024}
        proprietes = {"content_type": JSON_TYPE, "message_id": uuid.uuid4().hex, "correlation_id": correlation,
                      "reply_to": nom_ia_resultats(), "app_id": "todo-cli", "timestamp": int(maintenant), "delivery_mode": 2,
                      "expiration": str(duree * 1000)}
        messages.append((nom_ia(), "", json.dumps(corps, ensure_ascii=False), proprietes))
        registre[t["id"]] = {"projet": projet, "rev": rev, "jusqua": maintenant + duree}
        confiees.append({"id": t["id"], "titre": t["titre"]})
    if messages:
        envoyes, en_file, erreur = publier(messages, nom="enrich")
        if erreur:
            avertir(f"{erreur} ; {en_file} demande(s) en file d'attente (`todo amqp flush`)")
    _ecrire_json(REGISTRE_IA, registre)
    journal.informer("amqp_ai_sent", project=projet, count=len(confiees))
    return confiees, ignorees


def _oublier_ia(tid):
    registre = _lire_json(REGISTRE_IA, {})
    if registre.pop(tid, None) is not None:
        _ecrire_json(REGISTRE_IA, registre)


def _traiter_resultat_ia(conn, canal, methode, proprietes, octets, noter, stats):
    """Une proposition d'un worker IA → appliquée par `todo inbox enrich --apply -` dans le projet de la demande."""
    import time
    if stats["max"] is not None and stats["messages"] >= stats["max"]:
        canal.basic_nack(methode.delivery_tag, requeue=True)
        return
    stats["messages"] += 1
    correlation = _texte(getattr(proprietes, "correlation_id", None))
    worker = _texte(getattr(proprietes, "app_id", None)) or "worker"
    morceaux = correlation.split("/")
    projet = morceaux[0] if morceaux else "?"
    raison = None
    try:
        donnees = json.loads(octets.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        donnees = None
    if len(morceaux) != 3 or not all(morceaux):
        raison = "correlation_id manquant ou invalide (attendu : <projet>/<tâche>/<révision>)"
    elif not isinstance(donnees, dict) or donnees.get("statut") not in STATUTS:
        raison = "statut attendu : fait ou echec (corps JSON {\"statut\", \"proposition\" ou \"raison\"})"
    elif not config.existe(projet):
        canal.basic_ack(methode.delivery_tag)
        noter("ai_ignored", f"·  {projet} : projet disparu, proposition IA ignorée", project=projet)
        return
    if raison:
        stats["refus"] += 1
        rejeter(conn, canal, methode, proprietes, octets, projet, raison, file=nom_ia_resultats())
        noter("rejected", f"⚠️  proposition IA refusée : {raison} → {nom_rejets()}", project=projet, error=raison)
        return
    _, tid, rev = morceaux
    try:
        rev = int(rev)
    except ValueError:
        rev = None
    recu = {"id": tid, "rev": rev}
    if isinstance(donnees.get("appel"), dict):
        recu["appel"] = donnees["appel"]             # jetons de l'appel fait par le worker : comptés par `inbox enrich --apply`
    if donnees["statut"] == "fait":
        recu["proposition"] = donnees.get("proposition")
    else:
        recu["raison"] = f"{donnees.get('raison') or 'échec'} ({worker})"
    code, bilan, erreur = executer_cli(["inbox", "enrich", f"--project={projet}", "--apply", "-"], entree=json.dumps([recu]))
    if code is None or (code != 0 and "verrou" in (erreur or "").lower()):
        time.sleep(PAUSE_ECHEC)
        canal.basic_nack(methode.delivery_tag, requeue=True)
        noter("retry", f"↻  {projet} : {_derniere_ligne(erreur) or 'délai dépassé'} ; proposition IA rendue au broker", project=projet)
        return
    canal.basic_ack(methode.delivery_tag)
    _oublier_ia(tid)
    bilan = bilan or {}
    if bilan.get("enrichies"):
        x = bilan["enrichies"][0]
        stats["ia"] += 1
        noter("ai_applied", f"🤖 {projet} : « {x['titre']} » enrichie ({worker} · {', '.join(x['champs'])})", project=projet,
              task=x["id"], worker=worker)
    elif bilan.get("echecs"):
        x = bilan["echecs"][0]
        noter("ai_failed", f"✖️  {projet} : « {x['titre']} » non enrichie ({x['raison']}) → #ia-echec", project=projet, task=x["id"])
    else:
        x = (bilan.get("ignorees") or [{"raison": _derniere_ligne(erreur) or "rien appliqué", "id": tid}])[0]
        noter("ai_ignored", f"·  {projet} : proposition IA pour {tid[:8]} ignorée ({x['raison']})", project=projet)


# ---------------------------------------------------------------------------------------------- `todo amqp ai-worker`
def commande_worker_ia(nombre=None, nom=None, fmt="text"):
    """`amqp ai-worker` : prend les demandes de <préfixe>.ia une à une, appelle l'API avec la clé de CETTE machine, renvoie
    la réponse sur <préfixe>.ia.resultats. N'a besoin ni de la base todo ni de `[ai] enabled` : seulement de la clé."""
    import signal
    from . import ia
    if not _prerequis():
        return False
    try:
        requests, cle = ia._requests(), ia.cle_api()
    except ia.ErreurConfig as e:
        return _erreur(str(e), "ai_unavailable")
    nom = nom or f"ia@{socket.gethostname().split('.')[0]}"
    noter = compteurs.Suivi("amqp_ai_worker", _Journal(fmt))
    faites = {"n": 0}
    try:
        with connecter("ai-worker") as conn:
            if not existe(conn, Element("file", nom_ia(), "quorum"))[0]:
                raise ErreurAmqp(f"file {nom_ia()} absente : [ai] via = amqp, puis `todo amqp setup`", "amqp_not_setup")
            canal = conn.canal()
            canal.confirm_delivery()
            canal.basic_qos(prefetch_count=1)            # une demande à la fois : un worker lent ne retient rien

            def recevoir(ch, methode, proprietes, octets):
                appel = None
                try:
                    demande = json.loads(octets.decode("utf-8"))
                    titre = demande["tache"]["titre"]
                    a = ia.appeler_detail(requests, cle, demande["message"], demande.get("modele"), demande.get("systeme"),
                                          int(demande.get("max_tokens") or 1024))
                    appel = {"ok": True, "modele": a.modele, "usage": a.usage, "duree": a.duree, "essais": a.essais}
                    reponse = {"statut": "fait", "proposition": ia.extraire_json(a.texte), "appel": appel}
                    noter("ai_done", f"🤖 « {titre} » : proposition prête ({sum(a.usage.values())} jetons)",
                          task=demande["tache"]["id"])
                except ia.ErreurIA as e:
                    # appel réussi mais réponse inutilisable (jetons consommés) ou appel en échec : `consume` comptera
                    appel = {**appel, "code": e.code} if appel else {"ok": False, "code": e.code, "essais": e.essais}
                    reponse = {"statut": "echec", "raison": str(e), "appel": appel}
                    noter("ai_failed", f"✖️  « {demande['tache']['titre']} » : {e}", error=str(e))
                except (ValueError, KeyError, TypeError) as e:
                    reponse = {"statut": "echec", "raison": f"demande illisible ({type(e).__name__})"}
                    noter("ai_failed", f"✖️  demande illisible ({type(e).__name__})")
                ch.basic_publish(_texte(getattr(proprietes, "reply_to", None)) or nom_ia_resultats(), "",
                                 json.dumps(reponse, ensure_ascii=False).encode("utf-8"),
                                 properties=conn.pika.BasicProperties(content_type=JSON_TYPE, delivery_mode=2, app_id=nom,
                                                                      correlation_id=getattr(proprietes, "correlation_id", None)))
                ch.basic_ack(methode.delivery_tag)       # après la réponse : un worker arrêté avant rend la demande à la file
                faites["n"] += 1
                if nombre is not None and faites["n"] >= nombre:
                    ch.basic_cancel(etiquette)

            etiquette = canal.basic_consume(nom_ia(), recevoir)
            noter.connecte = True
            noter("start", f"👂 {nom} attend les demandes de {nom_ia()} ({conn.cible.adresse()}) ; Ctrl+C pour arrêter",
                  queue=nom_ia(), worker=nom)

            def arreter(*_):
                raise _Arret()
            precedent = signal.signal(signal.SIGTERM, arreter)
            try:
                while nombre is None or faites["n"] < nombre:
                    conn.brute.process_data_events(time_limit=1)
                    noter.battre()
            except (KeyboardInterrupt, _Arret):
                pass
            finally:
                signal.signal(signal.SIGTERM, precedent)
    except ErreurAmqp as e:
        return _erreur(str(e), e.code)
    noter("stop", f"👋 Arrêt : {faites['n']} demande(s) traitée(s).", handled=faites["n"])
    journal.informer("amqp_ai_worker_stop", handled=faites["n"])
    return True
