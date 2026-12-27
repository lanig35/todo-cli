"""API REST de todo-cli (Flask) : `todo serve`.

Le serveur ne touche pas à la base : chaque requête lance le CLI dans un sous-processus avec `--format json` et en
renvoie le résultat. Les verrous, les hooks (y compris « avant »), la journalisation, l'archivage automatique, `undo`
et les sauvegardes se comportent donc exactement comme en ligne de commande.

Flask est une dépendance optionnelle (`pip install flask`, ou `pip install 'todo-cli[server]'`) : le reste du programme
n'en a pas besoin, ce module n'est importé que par `todo serve`.

Sécurité : un jeton est obligatoire (`[server] token` ou TODO_SERVER_TOKEN), envoyé dans `Authorization: Bearer …` ;
seul `GET /api/v1/health` en est dispensé. Un second jeton facultatif, `[server] read_token`, ne permet que les lectures (GET) :
toute écriture est refusée (403 `read_only_token`). Chaque réponse authentifiée porte `X-Todo-Access: full` ou `read` (4.84.0) : le niveau du
jeton utilisé, pour qu'un client (la TUI) sache dès sa première lecture s'il pourra écrire. L'en-tête facultatif `X-Todo-Via: mcp` (minuscules, chiffres, - et _) indique
quel client écrit : il est transmis au CLI (TODO_VIA) et noté dans l'historique des tâches et le journal. Aucune requête n'est interprétée par un shell : le sous-processus reçoit une
liste d'arguments, les valeurs prennent la forme `--option=valeur` (une valeur ne peut jamais passer pour une option) et
les identifiants et noms de projet sont validés.
"""
import contextlib
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote

from . import __version__, changements, config, metriques, synchro, tombes

PREFIXE = "/api/v1"
_RE_ID = re.compile(r"^[0-9a-fA-F-]{1,36}$")
_RE_VIA = re.compile(r"^[a-z][a-z0-9_-]{0,19}$")
_LECTURES = ("GET", "HEAD", "OPTIONS")
LONGUEUR_APERCU = 2000          # GET /parse : texte analysé au plus (un titre fait 500 caractères au plus dans le web)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_PROGRAMME = "from todo_cli.cli import executer; executer()"

# Paramètres de filtre de GET /tasks (et de /next, /agenda pour ceux qui y existent) -> option du CLI
_FILTRES_VALEUR = ("status", "search", "search_in", "tag", "any_tag", "not_tag", "prio", "not_prio", "created_after",
                   "created_before", "done_after", "done_before", "due_before", "due_after", "sort", "limit", "start", "steps", "state")
_FILTRES_BOOLEENS = ("no_tag", "overdue", "today", "no_due", "blocked", "ready", "started", "was_started", "not_started", "recurring",
                     "no_recurring", "has_notes", "no_notes", "has_files", "no_files", "waiting", "with_waiting", "all_projects")
PAS_SURVEILLANCE = changements.PAS_SURVEILLANCE      # secondes entre deux regards sur le journal (long polling)
_ENTIERS = ("limit", "start", "days", "n")

# Champs d'une tâche acceptés en entrée (mêmes noms qu'en sortie) -> option de `add` / `task edit`
_CHAMPS_AJOUT = {"description": "desc", "priorite": "prio", "date_echeance": "due", "date_debut": "wait", "recurrence": "repeat"}
_CHAMPS_MODIF = {"titre": "title", "description": "desc", "priorite": "prio", "date_echeance": "due", "date_debut": "wait",
                 "recurrence": "repeat"}
_ACTIONS = ("done", "undone", "start", "unstart", "pause", "resume", "cancel", "postpone", "move")

# Raison technique du journal -> statut HTTP (les raisons absentes valent 400)
_STATUT_ERREUR = {"unknown_id": 404, "unknown_project": 404, "invalid_target_project": 404, "ambiguous_id": 409, "duplicate_id": 409,
                  "db_locked": 503, "dependency_cycle": 409, "hook_refused": 409, "hook_timeout": 409,
                  "hook_unavailable": 409, "hook_invalid": 409, "hook_error": 409, "not_done": 409,
                  "next_occurrence_done": 409, "postpone_done_task": 409, "start_done_task": 409, "invalid_step_number": 404,
                  "open_steps": 409, "confirmation_required": 409, "no_history": 409, "no_previous_version": 409, "unknown_version": 404,
                  "task_cancelled": 409, "task_done": 409, "not_started": 409, "not_paused": 409, "invalid_entry_number": 404,
                  "invalid_note_number": 404, "project_exists": 409, "reserved_project": 409, "current_project": 409,
                  "project_not_empty": 409, "project_error": 500}
_STATUT_422 = ("invalid_date", "invalid_priority", "invalid_repeat", "invalid_duration", "empty_title", "empty_note",
               "note_too_long", "recurrence_needs_due", "wait_after_due", "date_out_of_range", "invalid_combination",
               "nothing_to_edit", "empty_id", "invalid_project_name", "too_many_lines", "no_input", "empty_step", "step_too_long",
               "too_many_steps", "invalid_step_position", "missing_duration", "invalid_description", "selection_required")


_SWAGGER = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.17.14/"
_SWAGGER_CSS, _SWAGGER_JS = _SWAGGER + "swagger-ui.css", _SWAGGER + "swagger-ui-bundle.js"
_SWAGGER_CSS_SRI = "sha384-wxLW6kwyHktdDGr6Pv1zgm/VGJh99lfUbzSn6HNHBENZlCN7W602k9VkGdxuFvPn"
_SWAGGER_JS_SRI = "sha384-wmyclcVGX/WhUkdkATwhaK1X1JtiNrr2EoYJ+diV3vj4v6OC5yCeSu+yW13SYJep"
_PAGE_SWAGGER = """<!doctype html>
<html lang="fr">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>todo-cli · API (Swagger UI)</title>
  <link rel="stylesheet" href="{css}" integrity="{css_sri}" crossorigin="anonymous">
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="{js}" integrity="{js_sri}" crossorigin="anonymous"></script>
  <script src="{init}"></script>
</body>
</html>
"""


class ErreurApi(Exception):
    """Erreur renvoyée telle quelle au client : {"error": {"code", "message"}}."""

    def __init__(self, statut, code, message, **extra):
        super().__init__(message)
        self.statut, self.code, self.message, self.extra = statut, code, message, extra


def nettoyer(texte):
    """Message du CLI sans couleurs ni pictogrammes de tête."""
    texte = _ANSI.sub("", texte or "").strip()
    return re.sub(r"^[^\w'\"`(]+", "", texte.splitlines()[0] if texte else "").strip() or "erreur"


def classer_echec(code, stderr):
    """(statut HTTP, raison) d'une commande de lecture qui a échoué (sans JSON d'erreur)."""
    texte = nettoyer(stderr)
    if code == 2:
        return 400, "usage"
    if "Aucun identifiant" in texte or "liste est vide" in texte:
        return 404, "unknown_id"
    if "n'existe pas" in texte or "introuvable" in texte:
        return 404, "not_found"
    if "n'est plus conservé" in texte:
        return 410, "changes_gone"
    if "verrou" in texte.lower():
        return 503, "db_locked"
    return 400, "bad_request"


_RE_MOT_COMMANDE = re.compile(r"^[a-z][a-z-]*$")
_RE_IDENTIFIANT = re.compile(r"^[0-9a-f-]{6,}$")


def nom_commande(mots):
    """Nom d'une commande pour Server-Timing et le journal : ses deux premiers mots-clés, jamais ses arguments
    (identifiant, titre, nom de vue…), pour ne rien révéler du contenu des tâches."""
    noms = [m for m in mots if isinstance(m, str) and _RE_MOT_COMMANDE.match(m) and not _RE_IDENTIFIANT.match(m)]
    return " ".join(noms[:2]) or "todo"


def etag_de(tache):
    """Empreinte d'une tâche (valeur de l'en-tête ETag, guillemets compris)."""
    contenu = json.dumps(tache, sort_keys=True, ensure_ascii=False).encode()
    return '"' + hashlib.sha256(contenu).hexdigest()[:16] + '"'


class Moteur:
    """Lance le CLI dans un sous-processus ; les écritures sont sérialisées (un seul verrou, côté serveur)."""

    def __init__(self, delai=30):
        self.delai = delai
        self.contexte = threading.local()           # par requête : `via`, le client qui écrit (en-tête X-Todo-Via)
        self.ecriture = metriques.VerrouEcriture(self.contexte)   # un seul écrivain ; mesure l'attente (4.75.0)
        self.mesure = None                          # MetriquesServeur de l'application, ou None (Moteur seul, tests)
        racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.env = {k: v for k, v in os.environ.items() if k not in ("TODO_SERVER_TOKEN", "TODO_FORMAT", "TODO_PROJECT")}
        self.programme = f"import sys; sys.path.insert(0, {racine!r}); sys.argv[0] = 'todo'; {_PROGRAMME}"
        self.env["NO_COLOR"] = "1"
        self.env.pop("TODO_VIA", None)

    def lancer(self, mots, projet=None, options=(), positionnels=(), fin=(), entree=None, delai=None):
        """Exécute `todo <mots> [--project=P] [options] -- positionnels` ; retourne (code, stdout, stderr).

        `fin` : arguments laissés tels quels après tout le reste (nom de vue et son `--format=json`).
        `entree` : texte envoyé sur l'entrée standard du CLI (capture `inbox add` en lot) ; sinon l'entrée est fermée.
        """
        argv = [*mots, "--color=never"]
        if not fin:
            argv.append("--format=json")
        if projet:
            argv.append(f"--project={projet}")
        argv += list(options)
        if positionnels:
            argv += ["--", *positionnels]
        argv += list(fin)
        via = getattr(self.contexte, "via", None)
        debut = time.perf_counter()
        try:
            r = subprocess.run([sys.executable, "-c", self.programme, *argv], capture_output=True, text=True, timeout=delai or self.delai,
                               env={**self.env, "TODO_VIA": via} if via else self.env, **({"input": entree} if entree is not None else {"stdin": subprocess.DEVNULL}))
        except subprocess.TimeoutExpired:
            self._mesurer(mots, debut)
            self._echec("timeout")
            raise ErreurApi(504, "timeout", f"la commande a dépassé {delai or self.delai} s") from None
        self._mesurer(mots, debut)
        return r.returncode, r.stdout, r.stderr

    def _mesurer(self, mots, debut):
        """Note la durée d'un appel pour la requête en cours (Server-Timing, journal) et dans les métriques (/metrics)."""
        duree = time.perf_counter() - debut
        mesures = getattr(self.contexte, "mesures", None)
        if mesures is not None:
            mesures.append((nom_commande(mots), duree * 1000))
        if self.mesure is not None:
            mode = "write" if getattr(self.contexte, "en_ecriture", False) else "read"
            self.mesure.appels.observe(duree, nom_commande(mots), mode)

    def _echec(self, raison):
        if self.mesure is not None:
            self.mesure.echecs.inc(raison)

    def json(self, mots, projet=None, options=(), positionnels=(), fin=()):
        """Lecture : le JSON de la commande, ou ErreurApi."""
        code, sortie, erreur = self.lancer(mots, projet, options, positionnels, fin)
        if code != 0:
            erreur = erreur or sortie                  # certains messages (liste vide) partent sur stdout
            statut, raison = classer_echec(code, erreur)
            self._echec(raison)
            raise ErreurApi(statut, raison, nettoyer(erreur))
        try:
            return json.loads(sortie)
        except ValueError:
            self._echec("bad_output")
            raise ErreurApi(500, "bad_output", "sortie du CLI illisible") from None

    def ecrire(self, mots, projet=None, options=(), positionnels=(), entree=None):
        """Écriture : (JSON d'écriture du CLI) ou ErreurApi ; à appeler sous `self.ecriture`."""
        code, sortie, erreur = self.lancer(mots, projet, options, positionnels, entree=entree)
        try:
            resultat = json.loads(sortie)
        except ValueError:
            resultat = None
        if code == 0 and isinstance(resultat, dict):
            return resultat
        if isinstance(resultat, dict) and resultat.get("errors"):
            raison = resultat["errors"][0]
            statut = _STATUT_ERREUR.get(raison, 422 if raison in _STATUT_422 else 400)
            self._echec(raison)
            raise ErreurApi(statut, raison, nettoyer(erreur), result=resultat)
        erreur = erreur or sortie
        statut, raison = classer_echec(code, erreur)
        self._echec(raison)
        raise ErreurApi(statut, raison, nettoyer(erreur))


_ACTIONS_LOT = {                                             # POST /tasks/bulk (4.86.0) : action -> commande du CLI (comme le web)
    "done": ["done"], "undone": ["task", "undone"], "start": ["task", "start"], "unstart": ["task", "unstart"],
    "pause": ["task", "pause"], "resume": ["task", "resume"], "cancel": ["task", "cancel"], "postpone": ["task", "postpone"],
    "prio": ["task", "edit"], "add_tag": ["task", "edit"], "remove_tag": ["task", "edit"], "move": ["task", "move"],
    "remove": ["task", "remove"], "clear": ["inbox", "clear"],
}
MAX_LOT = 500                                                # tâches au plus par appel (comme le web)


def _liste(valeur, nom):
    """Liste de chaînes (ou chaîne séparée par des virgules) -> 'a,b'."""
    if isinstance(valeur, str):
        valeur = [v for v in valeur.split(",") if v.strip()]
    if not isinstance(valeur, list) or not all(isinstance(v, str) for v in valeur):
        raise ErreurApi(400, "invalid_body", f"« {nom} » doit être une liste de chaînes")
    return ",".join(v.strip() for v in valeur)


def _texte(valeur, nom):
    if not isinstance(valeur, str):
        raise ErreurApi(400, "invalid_body", f"« {nom} » doit être une chaîne")
    return valeur


def options_ajout(corps):
    """(titre, options) de `add` d'après le corps JSON."""
    inconnus = set(corps) - {"titre", "description", "priorite", "date_echeance", "date_debut", "recurrence", "tags", "apres", "saisie_rapide", "etapes",
                             "estimation"}
    if inconnus:
        raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(inconnus))}")
    titre = corps.get("titre")
    if not isinstance(titre, str) or not titre.strip():
        raise ErreurApi(422, "empty_title", "« titre » est obligatoire")
    options = [] if corps.get("saisie_rapide") else ["--literal"]
    for champ, option in _CHAMPS_AJOUT.items():
        if corps.get(champ) is not None:
            options.append(f"--{option}={_texte(corps[champ], champ)}")
    for champ, option in (("tags", "tags"), ("apres", "after")):
        if corps.get(champ):
            options.append(f"--{option}={_liste(corps[champ], champ)}")
    options += [f"--step={texte}" for texte in _etapes(corps.get("etapes", []), "etapes")]
    if corps.get("estimation") is not None:
        options.append(f"--estimate={duree(corps['estimation'], 'estimation')}")
    return titre, options


def duree(valeur, nom, zero=False):
    """Durée du corps JSON -> texte du CLI : un entier (minutes) ou un texte du CLI (`45m`, `2h`, `1h30`)."""
    if isinstance(valeur, bool) or not isinstance(valeur, (int, str)):
        raise ErreurApi(400, "invalid_body", f"« {nom} » doit être un nombre de minutes ou une durée (45m, 2h, 1h30)")
    if isinstance(valeur, int):
        if valeur < (0 if zero else 1) or valeur > 60000:
            raise ErreurApi(422, "invalid_duration", f"« {nom} » : de {0 if zero else 1} à 60000 minutes")
        return f"{valeur}m"
    return valeur


def _etapes(valeur, nom):
    """Liste de textes d'étapes (une ligne chacun) d'après le corps JSON."""
    if not isinstance(valeur, list) or not all(isinstance(v, str) for v in valeur):
        raise ErreurApi(400, "invalid_body", f"« {nom} » doit être une liste de chaînes")
    if any("\n" in v or "\r" in v for v in valeur):
        raise ErreurApi(422, "invalid_combination", f"« {nom} » : une étape tient sur une seule ligne")
    return valeur


def options_capture(corps):
    """(texte, options) de `inbox add` d'après le corps JSON : le texte passe sur l'entrée standard (une ligne = une tâche)."""
    inconnus = set(corps) - {"texte", "saisie_rapide", "doublons"}
    if inconnus:
        raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(inconnus))}")
    texte = corps.get("texte")
    if not isinstance(texte, str) or not texte.strip():
        raise ErreurApi(422, "empty_title", "« texte » est obligatoire")
    for champ in ("saisie_rapide", "doublons"):
        if champ in corps and not isinstance(corps[champ], bool):
            raise ErreurApi(400, "invalid_body", f"« {champ} » doit être un booléen")
    options = [] if corps.get("saisie_rapide", True) else ["--literal"]
    if corps.get("doublons"):
        options.append("--keep-duplicates")
    return texte if texte.endswith("\n") else texte + "\n", options


def options_modification(corps):
    """Options de `task edit` d'après le corps JSON (null = supprimer, quand le CLI le permet)."""
    inconnus = set(corps) - set(_CHAMPS_MODIF) - {"tags", "apres", "ajouter_tags", "retirer_tags", "note", "estimation"}
    if inconnus:
        raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(inconnus))}")
    options = []
    for champ, option in _CHAMPS_MODIF.items():
        if champ in corps:
            valeur = corps[champ]
            if valeur is None and champ in ("date_echeance", "date_debut", "recurrence"):
                valeur = "none"
            elif valeur is None:
                raise ErreurApi(400, "invalid_body", f"« {champ} » ne peut pas être null")
            options.append(f"--{option}={_texte(valeur, champ)}")
    if "tags" in corps:
        options.append(f"--tags={_liste(corps['tags'] or [], 'tags')}")
    if "apres" in corps:
        options.append(f"--after={_liste(corps['apres'] or [], 'apres') or 'none'}")
    for champ, option in (("ajouter_tags", "add-tag"), ("retirer_tags", "remove-tag")):
        if corps.get(champ):
            options.append(f"--{option}={_liste(corps[champ], champ)}")
    if corps.get("note"):
        options.append(f"--note={_texte(corps['note'], 'note')}")
    if "estimation" in corps:
        options.append(f"--estimate={'none' if corps['estimation'] is None else duree(corps['estimation'], 'estimation')}")
    return options


def options_requete(args, valeurs, booleens, extras=()):
    """Options du CLI d'après la chaîne de requête ; un paramètre inconnu est refusé (400)."""
    connus = set(valeurs) | set(booleens) | set(extras) | {"project"}
    inconnus = set(args) - connus
    if inconnus:
        raise ErreurApi(400, "unknown_parameter", f"paramètre(s) inconnu(s) : {', '.join(sorted(inconnus))}")
    options = []
    for nom in valeurs:
        if nom in args:
            valeur = args[nom]
            if nom in _ENTIERS and not valeur.isdigit():
                raise ErreurApi(400, "invalid_parameter", f"« {nom} » doit être un entier")
            options.append(f"--{nom.replace('_', '-')}={valeur}")
    for nom in booleens:
        if args.get(nom, "").lower() in ("1", "true", "yes", "oui", "on", ""):
            if nom in args:
                options.append(f"--{nom.replace('_', '-')}")
        elif args.get(nom, "").lower() not in ("0", "false", "no", "non", "off"):
            raise ErreurApi(400, "invalid_parameter", f"« {nom} » doit valoir true ou false")
    return options


def creer_application(token=None, delai=None, taille_max=None, web=None, jeton_lecture=None, timing=None):
    """Application Flask. Sans argument, lit les réglages `[server]` (utilisable par gunicorn : `todo_cli.serveur:creer_application()`)."""
    try:
        from flask import Flask, Response, jsonify, make_response, request, session
    except ImportError:
        raise RuntimeError("Flask n'est pas installé : pip install flask (ou pip install 'todo-cli[server]')") from None
    from . import journal, reglages
    token = token if token is not None else reglages.obtenir("server", "token")
    if not token:
        raise RuntimeError("aucun jeton : définir [server] token (todo config set server.token …) ou TODO_SERVER_TOKEN")
    jeton_lecture = reglages.obtenir("server", "read_token") if jeton_lecture is None else jeton_lecture
    if jeton_lecture and hmac.compare_digest(jeton_lecture.encode(), token.encode()):
        raise RuntimeError("[server] read_token doit être différent de [server] token")
    delai = delai or reglages.obtenir("server", "timeout")
    taille_max = taille_max or reglages.obtenir("server", "max_body")
    web = reglages.obtenir("server", "web") if web is None else web
    derriere_proxy = reglages.obtenir("server", "proxy")
    timing = reglages.obtenir("server", "timing") if timing is None else timing
    journal.initialiser()
    journal.definir_commande("serve")

    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.json.sort_keys = False
    app.config["MAX_CONTENT_LENGTH"] = taille_max
    if derriere_proxy:
        # Proxy HTTPS de confiance (nginx, Caddy…) : schéma, hôte et adresse viennent de X-Forwarded-*, le cookie est « Secure »
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
        app.config["SESSION_COOKIE_SECURE"] = True
    moteur = Moteur(delai)
    app.extensions["todo_moteur"] = moteur
    limiteur = None
    if reglages.obtenir("redis", "enabled") and reglages.obtenir("redis", "login_limit") > 0:
        from . import redis_todo                     # redis-py importé une fois, au démarrage du serveur
        limiteur = redis_todo.limiteur_connexions()
    app.extensions["todo_limiteur"] = limiteur
    demarrage = time.time()          # pour GET /system (depuis quand ce serveur tourne)
    from . import compteurs, metriques_metier
    metier = (metriques_metier.Cache(lambda: moteur.json(["report", "metrics"]))
              if reglages.obtenir("metrics", "business") else None)
    mesures = metriques.MetriquesServeur(__version__, demarrage, limiteur.bloquees if limiteur is not None else None,
                                         connecteurs=compteurs.series, metier=metier)
    metriques_actives = reglages.obtenir("metrics", "enabled")
    moteur.mesure = mesures
    moteur.ecriture.attente = mesures.attente.observe
    app.extensions["todo_metriques"] = mesures

    def repondre(donnees, statut=200, etag=None, **entetes):
        r = make_response(jsonify(donnees), statut)
        if etag:
            r.headers["ETag"] = etag
        for k, v in entetes.items():
            r.headers[k.replace("_", "-")] = v
        return r

    def projet_demande():
        nom = request.args.get("project")
        if nom is None:
            return None
        if not config._MOTIF_PROJET.match(nom):
            raise ErreurApi(422, "invalid_project_name", f"nom de projet invalide : {nom!r}")
        return nom

    def identifiant(valeur):
        if not _RE_ID.match(valeur):
            raise ErreurApi(404, "unknown_id", "identifiant invalide")
        return valeur

    def corps_json(obligatoire=True):
        if not request.get_data():
            if obligatoire:
                raise ErreurApi(400, "invalid_body", "corps JSON attendu")
            return {}
        corps = request.get_json(silent=True)
        if not isinstance(corps, dict):
            raise ErreurApi(400, "invalid_body", "le corps doit être un objet JSON (Content-Type: application/json)")
        return corps

    def verifier_etag(id_, projet):
        """Si-Match : refuse (412) quand la tâche a changé depuis la lecture. Sous le verrou d'écriture."""
        voulu = request.headers.get("If-Match")
        if not voulu or voulu.strip() == "*":
            return
        tache = moteur.json(["show", id_], projet)
        if etag_de(tache) not in [v.strip().removeprefix("W/") for v in voulu.split(",")]:
            raise ErreurApi(412, "precondition_failed", "la tâche a été modifiée depuis votre lecture", etag=etag_de(tache))

    def resultat_ecriture(resultat, statut=200, **entetes):
        taches = resultat.get("tasks") or []
        etag = etag_de({k: v for k, v in taches[0].items()}) if len(taches) == 1 and "titre" in taches[0] else None
        return repondre(resultat, statut, etag, **entetes)

    @app.before_request
    def entrer():
        """Requêtes en cours (/metrics) : comptée ici, décomptée par `sortir`, même après une erreur ou un flux."""
        mesures.en_cours.inc()
        request.environ["todo.en_cours"] = True

    @app.teardown_request
    def sortir(_erreur=None):
        if request.environ.pop("todo.en_cours", False):
            mesures.en_cours.dec()

    @app.before_request
    def authentifier():
        moteur.contexte.via = None           # rien ne passe d'une requête à l'autre (fils réutilisés)
        moteur.contexte.mesures = []         # durée de chaque appel au CLI (Server-Timing, journal)
        moteur.contexte.debut = time.perf_counter()
        if not request.path.startswith(PREFIXE + "/") or request.path in (PREFIXE + "/health", PREFIXE + "/openapi.json", PREFIXE + "/docs"):
            return None                      # l'interface web a sa propre garde (session) : voir web.py
        if request.path.startswith(PREFIXE + "/hooks/"):
            return None                      # webhook entrant : signé par le secret de la source, pas par le jeton (hooks_entrants)
        ip = request.remote_addr or "?"
        echecs = 0
        if limiteur is not None:
            echecs, reste = limiteur.etat(ip)
            if reste:                        # bloquée : on ne compare même pas le jeton
                mesures.refus.inc("too_many_attempts")
                r = repondre({"error": {"code": "too_many_attempts",
                                        "message": f"trop d'échecs d'authentification depuis cette adresse ; réessayer dans {reste} s"}}, 429)
                r.headers["Retry-After"] = str(reste)
                return r
        fourni = request.headers.get("Authorization", "")
        schema, _, valeur = fourni.partition(" ")
        valeur = valeur.strip().encode()
        complet = schema.lower() == "bearer" and hmac.compare_digest(valeur, token.encode())
        lecture = (schema.lower() == "bearer" and bool(jeton_lecture) and not complet
                   and hmac.compare_digest(valeur, jeton_lecture.encode()))
        if not complet and not lecture:
            mesures.refus.inc("unauthorized")
            if limiteur is not None and limiteur.echec(ip) == limiteur.limite:
                mesures.blocages.inc()
            r = repondre({"error": {"code": "unauthorized", "message": "jeton manquant ou invalide"}}, 401)
            r.headers["WWW-Authenticate"] = 'Bearer realm="todo"'
            return r
        if echecs and limiteur is not None:
            limiteur.succes(ip)              # bon jeton : le compteur de l'adresse repart à zéro
        if lecture and request.method not in _LECTURES:
            mesures.refus.inc("read_only_token")
            return repondre({"error": {"code": "read_only_token", "message": "ce jeton ne permet que la lecture ([server] read_token)"}}, 403)
        request.environ["todo.lecture_seule"] = lecture
        request.environ["todo.authentifie"] = True
        via = request.headers.get("X-Todo-Via", "").strip().lower()
        if via:
            if not _RE_VIA.match(via):
                return repondre({"error": {"code": "invalid_header", "message": "X-Todo-Via : minuscules, chiffres, - et _ (20 caractères au plus)"}}, 400)
            moteur.contexte.via = via
        return None

    @app.after_request
    def mesurer(reponse):
        """En-tête Server-Timing (un `cliN` par appel au CLI, puis `total`) et ligne de journal (niveau debug).

        Seulement pour une requête authentifiée (jeton de l'API ou session web) : un inconnu ne doit pas pouvoir mesurer le
        serveur. Jamais sur un flux (SSE) : ses en-têtes partent avant la fin du travail. Les noms ne portent que la commande,
        jamais ses arguments (`nom_commande`)."""
        if request.environ.get("todo.authentifie"):          # niveau du jeton (4.84.0) : un client sait d'emblée s'il peut écrire
            reponse.headers["X-Todo-Access"] = "read" if request.environ.get("todo.lecture_seule") else "full"
        appels = getattr(moteur.contexte, "mesures", None) or []
        debut = getattr(moteur.contexte, "debut", None)
        moteur.contexte.mesures = None
        if debut is None:
            return reponse
        route = request.url_rule.rule if request.url_rule else "(aucune)"     # modèle de route : nombre de séries borné
        mesures.requetes.inc(request.method, route, reponse.status_code)
        mesures.durees.observe(time.perf_counter() - debut, request.method, route)
        if request.path.startswith("/static/") or request.path == "/favicon.ico":
            return reponse
        total = (time.perf_counter() - debut) * 1000
        authentifie = request.environ.get("todo.authentifie") or (not request.path.startswith(PREFIXE) and session.get("ok"))
        if timing and authentifie and not reponse.is_streamed:
            entrees = [f'cli{i};desc="{nom}";dur={duree:.1f}' for i, (nom, duree) in enumerate(appels, 1)]
            reponse.headers["Server-Timing"] = ", ".join([*entrees, f"total;dur={total:.1f}"])
        if authentifie:
            journal.deboguer("requete", methode=request.method, route=request.url_rule.rule if request.url_rule else "?",
                             statut=reponse.status_code, duree_ms=round(total), appels=len(appels),
                             cli=",".join(f"{nom}:{round(duree)}" for nom, duree in appels))
        return reponse

    def page_html(statut, message):
        """Page d'erreur de l'interface web (None pour l'API, qui répond en JSON)."""
        if request.path.startswith(PREFIXE) or "todo_page_erreur" not in app.extensions:
            return None
        return app.extensions["todo_page_erreur"](statut, message)

    @app.errorhandler(ErreurApi)
    def erreur_api(e):
        page = page_html(e.statut, e.message)
        if page is not None:
            return page
        corps = {"error": {"code": e.code, "message": e.message}}
        corps.update(e.extra.get("result") and {"result": e.extra["result"]} or {})
        return repondre(corps, e.statut, e.extra.get("etag"))

    @app.errorhandler(404)
    def non_trouve(_):
        page = page_html(404, "Page introuvable.")
        if page is not None:
            return page
        return repondre({"error": {"code": "not_found", "message": "ressource inconnue"}}, 404)

    @app.errorhandler(405)
    def methode(_):
        page = page_html(405, "Méthode non autorisée.")
        if page is not None:
            return page
        return repondre({"error": {"code": "method_not_allowed", "message": "méthode non autorisée"}}, 405)

    @app.errorhandler(413)
    def trop_gros(_):
        page = page_html(413, "Formulaire trop volumineux.")
        if page is not None:
            return page
        return repondre({"error": {"code": "too_large", "message": "corps trop volumineux"}}, 413)

    @app.errorhandler(Exception)
    def inattendue(e):
        app.logger.exception("erreur inattendue")
        page = page_html(500, "Erreur interne.")
        if page is not None:
            return page
        return repondre({"error": {"code": "internal", "message": "erreur interne"}}, 500)

    # ---- lecture ----
    @app.get(PREFIXE + "/health")
    def sante():
        return repondre({"ok": True, "version": __version__})

    @app.get(PREFIXE + "/metrics")
    def exposer_metriques():
        """Métriques au format Prometheus (jeton de lecture ou complet). `[metrics] enabled = false` : 404."""
        if not metriques_actives:
            raise ErreurApi(404, "not_found", "métriques désactivées ([metrics] enabled = false)")
        r = make_response(mesures.rendre())
        r.headers["Content-Type"] = metriques.CONTENT_TYPE
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.get(PREFIXE + "/openapi.json")
    def description_openapi():
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "openapi.json"), encoding="utf-8") as f:
            description = json.load(f)
        description["info"]["version"] = __version__
        # « Try it out » doit viser ce serveur-ci (hôte et schéma vus par le client, y compris derrière un proxy), pas 127.0.0.1
        description["servers"] = [{"url": request.url_root.rstrip("/") + PREFIXE}]
        return repondre(description)

    @app.get(PREFIXE + "/docs")
    def documentation():
        """Swagger UI (chargé depuis jsDelivr, version fixée et empreintes SRI) sur le document OpenAPI du serveur."""
        from flask import url_for
        page = _PAGE_SWAGGER.format(css=_SWAGGER_CSS, js=_SWAGGER_JS, css_sri=_SWAGGER_CSS_SRI, js_sri=_SWAGGER_JS_SRI,
                                    init=url_for("static", filename="swagger-init.js"))
        r = make_response(page)
        r.headers["Content-Type"] = "text/html; charset=utf-8"
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.get(PREFIXE + "/projects")
    def projets():
        return repondre(moteur.json(["project", "list"]))

    def commande_projet(mots, options=(), positionnels=(), ecriture=True):
        """Lance `todo project …` (sortie JSON propre à ces commandes : `{"erreur": raison, "detail": …}` en cas de refus)."""
        with (moteur.ecriture if ecriture else contextlib.nullcontext()):
            code, sortie, erreur = moteur.lancer(["project", *mots], None, options, positionnels)
        try:
            resultat = json.loads(sortie)
        except ValueError:
            resultat = None
        if code == 0 and isinstance(resultat, dict):
            return resultat
        if isinstance(resultat, dict) and resultat.get("erreur"):
            raison = resultat["erreur"]
            statut = _STATUT_ERREUR.get(raison, 422 if raison in _STATUT_422 else 400)
            raise ErreurApi(statut, raison, resultat.get("detail") or raison)
        statut, raison = classer_echec(code, erreur or sortie)
        raise ErreurApi(statut, raison, nettoyer(erreur or sortie))

    @app.get(PREFIXE + "/projects/<nom>")
    def lire_projet(nom):
        """Un projet et sa description (comme `project describe NOM --format json`) ; les compteurs sont dans `GET /projects`."""
        options_requete(request.args, (), ())
        return repondre(commande_projet(["describe"], positionnels=[nom], ecriture=False))

    @app.post(PREFIXE + "/projects")
    def creer_projet():
        corps = corps_json()
        if set(corps) - {"nom", "description"}:
            raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(set(corps) - {'nom', 'description'}))}")
        nom = corps.get("nom")
        if not isinstance(nom, str) or not nom:
            raise ErreurApi(422, "invalid_project_name", "« nom » est obligatoire")
        options = [f"--description={_texte(corps['description'], 'description')}"] if corps.get("description") else []
        resultat = commande_projet(["create"], options, [nom])
        return repondre(resultat, 201, Location=f"{PREFIXE}/projects/{nom}")

    @app.patch(PREFIXE + "/projects/<nom>")
    def modifier_projet(nom):
        """Renomme (`{"nom": "nouveau"}`) ou décrit (`{"description": "…"}`, `null` ou `""` l'efface) : une seule chose par appel."""
        corps = corps_json()
        if set(corps) - {"nom", "description"} or not corps:
            raise ErreurApi(400, "invalid_body", "« nom » (renommer) ou « description » (décrire)")
        if len(corps) > 1:
            raise ErreurApi(422, "invalid_combination", "renommer et décrire se font en deux appels")
        if "nom" in corps:
            nouveau = corps["nom"]
            if not isinstance(nouveau, str) or not nouveau:
                raise ErreurApi(422, "invalid_project_name", "« nom » doit être le nouveau nom du projet")
            return repondre(commande_projet(["rename"], positionnels=[nom, nouveau]))
        texte = corps["description"]
        if texte is None or texte == "":
            return repondre(commande_projet(["describe"], ["--clear"], [nom]))
        return repondre(commande_projet(["describe"], positionnels=[nom, _texte(texte, "description")]))

    @app.delete(PREFIXE + "/projects/<nom>")
    def supprimer_projet(nom):
        """Déplace le projet dans la corbeille (`.trash/`) ; refusé s'il contient des tâches, sauf `?force=1` ; jamais `default`."""
        options = options_requete(request.args, (), ("force",))
        return repondre(commande_projet(["delete"], ["-y", *options], [nom]))

    @app.post(PREFIXE + "/undo")
    def annuler():
        """`todo undo` : annule la dernière modification du projet, ou la rétablit si c'était déjà une annulation.

        Le corps porte `last_seq` (celui de `GET /changes`) : si le journal a avancé depuis (autre client, CLI, TUI…),
        rien n'est annulé (412) — sinon on pourrait défaire le travail d'un autre. Suppose `[changes] enabled`."""
        corps = corps_json()
        if set(corps) - {"last_seq"}:
            raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(set(corps) - {'last_seq'}))}")
        vu = corps.get("last_seq")
        if isinstance(vu, bool) or not isinstance(vu, int) or vu < 0:
            raise ErreurApi(422, "invalid_parameter", "« last_seq » (entier ≥ 0, lu dans GET /changes) est obligatoire")
        if not reglages.obtenir("changes", "enabled"):
            raise ErreurApi(409, "changes_disabled", "annuler suppose le journal des changements ([changes] enabled)")
        projet = projet_demande()
        with moteur.ecriture:
            courant = moteur.json(["project", "current"], projet)
            dossier = courant["dossier"]
            actuel = changements.derniere_sequence(dossier)
            if actuel != vu:
                raise ErreurApi(412, "precondition_failed", f"le journal a avancé (last_seq {actuel}) depuis votre lecture ({vu})",
                                result={"last_seq": actuel})
            # `undo` n'a pas de sortie JSON : un `fin` non vide évite le --format=json ajouté d'office
            code, sortie, erreur = moteur.lancer(["undo"], projet, [], [], fin=["--color=never"])
            apres = changements.derniere_sequence(dossier)
        if code != 0:
            texte = nettoyer(erreur or sortie)
            if "Rien à annuler" in texte:
                raise ErreurApi(409, "nothing_to_undo", texte)
            statut, raison = classer_echec(code, erreur or sortie)
            raise ErreurApi(statut, raison, texte)
        lignes = [nettoyer(ligne) for ligne in sortie.splitlines() if ligne.strip()]
        return repondre({"ok": True, "action": "undo", "project": courant["projet"],
                         "last_seq": apres, "message": lignes[0] if lignes else ""})

    # ---- archive (4.70.0) ----
    def corps_ids(corps, obligatoire):
        ids = corps.get("ids")
        if ids is None:
            ids = []
        if not isinstance(ids, list) or not all(isinstance(i, str) and _RE_ID.match(i) for i in ids):
            raise ErreurApi(400, "invalid_body", "« ids » doit être une liste d'identifiants (ou de préfixes)")
        if obligatoire and not ids:
            raise ErreurApi(422, "empty_id", "« ids » : au moins un identifiant")
        return ids

    def ecrire_archive(mots, options, ids):
        with moteur.ecriture:
            return moteur.ecrire(mots, projet_demande(), options, ids)

    @app.post(PREFIXE + "/archive")
    def archiver():
        """`archive add` : les tâches terminées de `ids`, ou — sans `ids` — toutes les terminées, éventuellement filtrées
        par `older_than` (`30d`, `2w`, `6m`, `1y`) et `tags`."""
        corps = corps_json(obligatoire=False)
        inconnus = set(corps) - {"ids", "older_than", "tags"}
        if inconnus:
            raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(inconnus))}")
        ids = corps_ids(corps, False)
        options = []
        if corps.get("older_than") is not None:
            options.append(f"--older-than={_texte(corps['older_than'], 'older_than')}")
        if corps.get("tags"):
            options.append(f"--tag={_liste(corps['tags'], 'tags')}")
        return resultat_ecriture(ecrire_archive(["archive", "add"], options, ids))

    @app.post(PREFIXE + "/archive/restore")
    def desarchiver():
        """`archive restore` : remet des tâches archivées dans la liste."""
        corps = corps_json()
        if set(corps) - {"ids"}:
            raise ErreurApi(400, "invalid_body", "seul « ids » est attendu")
        return resultat_ecriture(ecrire_archive(["archive", "restore"], [], corps_ids(corps, True)))

    @app.post(PREFIXE + "/archive/purge")
    def purger():
        """`archive purge -y` : supprime DÉFINITIVEMENT de l'archive les tâches de `ids` ou celles terminées depuis `older_than`.
        Jamais toute l'archive d'un coup : sans `ids` ni `older_than`, 422 `selection_required`."""
        corps = corps_json()
        if set(corps) - {"ids", "older_than"}:
            raise ErreurApi(400, "invalid_body", "« ids » ou « older_than » sont attendus")
        ids = corps_ids(corps, False)
        if not ids and corps.get("older_than") is None:
            raise ErreurApi(422, "selection_required", "« ids » ou « older_than » est obligatoire (la purge totale n'est pas exposée)")
        options = ["-y"] + ([f"--older-than={_texte(corps['older_than'], 'older_than')}"] if corps.get("older_than") is not None else [])
        return resultat_ecriture(ecrire_archive(["archive", "purge"], options, ids))

    # ---- pièces jointes et vues : leurs commandes impriment leur propre JSON ----
    def commande_json(mots, projet, options=(), positionnels=(), ecriture=True, fin=()):
        with (moteur.ecriture if ecriture else contextlib.nullcontext()):
            code, sortie, erreur = moteur.lancer(mots, projet, options, positionnels, fin=list(fin))
        if code == 0:
            try:
                return json.loads(sortie)
            except ValueError:
                raise ErreurApi(500, "internal", "sortie du CLI illisible") from None
        texte = nettoyer(erreur or sortie)
        if "max_size" in texte:
            raise ErreurApi(413, "attachment_too_large", texte)
        if "introuvable" in texte and "vue" in texte:
            raise ErreurApi(404, "unknown_view", texte)
        if "ne peut mémoriser" in texte:
            raise ErreurApi(422, "invalid_view", texte)
        if "existe déjà" in texte and "vue" in texte:
            raise ErreurApi(409, "view_exists", texte)
        statut, raison = classer_echec(code, erreur or sortie)
        raise ErreurApi(statut, raison, texte)

    def numero_piece(numero):
        if not numero.isdigit() or int(numero) < 1:
            raise ErreurApi(404, "not_found", "numéro de pièce jointe invalide (1 = la première)")
        return numero

    def avec_etag(resultat, id_, projet, statut=200, **entetes):
        tache = moteur.json(["show"], projet, positionnels=[id_])
        return repondre(resultat, statut, etag_de(tache), **entetes)

    @app.get(PREFIXE + "/tasks/<id_>/attachments")
    def pieces(id_):
        options_requete(request.args, (), ())
        return repondre(commande_json(["attachment", "list"], projet_demande(), positionnels=[identifiant(id_)], ecriture=False))

    @app.post(PREFIXE + "/tasks/<id_>/attachments")
    def joindre(id_):
        """Téléverse un fichier (multipart : `fichier`, `commentaire` facultatif) et le copie dans le stockage de la tâche
        (`attachment add`). Taille : `[attachments] max_size`. Pas de lien vers un chemin du serveur."""
        id_, projet = identifiant(id_), projet_demande()
        try:
            request.max_content_length = reglages.obtenir("attachments", "max_size") * 1024 * 1024 + 65536
        except AttributeError:
            pass                                             # Flask < 3.1 : la limite globale [server] max_body s'applique
        fichier = request.files.get("fichier")
        nom = os.path.basename((fichier.filename or "").replace("\\", "/")).strip() if fichier else ""
        if not nom or nom in (".", ".."):
            raise ErreurApi(400, "invalid_body", "corps multipart attendu avec un champ « fichier »")
        commentaire = request.form.get("commentaire", "").strip()
        if len(commentaire) > 200:
            raise ErreurApi(422, "invalid_description", "« commentaire » : 200 caractères au plus")
        with tempfile.TemporaryDirectory(prefix="todo-televersement-") as dossier:
            chemin = os.path.join(dossier, nom)
            fichier.save(chemin)
            options = [f"--comment={commentaire}"] if commentaire else []
            with moteur.ecriture:
                verifier_etag(id_, projet)
                resultat = commande_json(["attachment", "add"], projet, options, [id_, chemin], ecriture=False)
                reponse = avec_etag(resultat, id_, projet, 201, Location=f"{PREFIXE}/tasks/{id_}/attachments/{resultat.get('total', 1)}")
        return reponse

    @app.get(PREFIXE + "/tasks/<id_>/attachments/<numero>")
    def telecharger(id_, numero):
        """Le fichier, toujours en pièce jointe (`application/octet-stream`, `nosniff`) : jamais interprété par un navigateur."""
        id_, projet, numero = identifiant(id_), projet_demande(), numero_piece(numero)
        options_requete(request.args, (), ())
        liste = commande_json(["attachment", "list"], projet, positionnels=[id_], ecriture=False).get("pieces_jointes") or []
        if int(numero) > len(liste):
            raise ErreurApi(404, "not_found", "pièce jointe introuvable")
        with tempfile.TemporaryDirectory(prefix="todo-telechargement-") as dossier:
            commande_json(["attachment", "save"], projet, [f"--to={dossier}", "--force"], [id_, numero], ecriture=False)
            noms = os.listdir(dossier)
            if len(noms) != 1:
                raise ErreurApi(500, "internal", "pièce jointe illisible")
            with open(os.path.join(dossier, noms[0]), "rb") as entree:
                contenu = entree.read()
        nom = liste[int(numero) - 1].get("nom") or noms[0]
        repli = "".join(c for c in nom if 32 <= ord(c) < 127 and c not in '"\\;') or "piece"
        rep = make_response(contenu)
        rep.headers["Content-Type"] = "application/octet-stream"
        rep.headers["Content-Disposition"] = f"attachment; filename=\"{repli}\"; filename*=UTF-8''{quote(nom, safe='')}"
        rep.headers["X-Content-Type-Options"] = "nosniff"
        return rep

    @app.delete(PREFIXE + "/tasks/<id_>/attachments/<numero>")
    def detacher(id_, numero):
        """`attachment remove` : détache la pièce n° `numero` (le fichier va à la corbeille des pièces)."""
        id_, projet, numero = identifiant(id_), projet_demande(), numero_piece(numero)
        options_requete(request.args, (), ())
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = commande_json(["attachment", "remove"], projet, positionnels=[id_, numero], ecriture=False)
            return avec_etag(resultat, id_, projet)

    # ---- vues enregistrées ----
    def nom_vue(nom):
        if not re.match(r"^[\w.-]{1,64}$", nom):
            raise ErreurApi(404, "unknown_view", "vue inconnue")
        return nom

    @app.post(PREFIXE + "/views")
    def enregistrer_vue():
        """`view save` : `{"nom": "urgentes", "args": ["list", "--prio", "high"], "replace": false}`. `args` est une commande
        de lecture (list, next, agenda, report…) et ses options, comme tapées ; `409` `view_exists` sans `replace`."""
        corps = corps_json()
        if set(corps) - {"nom", "args", "replace"}:
            raise ErreurApi(400, "invalid_body", "champs attendus : nom, args, replace")
        nom, mots = corps.get("nom"), corps.get("args")
        if not isinstance(nom, str) or not re.match(r"^[\w.-]{1,64}$", nom) or nom.startswith("-"):
            raise ErreurApi(422, "invalid_view_name", "« nom » : lettres, chiffres, - _ . (64 au plus)")
        if not isinstance(mots, list) or not mots or not all(isinstance(m, str) for m in mots):
            raise ErreurApi(422, "invalid_view", "« args » : liste non vide de chaînes (ex. [\"list\", \"--prio\", \"high\"])")
        options = ["--format=json"] + (["--replace"] if corps.get("replace") is True else [])
        resultat = commande_json(["view", "save"], projet_demande(), options, [nom, *mots])
        return repondre(resultat, 200 if resultat.get("remplacee") else 201, Location=f"{PREFIXE}/views/{nom}")

    @app.patch(PREFIXE + "/views/<nom>")
    def renommer_vue(nom):
        corps = corps_json()
        nouveau = corps.get("nom")
        if set(corps) != {"nom"} or not isinstance(nouveau, str) or not re.match(r"^[\w.-]{1,64}$", nouveau) or nouveau.startswith("-"):
            raise ErreurApi(422, "invalid_view_name", "{\"nom\": \"nouveau\"} est attendu")
        return repondre(commande_json(["view", "rename"], projet_demande(), ["--format=json"], [nom_vue(nom), nouveau]))

    @app.delete(PREFIXE + "/views/<nom>")
    def supprimer_vue(nom):
        options_requete(request.args, (), ())
        return repondre(commande_json(["view", "remove"], projet_demande(), ["--format=json"], [nom_vue(nom)]))

    @app.get(PREFIXE + "/tasks")
    def lister():
        options = options_requete(request.args, _FILTRES_VALEUR, _FILTRES_BOOLEENS)
        r = moteur.json(["list"], projet_demande(), [*options, "--with-total"])
        return repondre({"tasks": r["tasks"], "total": r["total"]})

    @app.get(PREFIXE + "/archive")
    def archive_():
        """Tâches archivées du projet (lecture par tranches, comme /tasks) : la synchronisation les relit pour suivre l'archivage."""
        options = options_requete(request.args, ("limit", "start"), ())
        r = moteur.json(["archive", "list"], projet_demande(), [*options, "--with-total"])
        return repondre({"tasks": r["tasks"], "total": r["total"]})

    @app.get(PREFIXE + "/tasks/<id_>")
    def afficher(id_):
        tache = moteur.json(["show"], projet_demande(), positionnels=[identifiant(id_)])
        return repondre(tache, etag=etag_de(tache))

    @app.get(PREFIXE + "/tasks/<id_>/history")
    def historique_(id_):
        """Versions successives d'une tâche ; `?version=N` : le contenu de cette version ; `?diff=true` : les changements de chaque version."""
        options = []
        if "version" in request.args:
            if not request.args["version"].isdigit() or int(request.args["version"]) < 1:
                raise ErreurApi(400, "invalid_parameter", "« version » doit être un entier positif")
            options.append(f"--version={request.args['version']}")
        if request.args.get("diff", "").lower() in ("1", "true", "yes"):
            options.append("--diff")
        return repondre(moteur.json(["task", "history"], projet_demande(), options, positionnels=[identifiant(id_)]))

    @app.post(PREFIXE + "/tasks/<id_>/revert")
    def revenir(id_):
        """Remet la tâche dans une version antérieure (`{"to": N}`, par défaut la précédente) : une écriture ordinaire, annulable."""
        id_ = identifiant(id_)
        corps = corps_json(obligatoire=False)
        if set(corps) - {"to"}:
            raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(set(corps) - {'to'}))}")
        options = []
        if "to" in corps:
            if not isinstance(corps["to"], int) or isinstance(corps["to"], bool) or corps["to"] < 1:
                raise ErreurApi(400, "invalid_body", "« to » doit être un entier positif (numéro de version)")
            options.append(f"--to={corps['to']}")
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["task", "revert"], projet, options, [id_])
        return resultat_ecriture(resultat)

    @app.get(PREFIXE + "/next")
    def prochaines():
        options = options_requete(request.args, ("tag", "prio"), ("all_projects",), extras=("n",))
        if "n" in request.args:
            if not request.args["n"].isdigit():
                raise ErreurApi(400, "invalid_parameter", "« n » doit être un entier")
            options += ["-n", request.args["n"]]
        return repondre({"tasks": moteur.json(["next"], projet_demande(), options)})

    @app.get(PREFIXE + "/tombstones")
    def tombes_():
        """Tombes du projet (suppressions à propager lors d'une synchronisation) : lecture du fichier, sans sous-processus de plus."""
        dossier = moteur.json(["project", "current"], projet_demande())["dossier"]
        return repondre({"tombstones": tombes.lire(os.path.join(dossier, config._FICHIERS["TOMBSTONES_FILE"]))})

    @app.post(PREFIXE + "/sync/push")
    def recevoir_synchro():
        """Une autre machine envoie ses tâches et ses tombes : le CLI (`todo sync --receive`) arbitre, la plus récente gagne."""
        corps = corps_json()
        if not isinstance(corps.get("tasks"), list) or not isinstance(corps.get("tombstones", {}), dict):
            raise ErreurApi(400, "invalid_body", "« tasks » (liste) est attendu, « tombstones » (objet) est facultatif")
        projet = projet_demande()
        creer = request.args.get("create_project") == "true"
        simuler = request.args.get("dry_run") == "true"
        with moteur.ecriture:
            absent = creer and projet and projet not in [p["projet"] for p in moteur.json(["project", "list"])["projets"]]
            if absent and simuler:                  # simulation : rien n'est créé, tout serait ajouté
                return repondre(synchro.bilan_projet_absent(corps))
            if absent:
                moteur.ecrire(["project", "create"], None, [], [projet])
            r = moteur.ecrire(["sync"], projet, ["--receive", *(["--dry-run"] if simuler else [])], entree=json.dumps(corps))
        return repondre(r)

    flux_ouverts = {"longpoll": 0, "eventsource": 0}
    verrou_flux = threading.Lock()

    def reserver_flux(genre):
        """Compte un flux ouvert (chacun occupe un thread) ; 503 au-delà du maximum réglé."""
        maxi = reglages.obtenir("server", "changes_max_feeds" if genre == "longpoll" else "changes_max_streams")
        with verrou_flux:
            if flux_ouverts[genre] >= maxi:
                mesures.flux_refuses.inc(genre)
                raise ErreurApi(503, "too_many_feeds", "trop de flux de changements ouverts, réessayer plus tard")
            flux_ouverts[genre] += 1
            mesures.flux.set(flux_ouverts[genre], genre)

    def liberer_flux(genre):
        with verrou_flux:
            flux_ouverts[genre] -= 1
            mesures.flux.set(flux_ouverts[genre], genre)

    @app.get(PREFIXE + "/changes")
    def changements_():
        args = request.args
        mode = args.get("feed", "normal")
        if mode not in ("normal", "longpoll", "eventsource"):
            raise ErreurApi(400, "invalid_parameter", "« feed » doit valoir normal, longpoll ou eventsource")
        attente = args.get("timeout")
        if attente is not None and not attente.isdigit():
            raise ErreurApi(400, "invalid_parameter", "« timeout » doit être un entier (secondes)")
        if attente is not None and mode != "longpoll":
            raise ErreurApi(400, "invalid_parameter", "« timeout » ne s'applique qu'avec feed=longpoll")
        reste = {k: v for k, v in args.items() if k not in ("feed", "timeout")}
        if mode == "eventsource" and "since" not in reste:     # reprise automatique d'EventSource, sinon : à partir de maintenant
            reste["since"] = request.headers.get("Last-Event-ID", "").strip() or "now"
        options = options_requete(reste, ("since", "limit", "tag", "status", "prio"), ("include_docs",))
        projet = projet_demande()
        r = moteur.json(["changes"], projet, options)
        if mode == "eventsource":
            reserver_flux("eventsource")
            return flux_sse(projet, options, r)
        if mode == "normal" or r["results"]:
            return repondre(r)
        maxi = reglages.obtenir("server", "changes_max_wait")
        duree = min(int(attente) if attente is not None else maxi, maxi)
        reserver_flux("longpoll")
        try:
            return repondre(attendre_changements(projet, options, r, duree))
        finally:
            liberer_flux("longpoll")

    def flux_sse(projet, options, r):
        """Réponse text/event-stream : une entrée par événement `change` (id = séquence, reprise par Last-Event-ID)."""
        battement = reglages.obtenir("server", "changes_heartbeat")

        def evenement(e):
            return f"id: {e['seq']}\nevent: change\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"

        def generateur():
            yield "retry: 3000\n\n"
            dossier = moteur.json(["project", "current"], projet)["dossier"]
            derniere, dernier_signe, courant = r["last_seq"], time.monotonic(), r
            for e in courant["results"]:
                yield evenement(e)
            while True:
                if changements.derniere_sequence(dossier) > derniere:
                    try:
                        courant = moteur.json(["changes"], projet, [o for o in options if not o.startswith("--since=")] + [f"--since={derniere}"])
                    except ErreurApi as ex:
                        yield f"event: {'gone' if ex.statut == 410 else 'error'}\ndata: {json.dumps({'code': ex.code, 'message': ex.message}, ensure_ascii=False)}\n\n"
                        return
                    for e in courant["results"]:
                        yield evenement(e)
                    derniere, dernier_signe = courant["last_seq"], time.monotonic()
                else:
                    time.sleep(PAS_SURVEILLANCE)
                    if time.monotonic() - dernier_signe >= battement:
                        dernier_signe = time.monotonic()
                        yield ": keepalive\n\n"

        rep = Response(generateur(), mimetype="text/event-stream")
        rep.call_on_close(lambda: liberer_flux("eventsource"))      # aussi quand le générateur n'a jamais démarré
        rep.headers["Cache-Control"] = "no-cache"
        rep.headers["X-Accel-Buffering"] = "no"           # nginx : ne pas mettre en tampon
        return rep

    def ouvrir_flux(projet):
        """Flux SSE des changements à partir de maintenant, sans contenu de tâche (pour l'interface web, qui s'authentifie par session)."""
        options = ["--since=now"]
        r = moteur.json(["changes"], projet, options)
        reserver_flux("eventsource")
        return flux_sse(projet, options, r)

    app.extensions["todo_ouvrir_flux"] = ouvrir_flux

    def attendre_changements(projet, options, r, duree):
        """Long polling : attend qu'une entrée de plus que `r["last_seq"]` apparaisse (surveillance du fichier), puis relit."""
        dossier = moteur.json(["project", "current"], projet)["dossier"]
        limite = time.monotonic() + duree
        options = [o for o in options if not o.startswith("--since=")]
        while time.monotonic() < limite:
            if changements.derniere_sequence(dossier) > r["last_seq"]:
                r = moteur.json(["changes"], projet, [*options, f"--since={r['last_seq']}"])
                if r["results"]:
                    return r
            else:
                time.sleep(PAS_SURVEILLANCE)
        return r

    # ---- saisie rapide (4.45.0) : ce qui serait compris d'un titre, sans rien créer ----
    def apercu_saisie(textes, literal=False, inbox=False, keep=()):
        """`todo task parse --format json` (un texte : un objet ; une liste : une liste) ; ne lit ni n'écrit la base."""
        liste = [textes] if isinstance(textes, str) else list(textes)
        if any(len(t) > LONGUEUR_APERCU for t in liste):
            raise ErreurApi(400, "invalid_parameter", f"« text » : {LONGUEUR_APERCU} caractères au plus")
        options = (["--literal"] if literal else []) + (["--inbox"] if inbox else []) + ([f"--keep={','.join(keep)}"] if keep else [])
        resultat = moteur.json(["task", "parse"], None, options, positionnels=liste)
        return [resultat] if isinstance(textes, (list, tuple)) and len(liste) == 1 else resultat
    app.extensions["todo_apercu_saisie"] = apercu_saisie

    @app.get(PREFIXE + "/parse")
    def analyser_saisie():
        """Aperçu de la saisie rapide : `text` (obligatoire), `literal`, `inbox` (comme `POST /inbox`), `keep` (champs donnés à part)."""
        options = options_requete(request.args, ("keep",), ("literal", "inbox"), extras=("text",))
        if "text" not in request.args:
            raise ErreurApi(400, "missing_parameter", "paramètre « text » obligatoire")
        keep = [c for c in request.args.get("keep", "").split(",") if c.strip()]
        return repondre(apercu_saisie(request.args["text"], "--literal" in options, "--inbox" in options, keep))

    # ---- système (4.44.0) : état, diagnostic, réglages ; servent aussi la page « Système » de l'interface web ----
    def infos_serveur():
        return {"version": __version__, "demarre": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(demarrage)),
                "depuis_secondes": int(time.time() - demarrage), "pid": os.getpid(), "interface_web": bool(web),
                "jeton_lecture": bool(jeton_lecture), "proxy": bool(derriere_proxy), "delai": delai, "taille_max": taille_max}

    app.extensions["todo_infos_serveur"] = infos_serveur   # aussi pour la page « Système » de l'interface web

    @app.get(PREFIXE + "/system")
    def systeme():
        """`todo admin status` (projet demandé) et l'état de ce serveur."""
        options_requete(request.args, (), ())
        etat = moteur.json(["admin", "status"], projet_demande())
        etat["serveur"] = infos_serveur()
        return repondre(etat)

    @app.get(PREFIXE + "/system/doctor")
    def diagnostic():
        """`todo admin doctor` en lecture seule (jamais --fix) ; sans vérifier les pièces jointes sauf `attachments=true`.

        Le diagnostic sort avec le code 1 quand il trouve une erreur : c'est un résultat, pas un échec de la requête (200)."""
        options = options_requete(request.args, (), ("attachments", "all_projects"))
        avec_pieces = "--attachments" in options
        options = [o for o in options if o != "--attachments"] + ([] if avec_pieces else ["--no-attachments"])
        code, sortie, erreur = moteur.lancer(["admin", "doctor"], projet_demande(), options)
        try:
            return repondre(json.loads(sortie))
        except ValueError:
            statut, raison = classer_echec(code or 1, erreur or sortie)
            raise ErreurApi(statut, raison, nettoyer(erreur or sortie)) from None

    @app.get(PREFIXE + "/system/config")
    def reglages_effectifs():
        """`todo config show` : valeurs effectives et origine, secrets masqués. Réservé au jeton complet (403 avec le jeton de lecture) :
        hôtes, chemins et choix de sécurité n'ont pas à être lus par un tableau de bord. L'adresse du webhook est réduite à son hôte,
        son chemin portant souvent un jeton."""
        options_requete(request.args, (), ())
        if request.environ.get("todo.lecture_seule"):
            raise ErreurApi(403, "full_token_required", "les réglages demandent le jeton complet ([server] token)")
        from .etat_systeme import hote_seul
        resultat = moteur.json(["config", "show"])
        for r in resultat.get("reglages", []):
            if r.get("cle") == "hooks.webhook_url" and r.get("valeur"):
                r["valeur"] = hote_seul(str(r["valeur"]))
        return repondre(resultat)

    @app.get(PREFIXE + "/agenda")
    def agenda():
        options = options_requete(request.args, ("days", "from"), ("all_projects",))
        return repondre(moteur.json(["agenda"], projet_demande(), options))

    @app.get(PREFIXE + "/stats")
    def stats():
        options_requete(request.args, (), ())
        return repondre(moteur.json(["report", "stats"], projet_demande()))

    @app.get(PREFIXE + "/views")
    def vues():
        return repondre(moteur.json(["view", "list"], projet_demande()))

    @app.get(PREFIXE + "/views/<nom>")
    def vue(nom):
        if not re.match(r"^[\w.-]{1,64}$", nom):
            raise ErreurApi(404, "not_found", "vue inconnue")
        return repondre({"view": nom, "result": moteur.json(["view", "run"], projet_demande(), fin=[nom, "--format=json"])})

    @app.get(PREFIXE + "/inbox")
    def boite():
        options_requete(request.args, (), ())
        return repondre({"tasks": moteur.json(["inbox", "list"], projet_demande())})

    # ---- écriture ----
    @app.post(PREFIXE + "/inbox")
    def capturer():
        texte, options = options_capture(corps_json())
        with moteur.ecriture:
            resultat = moteur.ecrire(["inbox", "add"], projet_demande(), options, entree=texte)
        taches = resultat.get("tasks") or []
        lieu = {"Location": f"{PREFIXE}/tasks/{taches[0]['id']}"} if len(taches) == 1 else {}
        return resultat_ecriture(resultat, 201 if taches else 200, **lieu)

    @app.post(PREFIXE + "/inbox/<id_>/clear")
    def trier(id_):
        id_ = identifiant(id_)
        corps_json(obligatoire=False)
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["inbox", "clear"], projet, [], [id_])
        return resultat_ecriture(resultat)

    @app.post(PREFIXE + "/tasks")
    def ajouter():
        titre, options = options_ajout(corps_json())
        with moteur.ecriture:
            resultat = moteur.ecrire(["add"], projet_demande(), options, [titre])
        taches = resultat.get("tasks") or []
        lieu = f"{PREFIXE}/tasks/{taches[0]['id']}" if taches else None
        return resultat_ecriture(resultat, 201, **({"Location": lieu} if lieu else {}))

    @app.patch(PREFIXE + "/tasks/<id_>")
    def modifier(id_):
        id_ = identifiant(id_)
        options = options_modification(corps_json()) + ["-y"]
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["task", "edit"], projet, options, [id_])
        return resultat_ecriture(resultat)

    @app.delete(PREFIXE + "/tasks/<id_>")
    def supprimer(id_):
        id_ = identifiant(id_)
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["task", "remove"], projet, ["-y"], [id_])
        return resultat_ecriture(resultat)

    def numero_etape(id_, segment, projet):
        """Numéro (1, 2…) de l'étape désignée par son numéro ou son identifiant stable (`s3`) : à appeler sous le verrou d'écriture."""
        if segment.isdigit():
            return segment
        if not re.match(r"^s\d+$", segment):
            raise ErreurApi(404, "invalid_step_number", f"étape inconnue : {segment}")
        etapes = moteur.json(["show"], projet, positionnels=[id_]).get("etapes") or []
        for position, e in enumerate(etapes, 1):
            if e.get("id") == segment:
                return str(position)
        raise ErreurApi(404, "invalid_step_number", f"étape inconnue : {segment}")

    @app.post(PREFIXE + "/tasks/<id_>/steps")
    def ajouter_etapes(id_):
        id_ = identifiant(id_)
        corps = corps_json()
        inconnus = set(corps) - {"texte", "etapes"}
        if inconnus:
            raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(inconnus))}")
        if ("texte" in corps) == ("etapes" in corps):
            raise ErreurApi(422, "invalid_combination", "« texte » (une étape) ou « etapes » (une liste), pas les deux ni aucun")
        projet = projet_demande()
        if "texte" in corps:
            texte = _etapes([corps["texte"]], "texte")[0]
            mots, options, positionnels, entree = ["step", "add"], [], [id_, texte], None
        else:
            lignes = _etapes(corps["etapes"], "etapes")
            if not lignes:
                raise ErreurApi(422, "empty_step", "« etapes » est vide")
            mots, options, positionnels, entree = ["step", "add"], ["--from-file=-"], [id_], "\n".join(lignes) + "\n"
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(mots, projet, options, positionnels, entree=entree)
        return resultat_ecriture(resultat, 201, Location=f"{PREFIXE}/tasks/{id_}")

    @app.post(PREFIXE + "/tasks/<id_>/steps/<etape>/<geste>")
    def agir_sur_etape(id_, etape, geste):
        if geste not in ("done", "undone", "move"):
            raise ErreurApi(404, "not_found", f"action inconnue : {geste}")
        id_ = identifiant(id_)
        corps = corps_json(obligatoire=geste == "move")
        if set(corps) - ({"to"} if geste == "move" else set()):
            raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(set(corps) - ({'to'} if geste == 'move' else set())))}")
        projet = projet_demande()
        with moteur.ecriture:
            numero = numero_etape(id_, etape, projet)
            options = []
            if geste == "move":
                if not isinstance(corps.get("to"), int) or isinstance(corps.get("to"), bool):
                    raise ErreurApi(422, "invalid_step_position", "« to » (position, 1 = en tête) est obligatoire")
                options.append(f"--to={corps['to']}")
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["step", geste], projet, options, [id_, numero])
        return resultat_ecriture(resultat)

    @app.patch(PREFIXE + "/tasks/<id_>/steps/<etape>")
    def modifier_etape(id_, etape):
        id_ = identifiant(id_)
        corps = corps_json()
        if set(corps) - {"texte"} or "texte" not in corps:
            raise ErreurApi(400, "invalid_body", "seul « texte » est modifiable (et obligatoire)")
        texte = _etapes([corps["texte"]], "texte")[0]
        projet = projet_demande()
        with moteur.ecriture:
            numero = numero_etape(id_, etape, projet)
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["step", "edit"], projet, [], [id_, numero, texte])
        return resultat_ecriture(resultat)

    @app.delete(PREFIXE + "/tasks/<id_>/steps/<etape>")
    def supprimer_etape(id_, etape):
        id_ = identifiant(id_)
        projet = projet_demande()
        with moteur.ecriture:
            numero = numero_etape(id_, etape, projet)
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["step", "remove"], projet, [], [id_, numero])
        return resultat_ecriture(resultat)

    @app.get(PREFIXE + "/tasks/<id_>/notes")
    def lire_notes(id_):
        """Notes d'une tâche, de la plus ancienne (n° 1) à la plus récente (comme `note list ID --format json`)."""
        options_requete(request.args, (), ())
        return repondre(moteur.json(["note", "list"], projet_demande(), positionnels=[identifiant(id_)]))

    @app.post(PREFIXE + "/tasks/<id_>/notes")
    def ajouter_note(id_):
        id_ = identifiant(id_)
        corps = corps_json()
        if set(corps) - {"texte"} or "texte" not in corps:
            raise ErreurApi(400, "invalid_body", "seul « texte » est accepté (et obligatoire)")
        texte = _texte(corps["texte"], "texte")
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["note", "add"], projet, [], [id_, texte])
        return resultat_ecriture(resultat, 201, Location=f"{PREFIXE}/tasks/{id_}/notes")

    def numero_note(numero):
        if not numero.isdigit() or int(numero) < 1:
            raise ErreurApi(404, "invalid_note_number", "numéro de note invalide (1 = la plus ancienne)")
        return numero

    @app.patch(PREFIXE + "/tasks/<id_>/notes/<numero>")
    def modifier_note(id_, numero):
        id_ = identifiant(id_)
        corps = corps_json()
        if set(corps) - {"texte"} or "texte" not in corps:
            raise ErreurApi(400, "invalid_body", "seul « texte » est modifiable (et obligatoire)")
        texte = _texte(corps["texte"], "texte")
        numero = numero_note(numero)
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["note", "edit"], projet, [], [id_, numero, texte])
        return resultat_ecriture(resultat)

    @app.delete(PREFIXE + "/tasks/<id_>/notes/<numero>")
    def supprimer_note(id_, numero):
        id_ = identifiant(id_)
        numero = numero_note(numero)
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["note", "delete"], projet, [], [id_, numero])
        return resultat_ecriture(resultat)

    @app.post(PREFIXE + "/tasks/bulk")
    def lot():
        """Une action sur plusieurs tâches (4.86.0) : une seule commande du CLI, donc un seul `todo undo` (sauf `move`). Succès
        partiel possible : 200 dès qu'une tâche a été traitée, avec `count`, `failed` et `errors` comme le CLI."""
        corps = corps_json()
        inconnus = set(corps) - {"action", "ids", "to", "prio", "tags"}
        if inconnus:
            raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(inconnus))}")
        action = corps.get("action")
        if action not in _ACTIONS_LOT:
            raise ErreurApi(400, "invalid_body", f"« action » : une de {', '.join(_ACTIONS_LOT)}")
        ids = list(dict.fromkeys(corps_ids(corps, True)))
        if len(ids) > MAX_LOT:
            raise ErreurApi(422, "too_many_ids", f"{len(ids)} tâches : {MAX_LOT} au plus à la fois")
        attendu = {"postpone": "to", "move": "to", "prio": "prio", "add_tag": "tags", "remove_tag": "tags"}.get(action)
        en_trop = {"to", "prio", "tags"} & set(corps) - ({attendu} if attendu else set())
        if en_trop:
            raise ErreurApi(400, "invalid_body", f"« {', '.join(sorted(en_trop))} » n'existe pas pour {action}")
        if attendu and not corps.get(attendu):
            raise ErreurApi(422, "invalid_combination", f"« {attendu} » est obligatoire pour {action}")
        options = [] if action == "clear" else ["-y"]
        if attendu == "to":
            options.append(f"--to={_texte(corps['to'], 'to')}")
        elif attendu == "prio":
            if corps["prio"] not in ("high", "medium", "low"):
                raise ErreurApi(400, "invalid_body", "« prio » : high, medium ou low")
            options.append(f"--prio={corps['prio']}")
        elif attendu == "tags":
            options.append(f"--{action.replace('_', '-')}={_liste(corps['tags'], 'tags')}")
        with moteur.ecriture:
            try:
                resultat = moteur.ecrire(_ACTIONS_LOT[action], projet_demande(), options, [identifiant(i) for i in ids])
            except ErreurApi as e:
                partiel = e.extra.get("result")
                if not (isinstance(partiel, dict) and partiel.get("count")):
                    raise
                resultat = partiel                          # quelques tâches traitées : le dire, avec les échecs
        return repondre(resultat)

    @app.post(PREFIXE + "/tasks/<id_>/<action>")
    def agir(id_, action):
        if action not in _ACTIONS:
            raise ErreurApi(404, "not_found", f"action inconnue : {action}")
        id_ = identifiant(id_)
        corps = corps_json(obligatoire=False)
        autorises = {"note"} | {"done": {"force"}, "undone": set(), "start": {"at"}, "unstart": set(), "pause": set(), "resume": set(),
                                "cancel": set(), "postpone": {"to"}, "move": {"to"}}[action]
        if set(corps) - autorises:
            raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(set(corps) - autorises))}")
        options = ["-y"]
        if "force" in corps:
            if not isinstance(corps["force"], bool):
                raise ErreurApi(400, "invalid_body", "« force » doit être un booléen")
            if corps["force"]:
                options.append("--force")
        if action == "move":
            options.append(f"--to={_texte(corps.get('to', ''), 'to')}")
            if not corps.get("to"):
                raise ErreurApi(422, "invalid_combination", "« to » (projet cible) est obligatoire")
        elif corps.get("to"):
            options.append(f"--to={_texte(corps['to'], 'to')}")
        if corps.get("at"):
            options.append(f"--at={_texte(corps['at'], 'at')}")
        if corps.get("note") and action in ("done", "start", "unstart", "undone", "pause", "resume", "cancel", "postpone"):
            options.append(f"--note={_texte(corps['note'], 'note')}")
        elif corps.get("note"):
            raise ErreurApi(400, "invalid_body", f"« note » n'existe pas pour {action}")
        mots = ["done"] if action == "done" else ["task", action]
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(mots, projet, options, [id_])
        return resultat_ecriture(resultat)

    # ---- temps de travail (4.62.0) ----
    @app.get(PREFIXE + "/tasks/<id_>/time")
    def journal_temps(id_):
        """Journal du temps passé, estimation, reste à faire et son historique (comme `task log ID --format json`)."""
        options_requete(request.args, (), ())
        return repondre(moteur.json(["task", "log"], projet_demande(), positionnels=[identifiant(id_)]))

    @app.post(PREFIXE + "/tasks/<id_>/time")
    def noter_temps(id_):
        """Ajoute une entrée au journal du temps passé : `{"minutes": 90}` ou `{"duree": "1h30"}`, `date`, `note`, `reste`."""
        id_ = identifiant(id_)
        corps = corps_json()
        inconnus = set(corps) - {"minutes", "duree", "date", "note", "reste"}
        if inconnus:
            raise ErreurApi(400, "invalid_body", f"champs inconnus : {', '.join(sorted(inconnus))}")
        if ("minutes" in corps) == ("duree" in corps):
            raise ErreurApi(422, "missing_duration", "indiquez « minutes » (entier) ou « duree » (45m, 2h, 1h30), pas les deux")
        valeur = duree(corps["minutes"] if "minutes" in corps else _texte(corps["duree"], "duree"), "minutes" if "minutes" in corps else "duree")
        options = []
        if corps.get("date"):
            options.append(f"--date={_texte(corps['date'], 'date')}")
        if corps.get("note"):
            options.append(f"--note={_texte(corps['note'], 'note')}")
        if corps.get("reste") is not None:
            options.append(f"--remaining={duree(corps['reste'], 'reste', zero=True)}")
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["task", "log"], projet, options, [id_, valeur])
        return resultat_ecriture(resultat, 201)

    @app.delete(PREFIXE + "/tasks/<id_>/time/<numero>")
    def supprimer_temps(id_, numero):
        id_ = identifiant(id_)
        if not numero.isdigit() or int(numero) < 1:
            raise ErreurApi(404, "invalid_entry_number", "numéro d'entrée invalide (1 = la première)")
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["task", "log"], projet, [f"--delete={numero}"], [id_])
        return resultat_ecriture(resultat)

    @app.put(PREFIXE + "/tasks/<id_>/remaining")
    def saisir_reste(id_):
        """Saisit le reste à faire : `{"reste": 60}` (minutes) ou `{"reste": "1h"}` ; gardé dans l'historique (burn-down)."""
        id_ = identifiant(id_)
        corps = corps_json()
        if set(corps) != {"reste"}:
            raise ErreurApi(400, "invalid_body", "le corps doit contenir « reste » seulement")
        projet = projet_demande()
        with moteur.ecriture:
            verifier_etag(id_, projet)
            resultat = moteur.ecrire(["task", "remaining"], projet, [], [id_, duree(corps["reste"], "reste", zero=True)])
        return resultat_ecriture(resultat)

    @app.post(PREFIXE + "/hooks/<source>")
    def recevoir_element(source):
        """Webhook entrant générique : applique l'état d'un élément externe au projet de la source (voir hooks_entrants)."""
        from . import hooks_entrants, reglages
        reglages.relire_si_change()               # `todo config set inbound.…` pris en compte sans redémarrer le serveur
        projet = hooks_entrants.sources().get(source) if hooks_entrants.RE_SOURCE.match(source) else None
        if projet is None:
            mesures.webhooks.inc("(inconnue)", "unknown_source")     # jamais le nom envoyé : séries en nombre borné
            raise ErreurApi(404, "unknown_source", "source inconnue (réglage [inbound] sources)")
        try:
            r = _recevoir_element(source, projet)
        except ErreurApi as e:
            mesures.webhooks.inc(source, e.code)
            raise
        mesures.webhooks.inc(source, r.get_json().get("action", "ok"))
        return r

    def _recevoir_element(source, projet):
        from . import hooks_entrants
        secret = hooks_entrants.secret(source)
        if not secret:
            raise ErreurApi(503, "no_secret", f"aucun secret pour cette source ({hooks_entrants.variable_secret(source)} "
                                              "ou [inbound] secret)")
        if not hooks_entrants.verifier_signature(secret, request.get_data(), request.headers.get("X-Todo-Signature", "")):
            raise ErreurApi(401, "invalid_signature", "signature X-Todo-Signature absente ou fausse")
        try:
            element = hooks_entrants.lire_element(corps_json())
            moteur.contexte.via = source          # historique et journal : « via github »
            with moteur.ecriture:
                bilan = hooks_entrants.appliquer(moteur, source, projet, element)
        except hooks_entrants.Refus as e:
            raise ErreurApi(e.statut, e.code, e.message) from None
        return repondre({"ok": True, "source": source, "project": projet, "id": element["id"], **bilan},
                        201 if bilan["action"] == "created" else 200)

    if web:
        from . import web as interface
        interface.enregistrer(app, moteur, token)
    return app


def servir(hote=None, port=None):
    """Lance le serveur (Werkzeug, multi-threads) : `todo serve`. Retourne un code de sortie."""
    from . import reglages
    hote = hote or reglages.obtenir("server", "host")
    port = port or reglages.obtenir("server", "port")
    try:
        app = creer_application()
    except RuntimeError as e:
        print(f" ❌ Erreur : {e}", file=sys.stderr)
        return 1
    if hote not in ("127.0.0.1", "localhost", "::1"):
        print(f" ⚠️  Le serveur écoute sur {hote} sans chiffrement : placez-le derrière un proxy HTTPS (le jeton circule en clair).",
              file=sys.stderr)
    print(f" 🌐 todo-cli {__version__} : interface web http://{hote}:{port}/  ·  API http://{hote}:{port}{PREFIXE}/  (Ctrl-C pour arrêter)")
    print(" ℹ️  Serveur de développement : pour un usage permanent, voir « Déploiement » du README (gunicorn, systemd, proxy HTTPS).")
    app.run(host=hote, port=port, threaded=True, use_reloader=False)
    return 0
