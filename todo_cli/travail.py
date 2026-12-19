"""Commandes du suivi du temps (4.61.0) : `task log` (journal du temps passé) et `task remaining` (reste à faire).

L'estimation se règle par `add --estimate` et `task edit --estimate` (taches.py). Modèle et calculs : temps.py.
"""
import dbm
import json
from datetime import datetime

from . import config, couleurs, ecriture_json, journal, revision, temps
from .filtres import resoudre_date_passee
from .formats import imprimer_plain, tableau
from .sauvegardes import sauvegarder_base
from .stockage import _base_existe, _normaliser_tache, _resoudre_id


def _erreur(raison, message, **champs):
    journal.echec(raison, **champs)
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {message}")
    return False


def _duree(texte, option, zero=False):
    try:
        return temps.parser_duree(texte, zero=zero)
    except ValueError as e:
        _erreur("invalid_duration", f"{e}." if option == "durée" else f"{option} : {e}.")
        return None


def resume(t):
    """Ligne « estimé · passé · reste » d'une tâche (vide si rien n'est renseigné)."""
    passe = temps.passe(t)
    morceaux = []
    if t.get('estimation'):
        morceaux.append(f"estimé {temps.lisible(t['estimation'])}")
    if passe or t.get('estimation'):
        morceaux.append(f"passé {temps.lisible(passe)}")
    if t.get('reste') is not None:
        morceaux.append(f"reste {temps.lisible(t['reste'])}")
    depasse = temps.depassement(t)
    if depasse:
        morceaux.append(f"{couleurs.CLR_DEL}dépassement {temps.lisible(depasse)}{couleurs.CLR_RESET}")
    return " · ".join(morceaux)


def _ouvrir(id_recherche, ecriture):
    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide.{couleurs.CLR_RESET}")
        return None
    return dbm.open(config.DB_NAME, 'w' if ecriture else 'r')


def commande_log(id_recherche, duree=None, jour=None, note=None, reste=None, supprimer=None, fmt="text"):
    """`task log ID 45m [--date J] [-m NOTE] [--remaining 1h]` ajoute une entrée ; `task log ID` liste le journal ;
    `task log ID --delete N` supprime l'entrée n°N. Retourne False en cas d'échec."""
    if supprimer is not None and (duree or note or reste or jour):
        return _erreur("invalid_combination", "--delete ne se combine pas avec une durée, --date, --note ni --remaining.")
    if duree is None and (note or jour or reste):
        return _erreur("missing_duration", "Indiquez la durée passée (45m, 2h, 1h30) avant --date, --note ou --remaining.")
    minutes = None
    if duree is not None:
        minutes = _duree(duree, "durée")
        if minutes is None:
            return False
    minutes_reste = None
    if reste is not None:
        minutes_reste = _duree(reste, "--remaining", zero=True)
        if minutes_reste is None:
            return False
    quand = datetime.now().date()
    if jour:
        quand = resoudre_date_passee(jour)
        if quand is None or quand > datetime.now().date():
            return _erreur("invalid_date", f"--date : date passée attendue (aujourd'hui, hier, 3d, AAAA-MM-JJ), pas {jour!r}.")
    note = note.strip() if note and note.strip() else None
    ecriture = minutes is not None or supprimer is not None

    db = _ouvrir(id_recherche, ecriture)
    if db is None:
        return False
    with db:
        cle = _resoudre_id(db, id_recherche)
        if cle is None:
            return False
        try:
            t = _normaliser_tache(db[cle])
        except ValueError:
            return _erreur("corrupted_entry", "Cette entrée est corrompue et ne peut pas être modifiée.")
        id_complet = cle.decode('utf-8', errors='replace')
        resultat = None
        if supprimer is not None:
            if not 1 <= supprimer <= len(t['temps']):
                quoi = "n'a aucune entrée de temps" if not t['temps'] else f"n'a que {len(t['temps'])} entrée(s)"
                return _erreur("invalid_entry_number", f"Entrée n°{supprimer} introuvable : '{t['titre']}' {quoi}.", index=supprimer)
            resultat = t['temps'].pop(supprimer - 1)
        elif minutes is not None:
            resultat = temps.ajouter_temps(t, minutes, quand.isoformat(), note)
            if minutes_reste is not None:
                temps.noter_reste(t, minutes_reste)
        if ecriture:
            revision.ecrire(db, cle, t)
            journal.noter(ids=[cle], titres=[t['titre']], modifie=True)

    if ecriture:
        sauvegarder_base()
        if fmt == "json" and ecriture_json.actif():
            pass                          # l'objet d'écriture habituel (tâche touchée) part à la sortie (ecriture_json.emettre)
        elif fmt == "json":
            print(json.dumps({"id": id_complet, "titre": t['titre'], "supprimee" if supprimer is not None else "entree": resultat,
                              "passe_minutes": temps.passe(t), "estimation": t['estimation'], "reste": t['reste']},
                             indent=2, ensure_ascii=False))
        elif supprimer is not None:
            print(f" {couleurs.CLR_DONE}⏱️{couleurs.CLR_RESET}  Entrée n°{supprimer} ({temps.lisible(resultat['minutes'])} le {resultat['date']}) "
                  f"supprimée de '{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}'. {couleurs.CLR_DIM}{resume(t)}{couleurs.CLR_RESET}")
        else:
            print(f" {couleurs.CLR_DONE}⏱️{couleurs.CLR_RESET}  {temps.lisible(minutes)} notées sur '{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}' "
                  f"({quand.isoformat()}). {couleurs.CLR_DIM}{resume(t)}{couleurs.CLR_RESET}")
            if t.get('reste') is None and t.get('estimation'):
                print(f"    {couleurs.CLR_DIM}Reste à faire non saisi : todo task remaining {id_complet[:8]} DURÉE{couleurs.CLR_RESET}")
        return True

    lignes = [(i, e['date'], e['minutes'], e.get('note', "")) for i, e in enumerate(t['temps'], start=1)]
    if fmt == "json":
        print(json.dumps({"id": id_complet, "titre": t['titre'], "estimation": t['estimation'], "reste": t['reste'],
                          "passe_minutes": temps.passe(t), "temps": t['temps'], "reste_historique": t['reste_historique']},
                         indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain(lignes)
    elif fmt == "table" and lignes:
        print(tableau(("N°", "DATE", "MINUTES", "NOTE"), lignes))
    elif not lignes:
        print(f" {couleurs.CLR_DIM}Aucun temps noté pour '{t['titre']}'. Ajout : todo task log {id_complet[:8]} 45m{couleurs.CLR_RESET}")
    else:
        print(f"\n {couleurs.CLR_CYAN}─── ⏱️  TEMPS PASSÉ : {t['titre']} ───{couleurs.CLR_RESET}")
        for i, jour_e, m, n in lignes:
            print(f"  {couleurs.CLR_DIM}{i:>3}. {jour_e}{couleurs.CLR_RESET}  {temps.lisible(m):>6}  {n}")
        print(f" {couleurs.CLR_CYAN}──────────────────────────────────────{couleurs.CLR_RESET}")
        print(f" {resume(t)}\n")
    return True


def commande_reste(id_recherche, duree, fmt="text"):
    """`task remaining ID 1h30` saisit le reste à faire (0 accepté) et le garde dans l'historique (burn-down)."""
    minutes = _duree(duree, "reste à faire", zero=True)
    if minutes is None:
        return False
    db = _ouvrir(id_recherche, True)
    if db is None:
        return False
    with db:
        cle = _resoudre_id(db, id_recherche)
        if cle is None:
            return False
        try:
            t = _normaliser_tache(db[cle])
        except ValueError:
            return _erreur("corrupted_entry", "Cette entrée est corrompue et ne peut pas être modifiée.")
        ancien = t['reste']
        temps.noter_reste(t, minutes)
        revision.ecrire(db, cle, t)
        journal.noter(ids=[cle], titres=[t['titre']], modifie=True)
    sauvegarder_base()
    id_complet = cle.decode('utf-8', errors='replace')
    if fmt == "json" and ecriture_json.actif():
        pass
    elif fmt == "json":
        print(json.dumps({"id": id_complet, "titre": t['titre'], "reste": minutes, "ancien": ancien, "estimation": t['estimation'],
                          "passe_minutes": temps.passe(t)}, indent=2, ensure_ascii=False))
    else:
        avant = f" (était {temps.lisible(ancien)})" if ancien is not None else ""
        print(f" {couleurs.CLR_DONE}⏳{couleurs.CLR_RESET} Reste à faire de '{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}' : "
              f"{temps.lisible(minutes)}{avant}. {couleurs.CLR_DIM}{resume(t)}{couleurs.CLR_RESET}")
    return True
