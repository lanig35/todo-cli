"""Journal des changements : registre ordonné de ce qui a été modifié, par projet (étude « flux de changements »).

Un fichier `changes.jsonl` par projet, à côté de la base (hors base : ni sauvegardé, ni touché par restore/reset/undo),
en ajout seulement, une entrée JSON par ligne :

    {"seq": 121, "id": "3f9a…", "type": "done", "time": "2026-11-27T20:31:02"}
    {"seq": 122, "id": "b71c…", "type": "remove", "time": "…", "deleted": true}
    {"seq": 123, "type": "resync", "command": "import", "time": "…"}

- `seq` : numéro strictement croissant, propre au projet, attribué sous un verrou de fichier (plusieurs `todo` peuvent
  écrire en même temps). Il ne redescend jamais, même après une purge.
- `type` : la commande qui a modifié la tâche (add, edit, done, undone, start, unstart, postpone, remove, move, step_add…).
  Terminer une tâche récurrente ajoute aussi une entrée `add` pour l'occurrence suivante qu'elle crée.
  `deleted: true` : la tâche n'est plus dans la liste de ce projet (suppression, déplacement vers un autre projet ou archivage).
  Avec `include_docs`, une tâche qui est maintenant dans l'archive porte en plus `archived: true` et `task` (sa version archivée).
- `resync` (sans `id`) : une commande a modifié la base sans désigner de tâche (import, restore, undo…) ; un lecteur du flux
  doit tout relire. `command` donne la commande en cause.
- Le journal ne contient jamais le contenu des tâches (ni titres, ni descriptions) : seulement des identifiants.

Réglages `[changes]` : enabled, max_entries (nombre d'entrées gardées), retention (jours). La purge garde toujours la
dernière entrée, pour que la séquence continue ; un lecteur dont `since` est plus ancien que la première entrée gardée doit
tout relire (l'API répondra 410).

Écrire le journal ne doit jamais faire échouer une commande : toute erreur est ignorée (avertissement au journal des actions).
"""
import contextlib
import dbm
import hashlib
import json
import os
import time
from datetime import datetime

try:
    import fcntl
except ImportError:                  # plateforme sans fcntl : pas de verrou
    fcntl = None

from . import config, journal, reglages

# Commandes qui ne touchent pas aux tâches du projet : jamais journalisées.
_IGNOREES = ("view_", "project_")
_SUPPRESSIONS = ("remove",)          # la tâche a quitté le projet
# Commandes qui touchent à un nombre inconnu de tâches sans toujours les désigner : on compare la base avant/après.
GLOBALES = ("undo", "restore", "reset", "import", "seed", "sync", "archive", "unarchive",
            "inbox_add", "inbox_file", "inbox_mail", "inbox_fetch", "inbox_triage", "inbox_clear")
MAX_DIFFERENCES = 1000               # au-delà, une seule entrée `resync` (le lecteur relit tout) plutôt que des milliers d'entrées
PAS_SURVEILLANCE = 0.5               # secondes entre deux regards sur le journal (--follow)
MARGE_PURGE = 0.1                    # on ne réécrit le fichier qu'après 10 % de dépassement de max_entries


def chemin(dossier=None):
    return os.path.join(dossier or config.DB_DIR, config._FICHIERS["CHANGES_FILE"])


@contextlib.contextmanager
def _verrou(fichier, delai=5):
    """Verrou exclusif sur `<fichier>.lock` ; None si on ne l'obtient pas à temps (l'entrée est alors perdue, sans bruit)."""
    if fcntl is None:
        yield True
        return
    try:
        fd = os.open(fichier + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        yield None
        return
    limite = time.monotonic() + delai
    obtenu = False
    while not obtenu:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            obtenu = True
        except BlockingIOError:
            if time.monotonic() >= limite:
                break
            time.sleep(0.02)
        except OSError:
            break
    try:
        yield True if obtenu else None
    finally:
        os.close(fd)


def _lignes(fichier):
    """Entrées valides du fichier (une ligne illisible, par exemple coupée par un plantage, est ignorée)."""
    try:
        with open(fichier, encoding="utf-8") as f:
            for ligne in f:
                try:
                    e = json.loads(ligne)
                except ValueError:
                    continue
                if isinstance(e, dict) and isinstance(e.get("seq"), int):
                    yield e
    except OSError:
        return


def _derniere_sequence(fichier):
    """Dernier numéro écrit, lu depuis la fin du fichier (0 si vide ou absent)."""
    try:
        with open(fichier, "rb") as f:
            f.seek(0, os.SEEK_END)
            taille = f.tell()
            lu = min(taille, 4096)
            while True:
                f.seek(taille - lu)
                bloc = f.read(lu)
                for ligne in reversed(bloc.splitlines()):
                    try:
                        e = json.loads(ligne)
                    except ValueError:
                        continue
                    if isinstance(e, dict) and isinstance(e.get("seq"), int):
                        return e["seq"]
                if lu >= taille:
                    return 0
                lu = min(taille, lu * 4)
    except OSError:
        return 0


def derniere_sequence(dossier=None):
    return _derniere_sequence(chemin(dossier))


def premiere_sequence(dossier=None):
    """Numéro de la plus ancienne entrée gardée (0 si le journal est vide)."""
    for e in _lignes(chemin(dossier)):
        return e["seq"]
    return 0


def lire(depuis=0, limite=None, dossier=None):
    """Entrées de `seq` > `depuis`, dans l'ordre, au plus `limite`."""
    sortie = []
    for e in _lignes(chemin(dossier)):
        if e["seq"] > depuis:
            sortie.append(e)
            if limite and len(sortie) >= limite:
                break
    return sortie


def _trop_vieille(entree):
    jours = reglages.obtenir("changes", "retention")
    try:
        return bool(jours) and datetime.fromisoformat(entree["time"]).timestamp() < datetime.now().timestamp() - jours * 86400
    except (KeyError, ValueError):
        return False


def _purger(fichier):
    """Retire les entrées au-delà de max_entries ou plus anciennes que `retention` jours, sauf la dernière. Sous verrou."""
    maxi = reglages.obtenir("changes", "max_entries")
    entrees = list(_lignes(fichier))
    gardees = [e for e in entrees[-maxi:] if not _trop_vieille(e)] or entrees[-1:]
    if len(gardees) == len(entrees):
        return
    tmp = f"{fichier}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for e in gardees:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    os.replace(tmp, fichier)


def ajouter(entrees, dossier=None):
    """Ajoute des entrées (dicts sans `seq` ni `time`) au journal du dossier de projet ; retourne les entrées écrites.

    Les numéros sont attribués sous verrou, à la suite du dernier. Ne lève jamais.
    """
    fichier = chemin(dossier)
    ecrites = []
    try:
        os.makedirs(os.path.dirname(fichier), exist_ok=True)
        with _verrou(fichier) as ok:
            if not ok:
                journal.avertir("changes_lock")
                return []
            seq = _derniere_sequence(fichier)
            maintenant = datetime.now().replace(microsecond=0).isoformat()
            with open(fichier, "a+", encoding="utf-8") as f:
                f.seek(0, os.SEEK_END)
                if f.tell():                                              # écriture précédente coupée net : on referme la ligne
                    f.seek(f.tell() - 1)
                    if f.read(1) != "\n":
                        f.write("\n")
                for e in entrees:
                    seq += 1
                    entree = {"seq": seq, "time": maintenant, **e}
                    f.write(json.dumps(entree, ensure_ascii=False) + "\n")
                    ecrites.append(entree)
            premiere = next(_lignes(fichier), None)                       # première ligne seulement : pas de relecture complète
            if premiere and (seq - premiere["seq"] + 1 > reglages.obtenir("changes", "max_entries") * (1 + MARGE_PURGE)
                             or _trop_vieille(premiere)):
                _purger(fichier)
    except Exception as e:
        journal.avertir("changes_write", erreur=str(e))
    return ecrites


_avant = None                        # empreintes de la base avant la commande en cours (commandes globales)


def instantane():
    """{id: empreinte de la valeur brute} de la base du projet courant ; {} si absente ou illisible."""
    try:
        if not (os.path.exists(config.DB_NAME) or os.path.exists(config.DB_NAME + ".db")):
            return {}
        with dbm.open(config.DB_NAME, "r") as db:
            return {k.decode("utf-8", errors="replace"): hashlib.sha1(db[k]).digest() for k in db.keys()}
    except Exception:
        return {}


def memoriser_avant():
    """À appeler (verrou pris) avant une commande globale : l'état de la base servira à calculer ce qu'elle a touché."""
    global _avant
    _avant = instantane() if reglages.obtenir("changes", "enabled") else None


def _differences(avant, apres):
    """Entrées (sans type) des tâches ajoutées/modifiées, puis disparues, entre deux instantanés."""
    touchees = [{"id": i} for i, h in apres.items() if avant.get(i) != h]
    parties = [{"id": i, "deleted": True} for i in avant if i not in apres]
    return touchees + parties


@contextlib.contextmanager
def comparer(commande):
    """Journalise tout ce que le bloc a changé dans la base (archivage automatique, par exemple). Ne lève jamais."""
    avant = instantane() if reglages.obtenir("changes", "enabled") else None
    try:
        yield
    finally:
        if avant is not None:
            try:
                _ecrire_differences(commande, avant, instantane())
            except Exception:
                pass


def _ecrire_differences(commande, avant, apres):
    diff = _differences(avant, apres)
    if len(diff) > MAX_DIFFERENCES:
        ajouter([{"type": "resync", "command": commande}])
    elif diff:
        ajouter([{"type": commande, **d} for d in diff])


def _occurrences_creees(ids):
    """Occurrences suivantes (à faire) des tâches `ids` : terminer une tâche récurrente en crée une, que la commande ne désigne pas."""
    from .stockage import _normaliser_tache
    trouvees = []
    try:
        with dbm.open(config.DB_NAME, "r") as db:
            for i in ids:
                brut = db.get(i.encode("utf-8")) if isinstance(i, str) else db.get(i)
                if brut is None:
                    continue
                suivante = _normaliser_tache(brut).get("suivante")
                autre = db.get(suivante.encode("utf-8")) if suivante else None
                if autre is not None and suivante not in ids and _normaliser_tache(autre)["statut"] == config.STATUT_A_FAIRE:
                    trouvees.append(suivante)
    except Exception:
        pass
    return trouvees


def enregistrer(commande, ids, vers=None):
    """Journalise une commande qui vient de modifier quelque chose (appelé par `hooks.declencher`). Ne lève jamais.

    `ids` : identifiants COMPLETS des tâches touchées ; vide : la commande ne désigne pas de tâche (entrée `resync`).
    Pour les commandes de GLOBALES (undo, restore, reset, import, archive…), la base est comparée à son état d'avant :
    une entrée par tâche ajoutée, modifiée ou disparue (`deleted`), ou un seul `resync` au-delà de MAX_DIFFERENCES.
    `vers` : projet de destination d'un `move` (la tâche y apparaît, et disparaît du projet courant).
    """
    try:
        if not commande or commande.startswith(_IGNOREES) or not reglages.obtenir("changes", "enabled"):
            return
        avant = _avant
        if avant is not None and commande in GLOBALES:    # commande globale : ce qui a réellement changé, tâche par tâche
            _ecrire_differences(commande, avant, instantane())
            return
        if ids:
            sortant = commande in _SUPPRESSIONS or (commande == "move" and vers)
            entrees = [{"id": i, "type": commande, **({"deleted": True} if sortant else {})} for i in ids]
            if commande == "done" or commande.startswith("step"):      # l'occurrence suivante d'une tâche récurrente est nouvelle : le flux doit la dire
                entrees += [{"id": i, "type": "add"} for i in _occurrences_creees(ids)]
        else:
            entrees = [{"type": "resync", "command": commande}]
        ajouter(entrees)
        if commande == "move" and vers and ids and config.existe(vers):
            ajouter([{"id": i, "type": "move"} for i in ids], dossier=config.dossier_du_projet(vers))
    except Exception:
        pass


# ------------------------------------------------------------------ lecture (flux)
LIMITE_DEFAUT, LIMITE_MAX = 100, 1000


class FluxPerime(Exception):
    """`since` hors de ce que le journal sait : trop ancien (purgé) ou dans le futur ; le lecteur doit tout relire."""


def _taches_courantes():
    from . import dependances, etapes
    from .stockage import _lire_taches
    return {t["id"]: etapes.avec_progression(t) for t in dependances.annoter(_lire_taches())}


def _archivees(identifiants):
    """{id: tâche archivée} pour ceux des `identifiants` qui sont dans l'archive du projet courant ({} si elle manque ou est illisible)."""
    from .stockage import _normaliser_tache
    trouvees = {}
    try:
        if not (os.path.exists(config.ARCHIVE_NAME) or os.path.exists(config.ARCHIVE_NAME + ".db")):
            return trouvees
        with dbm.open(config.ARCHIVE_NAME, "r") as archive:
            for i in identifiants:
                try:
                    brut = archive.get(i.encode("utf-8"))
                    if brut is not None:
                        trouvees[i] = {**_normaliser_tache(brut), "id": i}
                except ValueError:
                    continue
    except Exception:
        pass
    return trouvees


def flux(depuis=0, limite=LIMITE_DEFAUT, inclure=False, tag=None, statut=None, prio=None, dossier=None):
    """Lecture instantanée du journal : `{"results": [...], "last_seq": N}`, au plus `limite` entrées de `seq` > `depuis`.

    `inclure` : ajoute `task` (la tâche telle qu'elle est maintenant) aux entrées dont la tâche existe encore.
    `tag`, `statut` (todo/done), `prio` : ne gardent que les entrées dont la tâche existe encore et correspond ; les
    suppressions, les `resync` et les tâches introuvables passent toujours (un lecteur doit les voir). `last_seq` est la
    dernière entrée examinée, filtrée ou non : le lecteur reprend de là. Lève FluxPerime si `depuis` est invalide.
    """
    from .filtres import garder
    dernier, premier = derniere_sequence(dossier), premiere_sequence(dossier)
    if depuis > dernier or (premier and depuis < premier - 1):
        raise FluxPerime(f"séquence {depuis} : le journal couvre {premier}–{dernier}, il n'est plus conservé jusque-là (relire toutes les tâches)")
    limite = max(1, min(limite or LIMITE_DEFAUT, LIMITE_MAX))
    filtre = bool(tag or statut or prio)
    courantes = _taches_courantes() if (inclure or filtre) else {}
    resultats, derniere = [], depuis
    for e in _lignes(chemin(dossier)):
        if e["seq"] <= depuis:
            continue
        if len(resultats) >= limite:
            break
        derniere = e["seq"]
        t = courantes.get(e.get("id"))
        if filtre and t is not None and not e.get("deleted"):
            if (tag and not garder(t, tags=[tag])) or (statut and (t["statut"] == config.STATUT_A_FAIRE) != (statut == "todo")) \
                    or (prio and t["priorite"] != prio):
                continue
        if inclure and t is not None and not e.get("deleted"):
            e = {**e, "task": t}
        resultats.append(e)
    if inclure:             # une tâche sortie de la liste est peut-être dans l'archive : on la joint (`archived`)
        archivees = _archivees({e["id"] for e in resultats if e.get("deleted") and e.get("id")})
        resultats = [{**e, "archived": True, "task": archivees[e["id"]]} if e.get("deleted") and e.get("id") in archivees else e for e in resultats]
    return {"results": resultats, "last_seq": derniere}
