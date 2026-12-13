"""Remise à zéro complète (`todo admin reset --full`) : tous les projets, l'archive, l'historique, le journal, les pièces jointes.

Rien n'est supprimé : tout est DÉPLACÉ dans `<stockage>/.reset/<AAAAMMJJ_HHMMSS>/`, d'où on le récupère à la main (comme la corbeille des
projets). Sont conservés : la configuration, `machine_id`, les réglages de rappel, les vues enregistrées, la corbeille des projets et les verrous.

Les états de synchronisation (`sync_*.json`) et les tombes partent avec le reste : le projet n'a plus de lien avec la référence, qui n'est PAS
touchée (un `todo sync --pull` rapatrierait donc ses tâches ; videz-la aussi si vous voulez repartir de rien).
"""
import os
import shutil
import sys
from datetime import datetime

from . import config, couleurs, garde, journal, pieces_jointes, projets

DOSSIER = ".reset"
MOT = "RESET"
# Fichiers d'un projet qui disparaissent (préfixes : le moteur DBM ajoute selon le cas .db, .dat, .dir, .bak…)
_PREFIXES = ("todo_db", "todo_archive", "todo_history", "backups", "archive_auto", "webhook_queue", "mqtt_queue", "changes.jsonl", "tombstones.json", "sync_",
             pieces_jointes.DOSSIER)
_DESCRIPTION = "projet.json"


def _entrees(dossier, garder_projet):
    """Fichiers et dossiers de `dossier` à déplacer (noms triés)."""
    try:
        noms = sorted(os.listdir(dossier))
    except OSError:
        return []
    prefixes = _PREFIXES + (() if garder_projet else (_DESCRIPTION,))
    return [n for n in noms if n.startswith(prefixes)]


def _plan(destination, garder_projets):
    """([(projet, source, cible)], effectifs) : ce qui sera déplacé et ce qu'il contient."""
    deplacements, effectifs = [], []
    racine_pj = pieces_jointes.racine_configuree()
    for nom in config.projets():
        dossier = config.dossier_du_projet(nom)
        n = projets.compter(nom)
        syncs = garde.etats(dossier)
        effectifs.append((nom, n["a_faire"], n["terminees"], n["archivees"], syncs))
        sous = os.path.join(destination, nom)
        if nom != config.PROJET_DEFAUT and not garder_projets:
            deplacements.append((nom, dossier, sous))
        else:
            deplacements += [(nom, os.path.join(dossier, e), os.path.join(sous, e)) for e in _entrees(dossier, garder_projets)]
        if racine_pj and os.path.isdir(os.path.join(racine_pj, nom)):      # pièces jointes rangées hors du dossier du projet
            deplacements.append((nom, os.path.join(racine_pj, nom), os.path.join(destination, "attachments-ailleurs", nom)))
    return deplacements, effectifs


def _deplacer(deplacements):
    """Exécute les déplacements ; au premier échec, remet en place ceux qui ont réussi. Retourne le message d'erreur ou None."""
    faits = []
    for _, source, cible in deplacements:
        try:
            os.makedirs(os.path.dirname(cible), exist_ok=True)
            shutil.move(source, cible)
            faits.append((source, cible))
        except OSError as e:
            for origine, deplace in reversed(faits):
                try:
                    shutil.move(deplace, origine)
                except OSError:
                    pass
            return f"{source} : {e.strerror or e}"
    return None


def reinitialiser_tout(garder_projets=False, oui=False):
    """Remise à zéro complète, après confirmation (taper RESET, ou `oui`). Retourne False si elle n'a pas eu lieu par refus d'une règle."""
    horodatage = datetime.now().strftime("%Y%m%d_%H%M%S")
    destination = os.path.join(config.dossier(), DOSSIER, horodatage)
    deplacements, effectifs = _plan(destination, garder_projets)
    total = sum(a + b + c for _, a, b, c, _ in effectifs)
    if total == 0 and (garder_projets or len(effectifs) == 1):      # les restes (sauvegardes, journal) ne comptent pas : rien à perdre
        print(f" 📋 {couleurs.CLR_DIM}Rien à remettre à zéro : la base est déjà vide.{couleurs.CLR_RESET}")
        return True

    print(f" {couleurs.CLR_DEL}⚠️ DANGER :{couleurs.CLR_RESET} remise à zéro COMPLÈTE de {config.dossier()}")
    for nom, a, b, c, _syncs in effectifs:
        print(f"    {nom:<20} {a} à faire, {b} terminée(s), {c} archivée(s)")
    print(f"    Déplacé dans {destination} : listes, archives, historique, journal des changements, sauvegardes, pièces jointes"
          + ("." if garder_projets else ", et les projets autres que 'default'."))
    liens = sorted({(u, p) for *_, syncs in effectifs for u, p in ((s['url'], s['projet']) for s in syncs)})
    if liens:
        print(f"    {couleurs.CLR_DEL}Synchronisation :{couleurs.CLR_RESET} " + ", ".join(f"{u} (projet {p})" for u, p in liens)
              + " : ces liens sont oubliés, la référence n'est pas modifiée.")
    if not oui:
        try:
            reponse = input(f" Pour confirmer, tapez {MOT} : ").strip()
        except EOFError:
            reponse = ""
        if reponse != MOT:
            print(" ❌ Opération annulée.")
            return True

    erreur = _deplacer(deplacements)
    if erreur:
        journal.echec("reset_failed")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} remise à zéro interrompue, rien n'a été déplacé ({erreur}).", file=sys.stderr)
        return False
    os.makedirs(config.BACKUP_DIR, exist_ok=True)
    for nom in config.projets():
        os.makedirs(os.path.join(config.dossier_du_projet(nom), "backups"), exist_ok=True)
    journal.noter(modifie=True, full_reset=True, count=total, projects=len(effectifs), moved_to=destination)
    print(f" {couleurs.CLR_DONE}🗑️ Base remise à zéro{couleurs.CLR_RESET} ({total} tâche(s) dans {len(effectifs)} projet(s)).\n"
          f"    {couleurs.CLR_DIM}Pour tout récupérer : remettre le contenu de {destination} dans {config.dossier()} "
          f"(projet par projet, après avoir vidé l'état actuel).{couleurs.CLR_RESET}")
    if not config.existe(config.projet()):
        print(f"    {couleurs.CLR_DIM}Le projet courant « {config.projet()} » n'existe plus : `todo project use default`.{couleurs.CLR_RESET}")
    return True
