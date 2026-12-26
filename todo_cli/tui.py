"""TUI (curses) de todo-cli : `todo tui` — un client de l'API REST (`todo serve`), utilisable en SSH.

Séparation : `tui_modele.Etat` porte la logique (testée sans terminal) ; ce module ne contient que la mise en page (fonctions
pures `ligne_tache`, `lignes_fiche`, `lignes_agenda`, `lignes_stats`, elles aussi testées) et la boucle curses. Les appels
réseau tournent dans un fil : l'écran reste vivant (indicateur d'attente, redimensionnement) pendant que le serveur répond.
"""
import curses
import datetime
import locale
import sys
import textwrap
import threading
import time
import unicodedata

from . import reglages, sources, tui_raccourcis
from .client import ErreurClient, depuis_reglages
from .temps import lisible as duree
from .tui_modele import Etat, etat_de

# ---------------------------------------------------------------------- mise en page (fonctions pures)
def largeur(texte):
    """Largeur d'affichage en cellules (accents et caractères combinants gérés, CJK sur deux cellules)."""
    total = 0
    for c in texte:
        if unicodedata.combining(c):
            continue
        total += 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
    return total


def tronquer(texte, n):
    """Coupe à `n` cellules (… si trop long) ; chaînes sans retour à la ligne."""
    texte = " ".join(texte.split("\n"))
    if n <= 0:
        return ""
    if largeur(texte) <= n:
        return texte
    sortie, w = "", 0
    for c in texte:
        cw = largeur(c)
        if w + cw > n - 1:
            break
        sortie, w = sortie + c, w + cw
    return sortie + "…"


def ajuster(texte, n):
    """Tronque ou complète par des espaces pour occuper exactement `n` cellules."""
    texte = tronquer(texte, n)
    return texte + " " * (n - largeur(texte))


def ligne_tache(t, n, aujourdhui):
    """Segments (texte, style) d'une ligne de la liste, sur `n` cellules."""
    fait = t["statut"] != "A FAIRE"
    etat = etat_de(t)
    marque = {"done": "✓", "cancelled": "✗", "doing": "▶", "paused": "⏸"}.get(etat) or ("!" if t.get("bloquee_par") else " ")
    prio = {"high": "H", "medium": "M", "low": "L"}.get(t["priorite"], "?")
    echeance = t.get("date_echeance") or ""
    if fait:
        style_ech = "vert"
    elif echeance and echeance < aujourdhui:
        style_ech = "rouge"
    elif echeance == aujourdhui:
        style_ech = "jaune"
    else:
        style_ech = "normal"
    tags = " ".join("#" + x for x in t.get("tags", []))
    age = t.get("age_jours")                                      # présent dans la boîte de capture
    fixe = 2 + 2 + 9 + 11 + (4 if age is not None else 0)         # marque, priorité, id, échéance, âge
    etapes = t.get("etapes") or []
    suffixe = f" [{sum(1 for e in etapes if e['fait'])}/{len(etapes)}]" if etapes else ""
    notes, pieces = len(t.get("notes") or []), len(t.get("pieces_jointes") or [])
    indicateurs = (f" ✎{notes}" if notes else "") + (f" ⧉{pieces}" if pieces else "")       # notes, pièces jointes (glyphes sur une cellule)
    passe, estime = t.get("passe_minutes") or 0, t.get("estimation")
    temps_ = (f" ⏱{duree(passe)}" + (f"/{duree(estime)}" if estime else "")) if passe or estime else ""     # temps passé / estimé (4.65.0)
    if n - fixe - len(suffixe) - len(indicateurs) - len(temps_) < 12:     # écran étroit : le titre passe avant les indicateurs
        indicateurs = temps_ = ""
    reste = max(n - fixe - len(suffixe) - len(indicateurs) - len(temps_), 0)
    largeur_tags = min(largeur(tags), reste // 3) if tags else 0
    largeur_titre = max(reste - largeur_tags - (1 if largeur_tags else 0), 0)
    segments = [(marque + " ", "dim" if etat == "cancelled" else "vert" if fait else "cyan" if marque in ("▶", "⏸") else "jaune" if marque == "!" else "normal"),
                (prio + " ", "rouge" if prio == "H" and not fait else "dim" if prio == "L" else "normal"),
                (ajuster(t["id"][:8], 8) + " ", "dim"), (ajuster(echeance, 10) + " ", style_ech)]
    if age is not None:
        segments.append((ajuster(f"{age}j", 3) + " ", "jaune" if age >= 3 else "dim"))
    segments.append((ajuster(t["titre"], largeur_titre), "dim" if fait else "normal"))
    if suffixe:
        segments.append((suffixe, "vert" if all(e["fait"] for e in etapes) else "cyan"))
    if indicateurs:
        segments.append((indicateurs, "dim"))
    if temps_:
        segments.append((temps_, "rouge" if estime and passe > estime and not fait else "dim"))
    if largeur_tags:
        segments.append((" " + ajuster(tags, largeur_tags), "cyan"))
    return segments


def _paragraphe(texte, n, prefixe=""):
    sortie = []
    for ligne in str(texte).splitlines() or [""]:
        sortie += textwrap.wrap(ligne, max(n - len(prefixe), 10), initial_indent=prefixe, subsequent_indent=prefixe) or [prefixe.rstrip()]
    return sortie


def lignes_etapes(t, n, sel=None):
    """[(texte, style)] de la checklist : `sel` = index de l'étape sélectionnée (marquée ▸), None = aucune."""
    etapes = t.get("etapes") or []
    if not etapes:
        return []
    faits = sum(1 for e in etapes if e["fait"])
    L = [("", "normal"), (f"Étapes ({faits}/{len(etapes)})", "gras")]
    for i, e in enumerate(etapes):
        L.append((("▸ " if i == sel else "  ") + ("☑" if e["fait"] else "☐") + f" {i + 1:>2}  " + tronquer(e["texte"], max(n - 10, 10)),
                  "dim" if e["fait"] else "gras" if i == sel else "normal"))
    return L


def lignes_fiche(t, n, sel=None):
    """[(texte, style)] de la fiche d'une tâche ; `sel` : étape sélectionnée (voir `lignes_etapes`)."""
    L = [(x, "gras") for x in _paragraphe(t["titre"], n)] + [("", "normal")]
    etat = etat_de(t)
    suspendue = next((x["instant"] for x in reversed(t.get("transitions") or []) if x.get("vers") == "paused"), None)
    texte_etat = {"todo": "à faire", "doing": "en cours depuis " + (t.get("demarree") or "?"),
                  "paused": "suspendue" + (f" depuis {suspendue}" if suspendue else ""), "done": "terminée", "cancelled": "annulée"}[etat]
    L.append((f"État        {texte_etat}", "vert" if etat == "done" else "dim" if etat == "cancelled" else "cyan" if etat in ("doing", "paused") else "normal"))
    L.append((f"Priorité    {t['priorite']}", "rouge" if t["priorite"] == "high" else "normal"))
    L.append((f"Échéance    {t.get('date_echeance') or '—'}", "normal"))
    if t.get("date_debut"):
        L.append((f"Masquée     jusqu'au {t['date_debut']}", "dim"))
    if t.get("recurrence"):
        L.append((f"Récurrence  {t['recurrence']}", "normal"))
    L.append((f"Créée       {t.get('date_creation') or '—'}", "dim"))
    if t.get("source"):
        L.append((tronquer("Source      " + sources.libelle(t["source"]), n), "dim"))
    if t.get("date_terminee"):
        L.append((f"{'Annulée ' if etat == 'cancelled' else 'Terminée'}    {t['date_terminee']}", "dim"))
    passe, estime, reste = t.get("passe_minutes") or 0, t.get("estimation"), t.get("reste")
    if passe or estime or reste is not None:
        morceaux = ([f"estimé {duree(estime)}"] if estime else []) + [f"passé {duree(passe)}"] + ([f"reste {duree(reste)}"] if reste is not None else [])
        depasse = estime and passe > estime
        L.append(("Temps       " + " · ".join(morceaux) + (f" · dépassement {duree(passe - estime)}" if depasse else ""), "rouge" if depasse else "normal"))
    if t.get("tags"):
        L.append(("Tags        " + " ".join("#" + x for x in t["tags"]), "cyan"))
    if t.get("bloquee_par"):
        L.append(("Bloquée par " + ", ".join(b[:8] for b in t["bloquee_par"]), "jaune"))
    if t.get("suivante"):
        L.append((f"Suivante    {t['suivante'][:8]}", "dim"))
    L.append((f"Identifiant {t['id']}", "dim"))
    L += lignes_etapes(t, n, sel)
    if t.get("description"):
        L += [("", "normal"), ("Description", "gras")] + [(x, "normal") for x in _paragraphe(t["description"], n, "  ")]
    if t.get("temps"):
        L += [("", "normal"), (f"Temps passé ({len(t['temps'])} entrée{'s' if len(t['temps']) > 1 else ''})", "gras")]
        L += [(tronquer(f"  {x['date']}  {duree(x['minutes']):>6}  {x.get('note') or ''}", n), "normal") for x in t["temps"]]
    if t.get("notes"):
        L += [("", "normal"), (f"Notes ({len(t['notes'])})", "gras")]
        for note in t["notes"]:
            L.append((f"  {note.get('date', '')}" + (f" · {note['action']}" if note.get("action") not in (None, "note") else ""), "dim"))
            L += [(x, "normal") for x in _paragraphe(note.get("texte", ""), n, "    ")]
    if t.get("pieces_jointes"):
        L += [("", "normal"), (f"Pièces jointes ({len(t['pieces_jointes'])})", "gras")] + [("  " + str(p.get("nom", p) if isinstance(p, dict) else p), "normal") for p in t["pieces_jointes"]]
    return L


def lignes_historique(versions, sel, comparaison, n):
    """[(texte, style)] : versions (la plus récente d'abord, `▸` sur la sélection) puis sa comparaison avec l'état actuel."""
    L = [("Versions (la première est l'état actuel)", "gras")]
    for i, v in enumerate(versions):
        champs = ", ".join(v.get("champs") or []) or "(version initiale)"
        L.append((tronquer(("▸ " if i == sel else "  ") + f"v{v['n']}  {v.get('date') or '—'}  {v.get('origine') or '—'} · {v.get('commande') or '—'}  {champs}", n),
                  "cyan" if i == sel else "normal"))
    L.append(("", "normal"))
    if comparaison is None:
        L.append(("C'est l'état actuel de la tâche.", "dim"))
    elif not comparaison:
        L.append(("Même contenu que l'état actuel : rien à restaurer.", "dim"))
    else:
        L.append((f"Version {versions[sel]['n']} → état actuel", "gras"))
        for champ, avant, apres in comparaison:
            L.append((tronquer(f"  {champ:<16} {avant} → {apres}", n), "normal"))
    return L


def lignes_agenda(ag, n, aujourdhui=""):
    L = [(f"Agenda {ag['debut']} → {ag['fin']}", "gras"), ("", "normal")]
    if ag.get("en_retard"):
        L.append((f"En retard ({len(ag['en_retard'])})", "rouge"))
        L += [("  " + tronquer(f"{t['date_echeance']}  {t['titre']}", n - 2), "rouge") for t in ag["en_retard"]]
        L.append(("", "normal"))
    for jour in ag.get("jours", []):
        if jour["taches"]:
            charge = f"  · {duree(jour['reste_minutes'])} à faire" if jour.get("reste_minutes") else ""
            L.append((jour["date"] + ("  (aujourd'hui)" if jour["date"] == aujourdhui else "") + charge, "jaune" if jour["date"] == aujourdhui else "gras"))
            L += [("  " + tronquer(f"{ {'doing': '▶', 'paused': '⏸'}.get(etat_de(t), ' ')} {t['priorite'][0].upper()} {t['titre']}"
                                   + (f"  [reste {duree(t['reste'])}]" if t.get("reste") else ""), n - 2), "normal") for t in jour["taches"]]
    if len(L) == 2:
        L.append(("Rien de prévu sur cette période.", "dim"))
    L += [("", "normal"), (f"{ag.get('plus_tard', 0)} plus tard · {ag.get('sans_echeance', 0)} sans échéance", "dim")]
    return L


def lignes_stats(s, n):
    L = [("Statistiques", "gras"), ("", "normal")]
    for libelle, cle in (("Total", "total"), ("Terminées", "terminees"), ("Avancement %", "pourcentage_termine"), ("En retard", "en_retard"),
                         ("Pour aujourd'hui", "pour_aujourdhui"), ("Terminées aujourd'hui", "terminees_aujourdhui"),
                         ("Terminées sur 7 jours", "terminees_7_jours"), ("Priorité haute", "priorite_high"),
                         ("Priorité moyenne", "priorite_medium"), ("Priorité basse", "priorite_low"),
                         ("En cours", "en_cours"), ("Suspendues", "suspendues"), ("Annulées", "annulees"),
                         ("Temps passé (7 jours)", "temps_passe_7_jours"), ("Reste à faire", "reste_total"), ("En dépassement", "depassements")):
        valeur = duree(s.get(cle, 0)) if cle in ("temps_passe_7_jours", "reste_total") else s.get(cle, 0)
        L.append((f"  {libelle:<24}{valeur}", "rouge" if cle in ("en_retard", "depassements") and s.get(cle) else "normal"))
    tags = sorted(((k[4:], v) for k, v in s.items() if k.startswith("tag.")), key=lambda x: -x[1])
    if tags:
        L += [("", "normal"), ("Tags", "gras")] + [(f"  #{k:<22}{v}", "cyan") for k, v in tags]
    return L


def lignes_aide(ecran, n):
    """[(texte, style)] de la page d'aide d'un écran, mise en page sur `n` cellules (contenu : `tui_raccourcis.lignes_aide`)."""
    colonne = 18
    L = []
    for touches, libelle, titre in tui_raccourcis.lignes_aide(ecran):
        if titre:
            L += [(x, "gras") for x in _paragraphe(touches, n)]
        elif not libelle:
            L += [(x, "dim") for x in _paragraphe(touches, n)] if touches else [("", "normal")]
        else:
            suite = textwrap.wrap(libelle, max(n - colonne - 2, 20)) or [""]
            if largeur(touches) > colonne:                   # touches trop longues : seules sur leur ligne
                L.append(("  " + touches, "normal"))
                L += [(" " * (colonne + 2) + x, "normal") for x in suite]
            else:
                L.append(("  " + touches + " " * (colonne - largeur(touches)) + suite[0], "normal"))
                L += [(" " * (colonne + 2) + x, "normal") for x in suite[1:]]
    return L


def fenetre(total, sel, visibles):
    """Partie visible d'une liste à sélection : (haut, nombre affiché, nombre au-dessus, nombre en dessous).

    Quand tout ne tient pas, une ligne en haut et/ou en bas sert d'indicateur (« ↑ 12 au-dessus ») ; la sélection reste visible, au
    milieu de l'écran quand c'est possible."""
    if total <= visibles:
        return 0, total, 0, 0
    trouve = None
    for dessus in (0, 1):
        for dessous in (0, 1):
            place = max(visibles - dessus - dessous, 1)
            haut = max(0, min(sel - place // 2, total - place))
            if (haut > 0) == bool(dessus) and (haut + place < total) == bool(dessous):
                return haut, place, haut, total - haut - place
            trouve = haut, place, haut, total - haut - place
    return trouve


def fenetre_lignes(total, defilement, visibles):
    """Partie visible d'un texte qu'on fait défiler : (défilement ramené dans les bornes, lignes affichées, au-dessus, en dessous)."""
    if total <= visibles:
        return 0, total, 0, 0
    defilement = max(0, min(defilement, total - visibles + 1))   # dernière position : indicateur du haut et fin du texte
    place = visibles - (1 if defilement else 0)
    if defilement + place < total:
        place -= 1
    return defilement, place, defilement, total - defilement - place


def pluriel(n, mot):
    return f"{n} {mot}{'s' if n > 1 else ''}"


def nom_touche(c):
    """Nom (celui de `tui_raccourcis`) d'une touche lue par `get_wch()` : caractère, ou code curses des touches spéciales."""
    if isinstance(c, int):
        return {curses.KEY_DOWN: "↓", curses.KEY_UP: "↑", curses.KEY_LEFT: "←", curses.KEY_RIGHT: "→", curses.KEY_NPAGE: "PgDn",
                curses.KEY_PPAGE: "PgUp", curses.KEY_HOME: "Home", curses.KEY_END: "End", curses.KEY_ENTER: "Entrée"}.get(c, "")
    return {"\n": "Entrée", "\r": "Entrée", "\x1b": "Esc", " ": "Espace"}.get(c, c)


# ---------------------------------------------------------------------- écran curses
class Ecran:
    def __init__(self, scr, etat):
        self.scr, self.etat = scr, etat
        self.client = etat.client
        self.delai_ecran = 400                               # ms : la boucle se réveille pour voir si la liste a changé ailleurs
        self.changement = threading.Event()                  # levé par le fil de surveillance (flux SSE)
        self.arret = threading.Event()
        self.surveille = (False, None)
        self.fin_travail = 0.0                               # fin du dernier appel au serveur fait par la TUI elle-même
        self.mode = "liste"                                  # liste | fiche | page | aide
        self.defilement = 0                                  # fiche et pages
        self.page = []                                       # lignes (texte, style) d'une page agenda / stats / aide
        self.titre_page = ""
        self.attente = ""
        self.suivre_etape = False                            # fiche : faire défiler jusqu'à l'étape sélectionnée
        self.mode_avant, self.defilement_avant = "liste", 0  # écran d'où l'aide a été ouverte
        self.styles = {}
        self.demarrer_curses()

    def demarrer_curses(self):
        curses.curs_set(0)
        self.scr.keypad(True)
        base = {"normal": 0, "gras": curses.A_BOLD, "dim": curses.A_DIM}
        if curses.has_colors():
            curses.start_color()
            try:
                curses.use_default_colors()
                fond = -1
            except curses.error:
                fond = curses.COLOR_BLACK
            for i, c in enumerate((curses.COLOR_RED, curses.COLOR_YELLOW, curses.COLOR_GREEN, curses.COLOR_CYAN), 1):
                curses.init_pair(i, c, fond)
            base.update({"rouge": curses.color_pair(1), "jaune": curses.color_pair(2), "vert": curses.color_pair(3),
                         "cyan": curses.color_pair(4)})
        else:
            base.update({"rouge": curses.A_BOLD, "jaune": curses.A_BOLD, "vert": 0, "cyan": 0})
        self.styles = base

    # ------------------------------------------------------------------ primitives
    def ecrire(self, y, x, texte, attr=0):
        h, w = self.scr.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        texte = tronquer(texte, w - x - (1 if y == h - 1 else 0)) if largeur(texte) > w - x else texte
        try:
            self.scr.addstr(y, x, texte, attr)
        except curses.error:
            pass

    def segments(self, y, x, segments, extra=0):
        for texte, style in segments:
            self.ecrire(y, x, texte, self.styles.get(style, 0) | extra)
            x += largeur(texte)

    def attendre(self, fonction):
        """Exécute `fonction` dans un fil ; l'écran continue de tourner (indicateur) jusqu'à la réponse du serveur."""
        resultat = {}

        def travail():
            try:
                resultat["valeur"] = fonction()
            except BaseException as e:                       # noqa: BLE001 : remonté dans le fil principal
                resultat["erreur"] = e
        fil = threading.Thread(target=travail, daemon=True)
        fil.start()
        self.scr.timeout(80)
        tour = 0
        try:
            while fil.is_alive():
                self.attente = "Patientez " + "|/-\\"[tour % 4]
                self.dessiner()
                tour += 1
                self.scr.getch()                             # consomme (et ignore) les touches pendant l'attente
        finally:
            self.fin_travail = time.monotonic()
            self.scr.timeout(self.delai_ecran)
            self.attente = ""
            curses.flushinp()
        if "erreur" in resultat:
            raise resultat["erreur"]
        return resultat.get("valeur")

    # ------------------------------------------------------------------ dessin
    def dessiner(self):
        s, e = self.scr, self.etat
        s.erase()
        h, w = s.getmaxyx()
        if h < 6 or w < 30:
            self.ecrire(0, 0, "Terminal trop petit")
            s.refresh()
            return
        titre = {"liste": f" todo · {e.nom_projet()} · {e.libelle_filtres()} · {self.compte_taches()}",
                 "fiche": f" todo · {e.nom_projet()} · fiche", "page": f" todo · {self.titre_page}",
                 "aide": f" todo · {self.titre_page}", "historique": f" todo · {e.nom_projet()} · historique"}[self.mode]
        s.attron(curses.A_REVERSE)
        self.ecrire(0, 0, ajuster(titre, w))
        s.attroff(curses.A_REVERSE)
        if self.mode == "liste":
            self.dessiner_liste(h, w)
        else:
            if self.mode == "historique":
                lignes = lignes_historique(e.versions, e.version_sel, e.comparer_version(), w - 2)
            else:
                lignes = lignes_fiche(e.fiche, w - 2, e.etape) if self.mode == "fiche" and e.fiche else self.page
            visibles = h - 3
            if self.suivre_etape and self.mode == "fiche":      # garde l'étape sélectionnée à l'écran (indicateurs compris)
                self.suivre_etape = False
                y = next((i for i, (texte, _) in enumerate(lignes) if texte.startswith("▸")), None)
                if y is not None:
                    self.defilement = min(max(self.defilement, y - (visibles - 2) + 1), y)
            self.defilement, place, dessus, dessous = fenetre_lignes(len(lignes), self.defilement, visibles)
            y = 1
            if dessus:
                self.ecrire(y, 1, f"↑ {pluriel(dessus, 'ligne')} au-dessus", self.styles["dim"])
                y += 1
            for i, (texte, style) in enumerate(lignes[self.defilement:self.defilement + place]):
                self.ecrire(y + i, 1, texte, self.styles.get(style, 0))
            if dessous:
                self.ecrire(y + place, 1, f"↓ {pluriel(dessous, 'ligne')} en dessous", self.styles["dim"])
        niveau, texte = e.message
        if self.attente:
            niveau, texte = "info", self.attente
        style = {"erreur": "rouge", "ok": "vert", "info": "jaune"}.get(niveau, "normal")
        self.ecrire(h - 2, 0, ajuster(" " + texte, w), self.styles[style])
        self.ecrire(h - 1, 0, " " + tui_raccourcis.barre(self.mode, w - 2), self.styles["dim"])
        s.refresh()

    def dessiner_liste(self, h, w):
        e = self.etat
        visibles = h - 3
        if not e.taches:
            self.ecrire(2, 2, "Boîte vide : rien à trier (i : capturer · I : retour aux tâches)." if e.boite
                        else "Aucune tâche (a : ajouter · c : réinitialiser les filtres).", self.styles["dim"])
            return
        haut, place, dessus, dessous = fenetre(len(e.taches), e.sel, visibles)
        aujourdhui = datetime.date.today().isoformat()
        y0 = 1
        if dessus:
            self.ecrire(y0, 2, f"↑ {dessus} au-dessus", self.styles["dim"])
            y0 += 1
        for i, t in enumerate(e.taches[haut:haut + place]):
            y = y0 + i
            choisi = haut + i == e.sel
            if choisi:
                self.ecrire(y, 0, " " * (w - 1), curses.A_REVERSE)
            self.segments(y, 1, ligne_tache(t, w - 2, aujourdhui), curses.A_REVERSE if choisi else 0)
        if dessous:
            reste = e.reste()
            self.ecrire(y0 + place, 2, f"↓ {dessous} en dessous" + (f" · {reste} pas encore chargée{'s' if reste > 1 else ''}" if reste else ""),
                        self.styles["dim"])

    # ------------------------------------------------------------------ saisie
    def lire_touche(self):
        """Attend une touche. L'écran a un délai (`delai_ecran`) pour suivre les changements faits ailleurs : sans touche dans
        ce délai, `get_wch()` lève `curses.error` (« no input »). Ici, on attend l'utilisateur : on redemande, sans fin."""
        while True:
            try:
                return self.scr.get_wch()
            except curses.error:
                continue

    def saisir(self, invite, initial=""):
        """Ligne de saisie en bas de l'écran (édition au curseur, Entrée valide, Échap annule) -> texte | None."""
        texte, pos = list(initial), len(initial)
        curses.curs_set(1)
        try:
            while True:
                h, w = self.scr.getmaxyx()
                place = max(w - largeur(invite) - 3, 5)
                debut = max(0, pos - place + 1)
                self.dessiner()
                self.ecrire(h - 2, 0, ajuster(" " + invite + "".join(texte)[debut:debut + place], w), curses.A_BOLD)
                self.scr.move(h - 2, min(1 + largeur(invite) + largeur("".join(texte[debut:pos])), w - 1))
                self.scr.refresh()
                try:
                    c = self.lire_touche()
                except KeyboardInterrupt:
                    return None
                if c == curses.KEY_RESIZE:
                    continue
                if c in ("\n", "\r", curses.KEY_ENTER):
                    return "".join(texte)
                if c == "\x1b":
                    return None
                if c in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                    if pos:
                        del texte[pos - 1]
                        pos -= 1
                elif c == curses.KEY_DC:
                    if pos < len(texte):
                        del texte[pos]
                elif c == curses.KEY_LEFT:
                    pos = max(0, pos - 1)
                elif c == curses.KEY_RIGHT:
                    pos = min(len(texte), pos + 1)
                elif c in (curses.KEY_HOME, "\x01"):
                    pos = 0
                elif c in (curses.KEY_END, "\x05"):
                    pos = len(texte)
                elif c == "\x15":                              # Ctrl-U
                    texte, pos = [], 0
                elif isinstance(c, str) and c.isprintable():
                    texte.insert(pos, c)
                    pos += 1
        finally:
            curses.curs_set(0)

    def confirmer(self, question):
        self.etat.dire(question + " (o/N)", "info")
        self.dessiner()
        c = self.lire_touche()
        while c == curses.KEY_RESIZE:
            self.dessiner()
            c = self.lire_touche()
        self.etat.message = ("", "")
        return isinstance(c, str) and c.lower() in ("o", "y")

    def choisir(self, titre, options):
        """Menu plein écran (↑↓, Entrée, Échap) -> option | None."""
        i = 0
        while True:
            h, w = self.scr.getmaxyx()
            self.scr.erase()
            self.scr.attron(curses.A_REVERSE)
            self.ecrire(0, 0, ajuster(" " + titre, w))
            self.scr.attroff(curses.A_REVERSE)
            visibles = h - 3
            haut = max(0, min(i - visibles // 2, len(options) - visibles))
            for k, o in enumerate(options[haut:haut + visibles]):
                self.ecrire(1 + k, 2, o, curses.A_REVERSE if haut + k == i else 0)
            self.ecrire(h - 1, 0, " ↑↓ choisir · Entrée valider · Échap annuler", self.styles["dim"])
            self.scr.refresh()
            c = self.lire_touche()
            if c in (curses.KEY_UP, "k"):
                i = max(0, i - 1)
            elif c in (curses.KEY_DOWN, "j"):
                i = min(len(options) - 1, i + 1)
            elif c in ("\n", "\r", curses.KEY_ENTER):
                return options[i]
            elif c in ("\x1b", "q"):
                return None

    # ------------------------------------------------------------------ actions
    def faire(self, fonction, *args):
        return self.attendre(lambda: fonction(*args))

    def charger(self):
        self.faire(self.etat.charger)

    def compte_taches(self):
        e = self.etat
        if e.reste():
            return f"{len(e.taches)} sur {e.total} tâches"
        return f"{len(e.taches)} tâche(s)"

    def suite_si_besoin(self):
        """Charge le bloc suivant quand la sélection approche de la fin de ce qui est chargé."""
        if self.etat.besoin_suite():
            self.faire(self.etat.charger_suite)

    def tache_cible(self):
        return self.etat.fiche or self.etat.courante()

    def ouvrir_page(self, titre, lignes):
        self.mode, self.titre_page, self.page, self.defilement = "page", titre, lignes, 0

    # ------------------------------------------------------------------ touches (table : tui_raccourcis)
    def touche(self, c):
        """Exécute la touche `c` d'après la table des raccourcis de l'écran courant ; False = quitter la TUI."""
        r = tui_raccourcis.trouver(self.mode, nom_touche(c))
        if r is None:
            return True
        resultat = getattr(self, "a_" + r.action)()
        if self.mode == "fiche" and not self.etat.fiche:     # fiche fermée par un déplacement ou une suppression
            self.mode = "liste"
        return resultat is not False

    def hauteur_utile(self):
        """Lignes disponibles entre le titre et les deux lignes du bas."""
        return max(self.scr.getmaxyx()[0] - 3, 1)

    # --- liste : navigation
    def a_bas(self):
        self.etat.bouger(1)
        self.suite_si_besoin()

    def a_haut(self):
        self.etat.bouger(-1)

    def a_demi_bas(self):
        self.etat.bouger(max(1, self.hauteur_utile() // 2))
        self.suite_si_besoin()

    def a_demi_haut(self):
        self.etat.bouger(-max(1, self.hauteur_utile() // 2))

    def a_page_bas(self):
        self.etat.bouger(max(1, self.hauteur_utile() - 1))
        self.suite_si_besoin()

    def a_page_haut(self):
        self.etat.bouger(-max(1, self.hauteur_utile() - 1))

    def a_debut(self):
        self.etat.aller(False)

    def a_fin(self):
        self.faire(self.etat.aller, True)

    def a_ouvrir(self):
        if self.etat.courante() and self.faire(self.etat.ouvrir_fiche):
            self.mode, self.defilement = "fiche", 0

    # --- liste : ajouter, filtrer, autres pages
    def a_ajouter(self):
        titre = self.saisir("Nouvelle tâche : ")
        if titre is not None:
            self.faire(self.etat.ajouter, titre)

    def a_capturer(self):
        texte = self.saisir("Capturer (une idée à trier plus tard) : ")
        if texte is not None:
            self.faire(self.etat.capturer, texte)

    def a_boite(self):
        self.faire(self.etat.basculer_boite)

    def a_recharger(self):
        self.charger()
        self.etat.dire("Liste rechargée.", "info")

    def a_chercher(self):
        texte = self.saisir("Rechercher : ", self.etat.recherche)
        if texte is not None:
            self.faire(self.etat.definir_recherche, texte)

    def a_filtrer_tag(self):
        texte = self.saisir("Tag : ", self.etat.tag)
        if texte is not None:
            self.faire(self.etat.definir_tag, texte)

    def a_filtrer_statut(self):
        self.faire(self.etat.cycler_statut)

    def a_filtrer_priorite(self):
        self.faire(self.etat.cycler_prio)

    def a_trier_liste(self):
        self.faire(self.etat.cycler_tri)

    def a_reinitialiser(self):
        self.faire(self.etat.reinitialiser_filtres)

    def a_projet(self):
        e = self.etat
        noms = [p["projet"] + f"  ({p['a_faire']} à faire)" + (f" {p['description']}" if p.get("description") else "") for p in e.projets]
        choix = self.choisir("Projet", noms) if noms else None
        if choix:
            self.faire(e.changer_projet, choix.split("  (")[0])

    def a_agenda(self):
        ag = self.faire(self.etat.agenda, 7)
        if ag:
            self.ouvrir_page("agenda", lignes_agenda(ag, self.scr.getmaxyx()[1] - 2, datetime.date.today().isoformat()))

    def a_statistiques(self):
        st = self.faire(self.etat.stats)
        if st:
            self.ouvrir_page("statistiques", lignes_stats(st, self.scr.getmaxyx()[1] - 2))

    def a_quitter(self):
        return False

    # --- liste et fiche : agir sur la tâche
    def a_terminer(self):
        e = self.etat
        if not self.faire(e.basculer_termine) and e.refus_etapes and self.confirmer("Des étapes restent à cocher. Terminer quand même ?"):
            self.faire(e.basculer_termine, True)

    def a_demarrer(self):
        self.faire(self.etat.basculer_demarrage)

    def a_arreter(self):
        if self.tache_cible():
            self.faire(self.etat.annuler_demarrage)

    def a_annuler_tache(self):
        t = self.tache_cible()
        if not t:
            return
        if etat_de(t) in ("done", "cancelled"):
            self.etat.dire("Tâche déjà fermée.", "info")
        elif self.confirmer(f"Annuler « {tronquer(t['titre'], 40)} » (fermée sans être faite) ?"):
            motif = self.saisir("Motif (facultatif) : ")
            if motif is not None:
                self.faire(self.etat.annuler_tache, motif)

    def a_noter_temps(self):
        if not self.tache_cible():
            return
        temps_passe = self.saisir("Temps passé (45m, 1h30) : ")
        if temps_passe and temps_passe.strip():
            note = self.saisir("Ce qui a été fait (facultatif) : ")
            if note is not None:
                reste = self.saisir("Nouveau reste à faire (vide = inchangé) : ")
                if reste is not None:
                    self.faire(self.etat.noter_temps, temps_passe, note, reste)

    def a_saisir_reste(self):
        t = self.tache_cible()
        if not t:
            return
        actuel = t.get("reste")
        reste = self.saisir("Reste à faire (45m, 2h, 0m) : ", duree(actuel) if actuel is not None else "")
        if reste and reste.strip():
            self.faire(self.etat.saisir_reste, reste)

    def a_reporter(self):
        if not self.tache_cible():
            return
        to = self.saisir("Reporter à (date) : ")
        if to and to.strip():
            self.faire(self.etat.action, "postpone", {"to": to.strip()})

    def a_deplacer(self):
        e = self.etat
        if not self.tache_cible():
            return
        autres = [p["projet"] for p in e.projets if p["projet"] != e.nom_projet()]
        if not autres:
            e.dire("Aucun autre projet.", "info")
            return
        cible = self.choisir("Déplacer vers le projet…", autres)
        if cible:
            self.faire(e.action, "move", {"to": cible})

    def a_supprimer(self):
        t = self.tache_cible()
        if t and self.confirmer(f"Supprimer « {tronquer(t['titre'], 40)} » ?"):
            self.faire(self.etat.supprimer)
            if not self.etat.fiche:
                self.mode = "liste"

    def a_trier(self):
        if self.tache_cible():
            self.faire(self.etat.trier)

    def a_modifier_titre(self):
        t = self.tache_cible()
        if not t:
            return
        titre = self.saisir("Titre : ", t["titre"])
        if titre is not None and titre.strip() and titre != t["titre"]:
            self.faire(self.etat.modifier, {"titre": titre.strip()})

    def a_noter(self):
        if not self.tache_cible():
            return
        texte = self.saisir("Note : ")
        if texte is not None:
            self.faire(self.etat.noter, texte)

    def a_changer_priorite(self):
        if self.tache_cible():
            self.faire(self.etat.changer_priorite)

    # --- fiche : champs
    def _modifier_champ(self, invite, champ, vide=None):
        """Saisie d'un champ de la fiche, pré-remplie ; n'écrit que si la valeur change (`vide` : valeur envoyée pour un texte vide)."""
        actuel = self.etat.fiche.get(champ) or ""
        texte = self.saisir(invite, actuel)
        if texte is not None and texte.strip() != actuel.strip():
            self.faire(self.etat.modifier, {champ: texte.strip() or vide})

    def a_modifier_description(self):
        t = self.etat.fiche
        texte = self.saisir("Description : ", t.get("description", ""))
        if texte is not None and texte != t.get("description", ""):
            self.faire(self.etat.modifier, {"description": texte})

    def a_modifier_echeance(self):
        self._modifier_champ("Échéance (vide = aucune) : ", "date_echeance")

    def a_modifier_debut(self):
        self._modifier_champ("Masquée jusqu'au (vide = aucune date de début) : ", "date_debut")

    def a_modifier_tags(self):
        texte = self.saisir("Tags (séparés par des virgules) : ", ", ".join(self.etat.fiche.get("tags", [])))
        if texte is not None:
            self.faire(self.etat.modifier, {"tags": [x.strip() for x in texte.split(",") if x.strip()]})

    def a_modifier_estimation(self):
        t = self.etat.fiche
        actuel = duree(t.get("estimation")) if t.get("estimation") else ""
        texte = self.saisir("Temps estimé (45m, 2h, 1h30 ; vide = aucun) : ", actuel)
        if texte is not None and texte.strip() != actuel:
            self.faire(self.etat.estimer, texte)

    def a_relire_fiche(self):
        self.faire(self.etat.ouvrir_fiche, self.etat.fiche["id"])

    def a_historique(self):
        if self.faire(self.etat.ouvrir_historique):
            self.mode, self.defilement = "historique", 0

    def a_retour_liste(self):
        if self.etat.fiche:
            self.etat.fermer_fiche()
        self.mode = "liste"

    # --- fiche : étapes
    def a_etape_precedente(self):
        self.etat.bouger_etape(-1)
        self.suivre_etape = True

    def a_etape_suivante(self):
        self.etat.bouger_etape(1)
        self.suivre_etape = True

    def a_cocher_etape(self):
        self.faire(self.etat.basculer_etape)
        self.suivre_etape = True

    def a_ajouter_etape(self):
        if len(self.etat.etapes()) >= 20:
            self.etat.dire("Limite atteinte : 20 étapes par tâche.", "info")
            return
        texte = self.saisir("Nouvelle étape : ")
        if texte is not None:
            self.faire(self.etat.ajouter_etape, texte)
            self.suivre_etape = True

    def a_modifier_etape(self):
        e = self.etat
        if e.etapes():
            texte = self.saisir("Texte de l'étape : ", e.etapes()[e.etape]["texte"])
            if texte is not None and texte != e.etapes()[e.etape]["texte"]:
                self.faire(e.modifier_etape, texte)

    def a_monter_etape(self):
        self.faire(self.etat.deplacer_etape, -1)
        self.suivre_etape = True

    def a_descendre_etape(self):
        self.faire(self.etat.deplacer_etape, 1)
        self.suivre_etape = True

    def a_supprimer_etape(self):
        e = self.etat
        if e.etapes() and self.confirmer(f"Supprimer l'étape « {tronquer(e.etapes()[e.etape]['texte'], 40)} » ?"):
            self.faire(e.supprimer_etape)

    # --- historique
    def a_version_suivante(self):
        self.etat.bouger_version(1)

    def a_version_precedente(self):
        self.etat.bouger_version(-1)

    def a_restaurer(self):
        e = self.etat
        v = e.version_choisie()
        if e.version_sel == 0:
            e.dire("Choisissez une version antérieure à l'état actuel.", "info")
        elif v and self.confirmer(f"Restaurer la version {v['n']} ?") and self.faire(e.restaurer_version):
            self.mode = "fiche"

    def a_retour_fiche(self):
        self.mode = "fiche"

    # --- fiche, pages et aide : défilement
    def a_defiler_bas(self):
        self.defilement += 1

    def a_defiler_haut(self):
        self.defilement = max(0, self.defilement - 1)

    def a_defiler_demi_bas(self):
        self.defilement += max(1, self.hauteur_utile() // 2)

    def a_defiler_demi_haut(self):
        self.defilement = max(0, self.defilement - max(1, self.hauteur_utile() // 2))

    def a_defiler_page_bas(self):
        self.defilement += max(1, self.hauteur_utile() - 1)

    def a_defiler_page_haut(self):
        self.defilement = max(0, self.defilement - max(1, self.hauteur_utile() - 1))

    def a_defiler_debut(self):
        self.defilement = 0

    def a_defiler_fin(self):
        self.defilement = 10 ** 9                            # ramené à la dernière position possible au dessin

    # --- aide
    def a_aide(self):
        """Ouvre l'aide de l'écran courant (générée depuis la table des raccourcis)."""
        self.mode_avant, self.defilement_avant = self.mode, self.defilement
        titre = "aide · " + tui_raccourcis.NOMS_ECRANS[self.mode]
        self.ouvrir_page(titre, lignes_aide(self.mode, self.scr.getmaxyx()[1] - 2))
        self.mode = "aide"

    def a_fermer_aide(self):
        self.mode, self.defilement = self.mode_avant or "liste", self.defilement_avant

    # ------------------------------------------------------------------ mises à jour en direct
    def surveiller(self):
        """(Re)lance la surveillance du journal des changements du projet affiché (flux SSE) dans un fil de fond."""
        if self.surveille == (True, self.etat.projet):
            return
        self.arret.set()                                     # l'ancien fil s'arrête au prochain message du serveur
        self.arret = arret = threading.Event()
        self.surveille = (True, self.etat.projet)
        projet = self.etat.projet

        def travail():
            try:
                for _ in self.client.suivre_changements("now", projet=projet, arret=arret):
                    if arret.is_set():
                        return
                    self.changement.set()
            except Exception:                                # noqa: BLE001 : serveur sans journal, trop de flux, jeton… : la TUI reste utilisable sans
                pass
        threading.Thread(target=travail, daemon=True).start()

    def actualiser_si_besoin(self):
        """Recharge la liste si un autre client (web, CLI, API) l'a modifiée ; seulement quand on regarde la liste."""
        if self.mode == "liste" and self.changement.is_set() and not self.etat.boite:
            propre = time.monotonic() - self.fin_travail < 1.5     # sans doute l'écho de notre propre écriture : recharger sans le dire
            self.changement.clear()
            self.etat.charger()                              # direct, sans `faire` : celui-ci avale les touches tapées pendant l'attente
            self.fin_travail = time.monotonic()
            if not propre:
                self.etat.dire("Liste mise à jour (modifiée ailleurs)", "info")

    def boucle(self):
        self.charger()
        self.surveiller()
        self.scr.timeout(self.delai_ecran)
        while True:
            self.surveiller()
            self.actualiser_si_besoin()
            self.dessiner()
            try:
                c = self.scr.get_wch()
            except KeyboardInterrupt:
                return
            except curses.error:
                continue
            if c == curses.KEY_RESIZE:
                continue
            self.etat.message = ("", "")
            try:
                if not self.touche(c):
                    return
            except ErreurClient as e:
                self.etat.dire(e.message, "erreur")


def lancer(url=None, projet=None):
    """Point d'entrée de `todo tui` ; retourne un code de sortie."""
    try:
        client = depuis_reglages(url)
    except (RuntimeError, ValueError) as e:
        print(f" ❌ Erreur : {e}", file=sys.stderr)
        return 1
    try:
        client.projets()                                      # joignable ? jeton accepté ?
    except ErreurClient as e:
        aide = " (vérifiez le jeton)" if e.statut == 401 else " (le serveur tourne-t-il ? `todo serve`)" if e.statut == 0 else ""
        print(f" ❌ {client.base} : {e.message}{aide}", file=sys.stderr)
        return 1
    if not sys.stdout.isatty() or not sys.stdin.isatty():
        print(" ❌ Erreur : la TUI demande un terminal interactif.", file=sys.stderr)
        return 1
    locale.setlocale(locale.LC_ALL, "")

    def corps(scr):
        Ecran(scr, Etat(client, projet, bloc=reglages.obtenir("tui", "chunk"))).boucle()
    curses.wrapper(corps)
    return 0
