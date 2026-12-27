"""Définition de la ligne de commande (argparse) et aiguillage vers les commandes."""
import argparse
import json
import difflib
import os
import sys
from datetime import datetime
from .agenda import afficher_agenda
from .archive import MSG_FORMAT_ANCIENNETE, _parser_anciennete, archivage_automatique, archiver_taches, desarchiver_taches, lister_archive, purger_archive
from .affichage import CHAMPS_RECHERCHE, afficher_stats, afficher_tache, champs_recherche, lister_taches, selectionner
from .config import PRIORITES, STATUT_A_FAIRE
from . import config
from . import __version__, changements, couleurs, dependances, journal, lot, reglages, remise_a_zero, triage, verrou
from .stockage import _lire_taches
from . import deplacement, projets, stockage
from .deplacement import deplacer_taches
from .configuration import afficher_chemin, afficher_config, ecrire_reglage, initialiser_config, lire_reglage, retirer_reglage
from .dates import MSG_FORMATS_DATE, _resoudre_date
from .dates import _decaler
from .filtres import MSG_FORMATS_DATE_PASSEE, parser_instant, resoudre_date_passee
from .saisie import analyser_titre
from .prochaine import afficher_prochaines
from .rapports import (rapport_bloquees, rapport_delais, rapport_en_cours, rapport_etapes, rapport_retards, rapport_revue, rapport_stagnantes, rapport_suspendues,
                       rapport_tags, rapport_terminees)
from .rappel import activer_rappels, afficher_etat_rappels, desactiver_rappels, rappeler
from .sauvegardes import annuler_derniere_action, reinitialiser_base, restaurer_base
from .seed import peupler_fausses_taches
from .echange import exporter, importer
from .formats import FORMATS, colonnes_tache, resoudre as resoudre_format
from .notes import commande_note
from . import boite
from . import ecriture_json, etapes, etats, hooks, mqtt_etat, pieces_jointes, synchro, versions, vues, webhook
from .taches import ajouter_tache, annuler_demarrage, annuler_taches, demarrer_taches, reprendre_taches, suspendre_taches, marquer_terminee, modifier_tache, reporter_taches, rouvrir_tache, supprimer_tache


def _date_filtre(valeur, option):
    """Résout la valeur d'une option de filtre de date (absolue ou relative), ou quitte avec une erreur."""
    if valeur is None:
        return None
    date_obj = _resoudre_date(valeur)
    if date_obj is None:
        journal.echec("invalid_date")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Date non reconnue pour {couleurs.CLR_BOLD}{option}{couleurs.CLR_RESET} : '{valeur}'. "
              f"Formats acceptés : {couleurs.CLR_BOLD}{MSG_FORMATS_DATE}{couleurs.CLR_RESET}.")
        sys.exit(1)
    return date_obj

def _champs_recherche(valeur):
    """Type argparse de --search-in : un ou plusieurs champs séparés par des virgules."""
    try:
        return champs_recherche(valeur)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


_AIDE_SEARCH_IN = ("Limite --search à ces champs, séparés par des virgules : title, description, tags, notes "
                   "(défaut : all). Ex. : --search-in notes")


def _prios(valeur):
    """Type argparse : une ou plusieurs priorités séparées par des virgules."""
    noms = tuple(n.strip().lower() for n in str(valeur).split(",") if n.strip())
    mauvais = [n for n in noms if n not in PRIORITES]
    if not noms or mauvais:
        raise argparse.ArgumentTypeError(f"priorité inconnue : {', '.join(mauvais) or valeur} (attendues : {', '.join(PRIORITES)})")
    return noms


def _liste(valeurs):
    """Valeurs d'une option répétable ou séparée par des virgules, en minuscules sans doublon (None si absente)."""
    if not valeurs:
        return None
    res = []
    for v in valeurs:
        for x in str(v).split(","):
            x = x.strip().lower()
            if x and x not in res:
                res.append(x)
    return res or None


def _args_filtres_selection(p, prio=True):
    """Filtres par tag, priorité, récurrence, création et identifiant (list, archive list, actions en lot).

    `prio=False` omet --prio : `edit` l'utilise déjà pour la NOUVELLE priorité (--not-prio reste disponible).
    """
    p.add_argument('--tag', action='append', default=None, metavar='TAGS',
                   help="Seulement les tâches portant ce tag ; répétable ou séparé par des virgules : TOUS les tags indiqués")
    p.add_argument('--any-tag', action='append', default=None, metavar='TAGS',
                   help="Seulement les tâches portant AU MOINS UN de ces tags (répétable ou séparés par des virgules)")
    p.add_argument('--no-tag', action='store_true', help="Seulement les tâches sans aucun tag")
    p.add_argument('--not-tag', action='append', default=None, metavar='TAGS',
                   help="Écarter les tâches portant l'un de ces tags (répétable ou séparés par des virgules)")
    if prio:
        p.add_argument('--prio', type=_prios, default=None, metavar='PRIO',
                       help="Seulement cette priorité (ou plusieurs, séparées par des virgules : high,medium)")
    p.add_argument('--not-prio', type=_prios, default=None, metavar='PRIO', help="Écarter cette priorité (ou plusieurs, séparées par des virgules)")
    g = p.add_mutually_exclusive_group()
    g.add_argument('--recurring', action='store_true', help="Seulement les tâches récurrentes")
    g.add_argument('--no-recurring', action='store_true', help="Seulement les tâches non récurrentes")
    p.add_argument('--created-after', type=str, default=None, metavar='DATE',
                   help="Créées à partir de cette date, incluse (AAAA-MM-JJ, hier, ou durée écoulée : 7d, 2w, 1m, 1y)")
    p.add_argument('--created-before', type=str, default=None, metavar='DATE',
                   help="Créées au plus tard à cette date, incluse (mêmes formats que --created-after)")
    p.add_argument('--id', dest='filtre_id', action='append', default=None, metavar='ID',
                   help="Seulement la tâche dont l'identifiant commence par ID (répétable ou séparés par des virgules)")


_ATTRS_SELECTION = ('tag', 'any_tag', 'no_tag', 'not_tag', 'prio', 'not_prio', 'recurring', 'no_recurring',
                    'created_after', 'created_before', 'filtre_id')


def _etats(valeur):
    """Type argparse de --state : états séparés par des virgules (voir etats.py)."""
    try:
        return etats.parser_liste(valeur)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"état inconnu : {e} (todo, doing, paused, done, cancelled)") from None


def _args_filtres_notes(p):
    g = p.add_mutually_exclusive_group()
    g.add_argument('--has-notes', action='store_true', help="Seulement les tâches qui ont au moins une note")
    g.add_argument('--no-notes', action='store_true', help="Seulement les tâches sans note")
    g = p.add_mutually_exclusive_group()
    g.add_argument('--has-files', action='store_true', help="Seulement les tâches qui ont au moins une pièce jointe")
    g.add_argument('--no-files', action='store_true', help="Seulement les tâches sans pièce jointe")
    p.add_argument('--steps', choices=['open', 'done', 'none'], default=None,
                   help="Selon la checklist : open (étapes restant à cocher), done (toutes cochées), none (aucune étape)")
    g = p.add_mutually_exclusive_group()
    g.add_argument('--started', action='store_true', help="Seulement les tâches en cours : à faire et démarrées (`task start`)")
    g.add_argument('--was-started', action='store_true', help="Seulement les tâches qui ont été démarrées, terminées ou non (les terminées : --was-started --status done)")
    g.add_argument('--not-started', action='store_true', help="Seulement les tâches jamais démarrées")
    p.add_argument('--state', type=_etats, default=None, metavar='ÉTATS',
                   help="Seulement les tâches dans cet état : todo, doing (en cours), paused (suspendue), done (terminée), cancelled "
                        "(annulée) ; plusieurs séparés par des virgules. --status todo = todo,doing,paused ; --status done = done,cancelled")


def _args_filtres_attente(p):
    g = p.add_mutually_exclusive_group()
    g.add_argument('--waiting', action='store_true',
                   help="Seulement les tâches masquées jusqu'à leur date de début (--wait), sinon absentes de la liste")
    g.add_argument('--with-waiting', action='store_true', help="Inclut les tâches masquées jusqu'à leur date de début")


def _args_filtres_fin(p, archive=False):
    aide = "Terminées à partir de cette date, incluse (AAAA-MM-JJ, hier, ou durée écoulée : 7d, 2w, 1m, 1y)"
    p.add_argument('--done-after', type=str, default=None, metavar='DATE', help=aide)
    p.add_argument('--done-before', type=str, default=None, metavar='DATE',
                   help="Terminées au plus tard à cette date, incluse (mêmes formats que --done-after)")
    if archive:
        p.add_argument('--archived-after', type=str, default=None, metavar='DATE',
                       help="Archivées à partir de cette date, incluse (mêmes formats que --done-after)")
        p.add_argument('--archived-before', type=str, default=None, metavar='DATE',
                       help="Archivées au plus tard à cette date, incluse (mêmes formats que --done-after)")


def _date_passee(valeur, option):
    """Date d'une option sur le passé (--done-after…), ou erreur et sortie."""
    if valeur is None:
        return None
    date_obj = resoudre_date_passee(valeur)
    if date_obj is None:
        journal.echec("invalid_date")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Date non reconnue pour {couleurs.CLR_BOLD}{option}{couleurs.CLR_RESET} : '{valeur}'. "
              f"Formats acceptés : {couleurs.CLR_BOLD}{MSG_FORMATS_DATE_PASSEE}{couleurs.CLR_RESET}.")
        sys.exit(1)
    return date_obj


def _plage_vide(apres, avant, option_apres, option_avant):
    if apres is not None and avant is not None and apres > avant:
        journal.echec("empty_range")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Plage vide : {option_apres} ({apres}) est postérieure à {option_avant} ({avant}).")
        sys.exit(1)


def _filtres_communs(args, archive=False, sans_prio=False):
    """Dict d'options pour `filtres.garder`, d'après les options de la ligne de commande (erreur si incohérentes).

    `sans_prio` : ignore args.prio (pour `edit`, où --prio est la nouvelle priorité et non un filtre)."""
    f = {}
    tags, un_tag, pas_tags = _liste(args.tag), _liste(args.any_tag), _liste(args.not_tag)
    if args.no_tag and (tags or un_tag):
        journal.echec("invalid_combination")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --no-tag ne se combine pas avec --tag ni --any-tag.")
        sys.exit(1)
    f.update(tags=tags, un_tag=un_tag, pas_tags=pas_tags, prios=None if sans_prio else args.prio, pas_prios=args.not_prio,
             ids=_liste(args.filtre_id))
    if args.no_tag:
        f['sans_tag'] = True
    if args.recurring or args.no_recurring:
        f['recurrente'] = bool(args.recurring)
    f['cree_apres'] = _date_passee(args.created_after, '--created-after')
    f['cree_avant'] = _date_passee(args.created_before, '--created-before')
    _plage_vide(f['cree_apres'], f['cree_avant'], '--created-after', '--created-before')
    if getattr(args, 'no_due', False):
        f['sans_echeance'] = True
    if getattr(args, 'blocked', False) or getattr(args, 'ready', False):
        f['bloquee'] = bool(args.blocked)
    if args.has_notes or args.no_notes:
        f['notes'] = bool(args.has_notes)
    if args.has_files or args.no_files:
        f['fichiers'] = bool(args.has_files)
    if args.started:
        f['en_cours'] = True
    if getattr(args, 'state', None):
        f['etats'] = args.state
    if getattr(args, 'was_started', False):
        f['demarree'] = True
    if args.not_started:
        f['demarree'] = False
    if args.steps:
        f['etapes'] = args.steps
    if not archive:     # tâches masquées jusqu'à leur date de début : exclues, sauf --waiting (elles seules) ou --with-waiting
        f['en_attente'] = True if getattr(args, 'waiting', False) else None if getattr(args, 'with_waiting', False) else False
    f['fini_apres'] = _date_passee(args.done_after, '--done-after')
    f['fini_avant'] = _date_passee(args.done_before, '--done-before')
    _plage_vide(f['fini_apres'], f['fini_avant'], '--done-after', '--done-before')
    if archive:
        f['archive_apres'] = _date_passee(args.archived_after, '--archived-after')
        f['archive_avant'] = _date_passee(args.archived_before, '--archived-before')
        _plage_vide(f['archive_apres'], f['archive_avant'], '--archived-after', '--archived-before')
        if args.anciennete is not None:
            anciennete = _parser_anciennete(args.anciennete)
            if anciennete is None:
                journal.echec("invalid_duration")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Durée non reconnue pour --older-than : '{args.anciennete}'. "
                      f"Format : {MSG_FORMAT_ANCIENNETE}.")
                sys.exit(1)
            f['anciennete'] = _decaler(datetime.now().date(), -anciennete[0], anciennete[1])
    return {k: v for k, v in f.items() if v is not None}


def _args_archive_filtres(p):
    """Filtres, tri et tranche de `archive list`."""
    _args_filtres_selection(p)
    _args_filtres_notes(p)
    _args_filtres_fin(p, archive=True)
    p.add_argument('--older-than', dest='anciennete', type=str, default=None, metavar='DUREE',
                   help="Seulement les tâches terminées depuis au moins cette durée (30d, 2w, 6m, 1y)")
    p.add_argument('--sort', choices=['done', 'archived', 'alpha', 'priority'], default=None,
                   help="Critère de tri : done (défaut, la plus récemment terminée d'abord), archived, alpha, priority")
    p.add_argument('--limit', type=_entier_positif, default=None, metavar='N', help="N'afficher que N tâches (après filtres et tri)")
    p.add_argument('--start', type=_entier_positif, default=None, metavar='N', help="Commencer à la tâche n°N de la liste")
    _args_colonnes(p)


def _filtres_archive_actifs(args):
    return any([*(getattr(args, a) for a in _ATTRS_SELECTION), args.has_notes, args.no_notes, args.has_files, args.no_files, args.steps, args.started, getattr(args, 'was_started', False), getattr(args, 'state', None), args.not_started, args.done_after, args.done_before,
                args.archived_after, args.archived_before, args.sort, args.limit, args.start, args.columns])


_ATTRS_LOT = ('status', 'search', 'search_in', 'overdue', 'today', 'due_before', 'due_after', 'no_due', 'blocked', 'ready',
              'has_notes', 'no_notes', 'has_files', 'no_files', 'steps', 'started', 'was_started', 'not_started', 'state', 'waiting', 'done_after', 'done_before',
              *_ATTRS_SELECTION)


def _args_lot(p, statut=False, prio=True):
    """Options communes des actions en lot (done, undone, postpone, remove, edit) : sélection par filtre.

    Les filtres sont ceux de `list` ; sans identifiant, ils désignent les tâches visées. `statut` ajoute
    --status (done et postpone, undone s'appliquent d'office aux tâches à faire / terminées).
    `prio=False` : voir `_args_filtres_selection`.
    """
    g = p.add_argument_group("sélection par filtre (à la place des identifiants)",
                             "Les filtres de `list`, combinés par ET : la sélection est calculée d'abord, puis l'action s'applique à "
                             "chaque tâche retenue (une seule sauvegarde, un seul `undo`). Une confirmation est demandée à partir de "
                             "[general] batch_confirm tâches (5 par défaut) ; -y la passe.")
    g.add_argument('--all', dest='tout', action='store_true', help="Toutes les tâches concernées (sans filtre ni identifiant)")
    if statut:
        g.add_argument('--status', choices=['todo', 'done'], default=None, help="Seulement les tâches à faire (todo) ou terminées (done)")
    g.add_argument('--search', type=str, default=None, help='Recherche plein texte (titre, description, tags, notes), sans accents ni casse')
    g.add_argument('--search-in', type=_champs_recherche, default=None, metavar='CHAMPS', help=_AIDE_SEARCH_IN)
    _args_filtres_selection(g, prio=prio)
    gb = g.add_mutually_exclusive_group()
    gb.add_argument('--blocked', action='store_true', help="Seulement les tâches à faire qui attendent une dépendance (--after)")
    gb.add_argument('--ready', action='store_true', help="Seulement les tâches à faire qui ne sont pas bloquées")
    g.add_argument('--no-due', action='store_true', help="Seulement les tâches sans échéance")
    _args_filtres_notes(g)
    _args_filtres_attente(g)
    _args_filtres_fin(g)
    g.add_argument('--overdue', action='store_true', help="Tâches à faire dont l'échéance est dépassée")
    g.add_argument('--today', action='store_true', help="Tâches à faire dont l'échéance est aujourd'hui (avec --overdue : l'un ou l'autre)")
    g.add_argument('--due-before', type=str, default=None, metavar='DATE', help="Échéance au plus tard à cette date, incluse")
    g.add_argument('--due-after', type=str, default=None, metavar='DATE', help="Échéance à partir de cette date, incluse")
    g.add_argument('--dry-run', action='store_true', help="Montre les tâches visées sans rien modifier")
    g.add_argument('-y', '--yes', action='store_true', help="Ne pas demander de confirmation pour un lot")
    g.add_argument('--format', choices=FORMATS, default=None, help="Format de l'aperçu de --dry-run ; json sans --dry-run : un objet JSON (tâches touchées) sur stdout à la place des messages")
    _args_colonnes(g)


def _erreur_lot(cause, message, code=1):
    """Quitte avec une erreur de sélection (code 2 = erreur d'usage, sur stderr, comme argparse)."""
    if code == 2:
        journal.echec("usage", detail=message)
    else:
        journal.echec(cause)
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {message}", file=sys.stderr if code == 2 else sys.stdout)
    sys.exit(code)


def _ids_ou_lot(args, statut_implicite, infinitif, participe, sans_prio=False, etats_implicites=None):
    """Identifiants visés par une action : ceux donnés, ou la sélection par filtre (`None` : rien à faire).

    Sans filtre ni `--all`, les identifiants de la ligne de commande sont rendus tels quels. Avec un filtre, la
    sélection est calculée et figée (identifiants complets) ; elle est annoncée vide, simulée (`--dry-run`) ou
    confirmée avant que l'action ne soit lancée. `statut_implicite` : "todo" / "done" pour les actions qui ne
    concernent que ces tâches, None pour celles où `--status` choisit.
    """
    attrs = [a for a in _ATTRS_LOT if not (sans_prio and a == 'prio')]
    filtre = any(getattr(args, a, None) for a in attrs)
    if not filtre and not args.tout:
        if args.dry_run:
            _erreur_lot("invalid_combination", "--dry-run s'utilise avec un filtre ou --all.")
        if not args.ids:
            _erreur_lot("missing_target", "Indiquez au moins un identifiant, ou un filtre (--all pour toutes les tâches concernées).", code=2)
        return args.ids
    if args.ids:
        _erreur_lot("invalid_combination", "Indiquez des identifiants OU des filtres (ou --all), pas les deux.")
    if filtre and args.tout:
        _erreur_lot("invalid_combination", "--all ne se combine pas avec des filtres : ils désignent déjà les tâches visées.")
    _exiger_search(args)
    if args.no_due and (args.due_before or args.due_after):
        _erreur_lot("invalid_combination", "--no-due ne se combine pas avec --due-before ni --due-after.")
    avant = _date_filtre(args.due_before, '--due-before')
    apres = _date_filtre(args.due_after, '--due-after')
    if avant is not None and apres is not None and apres > avant:
        _erreur_lot("empty_range", f"Plage vide : --due-after ({apres}) est postérieure à --due-before ({avant}).")
    filtres = _filtres_communs(args, sans_prio=sans_prio)
    if etats_implicites:           # pause : les tâches en cours ; resume : les suspendues ; cancel : les ouvertes (--state restreint encore)
        filtres['etats'] = tuple(e for e in filtres.get('etats', etats_implicites) if e in etats_implicites)
    cibles = selectionner(dependances.annoter(_lire_taches()), statut_implicite or getattr(args, 'status', None), args.search,
                          args.search_in or CHAMPS_RECHERCHE, args.overdue, args.today, avant, apres, filtres)
    cibles.sort(key=lambda t: (t['statut'] != STATUT_A_FAIRE, t['date_echeance'] or "9999-12-31",
                               -PRIORITES.index(t['priorite']), t.get('date_creation') or "", t['id']))
    if not cibles:
        journal.noter(total=0)
        print(f" ℹ️  {couleurs.CLR_DIM}Aucune tâche ne correspond à ces critères : rien à {infinitif}.{couleurs.CLR_RESET}")
        return None
    if args.dry_run:
        lot.apercu(cibles, resoudre_format(args.format or 'auto'), _colonnes_effectives(args), participe)
        return None
    if not lot.confirmer(cibles, infinitif.capitalize(), reglages.obtenir('general', 'batch_confirm'), args.yes):
        return None
    journal.noter(selection="filter", count=len(cibles))
    return [t['id'] for t in cibles]


def _colonnes(valeur):
    """Type argparse de --columns."""
    try:
        return colonnes_tache(valeur)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _args_colonnes(p):
    p.add_argument('--columns', type=_colonnes, default=None, metavar='COLONNES',
                   help="Colonnes des formats table et plain, séparées par des virgules, dans cet ordre : id, status, state, prio, due, "
                        "wait, tags, title, notes, files, started, created, done, archived, recurrence, description, after, blocked. L'id est toujours présent "
                        "(placé en tête s'il manque). Défaut : id,status,prio,due,tags,title,notes (ou [general] columns)")


def _commande_parse(args):
    from .saisie import commande_apercu
    return commande_apercu(args.texte, args.literal, args.inbox, args.keep, args.format)


def _ligne_changement(e):
    cible = e.get("id", "")[:8] or f"({e.get('command', '')})"
    titre = f"  {e['task']['titre']}" if e.get("task") else ""
    return f" {e['seq']:>6}  {e['time']}  {e['type']:<10} {cible}{'  supprimée' if e.get('deleted') else ''}{titre}"


def _flux_ou_sortir(depuis, args):
    try:
        return changements.flux(depuis, args.limit or changements.LIMITE_DEFAUT, args.include_docs, args.tag, args.status, args.prio)
    except changements.FluxPerime as e:
        journal.echec("changes_gone")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {e}", file=sys.stderr)
        sys.exit(1)


def _suivre_changements(args):
    """`changes --follow` : affiche les entrées au fur et à mesure, jusqu'à Ctrl-C (ou --duration)."""
    import time
    depuis = changements.derniere_sequence() if args.since in (None, 'now') else args.since
    fin = time.monotonic() + args.duration if args.duration else None
    try:
        while True:
            r = _flux_ou_sortir(depuis, args)
            for e in r["results"]:
                print(json.dumps(e, ensure_ascii=False) if args.format == 'json' else _ligne_changement(e), flush=True)
            depuis = r["last_seq"]
            if len(r["results"]) >= (args.limit or changements.LIMITE_DEFAUT):
                continue                                   # lot plein : il y en a probablement d'autres
            if fin is not None and time.monotonic() >= fin:
                return
            time.sleep(changements.PAS_SURVEILLANCE)
    except KeyboardInterrupt:
        return


def _afficher_changements(args):
    if args.follow:
        return _suivre_changements(args)
    depuis = changements.derniere_sequence() if args.since == 'now' else (args.since or 0)
    r = _flux_ou_sortir(depuis, args)
    if args.format == 'json':
        print(json.dumps(r, indent=2, ensure_ascii=False))
        return
    if not r["results"]:
        print(f" {couleurs.CLR_DIM}Aucun changement après la séquence {depuis}.{couleurs.CLR_RESET}")
        return
    for e in r["results"]:
        print(_ligne_changement(e))
    print(f"\n {couleurs.CLR_DIM}last_seq = {r['last_seq']} (reprendre avec --since {r['last_seq']}){couleurs.CLR_RESET}")


def _limite_liste(args):
    """Nombre maximal de tâches de `list` (None = toutes). `--limit` l'emporte toujours (0 : pas de limite). Le réglage `[list] limit`
    est une préférence d'affichage : il ne s'applique qu'aux formats pour humains (text, table), jamais à json ni à plain, que lisent
    les scripts, l'API, l'interface web et la TUI."""
    if args.limit is not None:
        return args.limit or None
    if args.format in ('text', 'table'):
        return reglages.obtenir('list', 'limit') or None
    return None


def _colonnes_effectives(args):
    """Colonnes des formats table et plain : --columns, sinon [general] columns (TODO_COLUMNS, fichier, défaut)."""
    colonnes = args.columns or colonnes_tache(reglages.obtenir('general', 'columns'))
    if stockage.tous_projets() and 'project' not in colonnes:      # lecture transverse : la colonne du projet suit l'id
        colonnes = (colonnes[0], 'project', *colonnes[1:])
    return colonnes


def _exiger_search(args):
    """--search-in n'a de sens qu'avec --search."""
    if args.search_in is not None and args.search is None:
        journal.echec("invalid_combination")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --search-in s'utilise avec --search.")
        sys.exit(1)


def _entier_ou_zero(valeur):
    """Type argparse : entier >= 0 (0 = pas de limite, pour passer outre un réglage)."""
    try:
        n = int(valeur)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{valeur}' n'est pas un entier") from None
    if n < 0:
        raise argparse.ArgumentTypeError("doit être supérieur ou égal à 0 (0 : pas de limite)")
    return n


def _entier_positif(valeur):
    """Type argparse : entier >= 1."""
    try:
        n = int(valeur)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{valeur}' n'est pas un entier") from None
    if n < 1:
        raise argparse.ArgumentTypeError("doit être supérieur ou égal à 1")
    return n

class _Parseur(argparse.ArgumentParser):
    """ArgumentParser dont les erreurs d'usage (code 2) sont aussi écrites dans le journal."""

    def error(self, message):
        journal.echec("usage", detail=message)
        super().error(message)


def _completer_projets(prefix, parsed_args, **kwargs):
    """Complétion d'un nom de projet : ceux qui existent (rien n'est créé en complétant)."""
    return config.projets()


def _ajouter_options_couleur(p):
    """Ajoute --color, --no-color et --log-level à un parseur (principal ou de sous-commande).

    default=SUPPRESS : une option absente ne doit pas écraser celle donnée à l'autre niveau,
    ce qui permet `todo --no-color list` comme `todo list --no-color`.
    """
    p.add_argument('--color', choices=['auto', 'always', 'never'], dest='couleur', default=argparse.SUPPRESS,
                   help="Couleurs : auto (défaut : seulement dans un terminal, sauf si NO_COLOR est défini), always, never")
    p.add_argument('--no-color', action='store_const', const='never', dest='couleur', default=argparse.SUPPRESS,
                   help="Désactive les couleurs (équivaut à --color never)")
    p.add_argument('--log-level', choices=['off', 'error', 'warning', 'info', 'debug'], dest='niveau_log',
                   default=argparse.SUPPRESS, help="Niveau du journal pour cette commande (défaut : info, ou [log] level)")
    p.add_argument('-p', '--project', dest='projet', metavar='PROJET', default=argparse.SUPPRESS,
                   help="Projet (liste de tâches) à utiliser pour cette commande (prioritaire sur TODO_PROJECT et [general] project ; "
                        "`todo project list` les liste)").completer = _completer_projets
    p.add_argument('--config', dest='fichier_config', metavar='FICHIER', default=argparse.SUPPRESS,
                   help="Fichier de configuration à utiliser à la place de celui par défaut (prioritaire sur TODO_CONFIG) ; "
                        "à écrire en toutes lettres")


def _args_add(p):
    p.add_argument('titre', type=str,
                            help="Titre ; saisie rapide : 'Appeler Paul demain !high #pro ~weekly' (voir --literal)")
    p.add_argument('--desc', type=str, default="", help='Notes explicatives complémentaires')
    p.add_argument('--prio', choices=list(PRIORITES), default=None, help='Gravité / Priorité (défaut : medium, ou [add] priority)')
    p.add_argument('--due', type=str, default=None,
                            help="Échéance : AAAA-MM-JJ, aujourd'hui, demain, apres-demain, +3d/+2w/+1m/+1y ou un jour (lundi...)")
    p.add_argument('--wait', type=str, default=None, metavar='DATE',
                   help="Date de début : la tâche reste masquée (list, next, remind, agenda) jusqu'à cette date (mêmes formats que --due ; "
                        "au plus tard l'échéance)")
    p.add_argument('--tags', type=str, default=None, help='Tags catégoriels indexés (ex: pro,dev)')
    p.add_argument('--after', type=str, default=None, metavar='IDS',
                   help="Tâche(s) à terminer d'abord (identifiants ou préfixes, séparés par des virgules) : elle n'apparaît pas dans `next` tant qu'elles sont à faire")
    p.add_argument('--repeat', type=str, default=None,
                            help="Tâche récurrente : daily, weekly, monthly, yearly ou 3d/2w/1m/1y (échéance = aujourd'hui si --due absent)")
    p.add_argument('--estimate', type=str, default=None, metavar='DURÉE', help="Temps estimé pour la réaliser : 45m, 2h, 1h30")

    p.add_argument('--step', dest='etapes', action='append', default=[], metavar='TEXTE',
                   help=f"Ajoute une étape à la checklist de la tâche (répétable ; {etapes.LIMITE} au plus, {etapes.LONGUEUR_MAX} caractères chacune)")
    p.add_argument('--format', choices=FORMATS, default=None,
                   help="json : écrit sur stdout un objet JSON (la tâche créée) à la place du message ; les autres valeurs sont ignorées")
    p.add_argument('--literal', action='store_true',
                            help="Garde le titre tel quel : désactive la saisie rapide (dates, !priorité, #tags, ~récurrence)")


def _ajouter_tous_projets(p):
    p.add_argument('--all-projects', dest='tous_projets', action='store_true',
                   help="Porte sur tous les projets (lecture seule) ; chaque tâche indique son projet. "
                        "Les identifiants affichés s'utilisent ensuite avec -p PROJET")


def _args_list(p):
    _ajouter_tous_projets(p)
    p.add_argument('--status', choices=['todo', 'done'], help="Filtrer selon l'avancement")
    p.add_argument('--search', type=str, help='Recherche plein texte (titre, description, tags, notes), sans tenir compte des accents ni de la casse')
    p.add_argument('--search-in', type=_champs_recherche, default=None, metavar='CHAMPS', help=_AIDE_SEARCH_IN)
    _args_filtres_selection(p)
    g = p.add_mutually_exclusive_group()
    g.add_argument('--blocked', action='store_true', help="Seulement les tâches à faire qui attendent une dépendance (--after)")
    g.add_argument('--ready', action='store_true', help="Seulement les tâches à faire qui ne sont pas bloquées")
    p.add_argument('--no-due', action='store_true', help="Seulement les tâches sans échéance")
    _args_filtres_notes(p)
    _args_filtres_attente(p)
    _args_filtres_fin(p)
    p.add_argument('--overdue', action='store_true', help="Tâches à faire dont l'échéance est dépassée")
    p.add_argument('--today', action='store_true', help="Tâches à faire dont l'échéance est aujourd'hui (avec --overdue : l'un ou l'autre)")
    p.add_argument('--overdue-first', action=argparse.BooleanOptionalAction, default=None,
                             help="Place (--overdue-first, défaut) ou non (--no-overdue-first) les tâches en retard en premier ; "
                                  "sans, l'ordre de --sort s'applique à toute la liste. Réglage : [list] overdue_first")
    p.add_argument('--due-before', type=str, default=None, metavar='DATE',
                             help="Échéance au plus tard à cette date, incluse (AAAA-MM-JJ, demain, +7d, vendredi...). "
                                  "Exclut les tâches sans échéance et les terminées (sauf avec --status done)")
    p.add_argument('--due-after', type=str, default=None, metavar='DATE',
                             help="Échéance à partir de cette date, incluse (mêmes formats que --due-before)")
    p.add_argument('--limit', type=_entier_ou_zero, default=None, metavar='N',
                             help="N'afficher que N tâches (après filtres et tris) ; 0 : pas de limite. "
                                  "Réglage : [list] limit (formats text et table seulement)")
    p.add_argument('--start', type=_entier_positif, default=None, metavar='N',
                             help="Commencer à la tâche n°N de la liste (la numérotation affichée commence à 1)")
    p.add_argument('--with-total', action='store_true', dest='with_total',
                             help="Avec --format json : émet {\"total\", \"start\", \"tasks\"} ; total = nombre de tâches après filtres, avant --start/--limit")
    p.add_argument('--pager', action=argparse.BooleanOptionalAction, default=None,
                             help="Utilise (--pager) ou non (--no-pager) un pager (less) quand l'affichage dépasse l'écran. Réglage : [general] pager")
    p.add_argument('--sort', choices=['alpha', 'status', 'priority', 'due'], help='Critère de tri')
    _args_colonnes(p)
    p.add_argument('--format', choices=FORMATS, default=None, help='Structure de la sortie textuelle')



def _args_edit(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('--title', type=str, default=None, help='Nouveau titre')
    p.add_argument('--desc', type=str, default=None, help='Nouvelle description (chaîne vide pour effacer)')
    p.add_argument('--prio', choices=list(PRIORITES), default=None, help='Nouvelle priorité')
    p.add_argument('--due', type=str, default=None,
                             help="Nouvelle échéance : AAAA-MM-JJ, demain, +3d, lundi... ('none' pour la supprimer)")
    p.add_argument('--wait', type=str, default=None, metavar='DATE',
                   help="Nouvelle date de début : tâche masquée jusque-là (mêmes formats que --due ; 'none' pour la supprimer)")
    p.add_argument('--tags', type=str, default=None, help="Nouveaux tags, remplace les anciens (chaîne vide pour tout effacer)")
    p.add_argument('--add-tag', type=str, default=None, metavar='TAGS', help="Ajoute ces tags (séparés par des virgules) aux tags existants")
    p.add_argument('--remove-tag', type=str, default=None, metavar='TAGS', help="Retire ces tags (séparés par des virgules) des tags existants")
    p.add_argument('-m', '--note', type=str, default=None, help="Ajoute une note à chaque tâche modifiée")
    p.add_argument('--after', type=str, default=None, metavar='IDS',
                   help="Remplace les dépendances : tâche(s) à terminer d'abord (identifiants ou préfixes, séparés par des virgules ; 'none' pour les supprimer)")
    p.add_argument('--repeat', type=str, default=None,
                             help="Nouvelle répétition : daily, weekly, monthly, yearly, 3d/2w/1m/1y ('none' pour la supprimer)")
    p.add_argument('--estimate', type=str, default=None, metavar='DURÉE', help="Nouveau temps estimé : 45m, 2h, 1h30 ('none' pour le supprimer)")
    _args_lot(p, statut=True, prio=False)



def _args_show(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")
    p.add_argument('--format', choices=FORMATS, default=None,
                             help="Format de sortie (json : un objet, comme un élément de `list --format json`, compatible jq)")


def _args_historique(p):
    p.add_argument('id', type=str, nargs='?', default=None, help="UUID cible (préfixe unique accepté)")
    p.add_argument('--version', type=int, default=None, metavar='N', help="Afficher la version N (numéro donné par la liste)")
    p.add_argument('--diff', action='store_true', help="Montrer les champs modifiés par chaque version (avec --version : cette version seule)")
    p.add_argument('--purge', action='store_true', help="Supprimer l'historique de la tâche (avec --all : de tout le projet)")
    p.add_argument('--all', action='store_true', dest='tout', help="Avec --purge : toutes les tâches du projet")
    p.add_argument('-y', '--yes', action='store_true', help="Ne pas demander confirmation (--purge --all)")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie")


def _args_revert(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")
    p.add_argument('--to', type=int, default=None, metavar='N', help="Version à remettre (numéro donné par `task history`) ; par défaut la précédente")
    p.add_argument('--dry-run', action='store_true', dest='dry_run', help="Montrer les changements sans rien écrire")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : l'objet d'écriture habituel)")


def _instant(valeur):
    """Type argparse de --at : instant passé (voir filtres.parser_instant)."""
    try:
        return parser_instant(valeur)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _args_start(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('--at', type=_instant, default=None, metavar='HEURE',
                   help="Instant du démarrage, pour rattraper un oubli : 14:30, hier 9:15, 2026-11-20 16:00 (défaut : maintenant ; jamais dans le futur)")
    p.add_argument('-m', '--note', type=str, default=None, help="Ajoute une note à chaque tâche démarrée")
    _args_lot(p)


def _args_unstart(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('-m', '--note', type=str, default=None, help="Ajoute une note à chaque tâche dont le démarrage est annulé")
    _args_lot(p, statut=True)


def _args_pause(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('-m', '--note', type=str, default=None, help="Ajoute une note à chaque tâche suspendue (le motif, par exemple)")
    _args_lot(p)


def _args_resume(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('-m', '--note', type=str, default=None, help="Ajoute une note à chaque tâche reprise")
    _args_lot(p)


def _args_cancel(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('-m', '--note', '--reason', dest='note', type=str, default=None, help="Motif de l'annulation, gardé dans les notes de la tâche")
    _args_lot(p)


def _args_log(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")
    p.add_argument('duree', nargs='?', default=None, metavar='DURÉE',
                   help="Temps passé à ajouter : 45m, 2h, 1h30 (sans durée : liste le journal du temps de la tâche)")
    p.add_argument('--date', type=str, default=None, metavar='DATE', help="Jour du travail (défaut : aujourd'hui) : hier, 3d, AAAA-MM-JJ")
    p.add_argument('-m', '--note', type=str, default=None, help="Ce qui a été fait (gardé avec l'entrée)")
    p.add_argument('--remaining', type=str, default=None, metavar='DURÉE', help="Saisit aussi le nouveau reste à faire (comme `task remaining`)")
    p.add_argument('--delete', type=int, default=None, metavar='N', help="Supprime l'entrée n°N (numéro donné par la liste)")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : l'entrée ajoutée, ou le journal)")


def _args_remaining(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")
    p.add_argument('duree', metavar='DURÉE', help="Reste à faire : 45m, 2h, 1h30 ; 0m quand il ne reste rien (gardé dans l'historique du burn-down)")
    p.add_argument('--format', choices=FORMATS, default=None, help="json : un objet JSON à la place du message")


def _args_undone(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('-m', '--note', type=str, default=None, help="Ajoute une note à chaque tâche rouverte")
    _args_lot(p)


def _args_export(p):
    p.add_argument('fichier', nargs='?', default=None,
                               help="Fichier à écrire ; sans argument ou `-` : sortie standard (pour jq ou une redirection)")
    p.add_argument('--no-archive', action='store_true', help="Ne pas exporter l'archive")
    p.add_argument('--force', action='store_true', help="Remplacer le fichier s'il existe déjà")


def _args_import(p):
    p.add_argument('fichier', help="Fichier JSON à lire ; `-` : entrée standard")
    mode_import = p.add_mutually_exclusive_group()
    mode_import.add_argument('--update', action='store_true',
                             help="Si l'identifiant existe déjà, le contenu du fichier remplace la tâche (défaut : elle est ignorée)")
    mode_import.add_argument('--replace', action='store_true', help="Vide la liste et l'archive avant d'importer (confirmation demandée)")
    p.add_argument('--dry-run', action='store_true', help="Indique ce qui serait importé, sans rien modifier")
    p.add_argument('-y', '--yes', action='store_true', help="Ne pas demander de confirmation (avec --replace)")
    p.add_argument('--propagate', action='store_true',
                   help="Avec --replace sur un projet synchronisé : confirme que les suppressions se propageront à la référence "
                        "(sans cela, -y est refusé et la confirmation demande le nom du projet)")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format du bilan (json : compatible jq)")



def _args_restore(p):
    p.add_argument('backup', type=str, nargs='?', default=None,
                                help="Numéro (1 = la plus récente) ou préfixe d'horodatage ; sans argument : liste les sauvegardes")
    p.add_argument('-y', '--yes', action='store_true', help='Ne pas demander de confirmation')



def _args_done(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('-m', '--note', type=str, default=None, help="Ajoute une note à chaque tâche clôturée")
    p.add_argument('--force', action='store_true',
                   help="Termine même si des étapes restent à cocher, sans rien demander (voir [steps] on_done)")
    _args_lot(p)


def _args_move(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('--to', dest='vers', required=True, metavar='PROJET', type=str,
                   help="Projet de destination (il doit exister : `todo project create`)").completer = _completer_projets
    _args_lot(p, statut=True)


def _args_remove(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('-m', '--note', type=str, default=None,
                               help="Motif de la suppression : la tâche disparaît, il est écrit au journal (avec le titre)")
    _args_lot(p, statut=True)


def _args_postpone(p):
    p.add_argument('ids', nargs='*', metavar='id', type=str, help="UUID cible, un ou plusieurs (préfixe unique accepté) ; ou un filtre (voir plus bas)")
    p.add_argument('-m', '--note', type=str, default=None, help="Ajoute une note à chaque tâche reportée")
    p.add_argument('--to', type=str, default='+1d', metavar='DATE',
                                 help="Nouvelle échéance (défaut : +1d). +2d / +1w / +1m / +1y : décalage depuis l'échéance actuelle, "
                                      "ou depuis aujourd'hui si elle est dépassée ou absente ; ou date fixe : AAAA-MM-JJ, demain, lundi...")
    _args_lot(p)


def _args_seed(p):
    p.add_argument('count', type=_entier_positif, nargs='?', default=5, help='Nombre de tâches à créer (défaut : 5)')
    p.add_argument('--profile', choices=('realistic', 'minimal'), default='realistic',
                   help="realistic (défaut) : historique simulé et toutes les fonctions (notes, étapes, dépendances, récurrence, "
                        "boîte, archive…) ; minimal : titre, description, priorité, échéance et tags seulement (tests de charge)")
    p.add_argument('--seed', dest='graine', type=int, default=None, metavar='N',
                   help='Graine du hasard : la même graine redonne les mêmes tâches (titres, identifiants, dates relatives)')
    p.add_argument('--days', dest='jours', type=_entier_positif, default=90, metavar='N',
                   help='Profil realistic : période simulée, en jours avant aujourd\'hui (défaut : 90)')
    p.add_argument('--attachments', action='store_true',
                   help='Profil realistic : joint aussi de petits fichiers texte à environ 5 %% des tâches (écrits sur le disque)')
    p.add_argument('--locale', default='fr_FR', help='Langue des textes Faker (défaut : fr_FR)')
    p.add_argument('--dry-run', action='store_true', help="Affiche le bilan de ce qui serait créé, sans rien écrire")
    p.add_argument('--format', choices=('text', 'json'), default='text', help='Format du bilan (json : sur la sortie standard)')


def _args_agenda(p):
    _ajouter_tous_projets(p)
    p.add_argument('--days', type=_entier_positif, default=None, metavar='N',
                               help='Nombre de jours affichés (défaut : 7, ou [agenda] days)')
    p.add_argument('--from', dest='depuis', type=str, default=None, metavar='DATE',
                               help="Premier jour affiché (défaut : aujourd'hui ; mêmes formats que --due)")
    p.add_argument('--pager', action=argparse.BooleanOptionalAction, default=None,
                               help="Utilise (--pager) ou non (--no-pager) un pager (less) quand l'affichage dépasse l'écran. Réglage : [general] pager")
    p.add_argument('--format', choices=FORMATS, default=None, help='Format de sortie')


def _sequence(valeur):
    """Type argparse de --since : un entier >= 0, ou `now` (la dernière séquence du journal)."""
    if valeur == 'now':
        return 'now'
    try:
        n = int(valeur)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{valeur}' n'est ni un entier ni 'now'") from None
    if n < 0:
        raise argparse.ArgumentTypeError("doit être supérieur ou égal à 0")
    return n


def _args_sync(p):
    p.add_argument('--pull', nargs='?', const='', default=None, metavar='URL',
                   help="Lire la machine de référence et appliquer ici ce qui est plus récent ; "
                        "sans URL : [client] url. Le jeton est celui du client : TODO_CLIENT_TOKEN")
    p.add_argument('--push', nargs='?', const='', default=None, metavar='URL',
                   help="Envoyer à la machine de référence ce qu'elle n'a pas encore vu ; elle arbitre (la version la plus récente gagne, "
                        "les notes sont fusionnées). Avec --pull : on tire d'abord, puis on envoie")
    p.add_argument('--create-project', action='store_true', dest='create_project',
                   help="Avec --push : crée le projet sur la référence s'il n'y existe pas (jamais fait sans cette option)")
    p.add_argument('--receive', action='store_true', help=argparse.SUPPRESS)
    p.add_argument('--remote-project', dest='remote_project', default=None, metavar='NOM',
                   help="Projet de la référence à lire (défaut : le projet courant, de même nom)")
    p.add_argument('--full', action='store_true', help="Relire toutes les tâches au lieu de reprendre au point de reprise")
    p.add_argument('--dry-run', action='store_true', help="Indique ce qui changerait, sans rien modifier ni garder de point de reprise")
    p.add_argument('--follow', '-f', nargs='?', const='', default=None, metavar='URL',
                   help="Reste actif et synchronise dès que quelque chose change (flux de la référence, journal local), jusqu'à Ctrl-C ou SIGTERM. "
                        "Sans --pull ni --push : les deux sens ; sans URL : [client] url. Ne se combine pas avec --dry-run ni --full")
    p.add_argument('--interval', type=_entier_ou_zero, default=None, metavar='SECONDES',
                   help="Avec --follow : secondes entre deux synchronisations de contrôle, même sans événement (0 : aucune). Réglage : [sync] interval")
    p.add_argument('--duration', type=_entier_positif, default=None, metavar='SECONDES', help="Avec --follow : s'arrête après cette durée")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format du bilan (json : compatible jq ; avec --follow : un objet par synchronisation qui a changé quelque chose)")


def _args_changes(p):
    p.add_argument('--since', type=_sequence, default=None, metavar='SEQ',
                   help="Changements après cette séquence (défaut 0 : depuis le début du journal, ou now avec --follow ; now : la dernière, donc aucun)")
    p.add_argument('--follow', '-f', action='store_true',
                   help="Comme tail -f : attend et affiche les nouveaux changements au fil de l'eau (Ctrl-C pour arrêter). "
                        "Avec --format json : un objet JSON par ligne (une entrée)")
    p.add_argument('--duration', type=_entier_positif, default=None, metavar='SECONDES', help="Avec --follow : s'arrête après cette durée")
    p.add_argument('--limit', type=_entier_positif, default=None, metavar='N',
                   help=f"Au plus N entrées (défaut {changements.LIMITE_DEFAUT}, maximum {changements.LIMITE_MAX}) ; reprendre à `last_seq`")
    p.add_argument('--include-docs', action='store_true', dest='include_docs', help="Ajoute `task` : la tâche telle qu'elle est maintenant")
    p.add_argument('--tag', default=None, help="Seulement les tâches portant ce tag (les suppressions passent toujours)")
    p.add_argument('--status', choices=['todo', 'done'], default=None, help="Seulement les tâches à faire / terminées")
    p.add_argument('--prio', choices=['high', 'medium', 'low'], default=None, help="Seulement cette priorité")
    p.add_argument('--format', choices=FORMATS, default=None, help="json : {\"results\": […], \"last_seq\": N}, compatible jq")


def _args_next(p):
    _ajouter_tous_projets(p)
    p.add_argument('-n', '--count', type=_entier_positif, default=None, metavar='N',
                             help='Nombre de tâches affichées (défaut : 1, ou [next] count)')
    p.add_argument('--tag', type=str, default=None, help='Ne considérer que les tâches portant ce tag')
    p.add_argument('--prio', choices=list(PRIORITES), default=None, help='Ne considérer que cette priorité')
    _args_colonnes(p)
    p.add_argument('--format', choices=FORMATS, default=None, help='Format de sortie')


def _args_remind(p):
    p.add_argument('--limit', type=_entier_positif, default=None, metavar='N',
                               help='Nombre maximal de tâches listées (défaut : 5, ou [remind] limit)')
    p.add_argument('--soon', type=_entier_positif, default=None, metavar='N',
                               help="Signale aussi les échéances des N prochains jours (défaut : retards et aujourd'hui seulement, ou [remind] soon)")
    p.add_argument('--once-a-day', action='store_true',
                               help="N'affiche le rappel qu'une fois par jour (le premier terminal de la journée)")
    action = p.add_mutually_exclusive_group()
    action.add_argument('--write-status', action='store_true',
                        help="N'affiche rien : met à jour le résumé d'une ligne lu par l'invite du shell (pour cron)")
    action.add_argument('--summary', action='store_true',
                        help="Affiche seulement le résumé d'une ligne (« ⚠ 2 en retard · 1 aujourd'hui »), rien s'il n'y a rien : "
                             "objet d'un courriel (examples/cron/rappel-courriel.sh)")
    action.add_argument('--disable', action='store_true', help='Désactive les rappels (remind et --write-status deviennent muets)')
    action.add_argument('--enable', action='store_true', help='Réactive les rappels')
    action.add_argument('--status', action='store_true', help='Indique si les rappels sont activés')
    p.add_argument('--format', choices=FORMATS, default=None,
                               help="Format de sortie : json émet toujours un document (même sans rien à signaler), "
                                    "sans limite de tâches ; avec --enable, --disable ou --status, il décrit l'état des rappels")


def _args_unarchive(p):
    p.add_argument('ids', nargs='+', help="Identifiants (ou préfixes) des tâches archivées à récupérer")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : l'objet d'écriture habituel, sur stdout seul)")


def _args_sortie_rapport(p):
    _ajouter_tous_projets(p)
    p.add_argument('--pager', action=argparse.BooleanOptionalAction, default=None,
                   help="Utilise (--pager) ou non (--no-pager) un pager (less) quand l'affichage dépasse l'écran. Réglage : [general] pager")
    p.add_argument('--format', choices=FORMATS, default=None, help='Format de sortie (voir `todo --help`)')


def _args_rapport_tags(p):
    p.add_argument('--with-archive', action='store_true', help='Compter aussi les tâches archivées')
    p.add_argument('--sort', choices=['count', 'alpha'], default='count',
                   help="Ordre : nombre de tâches décroissant (count, défaut) ou alphabétique (alpha)")
    _args_sortie_rapport(p)


def _args_rapport_review(p):
    p.add_argument('--days', type=_entier_positif, default=None, metavar='N',
                   help="Durée de la revue en jours : semaine écoulée et semaine à venir (défaut : 7, ou [review] days)")
    p.add_argument('--older-than', type=str, default=None, metavar='DURÉE',
                   help="« Qui traînent » : tâches sans échéance créées il y a au moins cette durée (défaut : 30d, ou [review] stale)")
    p.add_argument('--limit', type=int, default=None, metavar='N',
                   help="Nombre maximal de tâches listées par section en format text (défaut : 10, ou [review] limit)")
    _args_sortie_rapport(p)


def _args_rapport_stale(p):
    p.add_argument('--older-than', type=str, default='30d', metavar='DURÉE',
                   help="Créées il y a au moins cette durée : 30d (défaut), 2w, 6m, 1y, hier ou AAAA-MM-JJ")
    _args_sortie_rapport(p)


def _args_rapport_done(p):
    p.add_argument('--since', type=str, default='7d', metavar='DATE',
                   help="Terminées à partir de cette date, incluse (défaut : 7d) : 7d, 2w, 1m, 1y, hier, aujourd'hui ou AAAA-MM-JJ")
    p.add_argument('--until', type=str, default=None, metavar='DATE',
                   help="Terminées au plus tard à cette date, incluse (défaut : aujourd'hui ; mêmes formats que --since)")
    p.add_argument('--with-archive', action='store_true', help='Inclure les tâches archivées')
    p.add_argument('--cancelled', action='store_true', help="Les tâches annulées sur la période, à la place des terminées")
    _args_sortie_rapport(p)


def _args_rapport_active(p):
    _args_sortie_rapport(p)


def _args_rapport_cycle(p):
    p.add_argument('--since', type=str, default='30d', metavar='DATE',
                   help="Terminées à partir de cette date, incluse (défaut : 30d) : 7d, 2w, 1m, 1y, hier, aujourd'hui ou AAAA-MM-JJ")
    p.add_argument('--until', type=str, default=None, metavar='DATE',
                   help="Terminées au plus tard à cette date, incluse (défaut : aujourd'hui ; mêmes formats que --since)")
    p.add_argument('--by', choices=['tag', 'prio'], default=None, help="Regroupe par tag (une tâche compte pour chacun de ses tags) ou par priorité")
    p.add_argument('--with-archive', action='store_true', help='Inclure les tâches archivées')
    _args_sortie_rapport(p)


def _args_rapport_periode(p, defaut, quoi):
    p.add_argument('--since', type=str, default=defaut, metavar='DATE',
                   help=f"{quoi} à partir de cette date, incluse (défaut : {defaut}) : 7d, 2w, 1m, 1y, hier, aujourd'hui ou AAAA-MM-JJ")
    p.add_argument('--until', type=str, default=None, metavar='DATE',
                   help=f"{quoi} au plus tard à cette date, incluse (défaut : aujourd'hui ; mêmes formats que --since)")


def _args_rapport_time(p):
    _args_rapport_periode(p, '7d', "Temps noté")
    p.add_argument('--by', choices=['day', 'week', 'tag', 'task'], default='day', help="Regroupe par jour (défaut), semaine, tag ou tâche")
    p.add_argument('--with-archive', action='store_true', help='Inclure les tâches archivées')
    _args_sortie_rapport(p)


def _args_rapport_estimates(p):
    _args_rapport_periode(p, '30d', "Terminées")
    p.add_argument('--by', choices=['tag', 'prio'], default=None, help="Regroupe par tag (une tâche compte pour chacun de ses tags) ou par priorité")
    p.add_argument('--with-archive', action='store_true', help='Inclure les tâches archivées')
    _args_sortie_rapport(p)


def _args_rapport_burndown(p):
    _args_rapport_periode(p, '4w', "Courbe")
    p.add_argument('--tag', action='append', default=None, metavar='TAGS', help="Seulement les tâches portant TOUS ces tags (répétable ou séparés par des virgules)")
    p.add_argument('--by', choices=['day', 'week'], default='day', help="Un point par jour (défaut) ou par semaine (le dimanche)")
    _args_sortie_rapport(p)


def _args_rapport_ai(p):
    p.add_argument('--days', type=int, default=30, metavar='N', help="Nombre de jours affichés, aujourd'hui compris (30 ; 90 au plus)")
    p.add_argument('--pager', action=argparse.BooleanOptionalAction, default=None,
                   help="Utilise (--pager) ou non (--no-pager) un pager (less) quand l'affichage dépasse l'écran. Réglage : [general] pager")
    p.add_argument('--format', choices=FORMATS, default=None, help='Format de sortie (voir `todo --help`)')


def _args_rapport_metrics(p):
    p.add_argument('--pager', action=argparse.BooleanOptionalAction, default=None,
                   help="Utilise (--pager) ou non (--no-pager) un pager (less) quand l'affichage dépasse l'écran. Réglage : [general] pager")
    p.add_argument('--format', choices=(*FORMATS, 'prometheus'), default=None,
                   help="Format de sortie (voir `todo --help`) ; `prometheus` : format texte de Prometheus (textfile collector)")


def _args_stats(p):
    _ajouter_tous_projets(p)
    p.add_argument('--with-archive', action='store_true', help='Compter aussi les tâches archivées')
    p.add_argument('--format', choices=FORMATS, default=None, help='Format de sortie (voir `todo --help`)')


def _args_reset(p):
    p.add_argument('--include-archive', action='store_true',
                              help="Vide aussi l'archive (par défaut, reset ne touche qu'à la liste)")
    p.add_argument('--full', action='store_true',
                   help="Remise à zéro COMPLÈTE : tous les projets, archives, historique, journal, sauvegardes et pièces jointes, "
                        "déplacés dans <stockage>/.reset/<date>/ (confirmation : taper RESET)")
    p.add_argument('--keep-projects', action='store_true', help="Avec --full : garde les projets (noms et descriptions), vidés")
    p.add_argument('-y', '--yes', action='store_true', help="Avec --full : ne pas demander la confirmation")


def _args_parse(p):
    p.add_argument('texte', nargs='+', help="Titre en saisie rapide, entre guillemets : 'Appeler Paul demain !high #pro' ; "
                                         "plusieurs titres : un aperçu chacun (en JSON : une liste)")
    p.add_argument('--literal', action='store_true', help="Comme `add --literal` : rien n'est extrait")
    p.add_argument('--inbox', action='store_true', help="Comme `inbox add` : ajoute le tag de la boîte")
    p.add_argument('--keep', metavar='CHAMPS', default='',
                   help="Champs donnés à part (due,prio,tags,repeat) : leurs marqueurs restent dans le titre, comme avec `add --due` etc.")
    p.add_argument('--format', choices=FORMATS, default=None, help='Format de sortie (voir `todo --help`)')


def _args_status(p):
    p.add_argument('--format', choices=FORMATS, default=None, help='Format de sortie (voir `todo --help`)')


def _args_doctor(p):
    p.add_argument('--fix', action='store_true',
                   help="Répare ce qui peut l'être sans perte (valeurs invalides déjà ignorées, dépendances vers des tâches disparues…) : "
                        "sauvegarde avant et après, `todo undo` annule ; un seul projet à la fois")
    p.add_argument('--dry-run', action='store_true', help="Avec --fix : montre les réparations sans rien modifier")
    p.add_argument('-y', '--yes', action='store_true', help="Avec --fix : ne pas demander de confirmation")
    p.add_argument('--strict', action='store_true', help="Code de sortie 1 aussi en cas d'avertissement (par défaut : seulement pour une erreur)")
    p.add_argument('--no-attachments', dest='sans_pieces', action='store_true',
                   help="Ne pas vérifier les pièces jointes (le calcul des empreintes peut être long avec de gros fichiers)")
    _ajouter_tous_projets(p)
    p.add_argument('--format', choices=FORMATS, default=None, help='Format de sortie (voir `todo --help`)')


def _args_undo(p):
    pass


def _completer_cles(prefix, parsed_args, **kwargs):
    """Complétion de `config get|set|unset CLE` : toutes les clés ; pour unset, celles écrites dans le fichier."""
    action = getattr(parsed_args, 'action', None)
    if action in ('get', 'set'):
        return reglages.cles()
    if action == 'unset':
        ecrits = reglages._charger_fichier()
        return [f"{s}.{c}" for (s, c) in ecrits]
    return []


def _completer_valeurs(prefix, parsed_args, **kwargs):
    """Complétion de `config set CLE VALEUR` : les choix du réglage, true/false, ou des fichiers pour un chemin."""
    if getattr(parsed_args, 'action', None) != 'set' or not getattr(parsed_args, 'cle', None):
        return []
    try:
        r = reglages.trouver(parsed_args.cle)
    except ValueError:
        return []
    if r.type == 'choix':
        return list(r.choix)
    if r.type == 'bool':
        return ['true', 'false']
    if r.type == 'chemin':
        from argcomplete.completers import FilesCompleter
        return FilesCompleter()(prefix=prefix, **kwargs)
    return []


def _args_config(p):
    p.add_argument('action', nargs='?', choices=['show', 'list', 'path', 'init', 'get', 'set', 'unset'], default='show',
                   help="show (ou list) : valeurs effectives et leur origine (défaut) ; path : chemin du fichier ; "
                        "init : crée un fichier modèle commenté ; get CLE : valeur effective d'un réglage ; "
                        "set CLE VALEUR : l'écrit dans le fichier ; unset CLE : le retire du fichier")
    p.add_argument('cle', nargs='?', default=None, metavar='CLE',
                   help="get, set, unset : réglage, sous la forme section.clé (list.limit)").completer = _completer_cles
    p.add_argument('valeur', nargs='?', default=None, metavar='VALEUR', help="set : nouvelle valeur").completer = _completer_valeurs
    p.add_argument('--file', action='store_true', help="get : valeur écrite dans le fichier de configuration, sans tenir compte de l'environnement ni des défauts")
    p.add_argument('--force', action='store_true', help="init : remplace un fichier existant")
    p.add_argument('--format', choices=FORMATS, default=None, help='Format de sortie (json : compatible jq, pour show, path et init)')


# --- Groupe ``project`` -------------------------------------------------------------------------------------------
def _args_projet_nom(p):
    p.add_argument('nom', type=str, metavar='NOM', help="Nom du projet (minuscules, chiffres, - et _)").completer = _completer_projets
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")

def _args_projet_creer(p):
    _args_projet_nom(p)
    p.add_argument('-d', '--description', type=str, default='', help="Description du projet (une ligne, 200 caractères au plus)")

def _args_projet_decrire(p):
    _args_projet_nom(p)
    p.add_argument('texte', type=str, nargs='?', default=None, metavar='TEXTE', help="Nouvelle description (sans texte : affiche l'actuelle)")
    p.add_argument('--clear', action='store_true', help="Supprime la description")

def _args_projet_renommer(p):
    p.add_argument('ancien', type=str, metavar='ANCIEN', help="Projet à renommer").completer = _completer_projets
    p.add_argument('nouveau', type=str, metavar='NOUVEAU', help="Nouveau nom")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")

def _args_projet_supprimer(p):
    _args_projet_nom(p)
    p.add_argument('--force', action='store_true', help="Supprime aussi un projet qui contient des tâches (déplacé dans la corbeille)")
    p.add_argument('-y', '--yes', action='store_true', help="Ne pas demander de confirmation")


# --- Groupe ``step`` : checklist d'une tâche ----------------------------------------------------------------------
def _args_step_id(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")


def _args_step_format(p):
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")


def _args_step_ajouter(p):
    _args_step_id(p)
    p.add_argument('texte', nargs='*', help=f"Texte de l'étape ({etapes.LONGUEUR_MAX} caractères au plus)")
    p.add_argument('--from-file', dest='fichier', type=str, default=None, metavar='FICHIER',
                   help="Une étape par ligne (- : entrée standard) ; `- ` retire la puce, `- [x] ` coche l'étape")
    _args_step_format(p)


def _args_step_lister(p):
    _args_step_id(p)
    _args_step_format(p)


def _args_step_numeros(p):
    _args_step_id(p)
    p.add_argument('numeros', type=int, nargs='+', metavar='N', help="Numéro(s) des étapes (voir `todo step list ID`)")
    _args_step_format(p)


def _args_step_modifier(p):
    _args_step_id(p)
    p.add_argument('numero', type=int, metavar='N', help="Numéro de l'étape (voir `todo step list ID`)")
    p.add_argument('texte', nargs='+', help="Nouveau texte (l'état fait / pas fait est conservé)")
    _args_step_format(p)


def _args_step_deplacer(p):
    _args_step_id(p)
    p.add_argument('numero', type=int, metavar='N', help="Numéro de l'étape à déplacer")
    p.add_argument('--to', dest='vers', type=int, required=True, metavar='M', help="Nouvelle position (1 = en tête)")
    _args_step_format(p)


# --- Groupes ``note``, ``archive`` et ``reminder`` : une feuille par action -------------------------------------
def _args_note_ajouter(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")
    p.add_argument('texte', nargs='+', help="Texte de la note (2000 caractères au plus ; les retours à la ligne sont gardés)")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")

def _args_note_lister(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")

def _args_note_modifier(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")
    p.add_argument('edit', type=int, metavar='N', help="Numéro de la note (voir `todo note list ID`)")
    p.add_argument('texte', nargs='+', help="Nouveau texte (la date de la note est conservée)")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")

def _args_note_supprimer(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")
    p.add_argument('delete', type=int, metavar='N', help="Numéro de la note à supprimer (numérotées de 1, la plus ancienne)")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")

# --- Groupe ``inbox`` : capture rapide (tâches à trier) -------------------------------------------------------------
def _options_capture(p):
    p.add_argument('--literal', action='store_true', help="Garde les lignes telles quelles : désactive la saisie rapide (dates, !priorité, #tags, ~récurrence)")
    p.add_argument('--keep-duplicates', dest='doublons', action='store_true',
                   help="Crée aussi les lignes identiques à une tâche encore dans la boîte (par défaut elles sont ignorées)")
    p.add_argument('--max', dest='maximum', type=int, default=None, metavar='N',
                   help="Nombre maximal de tâches créées (défaut : [inbox] max_per_run) ; au-delà, rien n'est créé")
    p.add_argument('--dry-run', action='store_true', help="Montre les tâches qui seraient créées sans rien modifier")
    p.add_argument('--format', choices=FORMATS, default=None,
                   help="json : un objet JSON (tâches créées) sur stdout à la place des messages ; avec --dry-run, l'aperçu en JSON")

def _args_inbox_ajouter(p):
    p.add_argument('texte', nargs='*', help="Texte de la tâche (saisie rapide comme `add`) ; sans texte ou avec '-' : une tâche par ligne de l'entrée standard")
    p.add_argument('--desc', type=str, default="", help="Description (avec un texte en argument)")
    _options_capture(p)

def _args_inbox_fichier(p):
    p.add_argument('fichier', type=str, metavar='FICHIER', help="Fichier texte : une ligne = une tâche, une ligne indentée complète la précédente")
    p.add_argument('--keep', action='store_true', help="Garde le fichier tel quel (par défaut il est vidé après l'import)")
    _options_capture(p)

def _args_inbox_courriel(p):
    p.add_argument('--literal', action='store_true', help="Garde l'objet tel quel : désactive la saisie rapide (dates, !priorité, #tags, ~récurrence)")
    p.add_argument('--dry-run', action='store_true', help="Montre la tâche qui serait créée sans rien modifier")
    p.add_argument('--format', choices=FORMATS, default=None,
                   help="json : un objet JSON (tâche créée) sur stdout à la place des messages ; avec --dry-run, l'aperçu en JSON")

def _args_inbox_relever(p):
    p.add_argument('--literal', action='store_true', help="Garde les objets tels quels : désactive la saisie rapide (dates, !priorité, #tags, ~récurrence)")
    p.add_argument('--max', dest='maximum', type=int, default=None, metavar='N',
                   help="Nombre maximal de messages relevés (défaut : [inbox] max_per_run) ; les autres restent non lus pour le prochain passage")
    p.add_argument('--dry-run', action='store_true', help="Montre les tâches qui seraient créées, sans rien modifier (ni la base, ni le serveur)")
    p.add_argument('--format', choices=FORMATS, default=None, help="json : un objet JSON (bilan de la relève) sur stdout à la place des messages")
    p.add_argument('--enrich', dest='enrichir', action='store_true', default=None,
                   help="Fait compléter les tâches créées par l'IA, comme `inbox enrich` (il faut [ai] enabled = true ; défaut : [ai] enrich_on_fetch)")
    p.add_argument('--no-enrich', dest='enrichir', action='store_false', help="N'enrichit pas, même avec [ai] enrich_on_fetch")

def _args_inbox_enrichir(p):
    p.add_argument('ids', nargs='*', metavar='ID',
                   help="Tâche(s) à enrichir (préfixes uniques acceptés, y compris après un échec #ia-echec) ; sans identifiant : "
                        "les courriels de la boîte jamais enrichis, les plus anciens d'abord")
    p.add_argument('--max', dest='maximum', type=int, default=None, metavar='N', help="Nombre maximal de tâches (défaut : [ai] max_per_run)")
    p.add_argument('--force', action='store_true', help="Enrichit aussi une tâche déjà enrichie (tag ia)")
    p.add_argument('--dry-run', action='store_true', help="Appelle l'IA et montre ses propositions, sans rien modifier")
    p.add_argument('--format', choices=FORMATS, default=None, help="json : le bilan (ou les propositions) en JSON sur stdout")
    p.add_argument('--via', choices=('direct', 'amqp'), default=None,
                   help="direct : appeler l'IA d'ici ; amqp : confier les demandes à des workers RabbitMQ (défaut : [ai] via)")
    p.add_argument('--apply', dest='appliquer', metavar='FICHIER', default=None,
                   help="Appliquer des résultats de workers IA reçus en JSON (- : entrée standard) ; lancé par `todo amqp consume`")

def _args_inbox_trier(p):
    p.add_argument('--max', dest='maximum', type=int, default=None, metavar='N', help="Nombre maximal de tâches à examiner (défaut : toutes)")

def _args_inbox_lister(p):
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")

def _args_inbox_vider(p):
    p.add_argument('ids', nargs='+', metavar='ID', help="Tâche(s) triée(s) : identifiants ou préfixes uniques")
    p.add_argument('--format', choices=FORMATS, default=None, help="json : un objet JSON (tâches touchées) sur stdout à la place des messages")

# --- Groupe ``attachment`` : fichiers joints aux tâches ------------------------------------------------------------
def _args_pj_ajouter(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")
    p.add_argument('fichiers', nargs='+', metavar='FICHIER', help="Fichier(s) à copier dans le stockage de la tâche")
    p.add_argument('--comment', type=str, default=None, help="Commentaire de la pièce (200 caractères au plus)")
    p.add_argument('--link', action='store_true', help="Ne pas copier : garder un lien vers le fichier, là où il est (pas de limite de taille ; `attachment check` le surveille)")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")

def _args_pj_lister(p):
    p.add_argument('id', type=str, nargs='?', default=None, help="UUID de la tâche (préfixe unique accepté) ; sans identifiant : toutes les tâches qui ont des pièces")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")

def _args_pj_numero(p):
    p.add_argument('id', type=str, help="UUID cible (préfixe unique accepté)")
    p.add_argument('numero', type=int, metavar='N', help="Numéro de la pièce (voir `todo attachment list ID`)")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")

def _args_pj_extraire(p):
    _args_pj_numero(p)
    p.add_argument('--to', dest='vers', type=str, default=None, metavar='DOSSIER', help="Dossier de destination (défaut : le dossier courant)")
    p.add_argument('--force', action='store_true', help="Écrase un fichier existant")

def _args_pj_gc(p):
    p.add_argument('--older-than', dest='anciennete', type=str, default=None, metavar='DUREE',
                   help="Ne supprime que ce qui est en corbeille depuis au moins cette durée (30d, 2w, 6m, 1y)")
    p.add_argument('-y', '--yes', action='store_true', help="Ne pas demander de confirmation")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")


def _args_archive_ajouter(p):
    p.add_argument('ids', nargs='*', help='Identifiants (ou préfixes) de tâches terminées à archiver ; sans identifiant : toutes les tâches terminées')
    p.add_argument('--older-than', dest='anciennete', type=str, default=None, metavar='DUREE',
                   help='Ne retient que les tâches terminées depuis au moins cette durée (30d, 2w, 6m, 1y)')
    p.add_argument('--tag', dest='tags_archive', action='append', default=None, metavar='TAGS',
                   help="Archive les tâches terminées portant ce tag (répétable ou séparé par des virgules : tous les tags) ; "
                        "les tâches à faire portant ce tag restent en place")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : l'objet d'écriture habituel, sur stdout seul)")

def _args_archive_lister(p):
    p.add_argument('--search', type=str, default=None, help="Recherche dans l'archive (titre, description, tags, notes), sans accents ni casse")
    p.add_argument('--search-in', type=_champs_recherche, default=None, metavar='CHAMPS', help=_AIDE_SEARCH_IN)
    _args_archive_filtres(p)
    p.add_argument('--with-total', action='store_true', dest='with_total',
                   help="Avec --format json : émet {\"total\", \"start\", \"tasks\"} ; total = nombre de tâches après filtres, avant --start/--limit")
    p.add_argument('--pager', action=argparse.BooleanOptionalAction, default=None,
                   help="Utilise (--pager) ou non (--no-pager) un pager (less) quand l'affichage dépasse l'écran. Réglage : [general] pager")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie")

def _args_archive_purger(p):
    p.add_argument('ids', nargs='*', help="Identifiants (ou préfixes) à supprimer de l'archive ; sans identifiant : toute l'archive (ou --older-than)")
    p.add_argument('--older-than', dest='anciennete', type=str, default=None, metavar='DUREE',
                   help='Ne retient que les tâches terminées depuis au moins cette durée (30d, 2w, 6m, 1y)')
    p.add_argument('-y', '--yes', action='store_true', help="Ne pas demander de confirmation")
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : l'objet d'écriture habituel, sur stdout seul)")

def _args_serve(p):
    p.add_argument('--host', default=None, help="Adresse d'écoute (défaut : [server] host, 127.0.0.1)")
    p.add_argument('--port', type=int, default=None, help="Port d'écoute (défaut : [server] port, 8765)")


def _args_tui(p):
    p.add_argument('--url', default=None, help="Adresse du serveur (défaut : [client] url, http://127.0.0.1:8765)")


def _args_format(p):
    p.add_argument('--format', choices=FORMATS, default=None, help="Format de sortie (json : compatible jq)")


def _args_mqtt_publier(p):
    _args_format(p)
    _ajouter_tous_projets(p)
    p.add_argument('--dry-run', action='store_true', help="Afficher les topics et les valeurs sans rien envoyer (broker inutile)")


def _args_mqtt_effacer(p):
    _args_format(p)
    p.add_argument('--name', dest='nom', metavar='PROJET', default=None,
                   help="Projet dont effacer les topics, même s'il n'existe plus (défaut : le projet courant)")
    p.add_argument('--dry-run', action='store_true', help="Afficher les topics qui seraient effacés sans rien envoyer")


def _args_mqtt_observer(p):
    _args_format(p)
    p.add_argument('-t', '--topic', dest='filtres', action='append', metavar='FILTRE',
                   help="Filtre d'abonnement, avec les jokers + (un niveau) et # (la suite) ; répétable "
                        "(défaut : <topic_prefix>/#, tout ce que publie todo)")
    p.add_argument('--count', dest='nombre', type=int, metavar='N', help="S'arrêter après N messages")
    p.add_argument('--seconds', dest='secondes', type=float, metavar='S', help="S'arrêter après S secondes")
    p.add_argument('--hex', dest='hexa', action='store_true',
                   help="Montrer aussi chaque paquet MQTT envoyé (→) et reçu (←), en hexadécimal, sur stderr")
    p.add_argument('--new-only', dest='nouveaux', action='store_true',
                   help="Sans les messages retenus : seulement ce qui est publié à partir de maintenant")


def _args_mqtt_rappeler(p):
    _args_format(p)
    _ajouter_tous_projets(p)
    p.add_argument('--dry-run', action='store_true', help="Afficher les alertes sans rien envoyer (broker inutile)")


def _args_mqtt_ecouter(p):
    _args_format(p)
    p.add_argument('--count', dest='nombre', type=int, metavar='N', help="S'arrêter après N tâches capturées (essai)")
    p.add_argument('--seconds', dest='secondes', type=float, metavar='S', help="S'arrêter après S secondes (essai)")


def _args_amqp_installer(p):
    _args_format(p)
    p.add_argument('--dry-run', action='store_true',
                   help="Afficher les exchanges, files et liaisons qui seraient déclarés, sans rien envoyer (ni pika ni broker)")


def _args_redis_installer(p):
    _args_format(p)
    p.add_argument('--dry-run', action='store_true',
                   help="Afficher les groupes qui seraient créés et les règles ACL, sans rien envoyer (ni redis-py ni serveur)")


def _args_redis_ecouter(p):
    _args_format(p)
    p.add_argument('--count', dest='nombre', type=int, metavar='N', help="S'arrêter après N messages traités (essai)")
    p.add_argument('--seconds', dest='secondes', type=float, metavar='S', help="S'arrêter après S secondes (essai)")


def _args_redis_envoyer(p):
    _args_format(p)
    p.add_argument('textes', nargs='*', metavar='TEXTE',
                   help="Texte du message (saisie rapide, une ligne = une tâche) ; sans texte ou avec - : l'entrée standard")
    p.add_argument('--json', dest='json_', action='store_true',
                   help="Le texte est un objet JSON (mêmes champs que POST /api/v1/tasks : titre, description, priorite, "
                        "date_echeance, tags, etapes…)")


def _args_redis_rejets(p):
    _args_format(p)
    g = p.add_mutually_exclusive_group()
    g.add_argument('--retry', dest='reessayer', action='store_true',
                   help="Remettre les messages dans leur stream d'origine (après correction du problème)")
    g.add_argument('--purge', dest='supprimer', action='store_true', help="Supprimer les rejets")
    p.add_argument('--id', dest='ident', metavar='ID',
                   help="Ne viser que le(s) rejet(s) dont l'identifiant (du rejet, du message ou du producteur) commence ainsi")


def _args_redis_connexions(p):
    _args_format(p)
    g = p.add_mutually_exclusive_group()
    g.add_argument('--unblock', dest='debloquer', metavar='IP', help="Effacer le compteur de cette adresse (débloquer)")
    g.add_argument('--unblock-all', dest='tout', action='store_true', help="Effacer tous les compteurs")


def _args_couchdb_init(p):
    _args_format(p)
    p.add_argument('--dry-run', action='store_true',
                   help="Afficher les comptes, bases, sécurité et vues qui seraient créés, sans rien envoyer (ni requests ni serveur)")
    p.add_argument('--reader', dest='lecteur', metavar='NOM',
                   help="Nom du compte en lecture seule (défaut : [couchdb] reader_username, todo-lecteur)")


def _args_couchdb_push(p):
    _args_format(p)
    p.add_argument('projets_cibles', nargs='*', metavar='PROJET',
                   help="Projets à envoyer (défaut : tous ceux de [couchdb] include, moins exclude ; chacun doit être retenu)")
    p.add_argument('--full', action='store_true',
                   help="Comparer à ce que CouchDB contient vraiment, au lieu de suivre le journal des changements")
    p.add_argument('--dry-run', action='store_true', help="Montrer ce qui serait envoyé ou supprimé, sans rien écrire")


def _args_couchdb_drop(p):
    _args_format(p)
    p.add_argument('projet_cible', metavar='PROJET', help="Projet dont la base est supprimée (il ne doit plus être retenu)")
    p.add_argument('--yes', '-y', action='store_true', help="Ne pas demander de confirmation")


def _args_amqp_consommer(p):
    _args_format(p)
    p.add_argument('--count', dest='nombre', type=int, metavar='N', help="S'arrêter après N messages traités (essai)")
    p.add_argument('--seconds', dest='secondes', type=float, metavar='S', help="S'arrêter après S secondes (essai)")


def _args_amqp_envoyer(p):
    _args_format(p)
    p.add_argument('textes', nargs='*', metavar='TEXTE',
                   help="Texte du message (saisie rapide, une ligne = une tâche) ; sans texte ou avec - : l'entrée standard")
    p.add_argument('--json', dest='json_', action='store_true',
                   help="Le texte est un objet JSON (mêmes champs que POST /api/v1/tasks : titre, description, priorite, "
                        "date_echeance, tags, etapes…)")


def _args_amqp_rejets(p):
    _args_format(p)
    g = p.add_mutually_exclusive_group()
    g.add_argument('--requeue', dest='remettre', action='store_true',
                   help="Republier les messages sur l'exchange des tâches, avec leur clé d'origine (après correction)")
    g.add_argument('--drop', dest='supprimer', action='store_true', help="Supprimer les messages")
    g.add_argument('--edit', dest='editer', action='store_true',
                   help="Avec --id : ouvrir le message dans l'éditeur ($EDITOR), republier la version corrigée, retirer l'original")
    p.add_argument('--id', dest='ident', metavar='MESSAGE_ID',
                   help="Ne viser que le(s) message(s) dont le message_id commence ainsi (voir la liste)")


def _args_amqp_regarder(p):
    _args_format(p)
    p.add_argument('-e', '--exchange', default='taches', metavar='EXCHANGE',
                   help="Exchange à observer : taches (défaut), etapes, resultats, rejets, inconnu… (préfixe ajouté) ou nom complet")
    p.add_argument('-k', '--key', dest='motifs', action='append', metavar='MOTIF',
                   help="Motif de clé de routage (répétable) : * = un mot, # = zéro ou plusieurs ; défaut #")
    p.add_argument('--durable', metavar='NOM',
                   help="File durable <préfixe>.watch.NOM, gardée entre deux lancements (rattrape ce qui est passé entre-temps)")
    p.add_argument('--count', dest='nombre', type=int, metavar='N', help="S'arrêter après N messages")
    p.add_argument('--seconds', dest='secondes', type=float, metavar='S', help="S'arrêter après S secondes")
    p.add_argument('--full', dest='complet', action='store_true', help="Afficher le message entier (texte : première ligne sinon)")


def _args_amqp_publier(p):
    _args_format(p)
    p.add_argument('--all-projects', dest='tous', action='store_true', help="Un événement resync pour chaque projet")
    p.add_argument('--dry-run', action='store_true', help="Montrer l'événement sans rien envoyer (ni pika ni broker)")


def _args_amqp_worker_ia(p):
    _args_format(p)
    p.add_argument('--count', dest='nombre', type=int, metavar='N', help="S'arrêter après N demandes (essai)")
    p.add_argument('--name', dest='nom', metavar='NOM', help="Nom du worker, repris dans les notes (défaut : ia@<machine>)")


def _args_amqp_pousser(p):
    p.add_argument('id', type=str, help="UUID de la tâche (préfixe unique accepté), portant le tag des workers")
    _args_format(p)


def _args_mqtt_file(p):
    _args_format(p)
    p.add_argument('--drop', dest='abandonner', action='store_true', help="Abandonner les messages en attente (sans les envoyer)")


def _completer_vues(prefix, parsed_args, **kwargs):
    """Complétion d'un nom de vue : celles du projet visé (aucune écriture, aucune erreur)."""
    return vues.noms_pour_completion(getattr(parsed_args, 'projet', None))


def _args_vue_enregistrer(p):
    _args_format(p)
    p.add_argument('--replace', action='store_true', help="Remplacer la vue si elle existe déjà")
    p.add_argument('nom', type=str, help="Nom de la vue (lettres, chiffres, - et _)")
    p.add_argument('mots', nargs=argparse.REMAINDER, metavar='[COMMANDE] OPTIONS',
                   help="Commande de lecture et ses options, comme tapées ; `list` si seules des options sont données "
                        "(les options propres à `view save` se placent avant le nom)")


def _args_vue_executer(p):
    p.add_argument('nom', type=str, help="Nom de la vue").completer = _completer_vues
    p.add_argument('reste', nargs=argparse.REMAINDER, metavar='OPTIONS',
                   help="Options ajoutées à celles de la vue (elles l'emportent : --format json, --limit 5, -p PROJET…)")


def _args_vue_nom(p):
    _args_format(p)
    p.add_argument('nom', type=str, help="Nom de la vue").completer = _completer_vues


def _args_vue_renommer(p):
    _args_format(p)
    p.add_argument('ancien', type=str, help="Nom actuel").completer = _completer_vues
    p.add_argument('nouveau', type=str, help="Nouveau nom")


_RAPPEL_DEFAUTS = dict(limit=None, soon=None, once_a_day=False, write_status=False, disable=False, enable=False, status=False)
_ARCHIVE_DEFAUTS = dict(ids=[], anciennete=None, tags_archive=None, purge=False, lister=False, search=None, search_in=None, yes=False, pager=None, format=None,
                     tag=None, any_tag=None, no_tag=False, not_tag=None, prio=None, not_prio=None, recurring=False,
                     no_recurring=False, created_after=None, created_before=None, filtre_id=None, has_notes=False, no_notes=False, has_files=False, no_files=False, steps=None, started=False, was_started=False, not_started=False, done_after=None, done_before=None,
                     archived_after=None, archived_before=None, sort=None, limit=None, start=None, columns=None, with_total=False)

# (groupe, aide, [(verbe, canon, constructeur, aide, valeurs par défaut)])
_GROUPES = [
    ('task', "Créer, consulter et faire avancer les tâches", [
        ('add', 'add', _args_add, 'Créer une nouvelle tâche', {}),
        ('parse', 'task_parse', _args_parse, "Montrer ce que la saisie rapide comprend d'un titre, sans rien créer", {}),
        ('list', 'list', _args_list, 'Afficher et filtrer les tâches', {}),
        ('show', 'show', _args_show, "Afficher le détail complet d'une tâche", {}),
        ('revert', 'revert', _args_revert, "Remettre une tâche dans une version antérieure (voir `task history`)", {}),
        ('history', 'history', _args_historique, "Versions successives d'une tâche (--version, --diff, --purge)", {}),
        ('edit', 'edit', _args_edit, 'Modifier une tâche', {}),
        ('done', 'done', _args_done, 'Clôturer une ou plusieurs tâches', {}),
        ('start', 'start', _args_start, "Noter le démarrage d'une ou plusieurs tâches (plusieurs peuvent être en cours)", {}),
        ('unstart', 'unstart', _args_unstart, "Annuler le démarrage d'une ou plusieurs tâches", {}),
        ('pause', 'pause', _args_pause, "Suspendre une ou plusieurs tâches en cours (le délai ne compte pas la suspension)", {}),
        ('resume', 'resume', _args_resume, "Reprendre une ou plusieurs tâches suspendues", {}),
        ('cancel', 'cancel', _args_cancel, "Annuler une ou plusieurs tâches (fermées sans être faites ; une série récurrente s'arrête)", {}),
        ('undone', 'undone', _args_undone, 'Rouvrir une tâche terminée ou annulée', {}),
        ('log', 'log', _args_log, "Noter du temps passé sur une tâche, ou lister son journal du temps", {}),
        ('remaining', 'remaining', _args_remaining, "Saisir le reste à faire d'une tâche (historique gardé pour le burn-down)", {}),
        ('remove', 'remove', _args_remove, 'Supprimer une ou plusieurs tâches', {}),
        ('move', 'move', _args_move, 'Déplacer une ou plusieurs tâches vers un autre projet', {}),
        ('postpone', 'postpone', _args_postpone, "Reporter l'échéance d'une ou plusieurs tâches", {}),
        ('next', 'next', _args_next, 'Afficher la ou les prochaines tâches à traiter', {}),
    ]),
    ('note', "Notes attachées aux tâches", [
        ('add', 'note', _args_note_ajouter, 'Ajouter une note à une tâche', dict(edit=None, delete=None, format=None)),
        ('list', 'note', _args_note_lister, "Lister les notes d'une tâche", dict(texte=[], edit=None, delete=None)),
        ('edit', 'note', _args_note_modifier, "Remplacer le texte d'une note", dict(delete=None, format=None)),
        ('delete', 'note', _args_note_supprimer, 'Supprimer une note', dict(texte=[], edit=None, format=None)),
    ]),
    ('step', "Étapes (checklist) des tâches", [
        ('add', 'step_add', _args_step_ajouter, 'Ajouter une étape à une tâche (ou une par ligne avec --from-file)', {}),
        ('list', 'step_list', _args_step_lister, "Lister les étapes d'une tâche", {}),
        ('done', 'step_done', _args_step_numeros, 'Cocher une ou plusieurs étapes', {}),
        ('undone', 'step_undone', _args_step_numeros, 'Décocher une ou plusieurs étapes', {}),
        ('edit', 'step_edit', _args_step_modifier, "Remplacer le texte d'une étape", {}),
        ('move', 'step_move', _args_step_deplacer, 'Changer la position d\'une étape', {}),
        ('remove', 'step_remove', _args_step_numeros, 'Supprimer une ou plusieurs étapes', {}),
    ]),
    ('inbox', "Capture rapide : tâches à trier (tag inbox)", [
        ('add', 'inbox_add', _args_inbox_ajouter, 'Capturer une tâche (ou une par ligne depuis l\'entrée standard)', {}),
        ('file', 'inbox_file', _args_inbox_fichier, 'Importer un fichier texte (une ligne = une tâche), puis le vider', {}),
        ('mail', 'inbox_mail', _args_inbox_courriel, 'Créer une tâche depuis UN courriel lu sur l\'entrée standard (procmail, maildrop…)', {}),
        ('fetch', 'inbox_fetch', _args_inbox_relever, 'Relever une boîte IMAP : un message non lu = une tâche', {}),
        ('enrich', 'inbox_enrich', _args_inbox_enrichir, "Faire compléter les courriels reçus par une IA (titre, étapes, tags, échéance)", {}),
        ('triage', 'inbox_triage', _args_inbox_trier, 'Trier la boîte une tâche à la fois (échéance, priorité, tags, projet, fait, supprimer)', {}),
        ('list', 'inbox_list', _args_inbox_lister, 'Lister les tâches à trier, la plus ancienne d\'abord', {}),
        ('clear', 'inbox_clear', _args_inbox_vider, "Marquer des tâches comme triées (retire le tag)", {}),
    ]),
    ('attachment', "Pièces jointes des tâches (fichiers copiés dans le stockage)", [
        ('add', 'attachment_add', _args_pj_ajouter, 'Joindre un ou plusieurs fichiers à une tâche', {}),
        ('list', 'attachment_list', _args_pj_lister, "Lister les pièces jointes d'une tâche (ou de toutes)", {}),
        ('check', 'attachment_check', _args_pj_lister, "Vérifier les pièces (fichiers manquants ou modifiés, orphelins) ; sans identifiant : toutes", {}),
        ('open', 'attachment_open', _args_pj_numero, 'Ouvrir une pièce jointe (ou afficher son chemin sans session graphique)', {}),
        ('save', 'attachment_save', _args_pj_extraire, 'Copier une pièce jointe dans un dossier', {}),
        ('remove', 'attachment_remove', _args_pj_numero, 'Détacher une pièce jointe (fichier mis en corbeille)', {}),
        ('gc', 'attachment_gc', _args_pj_gc, 'Vider la corbeille des pièces jointes (définitif)', {}),
    ]),
    ('archive', "Archive des tâches terminées", [
        ('add', 'archive', _args_archive_ajouter, 'Archiver les tâches terminées', _ARCHIVE_DEFAUTS),
        ('list', 'archive', _args_archive_lister, "Consulter l'archive", {**_ARCHIVE_DEFAUTS, 'lister': True}),
        ('purge', 'archive', _args_archive_purger, "Supprimer DÉFINITIVEMENT des tâches de l'archive", {**_ARCHIVE_DEFAUTS, 'purge': True}),
        ('restore', 'unarchive', _args_unarchive, "Remettre des tâches archivées dans la liste", {}),
    ]),
    ('reminder', "Rappels des tâches en retard (invite du shell, cron)", [
        ('check', 'remind', _args_remind, "Rappeler les tâches en retard (silencieux s'il n'y en a pas)", {}),
        ('enable', 'remind', _args_format, 'Réactiver les rappels', {**_RAPPEL_DEFAUTS, 'enable': True}),
        ('disable', 'remind', _args_format, 'Désactiver les rappels', {**_RAPPEL_DEFAUTS, 'disable': True}),
        ('status', 'remind', _args_format, 'Indiquer si les rappels sont activés', {**_RAPPEL_DEFAUTS, 'status': True}),
    ]),
    ('project', "Projets : listes de tâches indépendantes (perso, travail…)", [
        ('current', 'project_current', _args_format, 'Indiquer le projet courant et son origine', {}),
        ('list', 'project_list', _args_format, 'Lister les projets et leurs compteurs', {}),
        ('create', 'project_create', _args_projet_creer, 'Créer un projet (avec --description)', {}),
        ('describe', 'project_describe', _args_projet_decrire, "Afficher ou changer la description d'un projet", {}),
        ('use', 'project_use', _args_projet_nom, 'Choisir le projet courant (écrit [general] project)', {}),
        ('rename', 'project_rename', _args_projet_renommer, 'Renommer un projet', {}),
        ('delete', 'project_delete', _args_projet_supprimer, 'Supprimer un projet (déplacé dans la corbeille)', {}),
    ]),
    ('report', "Vues d'ensemble", [
        ('stats', 'stats', _args_stats, 'Tableau de bord des indicateurs', {}),
        ('agenda', 'agenda', _args_agenda, 'Tâches à faire jour par jour', {}),
        ('tags', 'report_tags', _args_rapport_tags, 'Tags utilisés, avec le nombre de tâches', {}),
        ('blocked', 'report_blocked', _args_sortie_rapport, 'Tâches bloquées par une dépendance, et ce qu\'elles attendent', {}),
        ('overdue', 'report_overdue', _args_sortie_rapport, 'Tâches en retard, les plus en retard d\'abord', {}),
        ('stale', 'report_stale', _args_rapport_stale, 'Tâches sans échéance qui traînent depuis longtemps', {}),
        ('done', 'report_done', _args_rapport_done, 'Bilan des tâches terminées sur une période', {}),
        ('active', 'report_active', _args_rapport_active, 'Tâches en cours et temps écoulé (hors suspension)', {}),
        ('paused', 'report_paused', _args_rapport_active, 'Tâches suspendues : depuis quand, et pourquoi', {}),
        ('cycle', 'report_cycle', _args_rapport_cycle, 'Délai démarrage → fin des tâches terminées', {}),
        ('time', 'report_time', _args_rapport_time, "Temps passé (task log) sur une période, par jour, semaine, tag ou tâche", {}),
        ('estimates', 'report_estimates', _args_rapport_estimates, "Estimé ou passé : la justesse des estimations des tâches terminées", {}),
        ('load', 'report_load', _args_rapport_active, "Charge restante : reste à faire par semaine d'échéance, et dépassements", {}),
        ('burndown', 'report_burndown', _args_rapport_burndown, "Burn-down : le reste à faire total jour après jour", {}),
        ('steps', 'report_steps', _args_sortie_rapport, 'Checklists des tâches à faire : prêtes à terminer, en cours, à commencer', {}),
        ('review', 'report_review', _args_rapport_review, 'Revue hebdomadaire : bilan de la semaine, points à traiter, semaine à venir', {}),
        ('ai', 'report_ai', _args_rapport_ai, "Usage de l'IA : appels et jetons par jour et par modèle, échecs, budget du mois", {}),
        ('metrics', 'report_metrics', _args_rapport_metrics,
         "Métriques de supervision de tous les projets (tâches par état, retards, temps, stockage, CouchDB, IA)", {}),
    ]),
    ('view', "Vues enregistrées : une commande de lecture mémorisée sous un nom (par projet)", [
        ('save', 'view_save', _args_vue_enregistrer, 'Enregistrer une vue (list, next, agenda, report … avec ses options)', {}),
        ('run', 'view_run', _args_vue_executer, 'Exécuter une vue, avec des options en plus si besoin', {}),
        ('list', 'view_list', _args_format, 'Lister les vues du projet', {}),
        ('show', 'view_show', _args_vue_nom, "Afficher la commande qu'une vue représente", {}),
        ('rename', 'view_rename', _args_vue_renommer, 'Renommer une vue', {}),
        ('remove', 'view_remove', _args_vue_nom, 'Supprimer une vue', {}),
    ]),
    ('hooks', "Webhook : file d'attente des événements à renvoyer (par projet)", [
        ('queue', 'hooks_queue', _args_format, "Afficher les événements en attente", {}),
        ('flush', 'hooks_flush', _args_format, "Renvoyer toute la file maintenant", {}),
        ('clear', 'hooks_clear', _args_format, "Vider la file sans rien envoyer", {}),
    ]),
    ('mqtt', "MQTT : état des projets publié sur un broker (messages retenus)", [
        ('publish', 'mqtt_publish', _args_mqtt_publier, "Publier maintenant l'état du projet (ou de tous : --all-projects)", {}),
        ('clear', 'mqtt_clear', _args_mqtt_effacer, "Effacer du broker les messages retenus d'un projet", {}),
        ('check', 'mqtt_check', _args_format, "Vérifier la connexion au broker (hôte, port, TLS, identifiants)", {}),
        ('watch', 'mqtt_watch', _args_mqtt_observer, "S'abonner et afficher les messages qui arrivent (retenus, puis nouveaux)", {}),
        ('remind', 'mqtt_remind', _args_mqtt_rappeler, "Publier les alertes : tâches en retard et du jour (QoS 1, pour cron)", {}),
        ('queue', 'mqtt_queue', _args_mqtt_file, "Messages QoS 1 en attente de renvoi (--drop : les abandonner)", {}),
        ('flush', 'mqtt_flush', _args_format, "Renvoyer maintenant la file d'attente", {}),
        ('listen', 'mqtt_listen', _args_mqtt_ecouter,
         "Écouter <préfixe>/+/inbox en permanence : chaque message devient une tâche de la boîte (service systemd)", {}),
    ]),
    ('amqp', "RabbitMQ (AMQP 0-9-1) : connecteur optionnel, [amqp] enabled (pip install 'todo-cli[amqp]')", [
        ('check', 'amqp_check', _args_format, "Vérifier la connexion au broker, sa version et la présence de la topologie", {}),
        ('setup', 'amqp_setup', _args_amqp_installer, "Déclarer exchanges, files et liaisons (idempotent ; --dry-run : les montrer)", {}),
        ('status', 'amqp_status', _args_format, "Messages en attente et consommateurs, file par file", {}),
        ('consume', 'amqp_consume', _args_amqp_consommer,
         "Consommer les files des projets en permanence : chaque message devient une tâche de la boîte (service systemd)", {}),
        ('send', 'amqp_send', _args_amqp_envoyer, "Publier une tâche dans la file du projet (-p), texte ou JSON", {}),
        ('rejects', 'amqp_rejects', _args_amqp_rejets,
         "Messages refusés et sans projet, avec la raison (--requeue, --drop, --id, --edit)", {}),
        ('watch', 'amqp_watch', _args_amqp_regarder,
         "Regarder passer les messages d'un exchange (une copie, rien n'est pris aux autres consommateurs)", {}),
        ('publish', 'amqp_publish', _args_amqp_publier,
         "[amqp] events : publier un événement resync (toutes les tâches du projet) pour les abonnés", {}),
        ('ai-worker', 'amqp_ai_worker', _args_amqp_worker_ia,
         "Worker IA : traiter les demandes d'enrichissement de la file <préfixe>.ia ([ai] via = amqp), avec la clé d'ici", {}),
        ('push-steps', 'amqp_push_steps', _args_amqp_pousser,
         "(Re)envoyer aux workers les étapes ouvertes d'une tâche #worker ([amqp] steps)", {}),
        ('flush', 'amqp_flush', _args_format, "Renvoyer les messages restés en file d'attente locale (broker injoignable)", {}),
    ]),
    ('redis', "Redis : connecteur optionnel, [redis] enabled (pip install 'todo-cli[redis]')", [
        ('ping', 'redis_ping', _args_format, "Vérifier que Redis répond : latence et version (code 1 sinon)", {}),
        ('status', 'redis_status', _args_format,
         "Serveur, utilisateur ACL, mémoire, streams d'entrée par projet, rejets, présence de l'écouteur", {}),
        ('setup', 'redis_setup', _args_redis_installer,
         "Créer les groupes de consommateurs des streams d'entrée (idempotent) et montrer les règles ACL à coller", {}),
        ('listen', 'redis_listen', _args_redis_ecouter,
         "Écouter les streams des projets en permanence : chaque message devient une tâche de la boîte (service systemd)", {}),
        ('send', 'redis_send', _args_redis_envoyer, "Ajouter une tâche au stream du projet (-p), texte ou JSON", {}),
        ('rejects', 'redis_rejects', _args_redis_rejets, "Messages refusés, avec la raison (--retry, --purge, --id)", {}),
        ('logins', 'redis_logins', _args_redis_connexions,
         "Adresses suivies par la limitation des tentatives de connexion ; --unblock IP, --unblock-all", {}),
        ('resync', 'redis_resync', _args_format,
         "Recalculer les compteurs de tous les projets dans <préfixe>stats:<projet> ([redis] stats)", {}),
    ]),
    ('couchdb', "CouchDB : copie des tâches vers CouchDB, optionnelle, [couchdb] enabled (pip install 'todo-cli[couchdb]')", [
        ('status', 'couchdb_status', _args_format,
         "Connexion avec le compte de todo, version, machine de référence, projets retenus, bases, sécurité et vues", {}),
        ('init', 'couchdb_init', _args_couchdb_init,
         "Créer les comptes (todo, lecteur), les bases des projets retenus, leur sécurité et leurs vues (administrateur CouchDB)", {}),
        ('push', 'couchdb_push', _args_couchdb_push,
         "Envoyer à CouchDB les tâches changées des projets retenus (seulement depuis la machine de référence)", {}),
        ('drop', 'couchdb_drop', _args_couchdb_drop,
         "Supprimer la base d'un projet qui n'est plus retenu (administrateur CouchDB)", {}),
    ]),
    ('server', "API REST (Flask) : gestion des tâches à distance", [
        ('serve', 'serve', _args_serve, "Lancer le serveur HTTP (jeton obligatoire : TODO_SERVER_TOKEN ou [server] token)", {}),
        ('tui', 'tui', _args_tui, "Interface texte (curses), cliente de l'API : todo tui [--url URL] [-p PROJET]", {}),
    ]),
    ('admin', "Maintenance de la base", [
        ('status', 'system_status', _args_status, "État du système : version, stockage, projets, sauvegardes, journal, connecteurs, synchronisation", {}),
        ('doctor', 'doctor', _args_doctor, "Diagnostic de la base, du stockage et de la configuration (--fix répare le réparable)", {}),
        ('undo', 'undo', _args_undo, "Annuler la dernière modification (un second 'undo' la rétablit)", {}),
        ('restore', 'restore', _args_restore, "Lister les sauvegardes ou restaurer l'une d'elles", {}),
        ('reset', 'reset', _args_reset, 'Détruire le contenu de la base', {}),
        ('seed', 'seed', _args_seed, 'Remplir la base avec de faux enregistrements', {}),
    ]),
    ('data', "Échange de données JSON", [
        ('export', 'export', _args_export, 'Exporter les tâches (et l\'archive) en JSON', {}),
        ('import', 'import', _args_import, 'Importer des tâches depuis un fichier JSON', {}),
        ('changes', 'changes', _args_changes, 'Journal des changements : ce qui a été modifié depuis une séquence donnée', {}),
        ('sync', 'sync', _args_sync, 'Synchroniser avec une machine de référence (`todo serve`) : --pull applique ce qu\'elle a de plus récent', {}),
    ]),
]
# Raccourcis de premier niveau (même syntaxe que dans le groupe) : nom -> (groupe, verbe)
_RACCOURCIS = {'add': 'task', 'list': 'task', 'show': 'task', 'done': 'task', 'next': 'task',
               'agenda': 'report', 'undo': 'admin', 'serve': 'server', 'tui': 'server', 'changes': 'data', 'sync': 'data'}
_VERBES = {g: {v[0] for v in verbes} for g, _, verbes in _GROUPES}
_OPTIONS_A_VALEUR = {'--color', '--log-level', '--config', '--project', '-p'}


def _mots(argv):
    """Mots de la commande (options globales ignorées) : ['archive', 'list', ...]."""
    mots, saute = [], False
    for a in argv:
        if saute:
            saute = False
        elif a in _OPTIONS_A_VALEUR:
            saute = True
        elif not a.startswith('-'):
            mots.append(a)
    return mots


# Commandes de la syntaxe 1.x, supprimées en 3.0 : nom -> ce qui les remplace (pour le message d'erreur)
_SUPPRIMEES = {
    'edit': 'task edit', 'undone': 'task undone', 'remove': 'task remove', 'postpone': 'task postpone',
    'note': 'note add|list|edit|delete',
    'archive': 'archive add|list|purge', 'unarchive': 'archive restore',
    'remind': 'reminder check|enable|disable|status',
    'stats': 'report stats', 'reset': 'admin reset', 'restore': 'admin restore', 'seed': 'admin seed',
    'export': 'data export', 'import': 'data import',
}


def _syntaxe_supprimee(mots):
    """Vrai si la ligne de commande utilise la syntaxe 1.x (plate), supprimée en 3.0, plutôt que les groupes."""
    if not mots:
        return False
    if mots[0] == 'archive':
        return len(mots) == 1 or mots[1] not in _VERBES['archive']
    if mots[0] == 'note':
        return len(mots) > 1 and mots[1] not in _VERBES['note']
    return mots[0] in _SUPPRIMEES


def _refuser_syntaxe_supprimee(nom):
    """Erreur d'usage (code 2) qui indique la commande actuelle équivalente ; rien n'est exécuté."""
    journal.echec("removed_command", command=nom)
    print(f"todo : la commande `todo {nom}` a été supprimée en 3.0 : utilisez `todo {_SUPPRIMEES[nom]}` "
          f"(table de correspondance : « Migration depuis la 2.x » dans le CHANGELOG).", file=sys.stderr)
    sys.exit(2)


def _commande_visee(mots):
    """Nom de commande (vocabulaire du journal) deviné avant l'analyse, pour tracer aussi les erreurs d'usage."""
    if not mots:
        return None
    if mots[0] in _RACCOURCIS:
        return mots[0]
    for groupe, _, verbes in _GROUPES:
        if mots[0] == groupe and len(mots) > 1:
            return next((v[1] for v in verbes if v[0] == mots[1]), None)
    return mots[0] if mots[0] == 'config' else None


def _branche(mots):
    """Partie de l'arbre que vise la ligne de commande, d'après ses mots (`_mots`) : (groupe, verbe).

    ('', nom) pour un raccourci ou `config` ; (groupe, verbe) pour une feuille d'un groupe ; (groupe, None) pour un groupe
    sans verbe connu (`todo task --help`, verbe mal orthographié : l'aide et l'erreur citent tous ses verbes) ; None
    quand rien n'est reconnu (aide générale, commande inconnue) : tout l'arbre est alors construit."""
    if not mots:
        return None
    if mots[0] in _RACCOURCIS or mots[0] == 'config':
        return ('', mots[0])
    if mots[0] in _VERBES:
        return (mots[0], mots[1] if len(mots) > 1 and mots[1] in _VERBES[mots[0]] else None)
    return None


def _construire(mots=None):
    """Construit le parseur : arbre de groupes (task, note, archive, reminder, project, report, admin, data) et raccourcis.

    Avec `mots` (4.50.0), seule la branche visée est construite (`_branche`) : l'arbre complet coûte ~20 ms sur un PC et
    ~150 ms sur un Raspberry Pi 4, à chaque commande, alors qu'une seule feuille sert. Sans `mots` (complétion du shell),
    ou si la commande n'est pas reconnue, tout l'arbre est construit, et les messages d'aide et d'erreur restent complets."""
    branche = _branche(mots) if mots is not None else None
    parser = _Parseur(description="Gestionnaire de tâches (To-Do List) CLI avancé et persistant.",
                      epilog="Formats de sortie (--format, réglage [general] format, variable TODO_FORMAT) : "
                             "text (affichage décoré), table (tableau aligné), plain (une ligne par enregistrement, "
                             "champs séparés par des tabulations, pour grep/cut/awk), json (compatible jq). "
                             "Par défaut (auto) : text dans un terminal, plain dans un pipe.")
    parser.add_argument('--version', action='version', version=f"todo {__version__}")
    tous = [parser]
    sub = parser.add_subparsers(dest="groupe", metavar="COMMANDE", help="Groupes de commandes et raccourcis")

    def feuille(parent, nom, constructeur, canon, aide, defauts=None):
        p = parent.add_parser(nom, help=aide, description=aide if aide != argparse.SUPPRESS else None)
        constructeur(p)
        p.set_defaults(canon=canon, **(defauts or {}))
        tous.append(p)
        return p

    for groupe, aide, verbes in _GROUPES:
        if branche and branche[0] != groupe:
            continue
        g = sub.add_parser(groupe, help=aide, description=aide)
        tous.append(g)
        sg = g.add_subparsers(dest="verbe", metavar="ACTION", required=True)
        for verbe, canon, constructeur, aide_v, defauts in verbes:
            if branche and branche[1] and branche[1] != verbe:
                continue
            feuille(sg, verbe, constructeur, canon, aide_v, defauts)
    for nom, groupe in _RACCOURCIS.items():
        if branche and branche != ('', nom):
            continue
        ligne = next(v for g, _, vs in _GROUPES if g == groupe for v in vs if v[0] == nom)
        feuille(sub, nom, ligne[2], ligne[1], f"Raccourci de `{groupe} {nom}` : {ligne[3]}", ligne[4])
    if not branche or branche == ('', 'config'):
        feuille(sub, 'config', _args_config, 'config', 'Voir les réglages effectifs ou créer un fichier de configuration')
    for p in tous:
        _ajouter_options_couleur(p)
    return parser


def _completer_ligne():
    """Réponse à une demande de complétion du shell (variable `_ARGCOMPLETE`, posée par argcomplete).

    Appuyer sur Tab ne doit jamais produire d'erreur ni de trace, ni écrire dans le journal ou les logs :
    le journal est coupé, les avertissements de configuration sont tus (voir `reglages`), et toute exception
    est avalée (la complétion est alors simplement vide). `_ARC_DEBUG=1` affiche la trace pour comprendre.
    """
    journal.desactiver()
    try:
        import argcomplete
        argcomplete.autocomplete(_construire())
    except BaseException:
        if os.environ.get('_ARC_DEBUG'):
            import traceback
            traceback.print_exc()
    sys.exit(0)


def _redis_apres_projet(ancien, nouveau=None):
    """Compteurs Redis d'un projet renommé ou supprimé ; redis-py n'est importé que si les compteurs servent."""
    if reglages.obtenir('redis', 'enabled') and reglages.obtenir('redis', 'stats'):
        from . import redis_todo
        redis_todo.apres_projet(ancien, nouveau)


def _amqp_apres_projet(ancien=None, nouveau=None):
    """File RabbitMQ du projet créé, renommé ou supprimé, si le connecteur est activé (pika importé seulement dans ce cas)."""
    if reglages.obtenir('amqp', 'enabled'):
        from . import amqp
        amqp.apres_projet(ancien, nouveau)


# Commandes qui ne déclenchent pas l'archivage automatique (elles gèrent déjà l'archive ou l'historique)
_SANS_ARCHIVAGE_AUTO = ('archive', 'unarchive', 'undo', 'restore', 'reset', 'import', 'seed', 'project_rename', 'project_delete', 'attachment_gc', 'doctor', 'system_status', 'task_parse',
                        'view_save', 'view_rename', 'view_remove', 'hooks_queue', 'hooks_flush', 'hooks_clear',
                        'mqtt_publish', 'mqtt_clear', 'mqtt_check', 'mqtt_watch', 'mqtt_remind', 'mqtt_queue', 'mqtt_flush',
                        'mqtt_listen', 'amqp_check', 'amqp_setup', 'amqp_status', 'amqp_consume', 'amqp_send',
                        'amqp_rejects', 'amqp_push_steps', 'amqp_flush', 'amqp_watch',
                        'amqp_publish', 'amqp_ai_worker', 'redis_ping', 'redis_status', 'redis_setup',
                        'redis_listen', 'redis_send', 'redis_rejects', 'redis_resync',
                        'redis_logins', 'couchdb_status', 'couchdb_init', 'couchdb_drop', 'couchdb_push')


def _mode_verrou(args):
    """Verrou à prendre sur la base : None (rien), PARTAGE (lecture) ou EXCLUSIF (écriture)."""
    c = args.commande
    if c == 'config' or c in ('serve', 'tui', 'inbox_triage', 'inbox_enrich', 'task_parse') or c in ('project_current', 'project_list', 'project_create', 'project_use'):
        return None
    if c in ('project_rename', 'project_delete'):
        return verrou.EXCLUSIF         # sur le projet visé (voir main)
    if c == 'sync':
        return None                    # le verrou n'est pris qu'après la lecture du réseau, le temps d'appliquer (voir synchro.tirer)
    if c in ('mqtt_clear', 'mqtt_check', 'mqtt_watch', 'mqtt_queue', 'mqtt_flush', 'mqtt_listen'):
        return None                    # aucune lecture de la base
    if c in ('amqp_check', 'amqp_setup', 'amqp_status', 'amqp_send', 'amqp_rejects', 'amqp_push_steps', 'amqp_flush',
             'amqp_watch', 'amqp_publish', 'amqp_ai_worker'):
        return None                    # seulement la liste des projets (des dossiers), jamais la base
    if c == 'amqp_consume':
        return None
    if c in ('redis_ping', 'redis_status', 'redis_setup', 'redis_send', 'redis_rejects', 'redis_logins'):
        return None
    if c == 'redis_listen':
        return None
    if c in ('couchdb_status', 'couchdb_init', 'couchdb_drop', 'couchdb_push'):
        return None                    # push lit chaque projet sous un verrou partagé rendu avant d'aller sur le réseau                    # chaque tâche est créée par un sous-processus `todo`, qui prend lui-même le verrou
    if c == 'redis_resync':
        return verrou.PARTAGE          # lecture de tous les projets ; relâché avant l'accès au réseau
    if c in ('mqtt_publish', 'mqtt_remind'):
        return verrou.PARTAGE          # lecture ; relâché avant l'accès au réseau
    if c in ('changes', 'report_ai', 'report_metrics'):
        return None                    # le journal (ou compteurs/ia.json) a son propre verrou : lecture sans toucher à la base
    if c == 'history':
        return verrou.EXCLUSIF if args.purge else verrou.PARTAGE
    if c in ('list', 'show', 'next', 'agenda', 'stats', 'export', 'remind', 'report_tags', 'report_blocked', 'report_overdue',
             'report_stale', 'report_done', 'report_active', 'report_paused', 'report_cycle', 'report_time', 'report_estimates', 'report_load', 'report_burndown', 'report_steps', 'report_review', 'inbox_list', 'view_list', 'view_show', 'hooks_queue', 'hooks_flush', 'hooks_clear', 'system_status', 'step_list', 'attachment_list', 'attachment_check', 'attachment_open', 'attachment_save'):
        return verrou.PARTAGE
    if c in ('inbox_add', 'inbox_file', 'inbox_mail', 'inbox_fetch') and args.dry_run:
        return verrou.PARTAGE
    if c == 'doctor':
        return verrou.EXCLUSIF if args.fix and not args.dry_run else verrou.PARTAGE
    if c == 'archive' and (args.lister or args.search is not None):
        return verrou.PARTAGE
    if c == 'log' and args.duree is None and args.delete is None:
        return verrou.PARTAGE          # lecture du journal du temps
    if c == 'note' and not args.texte and args.edit is None and args.delete is None:
        return verrou.PARTAGE
    if c == 'import' and args.dry_run:
        return verrou.PARTAGE
    if c in ('done', 'undone', 'postpone', 'remove', 'edit', 'revert', 'start', 'unstart', 'pause', 'resume', 'cancel') and args.dry_run:
        return verrou.PARTAGE          # simulation : ne modifie rien (ni archivage automatique)
    return verrou.EXCLUSIF


def _lecture_transverse(args, option):
    """Active la lecture de tous les projets : `--all-projects`, ou le rappel quand aucun projet n'est désigné par --project.

    Le rappel couvre tous les projets par défaut (même si un projet courant est choisi) : il sert à ne rien oublier.
    """
    if getattr(args, 'tous_projets', False):
        if option is not None:
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --all-projects ne se combine pas avec --project.", file=sys.stderr)
            sys.exit(1)
        stockage.definir_tous_projets(True)
        return True
    if args.commande == 'remind' and option is None:
        stockage.definir_tous_projets(True, etiqueter=len(config.projets()) > 1)
        return True
    return False


def _choisir_projet(args):
    """Fixe le projet de la commande (option > TODO_PROJECT > fichier > default) et refuse un projet inexistant.

    Seul le groupe `project` s'accommode d'un projet courant inexistant (il sert justement à le créer ou à en changer).
    """
    option = getattr(args, 'projet', None)
    if option is None and str(args.commande).startswith('inbox_') and reglages.obtenir('inbox', 'project').strip():
        try:                                       # [inbox] project : option -p > réglage > projet courant
            config.definir_projet(config.valider_nom(reglages.obtenir('inbox', 'project').strip()), "réglage [inbox] project")
        except ValueError as e:
            journal.echec("invalid_project_name", projet=reglages.obtenir('inbox', 'project'))
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {e} (réglage [inbox] project).", file=sys.stderr)
            sys.exit(1)
    if option is not None:
        try:
            config.definir_projet(config.valider_nom(option), "option")
        except ValueError as e:
            journal.echec("invalid_project_name", projet=option)
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {e} (option --project).", file=sys.stderr)
            sys.exit(1)
    nom = config.projet()
    journal.definir_projet(nom)
    transverse = _lecture_transverse(args, option)
    if not str(args.commande).startswith('project_') and not transverse and not config.existe(nom):
        proche = difflib.get_close_matches(nom, config.projets(), n=1)
        journal.echec("unknown_project", projet=nom)
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} le projet '{nom}' n'existe pas ({projets._origine_lisible(config.origine_projet())})"
              + (f" ; vouliez-vous dire '{proche[0]}' ?" if proche else "")
              + f" `todo project create {nom}` le crée, `todo project list` les liste.", file=sys.stderr)
        sys.exit(1)


def _canon_de(parser, mots):
    """Analyse une ligne de commande (erreur d'usage habituelle si elle est invalide) et retourne le nom canonique de sa commande."""
    # analyseur de la commande enregistrée, pas celui de `view save` : depuis 4.50.0, il ne contient que la branche visée
    return getattr(_construire(_mots(mots)).parse_args(mots), 'canon', None)


def _developper_vue(args, parser):
    """`view run NOM [OPTIONS]` : relit la vue du projet et la rejoue (ses options, puis celles données en plus) comme si
    elle avait été tapée ; options globales (--color, --log-level, -p…) conservées. Ne modifie rien : verrou de la commande réelle."""
    try:
        vue = vues.lire(args.nom)
        if vues.normaliser(vue['args'])[0] in ('view', 'run') or not vue['args']:
            raise vues.ErreurVue("views_file_invalid", f"la vue '{args.nom}' est invalide dans {vues.chemin()}.", vue=args.nom)
    except vues.ErreurVue as e:
        journal.echec(e.raison, **e.champs)
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {e}", file=sys.stderr)
        sys.exit(1)
    rejouee = vue['args'] + args.reste
    nouveau = _construire(_mots(rejouee)).parse_args(rejouee)       # branche de la commande de la vue (4.50.0)
    nouveau.commande = getattr(nouveau, 'canon', None)
    if nouveau.commande not in vues.COMMANDES_AUTORISEES:
        journal.echec("invalid_view", vue=args.nom)
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} la vue '{args.nom}' (ou les options ajoutées) ne désigne pas "
              f"une commande de lecture.", file=sys.stderr)
        sys.exit(2)
    for champ in ('projet', 'couleur', 'niveau_log', 'fichier_config'):
        if hasattr(args, champ) and not hasattr(nouveau, champ):
            setattr(nouveau, champ, getattr(args, champ))
    journal.definir_commande(nouveau.commande)
    journal.noter(view=args.nom)
    return nouveau


def main():
    if os.environ.get('_ARGCOMPLETE'):
        _completer_ligne()
    journal.initialiser()
    mots = _mots(sys.argv[1:])
    if _syntaxe_supprimee(mots) and not (mots == ['archive'] and {'-h', '--help'} & set(sys.argv[1:])):
        _refuser_syntaxe_supprimee(mots[0])             # `todo archive --help` décrit le groupe
    parser = _construire(mots)

    # La commande est connue du journal avant l'analyse, pour tracer aussi les erreurs d'usage
    journal.definir_commande(_commande_visee(mots))
    args = parser.parse_args()
    args.commande = getattr(args, 'canon', None)
    if ecriture_json.demande(args):                       # --format json explicite sur une écriture : stdout réservé au JSON
        ecriture_json.activer()
    if args.commande == 'config' and args.action == 'list':
        args.action = 'show'
    if args.commande == 'config':
        attendus = {'get': 1, 'unset': 1, 'set': 2}.get(args.action, 0)
        donnes = sum(v is not None for v in (args.cle, args.valeur))
        if donnes != attendus:
            parser.error({'get': "config get attend un réglage : todo config get section.clé",
                          'unset': "config unset attend un réglage : todo config unset section.clé",
                          'set': "config set attend un réglage et une valeur : todo config set section.clé valeur"}
                         .get(args.action, f"config {args.action} n'accepte pas d'argument supplémentaire"))
    if args.commande in ('view_save', 'view_run'):          # -p NOM placé après le nom de la vue : il vaut pour toute la commande
        champ = 'mots' if args.commande == 'view_save' else 'reste'
        projet_vue, reste = vues.extraire_projet(getattr(args, champ))
        setattr(args, champ, reste)
        if projet_vue is not None:
            args.projet = projet_vue
    explicite = getattr(args, 'fichier_config', None)
    if explicite is not None:
        reglages.definir_fichier(explicite)
        if (not os.path.isfile(reglages.chemin_config())
                and not (args.commande == 'config' and args.action in ('set', 'init', 'path'))):
            journal.echec("config_not_found", file=reglages.chemin_config())
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} fichier de configuration introuvable : "
                  f"{reglages.chemin_config()} (option --config). `todo --config FICHIER config init` le crée.", file=sys.stderr)
            sys.exit(1)
    _choisir_projet(args)
    config.preparer()               # dossier de stockage (après --config, qui peut en changer)
    journal.regler_niveau(getattr(args, 'niveau_log', None))
    couleurs._configurer_couleurs(reglages.obtenir('general', 'color', getattr(args, 'couleur', None)))
    if hasattr(args, 'format'):     # option > TODO_FORMAT > fichier > auto ; auto : text dans un terminal, plain sinon
        demande = args.format                 # valeur de --format (None si absent)
        choisi = reglages.obtenir('general', 'format', demande)
        # Les rappels (cron, e-mails, invite du shell) restent en text sauf demande explicite de plain ou table
        args.format = 'text' if (args.commande == 'remind' and choisi == 'auto') else resoudre_format(choisi)
        if getattr(args, 'columns', None):
            if demande in ('text', 'json'):
                journal.echec("invalid_combination")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --columns s'applique aux formats table et plain, pas à {demande}.")
                sys.exit(1)
            if args.format in ('text', 'json'):     # format venu du réglage ou d'un terminal : --columns suppose un tableau
                args.format = 'table'

    if args.commande == 'view_run':
        args = _developper_vue(args, parser)

    if args.commande == 'reset' and ((args.keep_projects or args.yes) and not args.full or args.full and args.include_archive):
        journal.echec("invalid_combination")
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --keep-projects et --yes s'utilisent avec --full, qui inclut déjà l'archive "
              f"(pas de --include-archive).", file=sys.stderr)
        sys.exit(1)
    mode_verrou = _mode_verrou(args)
    if args.commande in ('project_rename', 'project_delete'):
        args.courant = config.projet()            # le verrou se prend sur le projet visé, pas sur le courant
        cible = args.ancien if args.commande == 'project_rename' else args.nom
        if config._MOTIF_PROJET.match(cible) and config.existe(cible):
            config.definir_projet(cible, "option")
    if args.commande == 'reset' and args.full:
        verrou.prendre_projets(config.projets(), verrou.EXCLUSIF, reglages.obtenir('general', 'lock_timeout'))
    elif args.commande == 'move' and deplacement.cible_valide(args.vers) is None:
        noms = [n for n in config.projets() if n in (config.projet(), args.vers)]      # ordre commun : pas d'attente croisée
        verrou.prendre_projets(noms, verrou.EXCLUSIF, reglages.obtenir('general', 'lock_timeout'))
    elif mode_verrou and stockage.tous_projets():
        verrou.prendre_tous(reglages.obtenir('general', 'lock_timeout'))
    elif mode_verrou:
        verrou.prendre(mode_verrou, reglages.obtenir('general', 'lock_timeout'))
    if mode_verrou == verrou.EXCLUSIF and args.commande not in _SANS_ARCHIVAGE_AUTO:
        if reglages.obtenir('archive', 'auto_days'):
            with changements.comparer("archive"):
                archivage_automatique(reglages.obtenir('archive', 'auto_days'))
    if mode_verrou == verrou.EXCLUSIF and args.commande in changements.GLOBALES and not (args.commande == 'reset' and args.full):
        changements.memoriser_avant()

    # Moteur d'aiguillage vers l'action requise.
    # `succes` passe à False si un identifiant de done / remove / postpone n'a pas pu être traité :
    # le code de sortie vaut alors 1, ce qui permet de s'en servir dans un script.
    succes = True
    if args.commande == 'add':
        titre, due, prio, tags, repeter = args.titre, args.due, args.prio, args.tags, args.repeat
        analyse = None
        if not args.literal:
            # Une option explicite est prioritaire : le marqueur équivalent reste alors dans le titre
            analyse = analyser_titre(args.titre, due=args.due is None, prio=args.prio is None,
                                     tags=args.tags is None, repeat=args.repeat is None,
                                     prefixe_obligatoire=reglages.obtenir('add', 'date_prefix') == 'required')
            if analyse["trouve"]:
                titre = analyse["titre"]
                due = analyse["due"] or due
                prio = analyse["prio"] or prio
                tags = ",".join(analyse["tags"]) or tags
                repeter = analyse["repeat"] or repeter
            else:
                analyse = None
        prio = prio or reglages.obtenir('add', 'priority')   # option > titre > variable > fichier > défaut
        ajouter_tache(titre, args.desc, prio, due, tags, repeter=repeter, apres=args.after, etapes_texte=args.etapes, date_debut=args.wait,
                      estimation=args.estimate)
        if analyse:
            compris = []
            if analyse["due"]:
                compris.append(f"échéance {_resoudre_date(analyse['due']).strftime('%Y-%m-%d')}")
            if analyse["prio"]:
                compris.append(f"priorité {analyse['prio'].upper()}")
            if analyse["tags"]:
                compris.append("tags " + " ".join(f"#{tg}" for tg in analyse["tags"]))
            if analyse["repeat"]:
                compris.append(f"répétition {analyse['repeat']}")
            print(f"    {couleurs.CLR_DIM}⚡ Compris dans le titre : {' · '.join(compris)}{couleurs.CLR_RESET}")
    elif args.commande == 'list':
        _exiger_search(args)
        if args.no_due and (args.due_before or args.due_after):
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --no-due ne se combine pas avec --due-before ni --due-after.")
            sys.exit(1)
        filtres = _filtres_communs(args)
        avant = _date_filtre(args.due_before, '--due-before')
        apres = _date_filtre(args.due_after, '--due-after')
        if avant is not None and apres is not None and apres > avant:
            journal.echec("empty_range")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Plage vide : --due-after ({apres}) est postérieure à --due-before ({avant}).")
            sys.exit(1)
        lister_taches(args.status, args.search, args.sort, args.format,
                      retard=args.overdue, aujourdhui=args.today,
                      retards_en_premier=reglages.obtenir('list', 'overdue_first', args.overdue_first),
                      limite=_limite_liste(args), debut=args.start, avec_total=args.with_total,
                      pager=reglages.obtenir('general', 'pager', args.pager), champs=args.search_in or CHAMPS_RECHERCHE,
                      avant=avant, apres=apres, filtres=filtres, colonnes=_colonnes_effectives(args))
    elif args.commande == 'show':
        succes = afficher_tache(args.id, args.format)
    elif args.commande == 'revert':
        succes = versions.commande_revert(args.id, args.to, args.dry_run, args.format or 'text')
    elif args.commande == 'history':
        succes = versions.commande_historique(args.id, args.version, args.diff, args.purge, args.tout, not args.yes, resoudre_format(args.format or 'auto'))
    elif args.commande == 'start':
        ids = _ids_ou_lot(args, 'todo', "démarrer", "démarrées")
        succes = demarrer_taches(ids, args.at, args.note) if ids else True
    elif args.commande == 'unstart':
        ids = _ids_ou_lot(args, None, "annuler le démarrage de", "annulées")
        succes = annuler_demarrage(ids, args.note) if ids else True
    elif args.commande == 'pause':
        ids = _ids_ou_lot(args, 'todo', "suspendre", "suspendues", etats_implicites=(etats.EN_COURS,))
        succes = suspendre_taches(ids, args.note) if ids else True
    elif args.commande == 'resume':
        ids = _ids_ou_lot(args, 'todo', "reprendre", "reprises", etats_implicites=(etats.SUSPENDUE,))
        succes = reprendre_taches(ids, args.note) if ids else True
    elif args.commande == 'cancel':
        ids = _ids_ou_lot(args, 'todo', "annuler", "annulées")
        succes = annuler_taches(ids, args.note) if ids else True
    elif args.commande == 'undone':
        ids = _ids_ou_lot(args, 'done', "rouvrir", "rouvertes")
        succes = rouvrir_tache(ids, args.note) if ids else True
    elif args.commande == 'edit':
        champs = (args.title, args.desc, args.prio, args.due, args.tags, args.repeat, args.note, args.after, args.add_tag, args.remove_tag, args.wait, args.estimate)
        ids = args.ids if all(v is None for v in champs) else _ids_ou_lot(args, None, "modifier", "modifiées", sans_prio=True)
        if ids is not None and args.title is not None and (len(ids) > 1 or args.tout):
            _erreur_lot("invalid_combination", "--title ne s'applique qu'à une seule tâche.")
        succes = modifier_tache(ids, args.title, args.desc, args.prio, args.due, args.tags, args.repeat, args.note,
                                apres=args.after, tags_ajout=args.add_tag, tags_retrait=args.remove_tag, date_debut=args.wait, estimation=args.estimate) if ids is not None else True
    elif args.commande == 'log':
        from . import travail
        succes = travail.commande_log(args.id, args.duree, args.date, args.note, args.remaining, args.delete, resoudre_format(args.format or 'auto'))
    elif args.commande == 'remaining':
        from . import travail
        succes = travail.commande_reste(args.id, args.duree, resoudre_format(args.format or 'auto'))
    elif args.commande == 'note':
        succes = commande_note(args.id, args.texte, args.format, args.edit, args.delete)
    elif args.commande == 'inbox_add':
        succes = boite.commande_ajouter(args.texte, args.desc, args.literal, args.dry_run, args.doublons, args.maximum, args.format)
    elif args.commande == 'inbox_file':
        succes = boite.commande_fichier(args.fichier, args.keep, args.literal, args.dry_run, args.doublons, args.maximum, args.format)
    elif args.commande == 'inbox_mail':
        succes = boite.commande_courriel(args.literal, args.dry_run, args.format)
    elif args.commande == 'inbox_fetch':
        succes = boite.commande_relever(args.literal, args.dry_run, args.maximum, args.format, args.enrichir)
    elif args.commande == 'inbox_enrich':
        from . import ia
        succes = ia.commande_enrichir(args.ids, args.dry_run, args.force, args.maximum, args.format, args.via, args.appliquer)
    elif args.commande == 'inbox_triage':
        succes = triage.commande_trier(args.maximum, getattr(args, 'fichier_config', None))
    elif args.commande == 'inbox_list':
        succes = boite.commande_lister(args.format)
    elif args.commande == 'inbox_clear':
        succes = boite.commande_vider(args.ids)
    elif args.commande == 'attachment_add':
        succes = pieces_jointes.ajouter(args.id, args.fichiers, args.comment, args.format, args.link)
    elif args.commande == 'attachment_list':
        succes = pieces_jointes.lister(args.id, args.format)
    elif args.commande == 'attachment_check':
        succes = pieces_jointes.verifier(args.id, args.format)
    elif args.commande == 'attachment_open':
        succes = pieces_jointes.ouvrir(args.id, args.numero, args.format)
    elif args.commande == 'attachment_save':
        succes = pieces_jointes.extraire(args.id, args.numero, args.vers, args.force, args.format)
    elif args.commande == 'step_add':
        succes = etapes.commande_ajouter(args.id, args.texte, args.fichier, args.format)
    elif args.commande == 'step_list':
        succes = etapes.commande_lister(args.id, args.format)
    elif args.commande in ('step_done', 'step_undone'):
        succes = etapes.commande_cocher(args.id, args.numeros, args.commande == 'step_done', args.format)
    elif args.commande == 'step_edit':
        succes = etapes.commande_modifier(args.id, args.numero, args.texte, args.format)
    elif args.commande == 'step_move':
        succes = etapes.commande_deplacer(args.id, args.numero, args.vers, args.format)
    elif args.commande == 'step_remove':
        succes = etapes.commande_supprimer(args.id, args.numeros, args.format)
    elif args.commande == 'attachment_remove':
        succes = pieces_jointes.detacher(args.id, args.numero, args.format)
    elif args.commande == 'attachment_gc':
        anciennete = None
        if args.anciennete is not None:
            anciennete = _parser_anciennete(args.anciennete)
            if anciennete is None:
                journal.echec("invalid_duration")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Durée non reconnue pour --older-than : '{args.anciennete}'. "
                      f"Format : {MSG_FORMAT_ANCIENNETE}.")
                sys.exit(1)
        succes = pieces_jointes.vider_corbeille(anciennete, not args.yes, args.format)
    elif args.commande == 'export':
        succes = exporter(args.fichier, not args.no_archive, args.force)
    elif args.commande == 'import':
        mode = 'mettre_a_jour' if args.update else ('remplacer' if args.replace else 'ajouter')
        succes = importer(args.fichier, mode, args.dry_run, not args.yes, args.format, args.propagate)
    elif args.commande == 'restore':
        restaurer_base(args.backup, confirmer=not args.yes)
    elif args.commande == 'done':
        ids = _ids_ou_lot(args, 'todo', "valider", "validées")
        succes = marquer_terminee(ids, args.note, args.force) if ids else True
    elif args.commande == 'remove':
        ids = _ids_ou_lot(args, None, "supprimer", "supprimées")
        succes = supprimer_tache(ids, args.note) if ids else True
    elif args.commande == 'move':
        ids = _ids_ou_lot(args, None, "déplacer", "déplacées")
        ecriture_json.ajouter_extras(to=args.vers)
        succes = deplacer_taches(ids, args.vers) if ids else True
    elif args.commande == 'postpone':
        ids = _ids_ou_lot(args, 'todo', "reporter", "reportées")
        succes = reporter_taches(ids, args.to, args.note) if ids else True
    elif args.commande == 'seed':
        peupler_fausses_taches(args.count, profil=args.profile, graine=args.graine, jours=args.jours, pieces=args.attachments,
                               dry_run=args.dry_run, fmt=args.format, locale=args.locale)
    elif args.commande == 'changes':
        _afficher_changements(args)
    elif args.commande == 'sync':
        if args.receive:
            succes = synchro.recevoir(args.dry_run)
        elif args.follow is not None and (args.dry_run or args.full):
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --follow ne se combine pas avec --dry-run ni --full.", file=sys.stderr)
            sys.exit(2)
        elif (args.interval is not None or args.duration) and args.follow is None:
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --interval et --duration s'utilisent avec --follow.", file=sys.stderr)
            sys.exit(2)
        elif args.follow is not None:
            sens = tuple(s for s, v in (("pull", args.pull), ("push", args.push)) if v is not None) or ("pull", "push")
            if args.create_project and "push" not in sens:
                journal.echec("invalid_combination")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --create-project s'utilise avec --push.", file=sys.stderr)
                sys.exit(2)
            succes = synchro.suivre(args.follow or args.pull or args.push or "", args.remote_project, args.create_project, sens, args.interval, args.duration,
                                    args.format or "text")
        elif args.pull is None and args.push is None:
            journal.echec("missing_argument")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} indiquez le sens : `todo sync --pull [URL]`, `--push [URL]` ou les deux.", file=sys.stderr)
            sys.exit(2)
        elif args.create_project and args.push is None:
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --create-project s'utilise avec --push.", file=sys.stderr)
            sys.exit(2)
        else:
            url = args.pull or args.push or ""
            succes, bilans = True, {}
            if args.pull is not None:
                succes, bilans["pull"] = synchro.tirer(url, args.remote_project, args.full, args.dry_run)
            if args.push is not None and succes:
                succes, bilans["push"] = synchro.pousser(url, args.remote_project, args.create_project, args.dry_run)
            if bilans.get("pull") is not None or bilans.get("push") is not None:
                if args.format == 'json':
                    sortie = next(iter(bilans.values())) if len(bilans) == 1 else bilans
                    print(json.dumps(sortie, indent=2, ensure_ascii=False))
                else:
                    if bilans.get("pull"):
                        synchro.afficher_pull(bilans["pull"])
                    if bilans.get("push"):
                        synchro.afficher_push(bilans["push"])
    elif args.commande == 'agenda':
        if args.days is not None and args.days > 366:
            journal.echec("days_limit")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --days est limité à 366 jours.")
            sys.exit(1)
        afficher_agenda(_date_filtre(args.depuis, '--from'), reglages.obtenir('agenda', 'days', args.days), args.format,
                        pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'undo':
        succes = annuler_derniere_action()
    elif args.commande == 'next':
        afficher_prochaines(reglages.obtenir('next', 'count', args.count), args.tag, args.prio, args.format, _colonnes_effectives(args))
    elif args.commande == 'remind':
        if args.disable:
            desactiver_rappels(args.format)
        elif args.enable:
            activer_rappels(args.format)
        elif args.status:
            afficher_etat_rappels(args.format)
        elif args.once_a_day and (args.write_status or args.summary):
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --once-a-day ne s'utilise pas avec --write-status ni --summary.")
            sys.exit(1)
        elif args.format in ('json', 'plain', 'table') and args.summary:
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --summary produit une ligne de texte : pas de --format {args.format}.")
            sys.exit(1)
        elif args.format == 'json' and (args.once_a_day or args.write_status):
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --format json ne se combine pas avec --once-a-day ni --write-status "
                  f"(le JSON est émis à chaque appel).")
            sys.exit(1)
        else:
            rappeler(reglages.obtenir('remind', 'limit', args.limit), reglages.obtenir('remind', 'soon', args.soon),
                     args.once_a_day, args.write_status, args.format, resume=args.summary)
    elif args.commande == 'archive':
        liste = args.lister or args.search is not None or _filtres_archive_actifs(args)
        if args.purge and liste:
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --purge ne se combine pas avec --list, --search ni les filtres de liste.")
            sys.exit(1)
        if liste:
            _exiger_search(args)
            if args.ids:
                journal.echec("invalid_combination")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --list / --search ne se combinent pas avec des identifiants.")
                sys.exit(1)
            lister_archive(args.search, args.format, pager=reglages.obtenir('general', 'pager', args.pager),
                           champs=args.search_in or CHAMPS_RECHERCHE, filtres=_filtres_communs(args, archive=True),
                           tri=args.sort, limite=args.limit, debut=args.start, colonnes=_colonnes_effectives(args),
                           avec_total=args.with_total)
        else:
            tags_archive = _liste(getattr(args, 'tags_archive', None))
            if args.ids and (args.anciennete or tags_archive):
                journal.echec("invalid_combination")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Indiquez des identifiants OU --older-than / --tag, pas les deux.")
                sys.exit(1)
            anciennete = None
            if args.anciennete is not None:
                anciennete = _parser_anciennete(args.anciennete)
                if anciennete is None:
                    journal.echec("invalid_duration")
                    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} Durée non reconnue pour --older-than : '{args.anciennete}'. "
                          f"Format : {MSG_FORMAT_ANCIENNETE}.")
                    sys.exit(1)
            if ecriture_json.actif():
                ecriture_json.ajouter_extras(operation="purge" if args.purge else "add")
            if args.purge:
                succes = purger_archive(args.ids or None, anciennete, not args.yes)
            else:
                succes = archiver_taches(args.ids or None, anciennete, tags=tags_archive)
    elif args.commande == 'unarchive':
        succes = desarchiver_taches(args.ids)
    elif args.commande == 'config':
        if args.action == 'path':
            afficher_chemin(args.format)
        elif args.action == 'init':
            succes = initialiser_config(args.force, args.format)
        elif args.action == 'get':
            succes = lire_reglage(args.cle, args.format, args.file)
        elif args.action == 'set':
            succes = ecrire_reglage(args.cle, args.valeur, args.format)
        elif args.action == 'unset':
            succes = retirer_reglage(args.cle, args.format)
        else:
            afficher_config(args.format)
    elif args.commande == 'stats':
        afficher_stats(args.with_archive, args.format)
    elif args.commande == 'report_tags':
        rapport_tags(args.with_archive, args.sort, args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'report_blocked':
        rapport_bloquees(args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'report_overdue':
        rapport_retards(args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'report_stale':
        avant = _date_passee(args.older_than, '--older-than')
        rapport_stagnantes(avant, args.older_than, args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'report_done':
        depuis = _date_passee(args.since, '--since')
        jusqu_a = _date_passee(args.until, '--until') or datetime.now().date()
        _plage_vide(depuis, jusqu_a, '--since', '--until')
        rapport_terminees(depuis, jusqu_a, args.with_archive, args.format, pager=reglages.obtenir('general', 'pager', args.pager),
                          annulees=args.cancelled)
    elif args.commande == 'report_active':
        rapport_en_cours(args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'report_paused':
        rapport_suspendues(args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'report_steps':
        rapport_etapes(args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'report_cycle':
        depuis = _date_passee(args.since, '--since')
        jusqu_a = _date_passee(args.until, '--until') or datetime.now().date()
        _plage_vide(depuis, jusqu_a, '--since', '--until')
        rapport_delais(depuis, jusqu_a, args.with_archive, args.by, args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande in ('report_time', 'report_estimates', 'report_burndown'):
        from . import rapports_temps
        depuis = _date_passee(args.since, '--since')
        jusqu_a = _date_passee(args.until, '--until') or datetime.now().date()
        _plage_vide(depuis, jusqu_a, '--since', '--until')
        pager = reglages.obtenir('general', 'pager', args.pager)
        if args.commande == 'report_time':
            rapports_temps.rapport_feuille(depuis, jusqu_a, args.by, args.with_archive, args.format, pager)
        elif args.commande == 'report_estimates':
            rapports_temps.rapport_estimations(depuis, jusqu_a, args.by, args.with_archive, args.format, pager)
        else:
            rapports_temps.rapport_burndown(depuis, jusqu_a, _liste(args.tag), args.by, args.format, pager)
    elif args.commande == 'report_ai':
        from . import ia_usage
        if not 1 <= args.days <= ia_usage.JOURS_GARDES:
            journal.echec("days_limit")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --days doit être compris entre 1 et {ia_usage.JOURS_GARDES}.")
            sys.exit(1)
        ia_usage.rapport(args.days, args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'report_metrics':
        from . import metriques_metier
        metriques_metier.rapport(args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'report_load':
        from . import rapports_temps
        rapports_temps.rapport_charge(args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'report_review':
        if args.days is not None and args.days > 90:
            journal.echec("days_limit")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --days ne peut pas dépasser 90.")
            sys.exit(1)
        jours = reglages.obtenir('review', 'days', args.days)
        ancien = reglages.obtenir('review', 'stale', args.older_than)
        rapport_revue(jours, _date_passee(ancien, '--older-than'), ancien, reglages.obtenir('review', 'limit', args.limit),
                      args.format, pager=reglages.obtenir('general', 'pager', args.pager))
    elif args.commande == 'project_current':
        succes = projets.afficher_courant(config.projet(), config.origine_projet(), args.format)
    elif args.commande == 'project_list':
        succes = projets.lister(config.projet(), args.format)
    elif args.commande == 'project_create':
        succes = projets.creer(args.nom, args.format, args.description)
        if succes:
            _amqp_apres_projet(None, args.nom)
    elif args.commande == 'project_describe':
        succes = projets.decrire(args.nom, args.texte, args.clear, args.format)
    elif args.commande == 'project_use':
        succes = projets.utiliser(args.nom, args.format)
    elif args.commande == 'project_rename':
        succes = projets.renommer(args.ancien, args.nouveau, args.format)
        if succes and config.existe(args.nouveau) and not config.existe(args.ancien):   # renommé (pas un refus)
            mqtt_etat.apres_projet(args.ancien, args.nouveau)
            _amqp_apres_projet(args.ancien, args.nouveau)
            _redis_apres_projet(args.ancien, args.nouveau)
    elif args.commande == 'project_delete':
        succes = projets.supprimer(args.nom, args.courant, args.yes, args.force, args.format)
        if succes and not config.existe(args.nom):            # supprimé (pas une confirmation déclinée)
            mqtt_etat.apres_projet(args.nom)
            _amqp_apres_projet(args.nom)
            _redis_apres_projet(args.nom)
    elif args.commande == 'tui':
        from . import tui
        succes = tui.lancer(args.url, getattr(args, 'projet', None)) == 0
    elif args.commande == 'serve':
        from . import serveur
        succes = serveur.servir(args.host, args.port) == 0
    elif args.commande == 'hooks_queue':
        succes = webhook.commande_file(args.format)
    elif args.commande == 'hooks_flush':
        succes = webhook.commande_vider(args.format)
    elif args.commande == 'hooks_clear':
        succes = webhook.commande_purger(args.format)
    elif args.commande == 'mqtt_publish':
        succes = mqtt_etat.commande_publier(args.tous_projets, args.dry_run, args.format)
    elif args.commande == 'mqtt_clear':
        succes = mqtt_etat.commande_effacer(args.nom, args.dry_run, args.format)
    elif args.commande == 'mqtt_check':
        succes = mqtt_etat.commande_verifier(args.format)
    elif args.commande == 'mqtt_watch':
        if (args.nombre is not None and args.nombre < 1) or (args.secondes is not None and args.secondes <= 0):
            journal.echec("invalid_value")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --count et --seconds attendent une valeur positive.", file=sys.stderr)
            sys.exit(1)
        succes = mqtt_etat.commande_observer(args.filtres, args.nombre, args.secondes, args.hexa, args.format, args.nouveaux)
    elif args.commande == 'mqtt_remind':
        succes = mqtt_etat.commande_rappeler(args.tous_projets, args.dry_run, args.format)
    elif args.commande == 'mqtt_queue':
        succes = mqtt_etat.commande_file(args.abandonner, args.format)
    elif args.commande == 'mqtt_flush':
        succes = mqtt_etat.commande_vider(args.format)
    elif args.commande == 'mqtt_listen':
        if (args.nombre is not None and args.nombre < 1) or (args.secondes is not None and args.secondes <= 0):
            journal.echec("invalid_value")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --count et --seconds attendent une valeur positive.", file=sys.stderr)
            sys.exit(1)
        succes = mqtt_etat.commande_ecouter(args.nombre, args.secondes, args.format)
    elif args.commande.startswith('couchdb_'):
        from . import couchdb_todo
        if args.commande == 'couchdb_status':
            succes = couchdb_todo.commande_etat(args.format)
        elif args.commande == 'couchdb_push':
            succes = couchdb_todo.commande_pousser(args.projets_cibles, args.full, args.dry_run, args.format)
        elif args.commande == 'couchdb_init':
            succes = couchdb_todo.commande_initialiser(args.lecteur, args.dry_run, args.format)
        else:
            succes = couchdb_todo.commande_supprimer(args.projet_cible, args.yes, args.format)
    elif args.commande.startswith('redis_'):
        from . import redis_todo
        if args.commande == 'redis_ping':
            succes = redis_todo.commande_ping(args.format)
        elif args.commande == 'redis_status':
            succes = redis_todo.commande_etat(args.format)
        elif args.commande == 'redis_listen':
            if (args.nombre is not None and args.nombre < 1) or (args.secondes is not None and args.secondes <= 0):
                journal.echec("invalid_value")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --count et --seconds attendent une valeur positive.", file=sys.stderr)
                sys.exit(1)
            succes = redis_todo.commande_ecouter(args.nombre, args.secondes, args.format)
        elif args.commande == 'redis_send':
            succes = redis_todo.commande_envoyer(config.projet(), args.textes, args.json_, args.format)
        elif args.commande == 'redis_rejects':
            succes = redis_todo.commande_rejets(args.ident, args.reessayer, args.supprimer, args.format)
        elif args.commande == 'redis_resync':
            succes = redis_todo.commande_resync(args.format)
        elif args.commande == 'redis_logins':
            succes = redis_todo.commande_connexions(args.debloquer, args.tout, args.format)
        else:
            succes = redis_todo.commande_installer(args.dry_run, args.format)
    elif args.commande.startswith('amqp_'):
        from . import amqp
        if args.commande == 'amqp_check':
            succes = amqp.commande_verifier(args.format)
        elif args.commande == 'amqp_setup':
            succes = amqp.commande_installer(args.dry_run, args.format)
        elif args.commande == 'amqp_status':
            succes = amqp.commande_etat(args.format)
        elif args.commande == 'amqp_consume':
            if (args.nombre is not None and args.nombre < 1) or (args.secondes is not None and args.secondes <= 0):
                journal.echec("invalid_value")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --count et --seconds attendent une valeur positive.", file=sys.stderr)
                sys.exit(1)
            succes = amqp.commande_consommer(args.nombre, args.secondes, args.format)
        elif args.commande == 'amqp_send':
            succes = amqp.commande_envoyer(config.projet(), args.textes, args.json_, args.format)
        elif args.commande == 'amqp_push_steps':
            succes = amqp.commande_pousser_etapes(args.id, args.format)
        elif args.commande == 'amqp_flush':
            succes = amqp.commande_vider_sortie(args.format)
        elif args.commande == 'amqp_ai_worker':
            succes = amqp.commande_worker_ia(args.nombre, args.nom, args.format)
        elif args.commande == 'amqp_publish':
            succes = amqp.commande_publier(args.tous, args.dry_run, args.format)
        elif args.commande == 'amqp_watch':
            if (args.nombre is not None and args.nombre < 1) or (args.secondes is not None and args.secondes <= 0):
                journal.echec("invalid_value")
                print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --count et --seconds attendent une valeur positive.", file=sys.stderr)
                sys.exit(1)
            succes = amqp.commande_regarder(args.exchange, args.motifs, args.durable, args.nombre, args.secondes, args.format,
                                            args.complet)
        else:
            succes = amqp.commande_rejets(args.remettre, args.supprimer, args.format, args.ident, args.editer)
    elif args.commande == 'view_save':
        succes = vues.commande_enregistrer(args.nom, args.mots, args.replace, lambda mots: _canon_de(parser, mots), args.format)
    elif args.commande == 'view_list':
        succes = vues.commande_lister(args.format)
    elif args.commande == 'view_show':
        succes = vues.commande_afficher(args.nom, args.format)
    elif args.commande == 'view_rename':
        succes = vues.commande_renommer(args.ancien, args.nouveau, args.format)
    elif args.commande == 'view_remove':
        succes = vues.commande_supprimer(args.nom, args.format)
    elif args.commande == 'task_parse':
        succes = _commande_parse(args)
    elif args.commande == 'system_status':
        from .etat_systeme import commande_etat
        succes = commande_etat(args.format)
    elif args.commande == 'doctor':
        if args.fix and args.tous_projets:
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --fix ne se combine pas avec --all-projects (un projet à la fois : -p PROJET).", file=sys.stderr)
            sys.exit(1)
        if (args.dry_run or args.yes) and not args.fix:
            journal.echec("invalid_combination")
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} --dry-run et --yes s'utilisent avec --fix.", file=sys.stderr)
            sys.exit(1)
        from .diagnostic import diagnostiquer          # importé ici (4.50.0) : tire urllib.parse, inutile aux autres commandes
        succes = diagnostiquer(config.projets() if args.tous_projets else [config.projet()], args.fix, args.dry_run, args.yes,
                               args.strict, not args.sans_pieces, args.format)
    elif args.commande == 'reset':
        if args.full:
            succes = remise_a_zero.reinitialiser_tout(args.keep_projects, args.yes)
        else:
            reinitialiser_base(args.include_archive)
    else:
        parser.print_help()
        sys.exit(1)

    if not succes:
        sys.exit(1)


def executer():
    """Lance `main()`, traduit Ctrl+C en code de sortie 130 et écrit le message de synthèse du journal."""
    try:
        main()
    except KeyboardInterrupt:
        print(f"\n {couleurs.CLR_DIM}Interrompu.{couleurs.CLR_RESET}")
        journal.terminer(130)
        sys.exit(130)
    except BrokenPipeError:
        # `todo list | head` : le lecteur a fermé le tube, ce n'est pas une erreur ; stdout est redirigé vers
        # /dev/null pour que l'interpréteur ne signale pas un second échec en vidant sa sortie à l'arrêt.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        journal.terminer(0)
        sys.exit(0)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        ecriture_json.emettre(journal.bilan()["commande"], code)
        hooks.declencher()
        journal.terminer(code)
        raise
    except Exception:
        journal.critique()
        ecriture_json.emettre(journal.bilan()["commande"], 1)
        journal.terminer(1)
        raise
    ecriture_json.emettre(journal.bilan()["commande"], 0)
    hooks.declencher()
    journal.terminer(0)
