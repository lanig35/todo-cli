"""Opérations sur les tâches : ajout, fin, réouverture, modification, suppression, report."""
import dbm
import re
import sys
import uuid
from datetime import datetime
from .config import PRIORITES, STATUT_A_FAIRE, STATUT_TERMINE
from . import config
from . import revision, tombes
from . import couleurs, dependances, etapes, etats, hooks, journal, sources, temps
from .dates import MSG_FORMATS_DATE, MSG_FORMATS_REPETITION, _decaler, debut_suivant, _libelle_recurrence, _parse_date, _parser_recurrence, _prochaine_echeance, _resoudre_date, _sans_accents
from . import notes as carnet
from . import pieces_jointes
from .sauvegardes import sauvegarder_base
from .stockage import _afficher_bilan_lot, _base_existe, _normaliser_tache, _resoudre_ids


def _resoudre_estimation(texte, suppression=False):
    """Estimation (`--estimate`) en minutes ; 0 pour la supprimer ('none', avec `suppression`). Erreur et sortie sinon."""
    if suppression and texte.strip().lower() in ("", "none"):
        return 0
    try:
        return temps.parser_duree(texte)
    except ValueError as e:
        journal.echec("invalid_duration")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --estimate : {e}.")
        sys.exit(1)


def _resoudre_debut(texte, suppression=False):
    """Date de début (`--wait`) normalisée en AAAA-MM-JJ ; "" pour la supprimer ('none' ou vide, si `suppression`). Erreur et sortie sinon."""
    texte = texte.strip()
    if suppression and texte.lower() in ("", "none"):
        return ""
    date_obj = _resoudre_date(texte) if texte else None
    if date_obj is None:
        journal.echec("invalid_date")
        suite = " (ou 'none' pour la supprimer)" if suppression else ""
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Date de début non reconnue. Formats acceptés : {couleurs.CLR_BOLD}{MSG_FORMATS_DATE}{couleurs.CLR_RESET}{suite}.")
        sys.exit(1)
    return date_obj.strftime("%Y-%m-%d")

def _debut_apres_echeance(debut, echeance):
    """Vrai si la date de début tombe après l'échéance (refusé : la tâche réapparaîtrait déjà en retard)."""
    return bool(debut and echeance and debut > echeance)

def _message_debut_apres_echeance(debut, echeance, titre=None):
    journal.echec("wait_after_due")
    pour = f" de '{titre}'" if titre else ""
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} La date de début{pour} ({debut}) est postérieure à l'échéance ({echeance}).")

def _parser_tags(tags_str):
    """Transforme 'Pro, dev' en ['pro', 'dev'] (minuscules, sans vides)."""
    return [t.strip().lower() for t in tags_str.split(",") if t.strip()] if tags_str else []

def ajouter_tache(titre, description, priorite, date_echeance, tags_str, silencieux=False, sauvegarder=True, repeter=None, apres=None,
                  hook_avant=True, etapes_texte=None, source=None, date_debut=None, estimation=None):
    """Insère une tâche sérialisée en JSON dans la base clé-valeur intégrée.

    `date_debut` (`--wait`) : la tâche reste masquée de `list`, `next`, `remind` et de l'agenda jusqu'à cette date."""
    if not titre or not titre.strip():
        journal.echec("empty_title")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Le titre ne peut pas être vide.")
        sys.exit(1)

    priorite = (priorite or "medium").lower()
    if priorite not in PRIORITES:
        journal.echec("invalid_priority")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Priorité invalide. Valeurs possibles : {couleurs.CLR_BOLD}{', '.join(PRIORITES)}{couleurs.CLR_RESET}.")
        sys.exit(1)

    date_echeance = date_echeance or None
    if date_echeance:
        date_obj = _resoudre_date(date_echeance)
        if date_obj is None:
            journal.echec("invalid_date")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Date non reconnue. Formats acceptés : {couleurs.CLR_BOLD}{MSG_FORMATS_DATE}{couleurs.CLR_RESET}.")
            sys.exit(1)
        date_echeance = date_obj.strftime("%Y-%m-%d")

    # Récurrence : une tâche récurrente a toujours une échéance (aujourd'hui par défaut)
    recurrence = None
    echeance_par_defaut = False
    if repeter:
        recurrence = _parser_recurrence(repeter)
        if recurrence is None:
            journal.echec("invalid_repeat")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Répétition non reconnue. Valeurs acceptées : {couleurs.CLR_BOLD}{MSG_FORMATS_REPETITION}{couleurs.CLR_RESET}.")
            sys.exit(1)
        if not date_echeance:
            date_echeance = datetime.now().date().strftime("%Y-%m-%d")
            echeance_par_defaut = True

    date_debut = _resoudre_debut(date_debut) if date_debut else None
    if _debut_apres_echeance(date_debut, date_echeance):
        _message_debut_apres_echeance(date_debut, date_echeance)
        sys.exit(1)

    estimation = _resoudre_estimation(estimation) if estimation else None

    # Parsing et normalisation des tags optionnels
    tags = _parser_tags(tags_str)

    # Étapes de la checklist (`--step`) : validées avant toute écriture
    liste_etapes = []
    if etapes_texte:
        try:
            tache_vide = {"titre": titre.strip(), "etapes": []}
            etapes.ajouter_a(tache_vide, etapes.textes_valides(etapes_texte))
            liste_etapes = tache_vide["etapes"]
        except etapes.ErreurEtape as e:
            journal.echec(e.code, **e.champs)
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {e.message}")
            sys.exit(1)

    with dbm.open(config.DB_NAME, 'c') as db:
        dependances_ids = []
        if apres:
            dependances_ids = dependances.resoudre(db, dependances.liste_prefixes(apres))
            if dependances_ids is None:
                sys.exit(1)
        id_tache = str(uuid.uuid4())
        donnees_tache = {
            "titre": titre.strip(),
            "description": description if description else "",
            "priorite": priorite,
            "statut": STATUT_A_FAIRE,
            "etat": etats.A_FAIRE,
            "date_creation": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "date_echeance": date_echeance,
            "tags": tags,
            "recurrence": recurrence,
            "apres": dependances_ids,
        }
        if date_debut:
            donnees_tache["date_debut"] = date_debut
        if estimation:
            donnees_tache["estimation"] = estimation
        if liste_etapes:
            donnees_tache["etapes"] = liste_etapes
        origine = sources.normaliser(source)
        if origine:
            donnees_tache["source"] = origine
        if hook_avant and not hooks.avant("add", id_tache, {**donnees_tache, "id": id_tache}):
            sys.exit(1)
        # Conversion du dictionnaire en chaîne JSON exploitable par DBM
        revision.ecrire(db, id_tache, donnees_tache)
        journal.noter(ids=[id_tache], titres=[titre.strip()], modifie=True)

    if not silencieux:
        print(f" {couleurs.CLR_DONE}✅{couleurs.CLR_RESET} Tâche ajoutée : '{couleurs.CLR_BOLD}{titre.strip()}{couleurs.CLR_RESET}'")
        if recurrence:
            suite = " — première échéance : aujourd'hui" if echeance_par_defaut else f" — échéance : {date_echeance}"
            print(f"    {couleurs.CLR_DIM}↻ Répétition {_libelle_recurrence(recurrence)}{suite}{couleurs.CLR_RESET}")
        if date_debut and date_debut > datetime.now().date().strftime("%Y-%m-%d"):
            print(f"    {couleurs.CLR_DIM}💤 Masquée jusqu'au {date_debut} (todo list --waiting pour la voir){couleurs.CLR_RESET}")
        if dependances_ids:
            print(f"    {couleurs.CLR_DIM}🔒 Après : {', '.join(d[:8] for d in dependances_ids)}{couleurs.CLR_RESET}")
        if liste_etapes:
            print(f"    {couleurs.CLR_DIM}☐ {len(liste_etapes)} étape(s) à cocher : todo step list {id_tache[:8]}{couleurs.CLR_RESET}")
    if sauvegarder:
        sauvegarder_base()
    return id_tache

def id_occurrence_suivante(identifiant):
    """Identifiant de l'occurrence qui suit la tâche `identifiant` : toujours le même (UUID v5), jamais tiré au hasard.

    Deux machines qui terminent la même tâche récurrente avant de se synchroniser créent ainsi la MÊME occurrence suivante, que la
    synchronisation arbitre comme une seule tâche, au lieu d'en créer deux.
    """
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"todo-cli:suivante:{identifiant}"))


def _existe_dans_archive(cle):
    try:
        with dbm.open(config.ARCHIVE_NAME, 'r') as archive:
            return cle in archive
    except (*dbm.error, OSError):
        return False


def _creer_occurrence_suivante(db, t, identifiant):
    """Crée l'occurrence suivante d'une tâche récurrente (`identifiant`) qui vient d'être terminée.

    Copie titre, description, priorité, tags et récurrence ; la nouvelle échéance est
    calculée par _prochaine_echeance. L'identifiant est déterministe (`id_occurrence_suivante`) : si cette occurrence existe déjà
    (reçue d'une autre machine qui a terminé la tâche avant nous, ou archivée), on la relie sans en créer une deuxième.
    Renseigne t['suivante'] et retourne (id, échéance), ou None si la date sort de la plage supportée.
    """
    try:
        prochaine = _prochaine_echeance(t, datetime.now().date())
    except (ValueError, OverflowError):
        return None
    nouvelle = {
        "titre": t['titre'],
        "description": t['description'],
        "priorite": t['priorite'],
        "statut": STATUT_A_FAIRE,
        "etat": etats.A_FAIRE,
        "date_creation": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "date_echeance": prochaine.strftime("%Y-%m-%d"),
        "tags": list(t['tags']),
        "recurrence": t['recurrence'],
        "ancre": t['ancre'] or t['date_echeance'],   # l'échéance d'origine de la série se transmet d'occurrence en occurrence
    }
    debut = debut_suivant(t, prochaine)          # date de début : le même écart avant la nouvelle échéance
    if debut is not None:
        nouvelle["date_debut"] = debut.strftime("%Y-%m-%d")
    if t['etapes']:
        nouvelle["etapes"] = etapes.copie_decochee(t['etapes'])        # la checklist recommence à chaque occurrence
    id_nouvelle = id_occurrence_suivante(identifiant)
    cle = id_nouvelle.encode('utf-8')
    if cle in db or _existe_dans_archive(cle):
        t['suivante'] = id_nouvelle
        try:
            return id_nouvelle, _normaliser_tache(db[cle])['date_echeance'] if cle in db else None
        except ValueError:
            return id_nouvelle, None
    revision.ecrire(db, id_nouvelle, nouvelle)
    t['suivante'] = id_nouvelle
    return id_nouvelle, nouvelle['date_echeance']

def marquer_terminee(ids, note=None, forcer=False):
    """Bascule le statut d'une ou plusieurs tâches vers 'TERMINE' via préfixes d'ID (uniques).

    Si une tâche est récurrente, l'occurrence suivante est créée dans la foulée.
    `note` (optionnel) est ajoutée à chaque tâche effectivement terminée. Les étapes encore à cocher sont traitées selon
    `[steps] on_done` (voir etapes.avant_terminer) ; `forcer` termine quand même, sans rien demander.
    Retourne True si aucun identifiant n'a posé problème (introuvable, ambigu, entrée corrompue).
    """
    note = carnet.valider_note(note) if note is not None else None
    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, rien à valider.{couleurs.CLR_RESET}")
        return False

    nb_ok = 0
    with dbm.open(config.DB_NAME, 'w') as db:
        cles, echecs = _resoudre_ids(db, ids)
        for key in cles:
            try:
                t = _normaliser_tache(db[key])
            except ValueError:
                journal.echec("corrupted_entry")
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Cette entrée est corrompue et ne peut pas être modifiée.")
                echecs += 1
                continue
            if t['etat'] == etats.ANNULEE:
                journal.echec("task_cancelled")
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} La tâche '{t['titre']}' est annulée : 'undone' pour la rouvrir avant de la terminer.")
                echecs += 1
                continue
            if t['statut'] == STATUT_TERMINE:
                print(f" {couleurs.CLR_DIM}ℹ️  La tâche '{t['titre']}' est déjà terminée.{couleurs.CLR_RESET}")
                continue
            autorisee, remarque_etapes = etapes.avant_terminer(t, forcer)
            if not autorisee:
                echecs += 1
                continue
            if not hooks.avant("done", key, {**t, "id": key}, nombre=len(cles), ids=cles):
                echecs += 1
                continue
            attendues = dependances.en_attente(db, t)
            t['date_terminee'] = datetime.now().strftime("%Y-%m-%d %H:%M")
            etats.changer(t, etats.TERMINEE, t['date_terminee'])    # statut TERMINE ; depuis à faire, en cours ou suspendue
            occurrence = _creer_occurrence_suivante(db, t, key.decode('utf-8')) if t['recurrence'] else None
            if note:
                carnet.ajouter_a(t, note, "done")  # la note reste sur l'occurrence terminée, pas sur la suivante
            revision.ecrire(db, key, t)
            print(f" {couleurs.CLR_DONE}🎉{couleurs.CLR_RESET} Tâche '{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}' validée !")
            if remarque_etapes:
                print(f"    {remarque_etapes}")
            if attendues:
                liste_attendues = ", ".join("{} ({})".format(dep['titre'], d[:8]) for d, dep in attendues)
                print(f"    {couleurs.CLR_DEL}⚠️ Elle attendait encore : {liste_attendues}.{couleurs.CLR_RESET}")
            if note:
                carnet.confirmer_ajout()
            if occurrence:
                print(f"    {couleurs.CLR_CYAN}↻ Prochaine occurrence : {occurrence[1] or 'déjà créée'}{couleurs.CLR_RESET} {couleurs.CLR_DIM}(id: {occurrence[0][:8]}){couleurs.CLR_RESET}")
            elif t['recurrence']:
                print(f"    {couleurs.CLR_DEL}⚠️ Prochaine occurrence non créée : date hors limites.{couleurs.CLR_RESET}")
            nb_ok += 1
            journal.noter(ids=[key], titres=[t['titre']], modifie=True)

    # Une seule sauvegarde pour tout le lot, APRÈS fermeture de la base pour capturer les écritures
    if nb_ok:
        sauvegarder_base()
    _afficher_bilan_lot(len(ids), nb_ok, "validée(s)", echecs)
    return echecs == 0

def demarrer_taches(ids, instant=None, note=None):
    """Note l'instant de démarrage (maintenant, ou `instant`, un datetime passé) de une ou plusieurs tâches à faire.

    Plusieurs tâches peuvent être en cours en même temps. Une tâche déjà démarrée garde son instant (rien n'est
    écrasé : `unstart` puis `start --at` pour le corriger) ; une tâche terminée ne se démarre pas ; une tâche
    bloquée par une dépendance se démarre, avec un avertissement. Retourne True si aucun identifiant n'a posé problème.
    """
    note = carnet.valider_note(note) if note is not None else None
    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, rien à démarrer.{couleurs.CLR_RESET}")
        return False
    maintenant = datetime.now()
    quand = (instant or maintenant).strftime("%Y-%m-%d %H:%M")

    nb_ok = 0
    with dbm.open(config.DB_NAME, 'w') as db:
        cles, echecs = _resoudre_ids(db, ids)
        for key in cles:
            try:
                t = _normaliser_tache(db[key])
            except ValueError:
                journal.echec("corrupted_entry")
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Cette entrée est corrompue et ne peut pas être modifiée.")
                echecs += 1
                continue
            if t['statut'] == STATUT_TERMINE:
                journal.echec("start_done_task")
                quoi = "annulée" if t['etat'] == etats.ANNULEE else "terminée"
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} La tâche '{t['titre']}' est {quoi} : rien à démarrer ('undone' pour la rouvrir).")
                echecs += 1
                continue
            if t['etat'] == etats.SUSPENDUE:          # démarrer une tâche suspendue la reprend (comme `resume`)
                etats.changer(t, etats.EN_COURS, quand)
                if note:
                    carnet.ajouter_a(t, note, "start")
                revision.ecrire(db, key, t)
                print(f" {couleurs.CLR_TODO}▶️{couleurs.CLR_RESET}  Tâche '{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}' reprise "
                      f"{couleurs.CLR_DIM}({quand} ; démarrée le {t['demarree']}){couleurs.CLR_RESET}.")
                if note:
                    carnet.confirmer_ajout()
                nb_ok += 1
                journal.noter(ids=[key], titres=[t['titre']], modifie=True)
                continue
            if t['demarree']:
                print(f" {couleurs.CLR_DIM}ℹ️  La tâche '{t['titre']}' est déjà démarrée depuis le {t['demarree']} "
                      f"('unstart' pour annuler ce démarrage).{couleurs.CLR_RESET}")
                continue
            attendues = dependances.en_attente(db, t)
            t['demarree'] = quand
            etats.changer(t, etats.EN_COURS, quand)
            if note:
                carnet.ajouter_a(t, note, "start")
            revision.ecrire(db, key, t)
            print(f" {couleurs.CLR_TODO}▶️{couleurs.CLR_RESET}  Tâche '{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}' démarrée "
                  f"{couleurs.CLR_DIM}({quand}){couleurs.CLR_RESET}.")
            if attendues:
                liste_attendues = ", ".join("{} ({})".format(dep['titre'], d[:8]) for d, dep in attendues)
                print(f"    {couleurs.CLR_DEL}⚠️ Elle attend encore : {liste_attendues}.{couleurs.CLR_RESET}")
            if note:
                carnet.confirmer_ajout()
            nb_ok += 1
            journal.noter(ids=[key], titres=[t['titre']], modifie=True)

    if nb_ok:
        sauvegarder_base()
    if len(ids) > 1:
        _afficher_bilan_lot(len(ids), nb_ok, "démarrée(s)", echecs)
    return echecs == 0

def annuler_demarrage(ids, note=None):
    """Efface l'instant de démarrage de une ou plusieurs tâches (démarrage posé par erreur) : en cours ou suspendue -> à faire."""
    note = carnet.valider_note(note) if note is not None else None
    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, rien à annuler.{couleurs.CLR_RESET}")
        return False

    nb_ok = 0
    with dbm.open(config.DB_NAME, 'w') as db:
        cles, echecs = _resoudre_ids(db, ids)
        for key in cles:
            try:
                t = _normaliser_tache(db[key])
            except ValueError:
                journal.echec("corrupted_entry")
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Cette entrée est corrompue et ne peut pas être modifiée.")
                echecs += 1
                continue
            if not t['demarree']:
                print(f" {couleurs.CLR_DIM}ℹ️  La tâche '{t['titre']}' n'est pas démarrée.{couleurs.CLR_RESET}")
                continue
            ancien = t['demarree']
            t['demarree'] = None
            if t['etat'] in (etats.EN_COURS, etats.SUSPENDUE):
                etats.changer(t, etats.A_FAIRE)    # en cours ou suspendue -> à faire ; une tâche fermée le reste
            if note:
                carnet.ajouter_a(t, note, "unstart")
            revision.ecrire(db, key, t)
            print(f" {couleurs.CLR_TODO}⏹️{couleurs.CLR_RESET}  Démarrage de '{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}' annulé "
                  f"{couleurs.CLR_DIM}(c'était le {ancien}){couleurs.CLR_RESET}.")
            if note:
                carnet.confirmer_ajout()
            nb_ok += 1
            journal.noter(ids=[key], titres=[t['titre']], modifie=True)

    if nb_ok:
        sauvegarder_base()
    if len(ids) > 1:
        _afficher_bilan_lot(len(ids), nb_ok, "annulée(s)", echecs)
    return echecs == 0

def _changer_etats(ids, note, evenement, vide, participe, traiter):
    """Boucle commune de `pause`, `resume` et `cancel` : `traiter(t)` rend (True, message) si la tâche change,
    (None, message) si rien à faire (pas une erreur), (False, (cause, message)) si refusée."""
    note = carnet.valider_note(note) if note is not None else None
    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, rien à {vide}.{couleurs.CLR_RESET}")
        return False
    nb_ok = 0
    with dbm.open(config.DB_NAME, 'w') as db:
        cles, echecs = _resoudre_ids(db, ids)
        for key in cles:
            try:
                t = _normaliser_tache(db[key])
            except ValueError:
                journal.echec("corrupted_entry")
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Cette entrée est corrompue et ne peut pas être modifiée.")
                echecs += 1
                continue
            change, message = traiter(t)
            if change is None:
                print(f" {couleurs.CLR_DIM}ℹ️  {message}{couleurs.CLR_RESET}")
                continue
            if not change:
                journal.echec(message[0])
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} {message[1]}")
                echecs += 1
                continue
            if note:
                carnet.ajouter_a(t, note, evenement)
            revision.ecrire(db, key, t)
            print(f" {message}")
            if note:
                carnet.confirmer_ajout()
            nb_ok += 1
            journal.noter(ids=[key], titres=[t['titre']], modifie=True)
    if nb_ok:
        sauvegarder_base()
    if len(ids) > 1:
        _afficher_bilan_lot(len(ids), nb_ok, participe, echecs)
    return echecs == 0


def _nom(t):
    return f"'{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}'"


def suspendre_taches(ids, note=None):
    """Suspend des tâches en cours (`pause`) : en cours -> suspendue. Le démarrage est gardé ; le délai ne compte pas la suspension."""
    def traiter(t):
        if t['etat'] == etats.SUSPENDUE:
            return None, f"La tâche '{t['titre']}' est déjà suspendue depuis le {etats.depuis_quand(t, etats.SUSPENDUE) or '?'}."
        if t['etat'] != etats.EN_COURS:
            return False, ("not_started", f"La tâche '{t['titre']}' n'est pas en cours ({etats.LIBELLES[t['etat']].lower()}) : "
                                          f"seule une tâche en cours se suspend.")
        etats.changer(t, etats.SUSPENDUE)
        return True, f"{couleurs.CLR_TODO}⏸️{couleurs.CLR_RESET}  Tâche {_nom(t)} suspendue ('resume' pour la reprendre)."
    return _changer_etats(ids, note, "pause", "suspendre", "suspendue(s)", traiter)


def reprendre_taches(ids, note=None):
    """Reprend des tâches suspendues (`resume`) : suspendue -> en cours."""
    def traiter(t):
        if t['etat'] == etats.EN_COURS:
            return None, f"La tâche '{t['titre']}' est déjà en cours."
        if t['etat'] != etats.SUSPENDUE:
            return False, ("not_paused", f"La tâche '{t['titre']}' n'est pas suspendue ({etats.LIBELLES[t['etat']].lower()}) : "
                                         f"'start' pour démarrer une tâche à faire.")
        depuis = etats.depuis_quand(t, etats.SUSPENDUE)
        etats.changer(t, etats.EN_COURS)
        return True, (f"{couleurs.CLR_TODO}▶️{couleurs.CLR_RESET}  Tâche {_nom(t)} reprise"
                      f"{f' {couleurs.CLR_DIM}(suspendue depuis le {depuis}){couleurs.CLR_RESET}' if depuis else ''}.")
    return _changer_etats(ids, note, "resume", "reprendre", "reprise(s)", traiter)


def annuler_taches(ids, note=None):
    """Annule des tâches ouvertes (`cancel`) : statut TERMINE, état `cancelled`, `date_terminee` = date de fermeture.

    Une tâche annulée ne bloque plus celles qui en dépendent, et s'archive comme une terminée. Une tâche récurrente
    annulée arrête la série : aucune occurrence suivante n'est créée (`done` termine une occurrence et garde la série).
    `note` : le motif, gardé dans les notes de la tâche.
    """
    def traiter(t):
        if t['etat'] == etats.ANNULEE:
            return None, f"La tâche '{t['titre']}' est déjà annulée."
        if t['etat'] == etats.TERMINEE:
            return False, ("task_done", f"La tâche '{t['titre']}' est terminée : 'undone' pour la rouvrir avant de l'annuler.")
        t['date_terminee'] = datetime.now().strftime("%Y-%m-%d %H:%M")
        etats.changer(t, etats.ANNULEE, t['date_terminee'])
        serie = f"\n    {couleurs.CLR_DIM}↻ Tâche récurrente : la série s'arrête (aucune occurrence suivante).{couleurs.CLR_RESET}" if t['recurrence'] else ""
        return True, f"{couleurs.CLR_DEL}✖️{couleurs.CLR_RESET}  Tâche {_nom(t)} annulée.{serie}"
    return _changer_etats(ids, note, "cancel", "annuler", "annulée(s)", traiter)


def rouvrir_tache(ids, note=None):
    """Repasse une ou plusieurs tâches terminées ou annulées au statut 'A FAIRE' via préfixes d'ID (uniques).

    `note` est ajoutée à chaque tâche effectivement rouverte. Une seule sauvegarde pour tout le lot.
    Retourne True si aucun identifiant n'a posé problème (introuvable, ambigu, occurrence suivante déjà terminée).
    """
    if isinstance(ids, str):
        ids = [ids]
    note = carnet.valider_note(note) if note is not None else None
    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, rien à rouvrir.{couleurs.CLR_RESET}")
        return False

    nb_ok = 0
    with dbm.open(config.DB_NAME, 'w') as db:
        cles, echecs = _resoudre_ids(db, ids)
        for key in cles:
            try:
                t = _normaliser_tache(db[key])
            except ValueError:
                journal.echec("corrupted_entry")
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Cette entrée est corrompue et ne peut pas être modifiée.")
                echecs += 1
                continue
            if t['statut'] == STATUT_A_FAIRE:
                print(f" {couleurs.CLR_DIM}ℹ️  La tâche '{t['titre']}' est déjà à faire.{couleurs.CLR_RESET}")
                continue     # rien à faire : pas une erreur
            # Annuler la complétion d'une tâche récurrente annule aussi l'occurrence qu'elle a créée,
            # sinon on aurait deux occurrences actives (tant que celle-ci n'a pas été terminée).
            echeance_supprimee = None
            if t['suivante']:
                cle_suivante = t['suivante'].encode('utf-8')
                if cle_suivante in db:
                    try:
                        suivante = _normaliser_tache(db[cle_suivante])
                    except ValueError:
                        suivante = None
                    if suivante is not None and suivante['statut'] != STATUT_A_FAIRE:
                        journal.echec("next_occurrence_done")
                        print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Impossible : l'occurrence suivante de '{t['titre']}' est déjà terminée.")
                        echecs += 1
                        continue
                    if suivante is not None:
                        del db[cle_suivante]
                        tombes.enregistrer([(t['suivante'], suivante)])
                        echeance_supprimee = suivante['date_echeance']
                t['suivante'] = None

            etats.changer(t, etats.A_FAIRE)  # terminée ou annulée -> à faire (statut A FAIRE)
            t['date_terminee'] = None  # une tâche rouverte n'est plus terminée
            t['demarree'] = None       # ... ni démarrée : le cycle repart de zéro (`task start` pour le relancer)
            if note:
                carnet.ajouter_a(t, note, "undone")
            revision.ecrire(db, key, t)
            print(f" {couleurs.CLR_TODO}↩️{couleurs.CLR_RESET}  Tâche '{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}' rouverte.")
            if note:
                carnet.confirmer_ajout()
            if echeance_supprimee:
                print(f"    {couleurs.CLR_DIM}↻ L'occurrence suivante (échéance {echeance_supprimee}) a été supprimée.{couleurs.CLR_RESET}")
            nb_ok += 1
            journal.noter(ids=[key], titres=[t['titre']], modifie=True)

    # Une seule sauvegarde pour tout le lot, APRÈS fermeture de la base pour capturer les modifications
    if nb_ok:
        sauvegarder_base()
    if len(ids) > 1:
        _afficher_bilan_lot(len(ids), nb_ok, "rouverte(s)", echecs)
    return echecs == 0

def modifier_tache(ids, titre=None, description=None, priorite=None, date_echeance=None, tags_str=None, repeter=None, note=None, apres=None,
                   tags_ajout=None, tags_retrait=None, date_debut=None, estimation=None):
    """Modifie les champs fournis d'une ou plusieurs tâches (None = champ inchangé).

    `ids` : un préfixe d'identifiant ou une liste (les mêmes modifications s'appliquent à chaque tâche, avec une seule
    sauvegarde pour tout le lot). Retourne True si aucun identifiant n'a posé problème.

    - date_echeance : date absolue ou relative ; 'none' (ou chaîne vide) supprime l'échéance.
    - tags_str      : chaîne vide supprime tous les tags ; sinon remplace la liste.
    - tags_ajout / tags_retrait : tags (chaînes séparées par des virgules) ajoutés à la liste existante / retirés d'elle.
    - repeter       : 'weekly', '2w'... ; 'none' (ou chaîne vide) supprime la répétition.
    - note          : texte ajouté aux notes de la tâche (seul ou avec d'autres modifications).
    - apres         : identifiants des tâches à terminer avant celle-ci (remplace la liste) ; 'none' (ou chaîne vide) la vide.
    - date_debut    : date de début (`--wait`), la tâche est masquée jusque-là ; 'none' (ou chaîne vide) la supprime.
    """
    if isinstance(ids, str):
        ids = [ids]
    if all(v is None for v in (titre, description, priorite, date_echeance, tags_str, repeter, note, apres, tags_ajout, tags_retrait, date_debut, estimation)):
        journal.echec("nothing_to_edit")
        print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Rien à modifier. Options : --title, --desc, --prio, --due, --wait, --tags, --add-tag, --remove-tag, --repeat, --after, --estimate, --note.")
        return False
    if note is not None:
        note = carnet.valider_note(note)
    if tags_str is not None and (tags_ajout is not None or tags_retrait is not None):
        journal.echec("invalid_combination")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --tags remplace la liste : il ne se combine pas avec --add-tag ni --remove-tag.")
        sys.exit(1)
    ajout, retrait = _parser_tags(tags_ajout), _parser_tags(tags_retrait)

    # --- Validation des valeurs AVANT toute ouverture de la base ---
    if titre is not None:
        titre = titre.strip()
        if not titre:
            journal.echec("empty_title")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Le titre ne peut pas être vide.")
            sys.exit(1)

    if priorite is not None:
        priorite = priorite.lower()
        if priorite not in PRIORITES:
            journal.echec("invalid_priority")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Priorité invalide. Valeurs possibles : {couleurs.CLR_BOLD}{', '.join(PRIORITES)}{couleurs.CLR_RESET}.")
            sys.exit(1)

    if date_echeance is not None:
        date_echeance = date_echeance.strip()
        if date_echeance.lower() in ("", "none"):
            date_echeance = ""  # suppression de l'échéance
        else:
            date_obj = _resoudre_date(date_echeance)
            if date_obj is None:
                journal.echec("invalid_date")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Date non reconnue. Formats acceptés : {couleurs.CLR_BOLD}{MSG_FORMATS_DATE}{couleurs.CLR_RESET} (ou 'none' pour supprimer).")
                sys.exit(1)
            date_echeance = date_obj.strftime("%Y-%m-%d")  # forme absolue normalisée

    if date_debut is not None:
        date_debut = _resoudre_debut(date_debut, suppression=True)
    if estimation is not None:
        estimation = _resoudre_estimation(estimation, suppression=True)

    if repeter is not None:
        repeter = repeter.strip()
        if repeter.lower() in ("", "none"):
            repeter = ""  # suppression de la répétition
        else:
            recurrence_norm = _parser_recurrence(repeter)
            if recurrence_norm is None:
                journal.echec("invalid_repeat")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Répétition non reconnue. Valeurs acceptées : {couleurs.CLR_BOLD}{MSG_FORMATS_REPETITION}{couleurs.CLR_RESET}.")
                sys.exit(1)
            repeter = recurrence_norm

    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, rien à modifier.{couleurs.CLR_RESET}")
        return False

    nb_ok = 0
    with dbm.open(config.DB_NAME, 'w') as db:
        cles, echecs = _resoudre_ids(db, ids)
        for key in cles:
            modifications = []
            try:
                t = _normaliser_tache(db[key])
            except ValueError:
                journal.echec("corrupted_entry")
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Cette entrée est corrompue et ne peut pas être modifiée.")
                echecs += 1
                continue

            if titre is not None and titre != t['titre']:
                t['titre'] = titre
                modifications.append("titre")
            if description is not None and description != t['description']:
                t['description'] = description
                modifications.append("description")
            if priorite is not None and priorite != t['priorite']:
                t['priorite'] = priorite
                modifications.append("priorité")
            if date_echeance is not None and (date_echeance or None) != t['date_echeance']:
                t['date_echeance'] = date_echeance or None
                t['ancre'] = None                      # nouvelle échéance voulue : la série repart de cette date
                modifications.append("échéance")
            if tags_str is not None:
                nouveaux_tags = _parser_tags(tags_str)
                if nouveaux_tags != t['tags']:
                    t['tags'] = nouveaux_tags
                    modifications.append("tags")
            if ajout or retrait:
                nouveaux_tags = [x for x in t['tags'] if x not in retrait]
                nouveaux_tags += [x for x in ajout if x not in nouveaux_tags]
                if nouveaux_tags != t['tags']:
                    t['tags'] = nouveaux_tags
                    modifications.append("tags")
            if repeter is not None and (repeter or None) != t['recurrence']:
                t['recurrence'] = repeter or None
                t['ancre'] = None
                modifications.append("répétition")

            # Une tâche récurrente doit toujours avoir une échéance
            if t['recurrence'] and not t['date_echeance']:
                if date_echeance == "":
                    journal.echec("recurrence_needs_due")
                    print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Une tâche récurrente doit avoir une échéance : supprimez d'abord la répétition (--repeat none).")
                    echecs += 1
                    continue
                t['date_echeance'] = datetime.now().date().strftime("%Y-%m-%d")
                modifications.append("échéance (aujourd'hui par défaut)")

            if date_debut is not None and (date_debut or None) != t['date_debut']:
                t['date_debut'] = date_debut or None
                modifications.append("date de début")
            if estimation is not None and (estimation or None) != t['estimation']:
                t['estimation'] = estimation or None
                modifications.append("estimation")
            dates_touchees = date_debut is not None or date_echeance is not None or repeter is not None
            if dates_touchees and _debut_apres_echeance(t['date_debut'], t['date_echeance']):
                _message_debut_apres_echeance(t['date_debut'], t['date_echeance'], t['titre'])
                echecs += 1
                continue

            if apres is not None:
                nouvelles = dependances.resoudre(db, dependances.liste_prefixes(apres), key.decode('utf-8', errors='replace'))
                if nouvelles is None:
                    echecs += 1
                    continue
                if nouvelles != t['apres']:
                    t['apres'] = nouvelles
                    modifications.append("dépendances")

            if note:
                carnet.ajouter_a(t, note, "edit")
                modifications.append("note")

            if not modifications:
                print(f" {couleurs.CLR_DIM}ℹ️  Aucun changement : les valeurs fournies sont déjà celles de la tâche '{t['titre']}'.{couleurs.CLR_RESET}")
                continue     # valeurs déjà en place : pas une erreur

            revision.ecrire(db, key, t)
            journal.noter(ids=[key], titres=[t['titre']], modifie=True, fields=modifications)
            print(f" {couleurs.CLR_DONE}✏️{couleurs.CLR_RESET} Tâche '{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}' modifiée ({', '.join(modifications)}).")
            nb_ok += 1

    # Une seule sauvegarde pour tout le lot, APRÈS fermeture de la base pour capturer les modifications
    if nb_ok:
        sauvegarder_base()
    if len(ids) > 1:
        _afficher_bilan_lot(len(ids), nb_ok, "modifiée(s)", echecs)
    return echecs == 0

def supprimer_tache(ids, note=None):
    """Retire définitivement une ou plusieurs entrées de la base de données.

    `note` (le motif) ne peut pas être gardée dans une tâche qui disparaît : elle est écrite au
    journal, avec le titre, seul souvenir de la suppression.
    Retourne True si aucun identifiant n'a posé problème (introuvable, ambigu).
    """
    note = carnet.valider_note(note) if note is not None else None
    if note:
        journal.activer_titres()
        journal.noter(note=note, note_len=len(note))
    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, rien à supprimer.{couleurs.CLR_RESET}")
        return False

    nb_ok = 0
    supprimees = []
    with dbm.open(config.DB_NAME, 'w') as db:
        cles, echecs = _resoudre_ids(db, ids)
        for key in cles:
            try:
                derniere = _normaliser_tache(db[key])
                titre = derniere['titre']
            except ValueError:
                derniere, titre = None, None  # entrée corrompue : on peut quand même la supprimer
            del db[key]
            tombes.enregistrer([(key.decode('utf-8', errors='replace'), derniere)])
            supprimees.append(key.decode('utf-8', errors='replace'))
            journal.noter(ids=[key], titres=[titre] if titre else None, modifie=True)
            detail = f" : '{couleurs.CLR_BOLD}{titre}{couleurs.CLR_RESET}'" if titre else ""
            print(f" {couleurs.CLR_DEL}🗑️{couleurs.CLR_RESET} Tâche supprimée{detail}.")
            if note:
                print(f"    {couleurs.CLR_DIM}📝 Motif transmis au journal.{couleurs.CLR_RESET}")
            nb_ok += 1

    for identifiant in supprimees:      # fichiers joints : à la corbeille (récupérables par `undo`), pas effacés
        pieces_jointes.mettre_a_la_corbeille(identifiant)
    # Une seule sauvegarde pour tout le lot, APRÈS fermeture de la base
    if nb_ok:
        sauvegarder_base()
    _afficher_bilan_lot(len(ids), nb_ok, "supprimée(s)", echecs)
    return echecs == 0

def reporter_taches(ids, cible="+1d", note=None):
    """Reporte l'échéance d'une ou plusieurs tâches à faire.

    cible : - décalage '+Nd', '+Nw', '+Nm', '+Ny' : appliqué à partir de max(échéance actuelle,
              aujourd'hui). Reporter de 2 jours une tâche en retard (ou sans échéance) donne donc
              « aujourd'hui + 2 jours », pas une date déjà passée.
            - date fixe : AAAA-MM-JJ, demain, lundi... (mêmes formats que --due).
    `note` (optionnel) est ajoutée à chaque tâche effectivement reportée.
    Retourne True si aucun identifiant n'a posé problème.
    """
    note = carnet.valider_note(note) if note is not None else None
    aujourdhui = datetime.now().date()
    cible = (cible or "").strip()
    if _resoudre_date(cible, aujourdhui) is None:
        journal.echec("invalid_date")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Date non reconnue : '{cible}'. Formats acceptés : {couleurs.CLR_BOLD}{MSG_FORMATS_DATE}{couleurs.CLR_RESET}.")
        sys.exit(1)
    relatif = re.fullmatch(r"\+(\d{1,4})([dwmy])", _sans_accents(cible).lower())

    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, rien à reporter.{couleurs.CLR_RESET}")
        return False

    nb_ok = 0
    with dbm.open(config.DB_NAME, 'w') as db:
        cles, echecs = _resoudre_ids(db, ids)
        for key in cles:
            try:
                t = _normaliser_tache(db[key])
            except ValueError:
                journal.echec("corrupted_entry")
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Cette entrée est corrompue et ne peut pas être modifiée.")
                echecs += 1
                continue
            if t['statut'] == STATUT_TERMINE:
                journal.echec("postpone_done_task")
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} La tâche '{t['titre']}' est terminée : rien à reporter ('undone' pour la rouvrir).")
                echecs += 1
                continue

            try:
                if relatif:
                    base = max(_parse_date(t['date_echeance']) or aujourdhui, aujourdhui)
                    nouvelle = _decaler(base, int(relatif.group(1)), relatif.group(2))
                else:
                    nouvelle = _resoudre_date(cible, aujourdhui)
                nouvelle_txt = nouvelle.strftime("%Y-%m-%d")
            except (ValueError, OverflowError):
                journal.echec("date_out_of_range")
                print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Date hors limites pour la tâche '{t['titre']}'.")
                echecs += 1
                continue

            ancienne = t['date_echeance']
            if _debut_apres_echeance(t['date_debut'], nouvelle_txt):
                _message_debut_apres_echeance(t['date_debut'], nouvelle_txt, t['titre'])
                echecs += 1
                continue
            if nouvelle_txt == ancienne:
                print(f" {couleurs.CLR_DIM}ℹ️  La tâche '{t['titre']}' a déjà pour échéance le {ancienne}.{couleurs.CLR_RESET}")
                continue
            t['date_echeance'] = nouvelle_txt
            t['ancre'] = None                       # le report décale la série : elle repart de la nouvelle échéance
            if note:
                carnet.ajouter_a(t, note, "postpone")
            revision.ecrire(db, key, t)
            print(f" {couleurs.CLR_TODO}📅{couleurs.CLR_RESET} Tâche '{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}' reportée : "
                  f"{ancienne or 'aucune échéance'} → {couleurs.CLR_BOLD}{nouvelle_txt}{couleurs.CLR_RESET}")
            if note:
                carnet.confirmer_ajout()
            if t['recurrence']:
                print(f"    {couleurs.CLR_DIM}↻ Tâche récurrente : les prochaines occurrences partiront de cette échéance.{couleurs.CLR_RESET}")
            nb_ok += 1
            journal.noter(ids=[key], titres=[t['titre']], modifie=True)

    # Une seule sauvegarde pour tout le lot, APRÈS fermeture de la base
    if nb_ok:
        sauvegarder_base()
    _afficher_bilan_lot(len(ids), nb_ok, "reportée(s)", echecs)
    return echecs == 0
