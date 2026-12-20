"""CouchDB : connecteur optionnel, et groupe de commandes `todo couchdb` (4.71.0).

But du chantier : **copier** les tâches des projets choisis vers CouchDB, à sens unique (todo → CouchDB), depuis la seule machine
de référence (celle qui exécute `todo serve`, où toutes les autres envoient leurs tâches par `todo sync --push`). CouchDB est un
miroir : rien n'y est jamais relu. 4.71.0 pose le connecteur ; l'envoi des tâches (`todo couchdb push`) vient ensuite.

Ce module est le seul qui importe `requests` pour CouchDB, et seulement quand une commande `todo couchdb …` en a besoin
(`pip install 'todo-cli[couchdb]'`). Il ne s'appelle pas `couchdb.py`, pour ne pas se confondre avec la bibliothèque de ce nom.
Le connecteur est **désactivé** par défaut (`[couchdb] enabled = false`) ; `init --dry-run` n'a besoin ni de `requests` ni du
serveur.

Comptes (tous dans la base `_users` de CouchDB, sauf l'administrateur du serveur) :

    administrateur du serveur   section [admins] de CouchDB ; seulement pour `todo couchdb init` et `drop` (créer et supprimer
                                une base, écrire sa sécurité : un utilisateur de `_users` ne le peut pas). Son mot de passe est
                                demandé à chaque fois (ou TODO_COUCHDB_ADMIN_PASSWORD) et n'est jamais enregistré.
    todo                        rôle `todo` ; le seul compte de todo ensuite. Administrateur de chaque base (vues, liste des
                                lecteurs), sans pouvoir la créer ni la supprimer ; seul à pouvoir y écrire.
    todo-lecteur                rôle `todo_lecteur` ; lecture seule (Fauxton, réplication vers un autre CouchDB, une application).

Une base par projet retenu : `<db_prefix><projet>` (`todo-perso`). Sa sécurité (`_security`) :

    {"admins": {"names": ["todo"], "roles": []}, "members": {"names": ["todo"], "roles": ["todo_lecteur"]}}

et son document `_design/todo` : des vues (par statut, état, échéance, tag, emplacement) et une fonction `validate_doc_update`
qui refuse toute écriture ne venant pas de `todo` ni d'un administrateur du serveur (un membre peut sinon écrire).

Projets retenus : `[couchdb] include` (noms ou motifs `travail-*`, séparés par des virgules ; **vide = aucun**, `*` = tous), moins
`[couchdb] exclude`, qui l'emporte. Une base manquante n'est jamais créée par `todo` : `todo couchdb init` (avec le mot de passe
de l'administrateur) la crée.

Machine de référence : `[couchdb] machine` doit valoir l'identifiant de cette machine (`todo admin status`, ligne « Machine ») ;
`init` et `drop` (et plus tard `push`) refusent ailleurs. Un identifiant plutôt qu'un nom d'hôte : le fichier de configuration
peut être copié d'une machine à l'autre.

CouchDB 3.2 ou plus récent est attendu (une version plus ancienne est signalée, pas refusée) ; tout ce qui est utilisé existe en 3.2.
"""
import fnmatch
import json
import os
import re
import sys

from . import __version__, config, couleurs, journal, reglages, revision
from .formats import imprimer_plain, tableau

VERSION_MINIMALE = (3, 2)
INSTALLER = "pip install 'todo-cli[couchdb]' (ou sudo apt install python3-requests)"
ROLE_TODO = "todo"
ROLE_LECTEUR = "todo_lecteur"
DESIGN = "_design/todo"
PREFIXE_DEFAUT = "todo-"
_MOTIF_PREFIXE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_MOTIF_UTILISATEUR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}$")
VAR_ADMIN = "TODO_COUCHDB_ADMIN_PASSWORD"
VAR_LECTEUR = "TODO_COUCHDB_READER_PASSWORD"


class ErreurCouchDB(Exception):
    """Problème de configuration, de connexion ou refus du serveur : `code` pour le journal, le message pour l'utilisateur."""

    def __init__(self, message, code="couchdb_unreachable", statut=None):
        super().__init__(message)
        self.code = code
        self.statut = statut


# ---------------------------------------------------------------------------------------------- réglages
def actif():
    return bool(reglages.obtenir("couchdb", "enabled"))


def adresse():
    """`[couchdb] url` sans la barre finale (https://serveur:6984) ; ErreurCouchDB si elle est vide ou invalide."""
    url = reglages.obtenir("couchdb", "url").strip().rstrip("/")
    if not url:
        raise ErreurCouchDB("adresse du serveur vide : todo config set couchdb.url https://serveur:6984", "couchdb_no_url")
    if not url.startswith(("http://", "https://")) or "@" in url.split("//", 1)[1].split("/", 1)[0]:
        raise ErreurCouchDB(f"[couchdb] url invalide : {masquer_url(url)} (attendu : https://serveur:6984, sans identifiants : "
                            "ils vont dans couchdb.username et couchdb.password)", "invalid_couchdb_url")
    return url


def masquer_url(url):
    from .etat_systeme import masquer_url as masquer
    return masquer(url)


def description():
    """Adresse affichable (sans mot de passe), pour `admin status` ; l'adresse brute masquée si elle est invalide."""
    try:
        return adresse()
    except ErreurCouchDB:
        return masquer_url(reglages.obtenir("couchdb", "url").strip())


def prefixe():
    """Début du nom des bases ; `todo-` si le réglage est invalide pour CouchDB (`admin doctor` le signale)."""
    valeur = reglages.obtenir("couchdb", "db_prefix").strip()
    return valeur if _MOTIF_PREFIXE.match(valeur) else PREFIXE_DEFAUT


def nom_base(projet):
    """Base CouchDB d'un projet. Un nom de projet (minuscules, chiffres, - et _) est toujours valide pour CouchDB après le
    préfixe, qui commence par une lettre."""
    return prefixe() + projet


def utilisateur():
    return reglages.obtenir("couchdb", "username").strip() or "todo"


def lecteur():
    return reglages.obtenir("couchdb", "reader_username").strip() or "todo-lecteur"


def administrateur():
    return reglages.obtenir("couchdb", "admin_username").strip() or "admin"


def _lire_fichier(chemin, reglage):
    try:
        with open(os.path.expanduser(chemin), encoding="utf-8") as f:
            return f.read().strip()
    except OSError as e:
        raise ErreurCouchDB(f"[couchdb] {reglage} illisible ({chemin}) : {e.strerror or e}", "couchdb_password_file") from None


def mot_de_passe():
    """Mot de passe du compte `todo` : `[couchdb] password` (ou TODO_COUCHDB_PASSWORD), à défaut le fichier `password_file`."""
    valeur = reglages.obtenir("couchdb", "password")
    if valeur:
        return valeur
    fichier = reglages.obtenir("couchdb", "password_file").strip()
    return _lire_fichier(fichier, "password_file") if fichier else ""


def _demander(variable, invite):
    """Un mot de passe : la variable d'environnement, sinon une saisie masquée si on est dans un terminal, sinon ''."""
    valeur = os.environ.get(variable, "")
    if valeur:
        return valeur
    if sys.stdin is not None and sys.stdin.isatty():
        import getpass
        try:
            return getpass.getpass(f" {invite} : ")
        except (EOFError, KeyboardInterrupt):
            print(file=sys.stderr)
            return ""
    return ""


def motifs(cle):
    """Noms ou motifs d'un réglage `include` / `exclude` (séparés par des virgules ou des espaces)."""
    return [m for m in re.split(r"[,\s]+", reglages.obtenir("couchdb", cle).strip()) if m]


def decision(projet):
    """« retenu », « exclu » (par exclude) ou « non retenu » (absent d'include ; include vide = aucun projet)."""
    if any(fnmatch.fnmatchcase(projet, m) for m in motifs("exclude")):
        return "exclu"
    if any(fnmatch.fnmatchcase(projet, m) for m in motifs("include")):
        return "retenu"
    return "non retenu"


def projets_retenus():
    return [p for p in config.projets() if decision(p) == "retenu"]


def machine_ici():
    return revision.machine()


def machine_attendue():
    return reglages.obtenir("couchdb", "machine").strip()


def verifier_machine():
    """ErreurCouchDB si cette machine n'est pas la machine de référence déclarée dans `[couchdb] machine`."""
    ici, attendue = machine_ici(), machine_attendue()
    if not attendue:
        raise ErreurCouchDB(f"[couchdb] machine est vide : sur la machine de référence (celle de `todo serve`), "
                            f"todo config set couchdb.machine <identifiant> (cette machine : « {ici} »)", "not_reference_machine")
    if attendue != ici:
        raise ErreurCouchDB(f"cette machine (« {ici} ») n'est pas la machine de référence déclarée pour CouchDB (« {attendue} ») : "
                            "les envois vers CouchDB ne partent que de celle-ci", "not_reference_machine")


def avertir(message):
    rouge, raz = couleurs._couleurs_erreur()
    print(f" {rouge}⚠️{raz} CouchDB : {message}", file=sys.stderr)
    journal.avertir("couchdb", detail=message)


# ---------------------------------------------------------------------------------------------- client HTTP
def requests_():
    """Le module requests, ou ErreurCouchDB avec la commande pour l'installer."""
    try:
        import requests
    except ImportError:
        raise ErreurCouchDB(f"la bibliothèque requests manque : {INSTALLER}", "couchdb_requests_missing") from None
    return requests


def _raison(e):
    """Raison courte d'un échec réseau de requests (sans l'adresse, déjà affichée)."""
    texte = f"{type(e).__name__} {e}"
    for connue, lisible in (("address mismatch", "le certificat du serveur ne couvre pas cette adresse (son subjectAltName "
                                                 "doit contenir celle de couchdb.url)"),
                            ("Hostname mismatch", "le certificat du serveur ne couvre pas ce nom (son subjectAltName doit "
                                                  "contenir celui de couchdb.url)"),
                            ("certificate has expired", "le certificat du serveur a expiré (à renouveler)"),
                            ("CERTIFICATE_VERIFY_FAILED", "certificat du serveur refusé (réglage couchdb.ca_file ?)"),
                            ("WRONG_VERSION_NUMBER", "le port ne parle pas TLS (http:// au lieu de https:// ?)"),
                            ("SSLError", "échec de la négociation TLS"),
                            ("Connection refused", "connexion refusée"), ("ConnectTimeout", "délai de connexion dépassé"),
                            ("ReadTimeout", "pas de réponse dans le délai"), ("timed out", "délai dépassé"),
                            ("Name or service not known", "nom d'hôte inconnu"), ("nodename nor servname", "nom d'hôte inconnu"),
                            ("Temporary failure in name resolution", "nom d'hôte introuvable (DNS)"),
                            ("No route to host", "hôte injoignable"), ("Connection reset", "connexion coupée"),
                            ("RemoteDisconnected", "connexion coupée par le serveur")):
        if connue in texte:
            return lisible
    return str(e) or type(e).__name__


def _chemin(*morceaux):
    from urllib.parse import quote
    return "/" + "/".join(quote(m, safe=":_") for m in morceaux)


class Client:
    """Une session HTTP vers CouchDB avec un compte (`todo`, ou l'administrateur pour `init` et `drop`)."""

    def __init__(self, compte, mot_de_passe_, url=None):
        self.requests = requests_()
        self.url = url or adresse()
        self.compte = compte
        self.session = self.requests.Session()
        self.session.auth = (compte, mot_de_passe_)
        self.session.headers.update({"Accept": "application/json", "User-Agent": f"todo-cli/{__version__}"})
        ca = reglages.obtenir("couchdb", "ca_file").strip()
        self.session.verify = os.path.expanduser(ca) if ca else True
        self.delai = reglages.obtenir("couchdb", "timeout")

    def requete(self, methode, chemin, corps=None, attendus=(200, 201, 202)):
        """`(statut, réponse JSON)` ; ErreurCouchDB pour un échec réseau, 401, 403 ou tout statut hors de `attendus`."""
        try:
            # `verify` redonné à chaque requête : sinon REQUESTS_CA_BUNDLE ou CURL_CA_BUNDLE, s'ils sont définis, passent
            # avant celui de la session et `[couchdb] ca_file` est ignoré (comportement connu de requests).
            r = self.session.request(methode, self.url + chemin, json=corps, timeout=self.delai, verify=self.session.verify)
        except self.requests.exceptions.RequestException as e:
            raise ErreurCouchDB(f"serveur injoignable ({self.url}) : {_raison(e)}") from None
        try:
            donnees = r.json()
        except ValueError:
            donnees = {}
        if r.status_code in attendus:
            return r.status_code, donnees
        raison = donnees.get("reason") if isinstance(donnees, dict) else None
        if r.status_code == 401:
            raise ErreurCouchDB(f"identifiants refusés par {self.url} (utilisateur « {self.compte} »)", "couchdb_auth", 401)
        if r.status_code == 403:
            raise ErreurCouchDB(f"droits insuffisants pour « {self.compte} » ({methode} {chemin}) : {raison or 'refusé'}",
                                "couchdb_forbidden", 403)
        raise ErreurCouchDB(f"réponse inattendue de CouchDB à {methode} {chemin} : {r.status_code} {raison or r.reason or ''}".rstrip(),
                            "couchdb_error", r.status_code)

    def get(self, chemin, attendus=(200,)):
        return self.requete("GET", chemin, attendus=attendus)

    def put(self, chemin, corps=None, attendus=(200, 201, 202)):
        return self.requete("PUT", chemin, corps, attendus)

    def fermer(self):
        try:
            self.session.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.fermer()


def version_serveur(client):
    """`(version, suffisante)` d'après `GET /` (texte « ? » et True si elle est illisible)."""
    _, accueil = client.get("/")
    version = str(accueil.get("version") or "?") if isinstance(accueil, dict) else "?"
    try:
        suffisante = tuple(int(x) for x in version.split(".")[:2]) >= VERSION_MINIMALE
    except ValueError:
        suffisante = True
    return version, suffisante


def _avertissement_version(version):
    return (f"CouchDB {version} : todo attend CouchDB {'.'.join(map(str, VERSION_MINIMALE))} ou plus récent "
            "(sécurité des bases réservée aux administrateurs par défaut depuis la 3.0).")


# ---------------------------------------------------------------------------------------------- sécurité et vues
def securite():
    """Objet `_security` attendu de chaque base."""
    return {"admins": {"names": [utilisateur()], "roles": []}, "members": {"names": [utilisateur()], "roles": [ROLE_LECTEUR]}}


def securite_conforme(actuelle):
    """La sécurité d'une base est-elle au moins celle de `securite()` (d'autres noms ou rôles ajoutés à la main restent permis) ?"""
    if not isinstance(actuelle, dict):
        return False
    voulue = securite()
    for partie in ("admins", "members"):
        a = actuelle.get(partie) or {}
        for cle in ("names", "roles"):
            if not set(voulue[partie][cle]) <= set(a.get(cle) or []):
                return False
    return True


_VUES = {
    "par_statut": "function (doc) { if (doc.type === 'task' && doc.task) { emit(doc.task.statut || null, null); } }",
    "par_etat": "function (doc) { if (doc.type === 'task' && doc.task) { emit(doc.task.etat || null, null); } }",
    "par_echeance": "function (doc) { if (doc.type === 'task' && doc.task && doc.task.date_echeance) "
                    "{ emit(doc.task.date_echeance, null); } }",
    "par_tag": "function (doc) { if (doc.type === 'task' && doc.task && doc.task.tags) "
               "{ doc.task.tags.forEach(function (t) { emit(t, null); }); } }",
    "par_emplacement": "function (doc) { if (doc.type === 'task') { emit(doc.location || null, null); } }",
}


def document_conception():
    """`_design/todo` : les vues, et la règle « seul `todo` (ou un administrateur du serveur) écrit »."""
    valider = ("function (nouveau, ancien, utilisateur) {\n"
               "  if (utilisateur.roles.indexOf('_admin') !== -1) { return; }\n"
               f"  if (utilisateur.name === {json.dumps(utilisateur())}) {{ return; }}\n"
               "  throw({forbidden: 'lecture seule : seul le compte de todo écrit dans cette base'});\n"
               "}")
    return {"_id": DESIGN, "language": "javascript", "views": {nom: {"map": code} for nom, code in _VUES.items()},
            "validate_doc_update": valider, "todo": {"genere_par": "todo-cli"}}


def _meme_conception(actuel):
    voulu = document_conception()
    return isinstance(actuel, dict) and all(actuel.get(k) == voulu[k] for k in ("language", "views", "validate_doc_update"))


# ---------------------------------------------------------------------------------------------- commandes `todo couchdb …`
def _erreur(message, code, fmt="text"):
    journal.echec(code, detail=message)
    if fmt == "json":
        print(json.dumps({"ok": False, "error": message, "code": code}, indent=2, ensure_ascii=False))
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} CouchDB : {message}", file=sys.stderr)
    return False


def _prerequis(fmt="text"):
    """Vérifie que le connecteur est activé ; False (message affiché) sinon."""
    if actif():
        return True
    return _erreur("le connecteur est désactivé : todo config set couchdb.enabled true (ou TODO_COUCHDB_ENABLED=1)",
                   "couchdb_disabled", fmt)


def _client_todo():
    mdp = mot_de_passe()
    if not mdp:
        raise ErreurCouchDB(f"mot de passe du compte « {utilisateur()} » absent : TODO_COUCHDB_PASSWORD, ou réglage "
                            "couchdb.password_file (fichier lisible par vous seul)", "couchdb_no_password")
    return Client(utilisateur(), mdp)


def _client_admin():
    compte = administrateur()
    mdp = _demander(VAR_ADMIN, f"Mot de passe de l'administrateur CouchDB « {compte} »")
    if not mdp:
        raise ErreurCouchDB(f"mot de passe de l'administrateur « {compte} » absent : {VAR_ADMIN}, ou lancez la commande dans un "
                            "terminal pour le saisir (il n'est jamais enregistré)", "couchdb_no_admin_password")
    return Client(compte, mdp)


def _projets_et_decisions():
    return [(p, decision(p)) for p in config.projets()]


def collecter_etat(client):
    """État vu par le compte `todo` : serveur, session, et chaque projet local (décision, base, sécurité, vues)."""
    version, suffisante = version_serveur(client)
    _, session = client.get("/_session")
    contexte = (session or {}).get("userCtx") or {}
    projets = []
    for projet, choix in _projets_et_decisions():
        entree = {"project": projet, "decision": {"retenu": "included", "exclu": "excluded", "non retenu": "not_included"}[choix],
                  "database": nom_base(projet), "exists": None, "doc_count": None, "security": None, "design": None,
                  "error": None, "pending": None, "last_push": None}
        if choix == "retenu":
            entree["pending"], entree["last_push"] = retard(projet)
            try:
                statut, infos = client.get(_chemin(nom_base(projet)), attendus=(200, 404))
                entree["exists"] = statut == 200
                if statut == 200:
                    entree["doc_count"] = infos.get("doc_count")
                    _, sec = client.get(_chemin(nom_base(projet), "_security"))
                    entree["security"] = "ok" if securite_conforme(sec) else "differs"
                    statut, conception = client.get(_chemin(nom_base(projet)) + "/" + DESIGN, attendus=(200, 404))
                    entree["design"] = "missing" if statut == 404 else ("ok" if _meme_conception(conception) else "outdated")
            except ErreurCouchDB as e:
                if e.statut not in (401, 403):
                    raise
                entree["error"] = str(e)
        projets.append(entree)
    ici, attendue = machine_ici(), machine_attendue()
    return {"server": client.url, "version": version, "supported": suffisante, "username": contexte.get("name"),
            "roles": contexte.get("roles") or [], "machine": ici, "reference_machine": attendue or None,
            "is_reference": bool(attendue) and attendue == ici, "projects": projets}


def _texte_base(p):
    if p["decision"] != "included":
        return "-"
    if p["error"]:
        return "refusée"
    if not p["exists"]:
        return "absente"
    taches = (p["doc_count"] or 0) - (1 if p["design"] in ("ok", "outdated") else 0)   # sans le document de conception
    return f"présente ({taches} tâche(s))"


def commande_etat(fmt="text"):
    """`couchdb status` : connexion avec le compte `todo`, version, machine de référence, projets retenus et leurs bases."""
    if not _prerequis(fmt):
        return False
    try:
        with _client_todo() as client:
            etat = collecter_etat(client)
    except ErreurCouchDB as e:
        return _erreur(str(e), e.code, fmt)
    journal.informer("couchdb_status", serveur=etat["server"], version=etat["version"],
                     retenus=sum(1 for p in etat["projects"] if p["decision"] == "included"))
    if fmt == "json":
        print(json.dumps(etat, indent=2, ensure_ascii=False))
        return True
    libelles = {"included": "retenu", "excluded": "exclu", "not_included": "non retenu"}
    if fmt == "plain":
        imprimer_plain([[p["project"], libelles[p["decision"]], p["database"], _texte_base(p), p["security"] or "-"]
                        for p in etat["projects"]])
        return True
    print(f" ✅ CouchDB {etat['version']} répond : {etat['server']}, utilisateur « {etat['username'] or '?'} »"
          + (f" (rôles : {', '.join(etat['roles'])})" if etat["roles"] else "") + ".")
    if not etat["supported"]:
        print(f" {couleurs.CLR_DEL}⚠️  {_avertissement_version(etat['version'])}{couleurs.CLR_RESET}")
    if etat["is_reference"]:
        print(f" Machine de référence : oui (« {etat['machine']} »).")
    else:
        print(f" {couleurs.CLR_DEL}⚠️  Machine de référence : non — cette machine « {etat['machine']} », déclarée "
              f"« {etat['reference_machine'] or '(vide)'} » ([couchdb] machine).{couleurs.CLR_RESET}")
    print()
    conformite = {"ok": "conforme", "differs": "à revoir", None: "-"}
    vues = {"ok": "à jour", "outdated": "anciennes", "missing": "absentes", None: "-"}
    print(tableau(["Projet", "Réplication", "Base", "État", "Sécurité", "Vues", "Dernier envoi", "En attente"],
                  [[p["project"], libelles[p["decision"]], p["database"] if p["decision"] == "included" else "-",
                    _texte_base(p), conformite[p["security"]], vues[p["design"]],
                    (p["last_push"] or "jamais").replace("T", " ") if p["decision"] == "included" else "-",
                    "-" if p["decision"] != "included" or p["pending"] is None else (p["pending"] or "à jour")]
                   for p in etat["projects"]]))
    retenus = [p for p in etat["projects"] if p["decision"] == "included"]
    if not retenus:
        print(f"\n {couleurs.CLR_DIM}Aucun projet retenu : [couchdb] include est vide (ou tout est exclu). "
              f"Exemple : todo config set couchdb.include \"perso, travail-*\"{couleurs.CLR_RESET}")
    if any(p["exists"] is False or p["security"] == "differs" or p["design"] in ("missing", "outdated") for p in retenus):
        print(f"\n {couleurs.CLR_DIM}Bases absentes, sécurité ou vues à revoir : todo couchdb init (mot de passe de "
              f"l'administrateur demandé).{couleurs.CLR_RESET}")
    return True


# ---------------------------------------------------------------------------------------------- init
def _mot_de_passe_valide(url, nom, mdp):
    """Le compte accepte-t-il déjà ce mot de passe ? (`GET /_session` avec ses identifiants.)"""
    try:
        with Client(nom, mdp, url) as c:
            _, session = c.get("/_session")
    except ErreurCouchDB:
        return False
    return ((session or {}).get("userCtx") or {}).get("name") == nom


def _assurer_utilisateur(client, nom, role, mdp):
    """Crée ou complète `org.couchdb.user:<nom>` dans `_users` : « créé », « mis à jour » ou « inchangé ».
    Le mot de passe n'est changé que s'il est fourni (CouchDB le chiffre lui-même)."""
    chemin = _chemin("_users", f"org.couchdb.user:{nom}")
    statut, doc = client.get(chemin, attendus=(200, 404))
    if statut == 404:
        if (doc or {}).get("reason") == "Database does not exist.":
            raise ErreurCouchDB("la base _users n'existe pas : terminez la configuration de CouchDB (« single node setup » dans "
                                "Fauxton, ou PUT /_users)", "couchdb_no_users_db")
        if not mdp:
            raise ErreurCouchDB(f"le compte « {nom} » n'existe pas et aucun mot de passe n'est fourni pour le créer",
                                "couchdb_no_password")
        client.put(chemin, {"_id": f"org.couchdb.user:{nom}", "name": nom, "type": "user", "roles": [role], "password": mdp})
        return "créé"
    roles = list(doc.get("roles") or [])
    change = False
    if role not in roles:
        roles.append(role)
        change = True
    nouveau = dict(doc, roles=roles)
    if mdp and not _mot_de_passe_valide(client.url, nom, mdp):
        nouveau["password"] = mdp          # CouchDB remplace l'empreinte gardée dans le document par celle du nouveau mot de passe
        change = True
    if not change:
        return "inchangé"
    client.put(chemin, nouveau)
    return "mis à jour"


def _assurer_base(client, projet):
    """Base, sécurité et vues d'un projet : dictionnaire des résultats (« créée » / « existante », « écrite » / « conforme »…)."""
    base = _chemin(nom_base(projet))
    statut, _ = client.put(base, attendus=(201, 202, 412))
    resultat = {"project": projet, "database": nom_base(projet), "database_result": "créée" if statut in (201, 202) else "existante"}
    _, sec = client.get(base + "/_security")
    if securite_conforme(sec):
        resultat["security_result"] = "conforme"
    else:
        # On garde ce qui a été ajouté à la main (autres lecteurs), on ajoute ce qui manque. Le rôle `_admin` de la sécurité
        # par défaut d'une nouvelle base (« admin_only », CouchDB 3) est retiré : les administrateurs du serveur ont toujours
        # tous les droits, l'écrire ne sert à rien.
        voulue = securite()
        fusion = {}
        for partie in ("admins", "members"):
            a = (sec or {}).get(partie) or {}
            fusion[partie] = {cle: sorted((set(a.get(cle) or []) | set(voulue[partie][cle])) - {"_admin"})
                              for cle in ("names", "roles")}
        client.put(base + "/_security", fusion)
        resultat["security_result"] = "écrite"
    statut, actuel = client.get(base + "/" + DESIGN, attendus=(200, 404))
    if statut == 200 and _meme_conception(actuel):
        resultat["design_result"] = "à jour"
    else:
        doc = document_conception()
        if statut == 200:
            doc["_rev"] = actuel["_rev"]
        client.put(base + "/" + DESIGN, doc)
        resultat["design_result"] = "créées" if statut == 404 else "mises à jour"
    return resultat


def _plan(lecteur_):
    retenus = projets_retenus()
    return {"server": description(), "admin": administrateur(),
            "users": [{"name": utilisateur(), "role": ROLE_TODO}, {"name": lecteur_, "role": ROLE_LECTEUR}],
            "databases": [{"project": p, "database": nom_base(p)} for p in retenus],
            "security": securite(), "design": document_conception()}


def commande_initialiser(lecteur_=None, simulation=False, fmt="text"):
    """`couchdb init` : comptes `todo` et lecteur dans `_users`, base, sécurité et vues de chaque projet retenu (idempotent).
    Demande le mot de passe de l'administrateur du serveur. `--dry-run` : montre ce qui serait fait, sans requests ni serveur."""
    lecteur_ = lecteur_ or lecteur()
    if not _MOTIF_UTILISATEUR.match(lecteur_):
        return _erreur(f"nom de compte lecteur invalide : « {lecteur_} »", "invalid_parameter", fmt)
    if simulation:
        _afficher_plan(_plan(lecteur_), fmt)
        return True
    if not _prerequis(fmt):
        return False
    try:
        verifier_machine()
        mdp_todo = mot_de_passe()
        if not mdp_todo:
            raise ErreurCouchDB(f"mot de passe du compte « {utilisateur()} » absent : TODO_COUCHDB_PASSWORD ou "
                                "couchdb.password_file (c'est le mot de passe que `init` donne au compte)", "couchdb_no_password")
        with _client_admin() as client:
            version, suffisante = version_serveur(client)
            utilisateurs = [{"name": utilisateur(), "role": ROLE_TODO,
                             "result": _assurer_utilisateur(client, utilisateur(), ROLE_TODO, mdp_todo)}]
            _, doc_lecteur = client.get(_chemin("_users", f"org.couchdb.user:{lecteur_}"), attendus=(200, 404))
            mdp_lecteur = os.environ.get(VAR_LECTEUR, "")
            if not mdp_lecteur and not (doc_lecteur or {}).get("name"):
                mdp_lecteur = _demander(VAR_LECTEUR, f"Mot de passe à donner au compte lecteur « {lecteur_} »")
            utilisateurs.append({"name": lecteur_, "role": ROLE_LECTEUR,
                                 "result": _assurer_utilisateur(client, lecteur_, ROLE_LECTEUR, mdp_lecteur)})
            bases = [_assurer_base(client, p) for p in projets_retenus()]
            _, toutes = client.get("/_all_dbs")
            gardees = {b["database"] for b in bases}
            orphelines = sorted(b for b in (toutes or []) if b.startswith(prefixe()) and b not in gardees)
    except ErreurCouchDB as e:
        return _erreur(str(e), e.code, fmt)
    journal.informer("couchdb_init", serveur=client.url, version=version, bases=len(bases),
                     creees=sum(1 for b in bases if b["database_result"] == "créée"))
    resultat = {"ok": True, "server": client.url, "version": version, "supported": suffisante, "users": utilisateurs,
                "databases": bases, "orphans": orphelines}
    if fmt == "json":
        print(json.dumps(resultat, indent=2, ensure_ascii=False))
        return True
    if fmt == "plain":
        imprimer_plain([[b["project"], b["database"], b["database_result"], b["security_result"], b["design_result"]] for b in bases])
        return True
    print(f" CouchDB {version} sur {client.url} (administrateur « {administrateur()} »).")
    if not suffisante:
        print(f" {couleurs.CLR_DEL}⚠️  {_avertissement_version(version)}{couleurs.CLR_RESET}")
    print()
    print(tableau(["Compte", "Rôle", "Résultat"], [[u["name"], u["role"], u["result"]] for u in utilisateurs]))
    print()
    if bases:
        print(tableau(["Projet", "Base", "Base", "Sécurité", "Vues"],
                      [[b["project"], b["database"], b["database_result"], b["security_result"], b["design_result"]] for b in bases]))
    else:
        print(f" {couleurs.CLR_DIM}Aucun projet retenu : aucune base créée ([couchdb] include est vide).{couleurs.CLR_RESET}")
    if orphelines:
        print(f"\n {couleurs.CLR_DIM}Bases « {prefixe()}… » sans projet retenu (projet retiré ou renommé) : {', '.join(orphelines)}. "
              f"Elles sont gardées ; todo couchdb drop PROJET en supprime une.{couleurs.CLR_RESET}")
    print("\n ✅ Prêt. Le mot de passe de l'administrateur n'a pas été enregistré.")
    return True


def _afficher_plan(plan, fmt):
    if fmt == "json":
        print(json.dumps({"dry_run": True, **plan}, indent=2, ensure_ascii=False))
        return
    if fmt == "plain":
        imprimer_plain([[d["project"], d["database"]] for d in plan["databases"]])
        return
    print(f" Simulation : rien n'est envoyé. Serveur : {plan['server'] or '(couchdb.url vide)'} ; "
          f"administrateur « {plan['admin']} » (mot de passe demandé, jamais enregistré).\n")
    print(" Comptes créés ou complétés dans _users :")
    for u in plan["users"]:
        print(f"   {u['name']:<16} rôle {u['role']}")
    print("\n Bases (une par projet retenu) :")
    for d in plan["databases"]:
        print(f"   {d['database']:<24} projet {d['project']}")
    if not plan["databases"]:
        print(f"   {couleurs.CLR_DIM}aucune : [couchdb] include est vide{couleurs.CLR_RESET}")
    print("\n Sécurité de chaque base (_security) :")
    print("   " + json.dumps(plan["security"], ensure_ascii=False))
    print(f"\n Document {DESIGN} : vues {', '.join(plan['design']['views'])} ; écriture réservée à « {utilisateur()} » "
          "(validate_doc_update) :")
    for ligne in plan["design"]["validate_doc_update"].splitlines():
        print(f"   {ligne}")


# ---------------------------------------------------------------------------------------------- drop
def commande_supprimer(projet, oui=False, fmt="text"):
    """`couchdb drop PROJET` : supprime la base d'un projet qui n'est plus retenu (mot de passe de l'administrateur)."""
    try:
        config.valider_nom(projet)
    except ValueError as e:
        return _erreur(str(e), "invalid_project_name", fmt)
    if not _prerequis(fmt):
        return False
    if decision(projet) == "retenu":
        return _erreur(f"le projet « {projet} » est encore retenu ([couchdb] include) : retirez-le, ou ajoutez-le à "
                       "couchdb.exclude, avant de supprimer sa base", "couchdb_project_included", fmt)
    base = nom_base(projet)
    try:
        verifier_machine()
    except ErreurCouchDB as e:
        return _erreur(str(e), e.code, fmt)
    if not oui:
        if not (sys.stdin is not None and sys.stdin.isatty()):
            return _erreur(f"suppression de la base {base} : confirmez avec --yes", "confirmation_required", fmt)
        reponse = input(f" Supprimer la base CouchDB « {base} » et tous ses documents (irréversible) ? [o/N] ").strip().lower()
        if reponse not in ("o", "oui", "y", "yes"):
            print(" Abandon : rien n'a été supprimé.")
            return False
    try:
        with _client_admin() as client:
            statut, _ = client.requete("DELETE", _chemin(base), attendus=(200, 202, 404))
    except ErreurCouchDB as e:
        return _erreur(str(e), e.code, fmt)
    if statut == 404:
        return _erreur(f"la base {base} n'existe pas", "couchdb_no_database", fmt)
    journal.informer("couchdb_drop", base=base, projet=projet)
    if fmt == "json":
        print(json.dumps({"ok": True, "project": projet, "database": base, "deleted": True}, indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain([[projet, base, "supprimée"]])
    else:
        print(f" ✅ Base {base} supprimée.")
    return True


# ---------------------------------------------------------------------------------------------- push (4.72.0)
# Point de reprise d'un projet : `couchdb_<empreinte>.json` dans le dossier du projet (comme `sync_<empreinte>.json`), propre au
# couple (serveur, base) : changer d'adresse ou de préfixe repart de zéro.
#
#     {"url": "...", "database": "todo-perso", "last_seq": 42, "derniere": "2026-12-20T17:02:11",
#      "envoyes": {"<id>": [rev, origine, maj, "list"|"archive"]}}
#
# `envoyes` est ce que todo a écrit dans CouchDB (une suppression envoyée en retire la tâche) : une tâche dont la version et
# l'emplacement n'ont pas changé n'est jamais renvoyée. `last_seq` n'avance qu'une fois tout le projet envoyé sans erreur : après une coupure, on reprend au même point.

def fichier_point(projet, url=None):
    import hashlib
    url = (url or adresse()).rstrip("/")
    empreinte = hashlib.sha1(f"{url}\n{nom_base(projet)}".encode()).hexdigest()[:10]
    return os.path.join(config.dossier_du_projet(projet), f"couchdb_{empreinte}.json")


def lire_point(fichier):
    """Point de reprise, ou None s'il manque ou est abîmé (on relit alors tout)."""
    try:
        with open(fichier, encoding="utf-8") as f:
            brut = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(brut, dict) or not isinstance(brut.get("envoyes"), dict):
        return None
    seq = brut.get("last_seq")
    if not (isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0):
        return None
    envoyes = {}
    for i, v in brut["envoyes"].items():
        if not (isinstance(v, list) and len(v) == 4 and v[3] in ("list", "archive")):
            return None
        envoyes[i] = tuple(v)
    reussie = brut["derniere_reussie"] if "derniere_reussie" in brut else brut.get("derniere")     # point de la 4.72.0
    return {"last_seq": seq, "envoyes": envoyes, "derniere": brut.get("derniere"), "relire": bool(brut.get("relire")),
            "derniere_reussie": reussie if isinstance(reussie, str) else None}


def _ecrire_point(fichier, url, projet, last_seq, envoyes, relire=False, reussie=None):
    """`reussie` : date du dernier envoi complet (celle de maintenant si l'envoi a réussi, sinon la précédente)."""
    import time
    temporaire = f"{fichier}.tmp"
    maintenant = time.strftime("%Y-%m-%dT%H:%M:%S")
    with open(temporaire, "w", encoding="utf-8") as f:
        json.dump({"url": url.rstrip("/"), "database": nom_base(projet), "last_seq": last_seq, "relire": relire,
                   "derniere": maintenant, "derniere_reussie": maintenant if reussie is True else reussie,
                   "envoyes": {i: list(v) for i, v in sorted(envoyes.items()) if v and len(v) == 4}}, f, ensure_ascii=False, indent=1)
    os.replace(temporaire, fichier)


def _instantane(projet):
    """Ce qu'il faut du projet, lu sous un verrou partagé rendu aussitôt (le réseau ne retient jamais les écritures) :
    tâches de la liste et de l'archive, journal des changements (premier et dernier numéros, entrées)."""
    from . import changements, stockage, verrou
    precedent = config.projet()
    config.definir_projet(projet, "option")
    try:
        verrou.prendre_projets([projet], verrou.PARTAGE, reglages.obtenir("general", "lock_timeout"))
        try:
            dossier = config.dossier_du_projet(projet)
            return {"liste": {t["id"]: t for t in stockage._lire_taches()},
                    "archive": {t["id"]: t for t in stockage._lire_archive()},
                    "premiere": changements.premiere_sequence(dossier), "derniere": changements.derniere_sequence(dossier),
                    "entrees": changements.lire(0, dossier=dossier), "journal": bool(reglages.obtenir("changes", "enabled"))}
        finally:
            verrou.liberer()
    finally:
        config.definir_projet(precedent, "option")


def _signature(t, emplacement):
    return (*revision.lire(t), emplacement)


def _voulu(inst, identifiant):
    """`(signature, tâche, emplacement)` de ce que CouchDB doit avoir pour cette tâche ; `(None, None, None)` : à supprimer
    (supprimée, déplacée vers un autre projet, ou disparue)."""
    for emplacement, cle in (("list", "liste"), ("archive", "archive")):
        t = inst[cle].get(identifiant)
        if t is not None:
            return _signature(t, emplacement), t, emplacement
    return None, None, None


def document_tache(projet, t, emplacement, maintenant):
    tache = {k: v for k, v in t.items() if k != "projet"}
    rev, origine, maj = revision.lire(t)
    return {"_id": t["id"], "type": "task", "project": projet, "location": emplacement, "task": tache,
            "todo": {"rev": rev, "origine": origine, "maj": maj}, "exported_at": maintenant, "exported_by": machine_ici()}


def _a_relire(point, inst, complet):
    """Raison de tout comparer au lieu de suivre le journal (None : le journal suffit)."""
    if complet:
        return "full"
    if point is None:
        return "first"
    if not inst["journal"]:
        return "no_journal"
    if point["last_seq"] > inst["derniere"]:
        return "journal_reset"                         # journal recréé (projet restauré, déplacé…)
    if inst["premiere"] and point["last_seq"] < inst["premiere"] - 1:
        return "journal_purged"
    if point.get("relire"):
        return "incomplete"                            # la relecture précédente s'est arrêtée sur des erreurs
    if any(e.get("type") == "resync" for e in inst["entrees"] if e["seq"] > point["last_seq"]):
        return "resync"
    return None


def _candidats(point, inst, relecture):
    """Identifiants à examiner : ceux du journal depuis le point de reprise, ou tous (relecture)."""
    if relecture:
        return set(inst["liste"]) | set(inst["archive"]) | set((point or {}).get("envoyes") or {})
    return {e["id"] for e in inst["entrees"] if e["seq"] > point["last_seq"] and e.get("id")}


def _revs_couchdb(client, base, ids):
    """{id: (rev, supprimé)} de CouchDB pour `ids` (absents : pas de clé), par `POST /{db}/_all_docs` (`keys`)."""
    trouves = {}
    ids = sorted(ids)
    for i in range(0, len(ids), 500):
        _, r = client.requete("POST", _chemin(base, "_all_docs"), {"keys": ids[i:i + 500]}, attendus=(200,))
        for ligne in r.get("rows") or []:
            valeur = ligne.get("value") or {}
            if "error" not in ligne and valeur.get("rev"):
                trouves[ligne["key"]] = (valeur["rev"], bool(valeur.get("deleted")))
    return trouves


def _documents_couchdb(client, base):
    """{id: document} des tâches présentes dans CouchDB (lecture complète, pour `--full`)."""
    docs = {}
    _, r = client.requete("GET", _chemin(base, "_all_docs") + "?include_docs=true", attendus=(200,))
    for ligne in r.get("rows") or []:
        d = ligne.get("doc") or {}
        if not ligne.get("id", "").startswith("_design/") and d.get("type") == "task":
            docs[ligne["id"]] = d
    return docs


def _signature_doc(d):
    td = d.get("todo") or {}
    sig = (td.get("rev"), td.get("origine"), td.get("maj"), d.get("location"))
    return sig if all(x is not None for x in sig) else ("?",)


def _envoyer(client, base, docs, taille):
    """`_bulk_docs` par lots : (ids réussis, {id: raison} des échecs). Un conflit (le document a changé dans CouchDB entre la
    lecture des révisions et l'envoi) est retenté une fois avec la révision du moment."""
    reussis, echecs = {}, {}
    for i in range(0, len(docs), taille):
        lot = docs[i:i + taille]
        _, reponses = client.requete("POST", _chemin(base, "_bulk_docs"), {"docs": lot}, attendus=(201, 202))
        conflits = []
        for doc, rep in zip(lot, reponses or [], strict=False):
            if rep.get("ok") or (rep.get("rev") and not rep.get("error")):
                reussis[doc["_id"]] = True
            elif rep.get("error") == "conflict":
                conflits.append(doc)
            else:
                echecs[doc["_id"]] = f"{rep.get('error')} : {rep.get('reason') or ''}".rstrip(" :")
        if conflits:
            revs = _revs_couchdb(client, base, {d["_id"] for d in conflits})
            for d in conflits:
                rev = revs.get(d["_id"])
                if rev and not rev[1]:
                    d["_rev"] = rev[0]
                else:
                    d.pop("_rev", None)
            _, reponses = client.requete("POST", _chemin(base, "_bulk_docs"), {"docs": conflits}, attendus=(201, 202))
            for doc, rep in zip(conflits, reponses or [], strict=False):
                if rep.get("ok") or (rep.get("rev") and not rep.get("error")):
                    reussis[doc["_id"]] = True
                else:
                    echecs[doc["_id"]] = f"{rep.get('error')} : {rep.get('reason') or ''}".rstrip(" :")
    return reussis, echecs


_MOTIFS = {"full": "complète (--full)", "first": "premier envoi", "no_journal": "journal désactivé", "journal_reset": "journal recréé",
           "journal_purged": "journal purgé depuis", "resync": "base modifiée en bloc (import, restore, undo…)",
           "incomplete": "reprise d'une relecture interrompue"}


def pousser_projet(client, projet, complet=False, simulation=False):
    """Envoie un projet : dictionnaire de résultat. Une base absente ou refusée est une erreur de ce projet ; une panne du
    réseau ou du serveur lève ErreurCouchDB (les projets suivants échoueraient de même)."""
    base = nom_base(projet)
    resultat = {"project": projet, "database": base, "mode": "incremental", "reason": None, "sent": 0, "deleted": 0,
                "unchanged": 0, "errors": {}, "last_seq": None, "pending": 0, "ok": True}
    fichier = fichier_point(projet, client.url if client else None)
    point = lire_point(fichier)
    inst = _instantane(projet)
    resultat["last_seq"] = inst["derniere"]
    raison = _a_relire(point, inst, complet)
    if raison is not None:
        resultat["mode"], resultat["reason"] = "full_read", raison
    try:
        return _pousser(client, projet, base, fichier, point, inst, raison, simulation, resultat)
    except ErreurCouchDB as e:
        if e.statut == 404:
            return _base_absente(resultat)
        if e.statut in (401, 403):
            resultat.update(ok=False, errors={"*": str(e)})
            return resultat
        raise


def _pousser(client, projet, base, fichier, point, inst, raison, simulation, resultat):
    import time
    if client is not None:
        client.get(_chemin(base))                   # la base existe-t-elle encore ? (404 → « lancez todo couchdb init »)
    envoyes = dict((point or {}).get("envoyes") or {})
    candidats = _candidats(point, inst, raison is not None)
    if raison == "full":
        # --full : on ne se fie qu'à ce que CouchDB contient vraiment (base vidée, modifiée à la main, point de reprise perdu…).
        couchdb = _documents_couchdb(client, base)
        candidats |= set(couchdb)
        envoyes = {i: _signature_doc(d) for i, d in couchdb.items()}
    a_ecrire, a_supprimer = {}, set()
    for i in sorted(candidats):
        signature, t, emplacement = _voulu(inst, i)
        deja = envoyes.get(i)
        if signature is None:
            if deja is None:
                resultat["unchanged"] += 1          # jamais envoyée, ou suppression déjà faite
            else:
                a_supprimer.add(i)
        elif deja == signature:
            resultat["unchanged"] += 1
        else:
            a_ecrire[i] = (t, emplacement, signature)
    if simulation:
        resultat.update(sent=len(a_ecrire), deleted=len(a_supprimer), would_send=sorted(a_ecrire), would_delete=sorted(a_supprimer),
                        pending=max(0, inst["derniere"] - (point or {}).get("last_seq", 0)))
        return resultat
    if a_ecrire or a_supprimer:
        revs = _revs_couchdb(client, base, set(a_ecrire) | a_supprimer)
        maintenant = time.strftime("%Y-%m-%dT%H:%M:%S")
        docs = []
        for i, (t, emplacement, _) in a_ecrire.items():
            doc = document_tache(projet, t, emplacement, maintenant)
            if i in revs and not revs[i][1]:
                doc["_rev"] = revs[i][0]
            docs.append(doc)
        supprimes = []
        for i in sorted(a_supprimer):
            if i in revs and not revs[i][1]:
                docs.append({"_id": i, "_rev": revs[i][0], "_deleted": True})
                supprimes.append(i)
            else:
                envoyes.pop(i, None)                 # déjà absente de CouchDB : rien à envoyer
                resultat["unchanged"] += 1
        reussis, echecs = _envoyer(client, base, docs, reglages.obtenir("couchdb", "batch"))
        for i, (_, _, signature) in a_ecrire.items():
            if i in reussis:
                envoyes[i] = signature
                resultat["sent"] += 1
        for i in supprimes:
            if i in reussis:
                envoyes.pop(i, None)
                resultat["deleted"] += 1
        resultat["errors"] = echecs
    resultat["ok"] = not resultat["errors"]
    nouveau_seq = inst["derniere"] if resultat["ok"] else (point or {}).get("last_seq", 0)
    _ecrire_point(fichier, client.url, projet, nouveau_seq, envoyes, relire=raison is not None and not resultat["ok"],
                  reussie=True if resultat["ok"] else (point or {}).get("derniere_reussie"))
    resultat["pending"] = max(0, inst["derniere"] - nouveau_seq)
    return resultat


def _base_absente(resultat):
    resultat.update(ok=False, missing=True,
                    errors={"*": f"la base {resultat['database']} n'existe pas dans CouchDB : lancez todo couchdb init "
                                 "(mot de passe de l'administrateur)"})
    return resultat


def retard(projet):
    """`(entrées du journal non envoyées ou None si jamais envoyé, date du dernier envoi complet ou None)`, sans réseau."""
    from . import changements
    try:
        point = lire_point(fichier_point(projet))
    except ErreurCouchDB:
        return None, None
    if point is None:
        return None, None
    derniere = changements.derniere_sequence(config.dossier_du_projet(projet))
    return max(0, derniere - point["last_seq"]), point.get("derniere_reussie")


def fraicheur(projets=None, maintenant=None):
    """Âge du dernier envoi complet, sans réseau : `{"oldest": ISO|None, "hours": float|None, "stale": bool, "projects": {...}}`
    pour les projets retenus (ou `projets`). `oldest` est le plus ancien des derniers envois (un projet jamais envoyé compte
    comme infiniment ancien : `hours` None) ; `stale` vrai au-delà de `[couchdb] stale_after` heures (0 : jamais)."""
    from datetime import datetime
    maintenant = maintenant or datetime.now()
    projets = projets_retenus() if projets is None else projets
    par_projet, ages = {}, []
    for p in projets:
        _, quand = retard(p)
        try:
            age = (maintenant - datetime.fromisoformat(quand)).total_seconds() / 3600 if quand else None
        except ValueError:
            age = None
        par_projet[p] = {"last_push": quand, "hours": round(age, 2) if age is not None else None}
        ages.append((age, quand))
    if not ages:
        return {"oldest": None, "hours": None, "stale": False, "projects": {}}
    jamais = [a for a in ages if a[0] is None]
    age, quand = jamais[0] if jamais else max(ages, key=lambda a: a[0])
    limite = reglages.obtenir("couchdb", "stale_after")
    return {"oldest": quand, "hours": round(age, 2) if age is not None else None,
            "stale": bool(limite) and (age is None or age > limite), "projects": par_projet}


def commande_pousser(projets=None, complet=False, simulation=False, fmt="text"):
    """`couchdb push [PROJET…] [--full] [--dry-run]` : envoie les tâches changées des projets retenus (ou de ceux nommés)."""
    if not _prerequis(fmt):
        return False
    retenus = projets_retenus()
    if projets:
        for p in projets:
            try:
                config.valider_nom(p)
            except ValueError as e:
                return _erreur(str(e), "invalid_project_name", fmt)
            if not config.existe(p):
                return _erreur(f"projet inconnu : « {p} »", "unknown_project", fmt)
            if decision(p) != "retenu":
                return _erreur(f"le projet « {p} » n'est pas retenu pour CouchDB ([couchdb] include / exclude)",
                               "couchdb_project_not_included", fmt)
        cibles = [p for p in retenus if p in projets]
    else:
        cibles = retenus
    try:
        verifier_machine()
    except ErreurCouchDB as e:
        return _erreur(str(e), e.code, fmt)
    if not cibles:
        if fmt == "json":
            print(json.dumps({"ok": True, "projects": []}, indent=2, ensure_ascii=False))
        elif fmt != "plain":
            print(f" {couleurs.CLR_DIM}Aucun projet retenu : [couchdb] include est vide (ou tout est exclu).{couleurs.CLR_RESET}")
        return True
    resultats = []
    try:
        if simulation and not complet:
            client = None
            adresse()
            resultats = [pousser_projet(None, p, complet, True) for p in cibles]
        else:
            with _client_todo() as client:
                resultats = [pousser_projet(client, p, complet, simulation) for p in cibles]
    except ErreurCouchDB as e:
        return _erreur(str(e), e.code, fmt)
    ok = all(r["ok"] for r in resultats)
    journal.informer("couchdb_push", projets=len(resultats), envoyees=sum(r["sent"] for r in resultats),
                     supprimees=sum(r["deleted"] for r in resultats), erreurs=sum(len(r["errors"]) for r in resultats),
                     simulation=simulation)
    if not ok:
        journal.echec("couchdb_push_errors", detail="; ".join(f"{r['project']}: {len(r['errors'])}" for r in resultats if not r["ok"]))
    if fmt == "json":
        print(json.dumps({"ok": ok, "dry_run": simulation, "projects": resultats}, indent=2, ensure_ascii=False))
        return ok
    if fmt == "plain":
        imprimer_plain([[r["project"], r["database"], r["mode"], r["sent"], r["deleted"], r["unchanged"], len(r["errors"])]
                        for r in resultats])
        return ok
    if simulation:
        print(" Simulation : rien n'est envoyé.\n")
    modes = {"incremental": "journal"}
    print(tableau(["Projet", "Base", "Lecture", "Envoyées", "Supprimées", "Inchangées", "Erreurs"],
                  [[r["project"], r["database"], modes.get(r["mode"], _MOTIFS.get(r["reason"], r["reason"] or "")),
                    r["sent"], r["deleted"], r["unchanged"], len(r["errors"]) or "-"] for r in resultats]))
    for r in resultats:
        for i, raison in list(r["errors"].items())[:5]:
            cible = r["database"] if i == "*" else f"{r['project']} {i[:8]}"
            print(f" {couleurs.CLR_DEL}❌ {cible} : {raison}{couleurs.CLR_RESET}", file=sys.stderr)
        if len(r["errors"]) > 5:
            print(f" {couleurs.CLR_DEL}… et {len(r['errors']) - 5} autre(s) erreur(s) pour {r['project']}.{couleurs.CLR_RESET}",
                  file=sys.stderr)
    if not ok:
        print(f"\n {couleurs.CLR_DIM}Les projets en erreur reprendront au même point au prochain envoi.{couleurs.CLR_RESET}")
    return ok


# ---------------------------------------------------------------------------------------------- sans connexion
def resume_etat():
    """Pour `admin status` et la page Système : sans se connecter (la page ne doit pas attendre le serveur)."""
    if not actif():
        return {"actif": False, "serveur": "", "machine_reference": None, "projets": [], "dernier_envoi": None,
                "heures": None, "ancien": False}
    attendue = machine_attendue()
    f = fraicheur()
    return {"actif": True, "serveur": description(), "machine_reference": bool(attendue) and attendue == machine_ici(),
            "projets": projets_retenus(), "dernier_envoi": f["oldest"], "heures": f["hours"], "ancien": f["stale"]}


def constats_diagnostic():
    """Problèmes de configuration visibles sans se connecter : [(code, message)] ; rien si le connecteur est désactivé.
    `todo couchdb status` se connecte, lui."""
    if not actif():
        return []
    resultats = []
    try:
        requests_()
    except ErreurCouchDB as e:
        resultats.append((e.code, str(e)))
    try:
        adresse()
    except ErreurCouchDB as e:
        resultats.append((e.code, str(e)))
    valeur = reglages.obtenir("couchdb", "db_prefix").strip()
    if not _MOTIF_PREFIXE.match(valeur):
        resultats.append(("invalid_couchdb_prefix", f"[couchdb] db_prefix « {valeur} » invalide pour CouchDB (une minuscule "
                                                    f"d'abord, puis minuscules, chiffres, - et _) ; « {PREFIXE_DEFAUT} » est utilisé"))
    try:
        if not mot_de_passe():
            resultats.append(("couchdb_no_password", f"mot de passe du compte « {utilisateur()} » absent "
                                                     "(TODO_COUCHDB_PASSWORD ou couchdb.password_file)"))
    except ErreurCouchDB as e:
        resultats.append((e.code, str(e)))
    try:
        verifier_machine()
    except ErreurCouchDB as e:
        resultats.append((e.code, str(e)))
    if not projets_retenus():
        resultats.append(("couchdb_no_project", "aucun projet retenu : [couchdb] include est vide ou tout est exclu"))
    return resultats
