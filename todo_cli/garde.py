"""Garde-fou des opérations qui vident un projet synchronisé (`reset`, `import --replace`) et liens de synchronisation du projet (`etats`).

Sur une machine synchronisée, vider le projet enregistre une tombe par tâche (voir `tombes.py`) : à la prochaine synchronisation ces
suppressions se propagent à la référence, ou y sont déjà. Avant de les faire, on le dit et on demande une confirmation plus forte
que le simple « y » : saisir le nom du projet. Sans terminal (`-y`), l'opération est refusée sauf avec `--propagate`.

Un projet est « synchronisé » dès qu'il a un état `sync_<empreinte>.json` (créé par le premier `todo sync`).
"""
import glob
import json
import os
import sys

from . import config, couleurs, journal


def liens():
    """[(adresse, projet distant)] avec lesquels le projet courant a déjà été synchronisé (états `sync_*.json`), triés."""
    trouves = set()
    for fichier in glob.glob(os.path.join(config.DB_DIR, "sync_*.json")):
        try:
            with open(fichier, encoding="utf-8") as f:
                brut = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(brut, dict) and isinstance(brut.get("url"), str) and isinstance(brut.get("projet"), str):
            trouves.add((brut["url"], brut["projet"]))
    return sorted(trouves)


def etats(dossier=None):
    """Les synchronisations d'un projet (le courant par défaut) : `[{"url", "projet", "derniere"}]` (`derniere` : AAAA-MM-JJTHH:MM:SS, heure locale ; None si inconnue)."""
    trouves = []
    for fichier in sorted(glob.glob(os.path.join(dossier or config.DB_DIR, "sync_*.json"))):
        try:
            with open(fichier, encoding="utf-8") as f:
                brut = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(brut, dict) and isinstance(brut.get("url"), str) and isinstance(brut.get("projet"), str):
            derniere = brut.get("derniere") if isinstance(brut.get("derniere"), str) else None
            trouves.append({"url": brut["url"], "projet": brut["projet"], "derniere": derniere})
    return trouves


def confirmer_propagation(nombre, interactif=True, propager=False):
    """True si l'opération peut continuer : projet non synchronisé, rien à supprimer, `propager`, ou nom du projet saisi.

    `interactif` False (`-y`) sans `propager` : refus (message sur stderr, code `sync_guard` au journal).
    """
    cibles = liens()
    if not cibles or not nombre:
        return True
    projet = config.projet()
    lieux = ", ".join(f"{url} (projet {distant})" for url, distant in cibles)
    print(f" {couleurs.CLR_DEL}⚠️ Ce projet est synchronisé{couleurs.CLR_RESET} avec {lieux} : les {nombre} suppression(s) seront "
          f"propagées à la prochaine synchronisation (`todo sync --push` / `--pull`).")
    if propager:
        return True
    if not interactif:
        journal.echec("sync_guard")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} projet synchronisé : ajoutez --propagate pour confirmer que ces "
              f"suppressions doivent se propager.", file=sys.stderr)
        return False
    try:
        saisie = input(f" Tapez le nom du projet « {projet} » pour confirmer : ").strip()
    except EOFError:
        saisie = ""
    if saisie != projet:
        print(" ❌ Opération annulée.")
        return False
    return True
