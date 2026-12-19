"""Affichage : détail d'une tâche, liste (tri, filtres, pagination, pager) et statistiques."""
import dbm
import json
import os
import shlex
import shutil
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta
from .config import PRIORITES, STATUT_A_FAIRE, STATUT_TERMINE
from . import config
from . import couleurs, dependances, journal
from .dates import en_attente, _jours_restants, _libelle_echeance, _libelle_recurrence, _parse_date, _sans_accents, duree_lisible, lire_instant
from .filtres import garder
from .formats import imprimer_plain, sortie_taches, tableau
from . import etapes, etats, sources, temps
from .notes import lignes_notes
from .pieces_jointes import lignes_pieces
from .stockage import etiquette_projet, _base_existe, _lire_archive, _lire_taches, _normaliser_tache, _resoudre_id


def _resume_temps(t):
    from .travail import resume              # importé ici : seulement pour `show` d'une tâche qui a du temps
    return resume(t) if (t.get('estimation') or t.get('temps') or t.get('reste') is not None) else ""


def champs_tache(t, id_complet):
    """Champs renseignés d'une tâche, pour `show --format plain|table` : (clé, libellé, valeur ou tuple de valeurs).

    Les notes sont des tuples (date, texte). Les clés sont stables : c'est le contrat du format plain.
    """
    champs = [("id", "ID", id_complet), ("titre", "Titre", t['titre']),
              ("statut", "Statut", "done" if t['statut'] == STATUT_TERMINE else "todo"), ("etat", "État", t['etat']),
              ("priorite", "Priorité", t['priorite']), ("creee", "Créée le", t.get('date_creation') or ""),
              ("echeance", "Échéance", t['date_echeance'] or "")]
    if t['date_debut']:
        champs.append(("debut", "Début", t['date_debut']))
    if t['demarree']:
        champs.append(("demarree", "Démarrée le", t['demarree']))
    if t['statut'] == STATUT_TERMINE:
        champs.append(("terminee", "Annulée le" if t['etat'] == etats.ANNULEE else "Terminée le", t['date_terminee'] or ""))
    passe = sum(e['minutes'] for e in t.get('temps') or [])
    if t.get('estimation'):
        champs.append(("estimation", "Estimé (min)", str(t['estimation'])))
    if passe:
        champs.append(("passe", "Passé (min)", str(passe)))
    if t.get('reste') is not None:
        champs.append(("reste", "Reste (min)", str(t['reste'])))
    if t['recurrence']:
        champs.append(("repetition", "Répétition", t['recurrence']))
    if t['suivante']:
        champs.append(("suivante", "Suivante", t['suivante']))
    if t['apres']:
        champs.append(("apres", "Après", ",".join(t['apres'])))
    champs.append(("tags", "Tags", ",".join(t['tags'])))
    champs.append(("description", "Description", t['description'] or ""))
    for i, e in enumerate(t['etapes'], start=1):
        champs.append(("etape", f"Étape {i}", ("x" if e['fait'] else "-", e['texte'])))
    for i, n in enumerate(t['notes'], start=1):
        champs.append(("note", f"Note {i}", (n['date'], n['texte'])))
    for i, p in enumerate(t['pieces_jointes'], start=1):
        champs.append(("piece", f"Pièce {i}", (p['nom'], str(p['taille']))))
    return champs


def _lire_dep(db, identifiant):
    try:
        return _normaliser_tache(db[identifiant])
    except (KeyError, ValueError):
        return None


def afficher_tache(id_recherche, fmt="text"):
    """Affiche le détail complet d'une tâche (lecture seule). `fmt="json"` : l'objet tel que `list --format json` le décrit."""
    if not _base_existe():
        print(f" 📋 {couleurs.CLR_DIM}La liste est vide, rien à afficher.{couleurs.CLR_RESET}")
        return False

    with dbm.open(config.DB_NAME, 'r') as db:
        key = _resoudre_id(db, id_recherche)
        if key is None:
            return False
        try:
            t = _normaliser_tache(db[key])
        except ValueError:
            journal.echec("corrupted_entry")
            print(f" {couleurs.CLR_DEL}❌{couleurs.CLR_RESET} Cette entrée est corrompue et ne peut pas être affichée.")
            return False
        id_complet = key.decode('utf-8', errors='replace')
        t['id'] = id_complet
        attentes = [(d, _lire_dep(db, d)) for d in t['apres']] if fmt == "text" else []
        if fmt == "json":       # comme `list --format json` : les dépendances qui bloquent encore la tâche
            t['bloquee_par'] = [d for d, _ in dependances.en_attente(db, t)] if t['statut'] == STATUT_A_FAIRE else []

    if fmt == "json":
        t['id'] = id_complet
        print(json.dumps(etapes.avec_progression(t), indent=2, ensure_ascii=False))
        return True

    if fmt in ("plain", "table"):
        champs = champs_tache(t, id_complet)
        if fmt == "plain":
            imprimer_plain(([c] + ([v] if isinstance(v, str) else list(v))) for c, _, v in champs)
        else:
            print(tableau(("CHAMP", "VALEUR"), [(lib, v if isinstance(v, str) else " · ".join(v)) for _, lib, v in champs]))
        return True

    maintenant = datetime.now().date()
    a_faire = t['statut'] == STATUT_A_FAIRE
    if t['etat'] == etats.ANNULEE:
        statut = f"{couleurs.CLR_DIM}[✗] Annulée{couleurs.CLR_RESET}"
    elif not a_faire:
        statut = f"{couleurs.CLR_DONE}[✅] Terminée{couleurs.CLR_RESET}"
    elif t['etat'] == etats.SUSPENDUE:
        depuis = etats.depuis_quand(t, etats.SUSPENDUE)
        statut = f"{couleurs.CLR_TODO}[⏸] Suspendue{couleurs.CLR_RESET}" + (f" {couleurs.CLR_DIM}depuis le {depuis}{couleurs.CLR_RESET}" if depuis else "")
    elif t['demarree']:
        statut = f"{couleurs.CLR_TODO}[▶] En cours{couleurs.CLR_RESET}"
    else:
        statut = f"{couleurs.CLR_TODO}[⏳] À faire{couleurs.CLR_RESET}"
    couleur_prio = couleurs.CLR_P_HIGH if t['priorite'] == "high" else couleurs.CLR_P_MED if t['priorite'] == "medium" else couleurs.CLR_P_LOW

    if t['date_echeance']:
        echeance = t['date_echeance'] + (_libelle_echeance(t, maintenant) if a_faire else "")
    else:
        echeance = f"{couleurs.CLR_DIM}aucune{couleurs.CLR_RESET}"
    tags = f"{couleurs.CLR_TAG}" + " ".join(f"#{tg}" for tg in t['tags']) + f"{couleurs.CLR_RESET}" if t['tags'] else f"{couleurs.CLR_DIM}aucun{couleurs.CLR_RESET}"
    description = t['description'].replace("\n", "\n                ") if t['description'] else f"{couleurs.CLR_DIM}aucune{couleurs.CLR_RESET}"

    print(f"\n {couleurs.CLR_CYAN}─── 🔎 DÉTAIL DE LA TÂCHE ───{couleurs.CLR_RESET}")
    print(f"  {couleurs.CLR_BOLD}Titre       :{couleurs.CLR_RESET} {couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}")
    print(f"  {couleurs.CLR_BOLD}ID          :{couleurs.CLR_RESET} {id_complet}")
    print(f"  {couleurs.CLR_BOLD}Statut      :{couleurs.CLR_RESET} {statut}")
    print(f"  {couleurs.CLR_BOLD}Priorité    :{couleurs.CLR_RESET} {couleur_prio}{t['priorite'].upper()}{couleurs.CLR_RESET}")
    print(f"  {couleurs.CLR_BOLD}Créée le    :{couleurs.CLR_RESET} {t.get('date_creation') or f'{couleurs.CLR_DIM}inconnue{couleurs.CLR_RESET}'}")
    if t.get('source'):
        print(f"  {couleurs.CLR_BOLD}Source      :{couleurs.CLR_RESET} {sources.libelle(t['source'])}")
        if t['source'].get('message_id'):
            print(f"  {couleurs.CLR_BOLD}Message-ID  :{couleurs.CLR_RESET} {couleurs.CLR_DIM}{t['source']['message_id']}{couleurs.CLR_RESET}")
    print(f"  {couleurs.CLR_BOLD}Échéance    :{couleurs.CLR_RESET} {echeance}")
    if t['date_debut']:
        attente = f" {couleurs.CLR_DIM}(masquée jusque-là){couleurs.CLR_RESET}" if en_attente(t, maintenant) else ""
        print(f"  {couleurs.CLR_BOLD}Début       :{couleurs.CLR_RESET} {t['date_debut']}{attente}")
    debut = lire_instant(t['demarree'])
    if debut:
        fin = lire_instant(t['date_terminee']) if not a_faire else datetime.now()
        ecoule = f" {couleurs.CLR_DIM}(depuis {duree_lisible(etats.delai(t, fin)[0])}, hors suspension){couleurs.CLR_RESET}" if a_faire else ""
        print(f"  {couleurs.CLR_BOLD}Démarrée le :{couleurs.CLR_RESET} {t['demarree']}{ecoule}")
    if not a_faire:
        libelle = "Annulée le  :" if t['etat'] == etats.ANNULEE else "Terminée le :"
        print(f"  {couleurs.CLR_BOLD}{libelle}{couleurs.CLR_RESET} {t['date_terminee'] or f'{couleurs.CLR_DIM}inconnue{couleurs.CLR_RESET}'}")
        fin = lire_instant(t['date_terminee'])
        delai = etats.delai(t) if debut and fin else None
        if delai:
            suspendu = f", hors {duree_lisible(delai[1])} de suspension" if delai[1] else ""
            print(f"  {couleurs.CLR_BOLD}Délai       :{couleurs.CLR_RESET} {duree_lisible(delai[0])} {couleurs.CLR_DIM}(démarrage → fin, durée calendaire{suspendu}){couleurs.CLR_RESET}")
    travail = _resume_temps(t)
    if travail:
        print(f"  {couleurs.CLR_BOLD}Temps       :{couleurs.CLR_RESET} {travail} {couleurs.CLR_DIM}(todo task log){couleurs.CLR_RESET}")
    if t['recurrence']:
        print(f"  {couleurs.CLR_BOLD}Répétition  :{couleurs.CLR_RESET} ↻ {_libelle_recurrence(t['recurrence'])}")
    if t['suivante']:
        print(f"  {couleurs.CLR_BOLD}Suivante    :{couleurs.CLR_RESET} {t['suivante']}")
    for i, (d, dep) in enumerate(attentes):
        if dep is None:
            etat = f"{couleurs.CLR_DIM}introuvable (ignorée){couleurs.CLR_RESET}"
        elif dep['statut'] == STATUT_A_FAIRE:
            etat = f"{couleurs.CLR_DEL}🔒 à faire{couleurs.CLR_RESET} · {dep['titre']}"
        elif dep.get('etat') == etats.ANNULEE:
            etat = f"{couleurs.CLR_DIM}✗ annulée{couleurs.CLR_RESET} · {dep['titre']}"
        else:
            etat = f"{couleurs.CLR_DONE}✔ terminée{couleurs.CLR_RESET} · {dep['titre']}"
        print(f"  {couleurs.CLR_BOLD}{'Après' if i == 0 else '':<12}:{couleurs.CLR_RESET} {d[:8]} {etat}")
    print(f"  {couleurs.CLR_BOLD}Tags        :{couleurs.CLR_RESET} {tags}")
    print(f"  {couleurs.CLR_BOLD}Description :{couleurs.CLR_RESET} {description}")
    if t['etapes']:
        p = etapes.progression(t['etapes'])
        print(f"  {couleurs.CLR_BOLD}Étapes ({p['faits']}/{p['total']}){couleurs.CLR_RESET}")
        print("\n".join(etapes.lignes_etapes(t['etapes'], "    ")))
    if t['notes']:
        print(f"  {couleurs.CLR_BOLD}Notes ({len(t['notes'])}){couleurs.CLR_RESET}")
        print("\n".join(lignes_notes(t['notes'])))
    if t['pieces_jointes']:
        print(f"  {couleurs.CLR_BOLD}Pièces jointes ({len(t['pieces_jointes'])}){couleurs.CLR_RESET}")
        print("\n".join(lignes_pieces(t)))
    print(f" {couleurs.CLR_CYAN}─────────────────────────────{couleurs.CLR_RESET}\n")
    return True

def _afficher_texte(texte, pager=True):
    """Affiche un texte, via un pager quand il dépasse la hauteur du terminal.

    Le pager (less par défaut, ou la commande de $PAGER) n'est utilisé que si la sortie est un
    terminal interactif : dans un pipe ou une redirection, le texte est écrit tel quel.
    Si le pager est introuvable ou inutilisable, l'affichage se fait directement.
    """
    if pager and sys.stdout.isatty() and texte.count("\n") + 1 >= shutil.get_terminal_size().lines:
        try:
            cmd = shlex.split(os.environ.get("PAGER") or "less")
        except ValueError:
            cmd = []
        if cmd and shutil.which(cmd[0]):
            env = os.environ.copy()
            env.setdefault("LESS", "FRX")  # F : quitte si tout tient à l'écran, R : garde les couleurs, X : ne vide pas l'écran
            try:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, env=env)
                try:
                    proc.stdin.write((texte + "\n").encode("utf-8"))
                    proc.stdin.close()
                except BrokenPipeError:
                    pass  # l'utilisateur a quitté le pager avant la fin : normal
                while True:
                    try:
                        proc.wait()
                        break
                    except KeyboardInterrupt:
                        continue  # Ctrl+C est géré par le pager, pas par nous
                return
            except OSError:
                pass  # pager inutilisable : repli sur l'affichage direct
    print(texte)

CHAMPS_RECHERCHE = ("title", "description", "tags", "notes")


def normaliser_recherche(texte):
    """Texte comparable pour --search : sans accents ni majuscules ('Réunion' et 'reunion' se correspondent)."""
    return _sans_accents(texte).casefold()


def champs_recherche(valeur):
    """Champs désignés par --search-in (liste séparée par des virgules, ou `all`) ; ValueError si l'un est inconnu."""
    noms = [n.strip().lower() for n in str(valeur).split(",") if n.strip()]
    if not noms or "all" in noms:
        return CHAMPS_RECHERCHE
    inconnus = [n for n in noms if n not in CHAMPS_RECHERCHE]
    if inconnus:
        raise ValueError(f"champ inconnu : {', '.join(inconnus)} (attendus : {', '.join(CHAMPS_RECHERCHE)}, all)")
    return tuple(n for n in CHAMPS_RECHERCHE if n in noms)


def _texte_recherche(t, champs=CHAMPS_RECHERCHE):
    """Texte parcouru par --search (normalisé) : titre, description, tags et notes, ou seulement `champs`."""
    parties = {"title": t['titre'], "description": t['description'], "tags": " ".join(t['tags']),
               "notes": " ".join(n['texte'] for n in t['notes'])}
    return normaliser_recherche("\n".join(parties[c] for c in CHAMPS_RECHERCHE if c in champs))


def correspond_recherche(t, recherche, champs=CHAMPS_RECHERCHE):
    """Vrai si la tâche contient `recherche` (sans tenir compte des accents ni de la casse) dans `champs`."""
    return normaliser_recherche(recherche) in _texte_recherche(t, champs)

def selectionner(taches, statut_filtre=None, recherche_filtre=None, champs=CHAMPS_RECHERCHE, retard=False,
                 aujourdhui=False, avant=None, apres=None, filtres=None, maintenant=None):
    """Tâches qui satisfont tous les critères de `list` (les mêmes servent aux actions en lot).

    Mêmes paramètres que `lister_taches` : statut ("todo" / "done"), recherche plein texte, retard / aujourd'hui,
    bornes d'échéance (incluses) et dict `filtres` de `filtres.garder`. L'ordre d'entrée est conservé.
    """
    maintenant = maintenant or datetime.now().date()
    retenues = []
    for t in taches:
        if statut_filtre == "todo" and t['statut'] != STATUT_A_FAIRE: continue
        if statut_filtre == "done" and t['statut'] != STATUT_TERMINE: continue
        if avant is not None or apres is not None:
            echeance = _parse_date(t['date_echeance'])
            if echeance is None: continue
            if t['statut'] != STATUT_A_FAIRE and statut_filtre != "done": continue
            if avant is not None and echeance > avant: continue
            if apres is not None and echeance < apres: continue
        if retard or aujourdhui:
            jours = _jours_restants(t, maintenant)
            if t['statut'] != STATUT_A_FAIRE or jours is None: continue
            if not ((retard and jours < 0) or (aujourdhui and jours == 0)): continue
        if recherche_filtre and not correspond_recherche(t, recherche_filtre, champs): continue
        if filtres and not garder(t, **filtres): continue
        retenues.append(t)
    return retenues


def lister_taches(statut_filtre=None, recherche_filtre=None, tri=None, fmt="text",
                  retard=False, aujourdhui=False, retards_en_premier=True,
                  limite=None, debut=None, pager=True, avant=None, apres=None, champs=CHAMPS_RECHERCHE, filtres=None, colonnes=None,
                  avec_total=False):
    """Extrait, filtre, trie et met en forme l'ensemble des enregistrements actifs.

    retard / aujourdhui ne retiennent que les tâches À FAIRE dont l'échéance est
    dépassée / du jour ; s'ils sont combinés, une tâche qui satisfait l'un OU l'autre est gardée.

    avant / apres (objets date) bornent l'échéance, bornes INCLUSES. Une tâche sans échéance
    valide est exclue, et les tâches terminées aussi, sauf si statut_filtre vaut "done".

    filtres : dict d'options de `filtres.garder` (tags, priorités, notes, échéance absente, dates…).

    limite / debut : n'affichent qu'une tranche de la liste triée (debut commence à 1,
    comme la numérotation affichée). pager : autorise l'usage d'un pager en mode table.

    avec_total (format json) : émet `{"total": N, "start": D, "tasks": [...]}` au lieu du tableau nu ;
    `total` est le nombre de tâches APRÈS filtres et AVANT découpage (pour paginer).
    """
    maintenant = datetime.now().date()

    def _json_vide(total=0):
        print(json.dumps({"total": total, "start": debut or 1, "tasks": []}) if avec_total else "[]")

    toutes = dependances.annoter(_lire_taches())

    if not toutes:
        if fmt == "json":
            _json_vide()
        elif fmt != "plain":
            print(f" 📋 {couleurs.CLR_DIM}La liste est vide !{couleurs.CLR_RESET}")
        return

    # Application sélective des filtres
    liste_taches = selectionner(toutes, statut_filtre, recherche_filtre, champs, retard, aujourdhui, avant, apres, filtres, maintenant)

    # Tâches masquées jusqu'à leur date de début (`--wait`) qui auraient été retenues : signalées en mode texte
    note_masquees = ""
    if fmt == "text" and filtres and filtres.get('en_attente') is False:
        masquees = len(selectionner(toutes, statut_filtre, recherche_filtre, champs, retard, aujourdhui, avant, apres,
                                    {**filtres, 'en_attente': True}, maintenant))
        if masquees:
            note_masquees = f" {couleurs.CLR_DIM}💤 {masquees} tâche(s) masquée(s) jusqu'à leur date de début → todo list --waiting{couleurs.CLR_RESET}"

    if not liste_taches:
        if fmt == "json":
            _json_vide()
        elif fmt != "plain":
            print(f" {couleurs.CLR_DIM}Aucune tâche ne correspond à vos critères.{couleurs.CLR_RESET}")
            if note_masquees:
                print(note_masquees)
        return

    # Ordre de base DÉTERMINISTE (indispensable pour que --limit/--start ne répètent ni ne sautent
    # de tâches d'un appel à l'autre) : à faire avant terminées, puis échéance, puis
    # priorité (haute d'abord), date de création, puis id. Les tris ci-dessous sont stables et
    # s'appuient donc sur cet ordre.
    liste_taches.sort(key=lambda x: (x['statut'] != STATUT_A_FAIRE,
                                     x['date_echeance'] or "9999-12-31",
                                     -PRIORITES.index(x['priorite']),  # high (index 2) en premier
                                     x.get('date_creation') or "",
                                     x['id']))

    # Application des règles d'ordonnancement (Tris)
    if tri == "alpha":
        liste_taches.sort(key=lambda x: x['titre'].lower())
    elif tri == "status":
        liste_taches.sort(key=lambda x: x['statut'])
    elif tri == "priority":
        ordre_prio = {"high": 1, "medium": 2, "low": 3}
        liste_taches.sort(key=lambda x: ordre_prio.get(x['priorite'], 4))
    elif tri == "due":
        liste_taches.sort(key=lambda x: x['date_echeance'] if x['date_echeance'] else "9999-12-31")

    # Les tâches à faire en retard passent toujours en premier. Le regroupement est stable :
    # à l'intérieur de chaque groupe, l'ordre du tri choisi (--sort) est conservé.
    # Sans --sort, l'ordre de base classe déjà les retards du plus ancien au plus récent.
    def _en_retard(t):
        jours = _jours_restants(t, maintenant)
        return t['statut'] == STATUT_A_FAIRE and jours is not None and jours < 0

    # retards_en_premier=False (option --no-overdue-first) laisse l'ordre du tri tel quel.
    if retards_en_premier:
        en_retard = [t for t in liste_taches if _en_retard(t)]
        liste_taches = en_retard + [t for t in liste_taches if not _en_retard(t)]

    # --- Tranche demandée (--start / --limit), appliquée APRÈS filtres et tris ---
    total = len(liste_taches)
    indice_debut = (debut or 1) - 1
    indice_fin = indice_debut + limite if limite else total
    page = liste_taches[indice_debut:indice_fin]

    if not page:
        if fmt == "json":
            _json_vide(total)
        elif fmt != "plain":
            print(f" {couleurs.CLR_DIM}Aucune tâche à partir de la position {indice_debut + 1} : la liste n'en compte que {total}.{couleurs.CLR_RESET}")
        return

    # --- MODE SORTIE FLUX JSON (COMPATIBLE JQ) : tranche seule, sans numérotation ni pied de page ---
    if fmt == "json":
        taches_json = [etapes.avec_progression(t) for t in page]
        if avec_total:
            taches_json = {"total": total, "start": indice_debut + 1, "tasks": taches_json}
        print(json.dumps(taches_json, indent=2, ensure_ascii=False))
        return

    # --- plain (une ligne par tâche, pour les pipes) et table (tableau aligné, sans couleur) ---
    if sortie_taches(fmt, page, colonnes):
        return

    # --- MODE AFFICHAGE TEXTE (ANSI, STYLISÉ) ---
    lignes = [f"\n {couleurs.CLR_CYAN}─── 📋 MA TO-DO LIST ───{couleurs.CLR_RESET}"]
    largeur = len(str(indice_debut + len(page)))  # largeur de la numérotation (alignement)

    for position, t in enumerate(page, start=indice_debut + 1):
        a_faire = t['statut'] == STATUT_A_FAIRE
        prefixe = (f"{couleurs.CLR_TODO}[⏳]{couleurs.CLR_RESET}" if a_faire else f"{couleurs.CLR_DIM}[✗]{couleurs.CLR_RESET}"
                   if t['etat'] == etats.ANNULEE else f"{couleurs.CLR_DONE}[✅]{couleurs.CLR_RESET}")
        texte_titre = f"{couleurs.CLR_BOLD}{t['titre']}{couleurs.CLR_RESET}" if a_faire else f"{couleurs.CLR_DIM}{t['titre']}{couleurs.CLR_RESET}"
        prio_color = f"{couleurs.CLR_P_HIGH}[{t['priorite'].upper()}]{couleurs.CLR_RESET}" if t['priorite'] == "high" else f"{couleurs.CLR_P_MED}[{t['priorite'].upper()}]{couleurs.CLR_RESET}" if t['priorite'] == "medium" else f"{couleurs.CLR_P_LOW}[{t['priorite'].upper()}]{couleurs.CLR_RESET}"
        # Évaluation dynamique du compte à rebours de l'échéance
        echeance_str = _libelle_echeance(t, maintenant)
        display_tags = f" {couleurs.CLR_TAG}" + " ".join([f"#{tg}" for tg in t['tags']]) + f"{couleurs.CLR_RESET}" if t['tags'] else ""
        rec_str = f" {couleurs.CLR_DIM}↻ {_libelle_recurrence(t['recurrence'])}{couleurs.CLR_RESET}" if (t['recurrence'] and a_faire) else ""
        nb_notes = f" {couleurs.CLR_DIM}📝{len(t['notes'])}{couleurs.CLR_RESET}" if t['notes'] else ""
        debut = lire_instant(t['demarree']) if a_faire else None
        if debut and t['etat'] == etats.SUSPENDUE:
            nb_notes = f" {couleurs.CLR_TODO}⏸ suspendue{couleurs.CLR_RESET}" + nb_notes
        elif debut:
            nb_notes = f" {couleurs.CLR_TODO}▶ {duree_lisible(etats.delai(t)[0])}{couleurs.CLR_RESET}" + nb_notes
        if t['pieces_jointes']:
            nb_notes += f" {couleurs.CLR_DIM}📎{len(t['pieces_jointes'])}{couleurs.CLR_RESET}"
        passe = sum(e['minutes'] for e in t.get('temps') or [])
        if passe or t.get('estimation'):          # ⏱ passé/estimé (4.61.0)
            depasse = t.get('estimation') and passe > t['estimation']
            couleur = couleurs.CLR_DEL if depasse else couleurs.CLR_DIM
            nb_notes += f" {couleur}⏱ {temps.lisible(passe)}{'/' + temps.lisible(t['estimation']) if t.get('estimation') else ''}{couleurs.CLR_RESET}"
        if en_attente(t, maintenant):
            nb_notes += f" {couleurs.CLR_DIM}💤 dès le {t['date_debut']}{couleurs.CLR_RESET}"
        if t.get('bloquee_par'):
            nb_notes += f" {couleurs.CLR_DEL}🔒{couleurs.CLR_RESET}{couleurs.CLR_DIM} après {', '.join(d[:8] for d in t['bloquee_par'])}{couleurs.CLR_RESET}"
        numero = f"{couleurs.CLR_DIM}{position:>{largeur}}.{couleurs.CLR_RESET}"
        lignes.append(f"  {numero} {prefixe} {prio_color} {texte_titre}{etapes.etiquette(t)}{echeance_str}{rec_str}{display_tags}{etiquette_projet(t)}{nb_notes} {couleurs.CLR_DIM}(id: {t['id'][:8]}){couleurs.CLR_RESET}")
        if t['description']:
            lignes.append(f"      {' ' * (largeur + 2)}{couleurs.CLR_DIM if not a_faire else ''}↳ {t['description']}{couleurs.CLR_RESET}")
    lignes.append(f" {couleurs.CLR_CYAN}──────────────────────────────────────{couleurs.CLR_RESET}")

    # Pied de page : situe la tranche affichée dans la liste complète et indique la suite
    if len(page) < total:
        premiere, derniere = indice_debut + 1, indice_debut + len(page)
        resume = f"Affichage {premiere}–{derniere} sur {total}"
        if derniere < total:
            resume += f" · suite : --start {derniere + 1}" + (f" --limit {limite}" if limite else "")
    else:
        resume = f"{total} tâche(s)"
    lignes.append(f" {couleurs.CLR_DIM}{resume}{couleurs.CLR_RESET}" + ("" if note_masquees else "\n"))
    if note_masquees:
        lignes.append(note_masquees + "\n")

    _afficher_texte("\n".join(lignes), pager)

def afficher_stats(avec_archive=False, fmt="text"):
    """Agrège les métadonnées pour générer des indicateurs de performance et des graphiques texte.

    avec_archive : compte aussi les tâches archivées (toutes terminées) dans le volume, la
    progression et le rythme de complétion.
    """
    taches = _lire_taches()
    archivees = _lire_archive() if avec_archive else []
    taches = taches + archivees
    total = len(taches)
    if total == 0:
        if fmt == "json":
            print(json.dumps({"total": 0}, indent=2))
        elif fmt != "plain":
            print(f" 📊 {couleurs.CLR_DIM}Aucune statistique disponible. La base est vide.{couleurs.CLR_RESET}")
        return

    faits = 0
    par_etat = dict.fromkeys(etats.ETATS, 0)
    passe_7_jours = reste_total = depassements = 0
    faits_aujourdhui = 0
    faits_7_jours = 0
    prio_counts = {"high": 0, "medium": 0, "low": 0}
    retards = 0
    aujourdhui = 0
    maintenant = datetime.now().date()
    tous_les_tags = []
    etapes_cochees = etapes_a_cocher = 0
    avec_etapes = False

    for t in taches:
        if t['etapes']:
            avec_etapes = True
            etapes_cochees += etapes.progression(t['etapes'])['faits']
            if t['statut'] == STATUT_A_FAIRE:
                etapes_a_cocher += len(etapes.ouvertes(t))
        par_etat[t['etat']] += 1
        passe_7_jours += temps.passe(t, maintenant - timedelta(days=6), maintenant)
        if t['statut'] == STATUT_A_FAIRE:
            reste_total += t.get('reste') or 0
            depassements += 1 if temps.depassement(t) else 0
        if t['etat'] == etats.ANNULEE:
            continue  # annulée : ni faite, ni charge, ni alerte (comptée dans `annulees`)
        if t['statut'] == STATUT_TERMINE:
            faits += 1
            # Rythme de complétion (les anciennes tâches sans date ne sont pas comptées)
            date_fin = _parse_date((t['date_terminee'] or "")[:10])
            if date_fin is not None:
                ecart = (maintenant - date_fin).days
                if ecart == 0: faits_aujourdhui += 1
                if 0 <= ecart < 7: faits_7_jours += 1
            continue  # Les tâches terminées n'entrent ni dans la charge ni dans les alertes

        # 'priorite' est déjà normalisée : pas de KeyError possible
        prio_counts[t['priorite']] += 1
        tous_les_tags.extend(t['tags'])

        date_obj = _parse_date(t['date_echeance'])
        if date_obj is not None:
            jours = (date_obj - maintenant).days
            if jours < 0: retards += 1
            elif jours == 0: aujourdhui += 1

    utiles = max(1, total - par_etat[etats.ANNULEE])      # la progression ne compte pas les annulées
    if fmt in ("json", "plain", "table"):
        top = Counter(tous_les_tags).most_common(3)
        mesures = [("total", "Tâches au total", total)]
        if avec_archive:
            mesures.append(("archivees", "dont archivées", len(archivees)))
        mesures += [("terminees", "Terminées", faits), ("pourcentage_termine", "Terminées (%)", int((faits / utiles) * 100)),
                    ("terminees_aujourdhui", "Terminées aujourd'hui", faits_aujourdhui),
                    ("terminees_7_jours", "Terminées sur 7 jours", faits_7_jours)]
        fermees = faits + par_etat[etats.ANNULEE]
        mesures += [("a_faire", "À faire (pas démarrées)", par_etat[etats.A_FAIRE]), ("en_cours", "En cours", par_etat[etats.EN_COURS]),
                    ("suspendues", "Suspendues", par_etat[etats.SUSPENDUE]), ("annulees", "Annulées", par_etat[etats.ANNULEE]),
                    ("pourcentage_annule", "Annulées (% des fermées)", int(par_etat[etats.ANNULEE] * 100 / fermees) if fermees else 0)]
        mesures += [(f"priorite_{p}", f"À faire, priorité {p}", prio_counts[p]) for p in PRIORITES[::-1]]
        mesures += [("en_retard", "En retard", retards), ("pour_aujourdhui", "Pour aujourd'hui", aujourdhui)]
        mesures += [("temps_passe_7_jours", "Temps passé sur 7 jours (min)", passe_7_jours), ("reste_total", "Reste à faire (min)", reste_total),
                    ("depassements", "Tâches ouvertes en dépassement", depassements)]
        if avec_etapes:                                           # absentes tant qu'aucune tâche n'a de checklist
            mesures += [("etapes_cochees", "Étapes cochées", etapes_cochees), ("etapes_a_cocher", "Étapes à cocher", etapes_a_cocher)]
        mesures += [(f"tag.{tg}", f"Tag #{tg}", c) for tg, c in top]
        if fmt == "json":
            print(json.dumps({cle: v for cle, _, v in mesures}, indent=2, ensure_ascii=False))
        elif fmt == "plain":
            imprimer_plain((cle, v) for cle, _, v in mesures)
        else:
            print(tableau(("INDICATEUR", "VALEUR"), [(lib, v) for _, lib, v in mesures]))
        return

    # Rendu de la barre de complétion horizontale
    pct_accompli = int((faits / utiles) * 100)
    barre_longueur = 20
    blocs_faits = int((faits / utiles) * barre_longueur)
    barre_str = f"{couleurs.CLR_DONE}{'█' * blocs_faits}{couleurs.CLR_RESET}{couleurs.CLR_DIM}{'░' * (barre_longueur - blocs_faits)}{couleurs.CLR_RESET}"

    print(f"\n {couleurs.CLR_CYAN}─── 📊 TABLEAU DE BORD DE VOS TÂCHES ───{couleurs.CLR_RESET}")
    print(f"  {couleurs.CLR_BOLD}Volume global :{couleurs.CLR_RESET} {total} tâche(s) au total"
          + (f" {couleurs.CLR_DIM}(dont {len(archivees)} archivée(s)){couleurs.CLR_RESET}" if avec_archive else ""))
    print(f"  {couleurs.CLR_BOLD}Progression   :{couleurs.CLR_RESET} [{barre_str}] {couleurs.CLR_BOLD}{pct_accompli}%{couleurs.CLR_RESET} terminées ({faits}/{total - par_etat[etats.ANNULEE]}{', hors annulées' if par_etat[etats.ANNULEE] else ''})")
    print(f"  {couleurs.CLR_BOLD}Rythme        :{couleurs.CLR_RESET} {couleurs.CLR_DONE}{faits_aujourdhui}{couleurs.CLR_RESET} terminée(s) aujourd'hui · {couleurs.CLR_DONE}{faits_7_jours}{couleurs.CLR_RESET} sur les 7 derniers jours")
    print(f"  {couleurs.CLR_BOLD}États         :{couleurs.CLR_RESET} {par_etat[etats.A_FAIRE]} à faire · {couleurs.CLR_TODO}▶ {par_etat[etats.EN_COURS]}{couleurs.CLR_RESET} en cours · "
          f"⏸ {par_etat[etats.SUSPENDUE]} suspendue(s) · {couleurs.CLR_DONE}✓ {faits}{couleurs.CLR_RESET} terminée(s) · {couleurs.CLR_DIM}✗ {par_etat[etats.ANNULEE]} annulée(s){couleurs.CLR_RESET}")
    if passe_7_jours or reste_total or depassements:
        print(f"  {couleurs.CLR_BOLD}Temps         :{couleurs.CLR_RESET} passé {temps.lisible(passe_7_jours)} sur 7 jours · reste à faire "
              f"{temps.lisible(reste_total)}" + (f" · {couleurs.CLR_DEL}{depassements} en dépassement{couleurs.CLR_RESET}" if depassements else ""))
    if avec_etapes:
        print(f"  {couleurs.CLR_BOLD}Étapes        :{couleurs.CLR_RESET} {couleurs.CLR_DONE}{etapes_cochees}{couleurs.CLR_RESET} cochée(s) · {etapes_a_cocher} à cocher sur les tâches à faire")

    print(f"\n  {couleurs.CLR_BOLD}{couleurs.CLR_TODO}📋 Charge active par Priorité :{couleurs.CLR_RESET}")
    for p in PRIORITES[::-1]:  # high, medium, low
        c = prio_counts[p]
        lbl = f"{couleurs.CLR_P_HIGH}HAUTE {couleurs.CLR_RESET}" if p == 'high' else f"{couleurs.CLR_P_MED}MOYENNE{couleurs.CLR_RESET}" if p == 'medium' else f"{couleurs.CLR_P_LOW}BASSE  {couleurs.CLR_RESET}"
        barre_p = '█' * c
        print(f"    - {lbl} : {couleurs.CLR_BOLD}{c}{couleurs.CLR_RESET} \t{couleurs.CLR_DIM}{barre_p}{couleurs.CLR_RESET}")

    print(f"\n  {couleurs.CLR_BOLD}{couleurs.CLR_TAG}🏷️  Top Tags actifs :{couleurs.CLR_RESET}")
    if tous_les_tags:
        top_tags = Counter(tous_les_tags).most_common(3)
        for tag, count in top_tags:
            print(f"    - {couleurs.CLR_TAG}#{tag}{couleurs.CLR_RESET} : {count} tâche(s)")
    else:
        print(f"    {couleurs.CLR_DIM}Aucun tag utilisé sur vos tâches actives.{couleurs.CLR_RESET}")

    print(f"\n  {couleurs.CLR_BOLD}{couleurs.CLR_DEL}🚨 Alertes & Échéances (Actives) :{couleurs.CLR_RESET}")
    print(f"    - En retard        : {couleurs.CLR_DEL}{couleurs.CLR_BOLD}{retards}{couleurs.CLR_RESET} tâche(s)")
    print(f"    - Pour aujourd'hui : {couleurs.CLR_P_HIGH}{couleurs.CLR_BOLD}{aujourdhui}{couleurs.CLR_RESET} tâche(s)")
    print(f" {couleurs.CLR_CYAN}────────────────────────────────────────{couleurs.CLR_RESET}\n")
