"""Webhook entrant générique : `POST /api/v1/hooks/<source>` recopie dans un projet l'état d'éléments externes.

Premier usage : les issues GitHub d'un dépôt, poussées par un script qui interroge GitHub (`gh`) à intervalle régulier.
Rien ici n'est propre à GitHub : la source envoie un **état** dans un format neutre, et todo l'applique.

    {"id": "github:lanig35/todo-cli#145", "title": "#145 …", "state": "open" | "closed" | "cancelled",
     "url": "https://…", "tags": ["bug"], "description": "…", "started": true | false,
     "updated": "2026-12-15T19:40:00Z"}

Seuls `id`, `title` et `updated` sont obligatoires (`state` vaut `open` par défaut ; `started` absent = sans avis).
`cancelled` (4.66.0) : fermé **sans être fait** (issue GitHub fermée « not planned » ou en doublon) : la tâche est annulée
(`task cancel`) au lieu d'être terminée.

Règles (décisions du 2026-12-15) :
  - élément inconnu et ouvert : la tâche est créée **dans la liste** du projet de la source (pas dans la boîte), avec les tags
    reçus et le nom de la source en tag ; l'adresse et la description vont dans la description de la tâche ;
  - élément inconnu et déjà fermé : rien n'est créé (un premier passage sur tout l'historique ne crée pas des dizaines de
    tâches terminées) ; il sera créé s'il est rouvert ;
  - élément connu et `updated` plus récent : seuls les **changements** de l'élément sont appliqués — titre modifié, tags
    ajoutés ou retirés, fermé (tâche terminée) ou rouvert (tâche rouverte, sortie de l'archive au besoin), `started` passé
    à vrai (`task start`) ou à faux (`task unstart`, « arrêter », depuis 4.58.0) ; ce qui a été fait
    à la main dans todo n'est pas écrasé : une tâche terminée à la main reste terminée tant que l'élément ne change pas d'état ;
  - `updated` identique ou plus ancien : rien (renvoyer le même état ne crée jamais de doublon) ;
  - tâche supprimée à la main : elle n'est jamais recréée.

Todo garde la correspondance élément → tâche dans `entrees_externes.json`, dans le dossier du projet, avec le dernier état
reçu (titre, tags, état, `updated`) : c'est à lui que l'état suivant est comparé. Changer le projet d'une source repart de
zéro dans le nouveau projet.

Sécurité : un secret par source (`TODO_INBOUND_SECRET_<SOURCE>`, sinon `[inbound] secret`), jamais le jeton de l'API ;
signature `X-Todo-Signature: sha256=<HMAC-SHA256 du corps brut>` (la même que celle du webhook sortant). Une source ne
touche qu'au projet que lui donne `[inbound] sources`. Rejouer un ancien corps signé ne fait rien (`updated` plus ancien).

Les écritures passent par le CLI (`add`, `task edit`, `done`, `task undone`, `archive restore`), comme le reste de l'API :
hooks, journal, historique (`via` = nom de la source), sauvegardes et `undo` s'appliquent.
"""
import hashlib
import hmac
import json
import os
import re
from datetime import UTC, datetime

from . import config, reglages

FICHIER = "entrees_externes.json"
RE_SOURCE = re.compile(r"^[a-z][a-z0-9_-]{0,19}$")
MAX_ID, MAX_TITRE, MAX_DESCRIPTION, MAX_URL = 200, 500, 4000, 1000
MAX_TAGS, MAX_TAG = 20, 50
FERMES = ("closed", "cancelled")          # cancelled : fermé sans être fait -> tâche annulée (4.66.0)
_CHAMPS = {"id", "title", "state", "url", "tags", "description", "updated", "started"}


class Refus(Exception):
    """Requête refusée : statut HTTP, code d'erreur, message."""

    def __init__(self, statut, code, message):
        super().__init__(message)
        self.statut, self.code, self.message = statut, code, message


# ---------------------------------------------------------------------------------------------------------- réglages
def sources():
    """Sources déclarées : {source: projet}, d'après `[inbound] sources` (« github=todo-dev, maison=perso »).

    Une entrée invalide est ignorée (avertissement par `admin doctor`, pas ici : une requête ne doit pas échouer pour une
    autre source)."""
    resultat = {}
    for morceau in (reglages.obtenir("inbound", "sources") or "").split(","):
        nom, _, projet = morceau.partition("=")
        nom, projet = nom.strip().lower(), projet.strip()
        if RE_SOURCE.match(nom) and config._MOTIF_PROJET.match(projet):
            resultat[nom] = projet
    return resultat


def variable_secret(source):
    """Variable d'environnement du secret propre à une source : TODO_INBOUND_SECRET_GITHUB."""
    return "TODO_INBOUND_SECRET_" + source.upper().replace("-", "_")


def secret(source):
    """Secret d'une source : sa variable d'environnement, sinon `[inbound] secret` (commun), sinon vide."""
    return os.environ.get(variable_secret(source)) or reglages.obtenir("inbound", "secret") or ""


def signature(secret_, corps):
    """Valeur de l'en-tête X-Todo-Signature pour un corps (octets)."""
    return "sha256=" + hmac.new(secret_.encode(), corps, hashlib.sha256).hexdigest()


def verifier_signature(secret_, corps, entete):
    """Vrai si l'en-tête porte la bonne signature du corps (comparaison à temps constant)."""
    return bool(entete) and hmac.compare_digest(signature(secret_, corps).encode(), entete.strip().encode())


# ---------------------------------------------------------------------------------------------------------- format neutre
def _date(valeur):
    """`updated` -> datetime UTC (ISO 8601, `Z` accepté ; sans fuseau = UTC)."""
    if not isinstance(valeur, str):
        raise Refus(400, "invalid_body", "« updated » doit être une date ISO 8601")
    try:
        d = datetime.fromisoformat(valeur.strip())
    except ValueError:
        raise Refus(422, "invalid_date", f"« updated » n'est pas une date ISO 8601 : {valeur!r}") from None
    return (d.replace(tzinfo=UTC) if d.tzinfo is None else d).astimezone(UTC)


def _ligne(valeur, nom, maximum, obligatoire=False):
    if valeur is None and not obligatoire:
        return ""
    if not isinstance(valeur, str):
        raise Refus(400, "invalid_body", f"« {nom} » doit être une chaîne")
    valeur = " ".join(valeur.split())
    if obligatoire and not valeur:
        raise Refus(422, "empty_title" if nom == "title" else "invalid_body", f"« {nom} » est obligatoire")
    if len(valeur) > maximum:
        raise Refus(422, "too_long", f"« {nom} » dépasse {maximum} caractères")
    return valeur


def normaliser_tag(tag):
    """Tag tel que todo le garde : minuscules, espaces réduits, sans virgule (séparateur de `--tags`)."""
    return " ".join(tag.replace(",", " ").split()).lower()[:MAX_TAG]


def lire_element(corps):
    """Élément validé d'après le corps JSON (dict) : id, titre, etat, url, tags (triés, normalisés), description, maj."""
    if not isinstance(corps, dict):
        raise Refus(400, "invalid_body", "le corps doit être un objet JSON")
    inconnus = set(corps) - _CHAMPS
    if inconnus:
        raise Refus(400, "invalid_body", f"champs inconnus : {', '.join(sorted(inconnus))}")
    id_ = _ligne(corps.get("id"), "id", MAX_ID, obligatoire=True)
    titre = _ligne(corps.get("title"), "title", MAX_TITRE, obligatoire=True)
    etat = corps.get("state", "open")
    if etat not in ("open",) + FERMES:
        raise Refus(422, "invalid_state", "« state » vaut open, closed ou cancelled")
    url = _ligne(corps.get("url"), "url", MAX_URL)
    if url and not re.match(r"^https?://", url):
        raise Refus(422, "invalid_url", "« url » doit commencer par http:// ou https://")
    tags = corps.get("tags") or []
    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
        raise Refus(400, "invalid_body", "« tags » doit être une liste de chaînes")
    tags = sorted({normaliser_tag(t) for t in tags} - {""})
    if len(tags) > MAX_TAGS:
        raise Refus(422, "too_many_tags", f"{MAX_TAGS} tags au plus")
    description = corps.get("description")
    if description is not None and not isinstance(description, str):
        raise Refus(400, "invalid_body", "« description » doit être une chaîne")
    description = (description or "").strip()
    if len(description) > MAX_DESCRIPTION:
        raise Refus(422, "too_long", f"« description » dépasse {MAX_DESCRIPTION} caractères")
    demarre = corps.get("started")
    if demarre is not None and not isinstance(demarre, bool):
        raise Refus(400, "invalid_body", "« started » vaut true ou false")
    if "updated" not in corps:
        raise Refus(422, "invalid_date", "« updated » est obligatoire")
    return {"id": id_, "titre": titre, "etat": etat, "url": url, "tags": tags, "description": description,
            "demarre": demarre, "maj": _date(corps["updated"])}


# ---------------------------------------------------------------------------------------------------------- correspondances
def _chemin(projet):
    """Fichier des correspondances d'un projet, dans le dossier du projet (il le suit s'il est renommé).

    Calculé à chaque appel d'après `[general] db_dir` : le serveur tourne longtemps, `config.dossier()` est mémorisé."""
    racine = reglages.obtenir("general", "db_dir")
    dossier = racine if projet == config.PROJET_DEFAUT else os.path.join(racine, config._SOUS_DOSSIER, projet)
    return os.path.join(dossier, FICHIER)


def lire_correspondances(projet):
    """{source: {id externe: entrée}} d'un projet ; fichier absent ou illisible = vide."""
    try:
        with open(_chemin(projet), encoding="utf-8") as f:
            donnees = json.load(f)
    except (OSError, ValueError):
        return {}
    return donnees if isinstance(donnees, dict) else {}


def ecrire_correspondances(projet, donnees):
    chemin = _chemin(projet)
    temporaire = chemin + ".tmp"
    with open(temporaire, "w", encoding="utf-8") as f:
        json.dump(donnees, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(temporaire, chemin)


def _entree(element, tache, supprimee=False, ancienne=None):
    """Dernier état reçu ; `started` absent de l'envoi = on garde le dernier connu."""
    demarre = element["demarre"] if element["demarre"] is not None else (ancienne or {}).get("demarre")
    return {"tache": tache, "titre": element["titre"], "tags": element["tags"], "etat": element["etat"],
            "demarre": demarre, "maj": element["maj"].isoformat().replace("+00:00", "Z"), "supprimee": supprimee}


# ---------------------------------------------------------------------------------------------------------- application
def description_tache(element):
    """Description de la tâche créée : la description reçue, puis l'adresse de l'élément."""
    morceaux = [element["description"]] if element["description"] else []
    if element["url"]:
        morceaux.append(element["url"])
    return "\n\n".join(morceaux)


def _creer(moteur, source, projet, element):
    options = ["--literal"]
    tags = sorted(set(element["tags"]) | {source})
    options.append("--tags=" + ",".join(tags))
    if description_tache(element):
        options.append("--desc=" + description_tache(element))
    resultat = moteur.ecrire(["add"], projet, options, [element["titre"]])
    return resultat["tasks"][0]["id"]


def _trouver(moteur, projet, tache):
    """Où est la tâche : ("liste", tâche), ("archive", tâche) ou (None, None) si elle a été supprimée."""
    from .serveur import ErreurApi
    try:
        return "liste", moteur.json(["show", tache], projet)
    except ErreurApi as e:
        if e.statut != 404:
            raise
    archivees = moteur.json(["archive", "list"], projet, [f"--id={tache}"])
    archivees = [t for t in archivees if t.get("id") == tache] if isinstance(archivees, list) else []
    return ("archive", archivees[0]) if archivees else (None, None)


def appliquer(moteur, source, projet, element):
    """Applique l'état `element` reçu de `source` ; à appeler sous `moteur.ecriture`.

    Retourne {"action": created|updated|unchanged|ignored, "task": id|None, "changes": [...], "reason"?}."""
    if not os.path.isdir(os.path.dirname(_chemin(projet))):
        raise Refus(404, "unknown_project", f"le projet '{projet}' de cette source n'existe pas ([inbound] sources)")
    toutes = lire_correspondances(projet)
    connues = toutes.setdefault(source, {})
    ancienne = connues.get(element["id"])

    def enregistrer(entree):
        connues[element["id"]] = entree
        ecrire_correspondances(projet, toutes)

    if ancienne is None or (ancienne.get("tache") is None and not ancienne.get("supprimee")):
        if ancienne is not None and element["maj"] <= _date(ancienne["maj"]):
            return {"action": "unchanged", "task": None, "changes": []}
        if element["etat"] in FERMES:
            enregistrer(_entree(element, None))
            return {"action": "ignored", "task": None, "changes": [], "reason": "closed"}
        tache = _creer(moteur, source, projet, element)
        changements = ["created"]
        if element["demarre"]:
            moteur.ecrire(["task", "start"], projet, ["-y"], [tache])
            changements.append("started")
        enregistrer(_entree(element, tache))
        return {"action": "created", "task": tache, "changes": changements}

    tache = ancienne["tache"]
    if ancienne.get("supprimee"):
        return {"action": "ignored", "task": None, "changes": [], "reason": "deleted"}
    if element["maj"] <= _date(ancienne["maj"]):
        return {"action": "unchanged", "task": tache, "changes": []}

    lieu, actuelle = _trouver(moteur, projet, tache)
    if lieu is None:                                  # supprimée à la main : jamais recréée
        enregistrer(_entree(element, tache, supprimee=True, ancienne=ancienne))
        return {"action": "ignored", "task": None, "changes": [], "reason": "deleted"}

    changements = []
    ajoutes = sorted(set(element["tags"]) - set(ancienne.get("tags") or []))
    retires = sorted(set(ancienne.get("tags") or []) - set(element["tags"]))
    titre_change = element["titre"] != ancienne.get("titre")
    rouvrir = element["etat"] == "open" and ancienne.get("etat") in FERMES
    fermer = element["etat"] in FERMES and ancienne.get("etat") == "open"
    demarrer = element["demarre"] is True and ancienne.get("demarre") is not True     # None = jamais reçu
    arreter = element["demarre"] is False and ancienne.get("demarre") is True

    if rouvrir and lieu == "archive":
        code, _, erreur = moteur.lancer(["archive", "restore"], projet, fin=[tache])
        if code != 0:
            from .serveur import ErreurApi, nettoyer
            raise ErreurApi(409, "restore_failed", nettoyer(erreur))
        lieu = "liste"
        changements.append("restored")
    if lieu == "liste" and (titre_change or ajoutes or retires):
        options = ["-y"]
        if titre_change:
            options.append("--title=" + element["titre"])
            changements.append("title")
        if ajoutes:
            options.append("--add-tag=" + ",".join(ajoutes))
            changements.append("tags_added")
        if retires:
            options.append("--remove-tag=" + ",".join(retires))
            changements.append("tags_removed")
        moteur.ecrire(["task", "edit"], projet, options, [tache])
    termine = (actuelle or {}).get("statut") == "TERMINE"
    demarree = bool((actuelle or {}).get("demarree"))
    if arreter and lieu == "liste" and demarree:          # avant `done`, qui garde la date de démarrage
        moteur.ecrire(["task", "unstart"], projet, ["-y"], [tache])
        changements.append("stopped")
        demarree = False
    if fermer and lieu == "liste" and not termine:
        if element["etat"] == "cancelled":                # fermé sans être fait : annulée, pas terminée
            moteur.ecrire(["task", "cancel"], projet, ["-y"], [tache])
            changements.append("cancelled")
        else:
            moteur.ecrire(["done"], projet, ["-y", "--force"], [tache])
            changements.append("done")
        termine = True
    if rouvrir and termine:
        moteur.ecrire(["task", "undone"], projet, ["-y"], [tache])   # terminée ou annulée ; `undone` efface aussi le démarrage
        changements.append("reopened")
        termine, demarree = False, False
        demarrer = demarrer or element["demarre"] is True     # rouverte alors qu'elle est en cours chez la source
    if demarrer and lieu == "liste" and not termine and not demarree:
        moteur.ecrire(["task", "start"], projet, ["-y"], [tache])
        changements.append("started")
    enregistrer(_entree(element, tache, ancienne=ancienne))
    return {"action": "updated" if changements else "unchanged", "task": tache, "changes": changements}
