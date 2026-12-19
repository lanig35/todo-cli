"""Historique des tâches : les versions successives de chaque tâche, pour revenir en arrière.

Chaque projet a une base DBM `todo_history` (copiée dans les sauvegardes avec la liste et l'archive, donc restaurée avec elles) :
l'identifiant d'une tâche y est associé à la liste de ses versions, de la plus ancienne à la plus récente, dont la dernière est
toujours l'état courant :

    {"n": 3, "date": "2026-12-05T13:20:11", "commande": "note", "rev": 7, "origine": "portable", "maj": "…", "tache": {…}}

`via` (facultatif) : le client qui a demandé l'écriture par l'API (en-tête X-Todo-Via, par exemple `mcp`).

`n` est un numéro de version propre à la tâche (il ne se réutilise pas quand les plus anciennes versions sont élaguées) ;
`tache` est le contenu sans les champs de révision ni l'identifiant. Règles :

- l'historique est local : la synchronisation ne l'échange pas (une écriture reçue d'une autre machine y est une version comme une autre) ;
- une tâche archivée n'a pas d'historique : il est supprimé à l'archivage et repart d'une version initiale si elle est récupérée ;
- supprimer une tâche supprime son historique ;
- il est borné par `[history] max_versions` et `[history] retention_days` (la dernière version est toujours gardée) ;
- jamais bloquant : une erreur d'accès à l'historique n'empêche pas l'écriture de la tâche.
"""
import dbm
import glob
import json
import os
import re
import time

from . import config, reglages, revision

_FORMAT_DATE = "%Y-%m-%dT%H:%M:%S"
_ABSENTE = "(avant l'historique)"


def actif():
    return bool(reglages.obtenir("history", "enabled"))


def _existe():
    return bool(glob.glob(f"{config.HISTORY_NAME}*"))


def _identifiant(cle):
    return cle.decode("utf-8", errors="replace") if isinstance(cle, bytes) else str(cle)


def _decoder(brut):
    try:
        versions = json.loads(brut.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return []
    return [v for v in versions if isinstance(v, dict) and isinstance(v.get("tache"), dict) and isinstance(v.get("n"), int)] \
        if isinstance(versions, list) else []


def lire(identifiant):
    """Versions de la tâche (de la plus ancienne à la plus récente), [] s'il n'y en a pas."""
    if not _existe():
        return []
    try:
        with dbm.open(config.HISTORY_NAME, "r") as base:
            brut = base.get(_identifiant(identifiant).encode("utf-8"))
    except (OSError, *dbm.error):
        return []
    return _decoder(brut) if brut is not None else []


def identifiants():
    """Identifiants des tâches qui ont un historique."""
    if not _existe():
        return []
    try:
        with dbm.open(config.HISTORY_NAME, "r") as base:
            return sorted(_identifiant(k) for k in base.keys())
    except (OSError, *dbm.error):
        return []


def via():
    """Client qui a demandé l'écriture (variable TODO_VIA, posée par `todo serve` d'après l'en-tête X-Todo-Via), ou None."""
    valeur = os.environ.get("TODO_VIA", "").strip().lower()
    return valeur if re.match(r"^[a-z][a-z0-9_-]{0,19}$", valeur) else None


def _version(n, t, commande, date=None):
    rev, origine, maj = revision.lire(t)
    version = {"n": n, "date": date or time.strftime(_FORMAT_DATE), "commande": commande, "tache": revision.contenu_sans_revision(t)}
    if via() and commande != _ABSENTE:
        version["via"] = via()
    if rev:
        version.update(rev=rev, origine=origine, maj=maj)
    return version


def _commande():
    from . import journal
    return journal.bilan().get("commande") or "todo"


def _elaguer(versions):
    """Applique la rétention : durée (la dernière version est toujours gardée) puis nombre de versions."""
    jours = reglages.obtenir("history", "retention_days")
    if jours and len(versions) > 1:
        limite = time.strftime(_FORMAT_DATE, time.localtime(time.time() - jours * 86400))
        versions = [v for v in versions[:-1] if not v.get("date") or v["date"] >= limite] + versions[-1:]
    maximum = reglages.obtenir("history", "max_versions")
    return versions[-maximum:]


def noter(cle, avant, apres):
    """Enregistre l'écriture d'une tâche vivante : `avant` est son entrée stockée juste avant (dict, ou None si elle est nouvelle
    dans la liste), `apres` la version qui vient d'être estampillée. Sans effet si l'historique est désactivé ; ne lève jamais."""
    if not actif() or not isinstance(apres, dict):
        return
    identifiant = _identifiant(cle)
    try:
        os.makedirs(os.path.dirname(os.path.abspath(config.HISTORY_NAME)), exist_ok=True)
        with dbm.open(config.HISTORY_NAME, "c") as base:
            cle_b = identifiant.encode("utf-8")
            versions = _decoder(base[cle_b]) if cle_b in base else []
            if not versions and isinstance(avant, dict):                 # tâche d'avant l'historique : sa version d'alors devient la première
                versions = [_version(1, avant, _ABSENTE)]
            contenu = revision.contenu_sans_revision(apres)
            if versions and versions[-1]["tache"] == contenu:            # même contenu (restauration, réestampillage) : la dernière version suit
                rev, origine, maj = revision.lire(apres)
                if rev:
                    versions[-1].update(rev=rev, origine=origine, maj=maj)
            else:
                versions.append(_version(versions[-1]["n"] + 1 if versions else 1, apres, _commande()))
            base[cle_b] = json.dumps(_elaguer(versions), ensure_ascii=False)
    except (OSError, ValueError, *dbm.error):
        pass


def supprimer(identifiants):
    """Supprime l'historique de ces tâches (suppression, archivage, déplacement). Sans effet si rien n'existe."""
    if not _existe():
        return
    try:
        with dbm.open(config.HISTORY_NAME, "w") as base:
            for identifiant in identifiants:
                cle = _identifiant(identifiant).encode("utf-8")
                if cle in base:
                    del base[cle]
    except (OSError, *dbm.error):
        pass


def purger(identifiants=None):
    """Efface l'historique de ces tâches, ou de tout le projet si `identifiants` est None. Retourne le nombre de tâches concernées."""
    if not _existe():
        return 0
    try:
        with dbm.open(config.HISTORY_NAME, "w") as base:
            visees = [k for k in base.keys()] if identifiants is None else [k for k in (i.encode("utf-8") for i in identifiants) if k in base]
            for cle in visees:
                del base[cle]
            return len(visees)
    except (OSError, *dbm.error):
        return 0


def _valeur(valeur):
    """Un champ absent, None, vide ou liste vide : même valeur (une tâche récente enregistre des champs vides que l'ancienne n'avait pas)."""
    return None if valeur in (None, "", [], {}) else valeur


def champs_modifies(avant, apres):
    """Noms des champs qui diffèrent entre deux contenus de tâche (dicts)."""
    differents = {c for c in set(avant) | set(apres) if _valeur(avant.get(c)) != _valeur(apres.get(c))}
    # `etat` (4.60.0) absent d'une tâche plus ancienne : sa première réécriture l'ajoute avec la valeur déduite, sans rien changer
    if "etat" in differents and "etat" not in avant:
        from .etats import deduire
        if apres.get("etat") == deduire(avant):
            differents.discard("etat")
    return sorted(differents)


def version(identifiant, numero):
    """La version de ce numéro, ou None."""
    return next((v for v in lire(identifiant) if v["n"] == numero), None)
