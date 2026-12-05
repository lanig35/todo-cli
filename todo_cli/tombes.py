"""Tombes : la trace des tâches supprimées, pour que la synchronisation propage une suppression au lieu de la défaire.

Sans tombe, une machine qui n'a plus une tâche ne peut pas savoir si elle l'a supprimée ou si elle ne l'a jamais reçue.
Chaque projet a un fichier `tombstones.json` (hors base : ni sauvegardé, ni touché par `undo`/`restore`) qui associe
l'identifiant d'une tâche supprimée à une version postérieure à la dernière qu'elle a eue :

    {"<id>": {"rev": 4, "origine": "portable", "maj": "000001764…", "supprimee": "2026-11-30T13:52:10"}}

La tombe ne contient ni titre ni contenu. Elle est comparée à la tâche de même identifiant avec la même clé d'ordre
(`revision.cle_ordre`) : la plus récente gagne, donc une tâche réécrite ou restaurée après sa suppression redevient vivante.
Les tombes de plus de `[sync] tombstone_retention` mois sont purgées au fil des écritures.
"""
import json
import os
import time

from . import config, historique, reglages, revision

_FORMAT_DATE = "%Y-%m-%dT%H:%M:%S"
_SECONDES_PAR_MOIS = 30 * 86400


def chemin():
    """Fichier des tombes du projet courant."""
    return config.TOMBSTONES_FILE


def _valide(tombe):
    return (isinstance(tombe, dict) and revision.valide("rev", tombe.get("rev")) and revision.valide("origine", tombe.get("origine"))
            and revision.valide("maj", tombe.get("maj")) and isinstance(tombe.get("supprimee"), str))


def lire_fichier(fichier=None):
    """Lit les tombes : retourne `(tombes, probleme)` ; `probleme` est None, ou un texte si le fichier est illisible
    ou contient des entrées invalides (celles-ci sont alors absentes de `tombes`)."""
    fichier = fichier or chemin()
    try:
        with open(fichier, encoding="utf-8") as f:
            brut = json.load(f)
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError) as e:
        return {}, f"fichier illisible ({e})"
    if not isinstance(brut, dict):
        return {}, "structure inattendue (un objet est attendu)"
    valides = {i: t for i, t in brut.items() if _valide(t)}
    if len(valides) != len(brut):
        return valides, f"{len(brut) - len(valides)} entrée(s) invalide(s)"
    return valides, None


def lire(fichier=None):
    """Tombes du projet : `{identifiant: tombe}` (vide si le fichier manque ou est illisible)."""
    return lire_fichier(fichier)[0]


def _ecrire(tombes, fichier):
    temporaire = f"{fichier}.tmp"
    with open(temporaire, "w", encoding="utf-8") as f:
        json.dump(tombes, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(temporaire, fichier)


def _expiree(tombe, maintenant, mois):
    if not mois:
        return False
    try:
        return maintenant - time.mktime(time.strptime(tombe["supprimee"], _FORMAT_DATE)) > mois * _SECONDES_PAR_MOIS
    except (ValueError, OverflowError):
        return False


def _charger_pour_ecriture(fichier):
    """Tombes actuelles ; un fichier illisible est mis de côté (`.corrompu`) plutôt qu'écrasé en silence."""
    tombes, probleme = lire_fichier(fichier)
    if probleme and probleme.startswith(("fichier illisible", "structure")):
        os.replace(fichier, f"{fichier}.corrompu")
    return tombes


def enregistrer(supprimees, fichier=None):
    """Note la suppression de tâches : `supprimees` = [(identifiant, dernière version connue ou None)].

    La tombe est postérieure à cette dernière version (et à une éventuelle tombe déjà là). Purge au passage les tombes expirées.
    """
    supprimees = list(supprimees)
    if not supprimees:
        return
    if fichier is None:
        historique.supprimer([identifiant for identifiant, _ in supprimees])     # supprimer une tâche supprime son historique
    fichier = fichier or chemin()
    os.makedirs(os.path.dirname(fichier), exist_ok=True)
    tombes = _charger_pour_ecriture(fichier)
    maintenant = time.time()
    mois = reglages.obtenir("sync", "tombstone_retention")
    for identifiant, derniere in supprimees:
        tombe = revision.estampiller({}, derniere, tombes.get(identifiant))
        tombe["supprimee"] = time.strftime(_FORMAT_DATE, time.localtime(maintenant))
        tombes[identifiant] = tombe
    tombes = {i: t for i, t in tombes.items() if not _expiree(t, maintenant, mois)}
    _ecrire(tombes, fichier)


def adopter(distantes, fichier=None):
    """Fusionne des tombes reçues d'une autre machine : pour chaque identifiant, la plus récente est gardée. Retourne les adoptées."""
    fichier = fichier or chemin()
    valides = {i: t for i, t in distantes.items() if _valide(t)}
    if not valides:
        return {}
    os.makedirs(os.path.dirname(fichier), exist_ok=True)
    tombes = _charger_pour_ecriture(fichier)
    adoptees = {i: dict(t) for i, t in valides.items() if i not in tombes or revision.cle_ordre(t) > revision.cle_ordre(tombes[i])}
    if adoptees:
        tombes.update(adoptees)
        maintenant, mois = time.time(), reglages.obtenir("sync", "tombstone_retention")
        _ecrire({i: t for i, t in tombes.items() if not _expiree(t, maintenant, mois)}, fichier)
    return adoptees


def oublier(identifiants, fichier=None):
    """Retire les tombes d'identifiants redevenus vivants (sans effet s'il n'y en a pas)."""
    fichier = fichier or chemin()
    tombes, probleme = lire_fichier(fichier)
    if probleme and not tombes:
        return
    a_oublier = set(identifiants)
    restantes = {i: t for i, t in tombes.items() if i not in a_oublier}
    if len(restantes) != len(tombes):
        _ecrire(restantes, fichier)


def l_emporte_sur(tombe, tache):
    """La tombe est-elle plus récente que la tâche de même identifiant (qui est alors considérée comme supprimée) ?"""
    return revision.cle_ordre(tombe) > revision.cle_ordre(tache)

