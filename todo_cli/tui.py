"""TUI (curses) de todo-cli : `todo tui` — un client de l'API REST (`todo serve`), utilisable en SSH.

Séparation : `tui_modele.Etat` porte la logique (testée sans terminal) ; ce module ne contient que la mise en page (fonctions
pures `ligne_tache`, `lignes_fiche`, `lignes_agenda`, `lignes_stats`, elles aussi testées) et la boucle curses. Les appels
réseau tournent dans un fil : l'écran reste vivant (indicateur d'attente, redimensionnement) pendant que le serveur répond.
"""
import curses
import datetime
import locale
import os
import shlex
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unicodedata

from . import reglages, sources, texte_riche, tui_raccourcis
from .client import ErreurClient, depuis_reglages
from .temps import lisible as duree
from .tui_modele import (ACTIONS_LOT, BLOCAGES, ECHEANCES, GROUPES, LIBELLES_BLOCAGE, LIBELLES_COLONNE, LIBELLES_ECHEANCE, LIBELLES_PRIO, LIBELLES_STATUT,
                         STATUTS, Etat, colonnes_tableau, etat_de, expliquer, groupe_echeance)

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


class LigneRiche(str):
    """Ligne de la fiche mise en forme (4.88.0) : une chaîne ordinaire (le texte sans la syntaxe Markdown, pour les tests
    et tout ce qui ne lit que le texte), qui porte aussi ses `morceaux` (texte_riche.Morceau : styles et liens) pour le
    dessin."""
    __slots__ = ("morceaux",)

    def __new__(cls, morceaux):
        objet = super().__new__(cls, "".join(p.texte for p in morceaux))
        objet.morceaux = list(morceaux)
        return objet


def riche_tronque(prefixe, morceaux, n):
    """LigneRiche de `prefixe` (texte simple) suivi de `morceaux`, coupée à `n` cellules (… à la fin si trop longue)."""
    sortie, place = [texte_riche.Morceau(prefixe)] if prefixe else [], n - largeur(prefixe)
    for p in morceaux:
        if place <= 0:
            break
        if largeur(p.texte) <= place:
            sortie.append(p)
            place -= largeur(p.texte)
            continue
        coupe = tronquer(p.texte, place)
        sortie.append(texte_riche.Morceau(coupe, p.styles, p.url))
        place = 0
    return LigneRiche(sortie)


def _paragraphe_riche(texte, n, prefixe=""):
    """Lignes (LigneRiche) d'un texte en Markdown léger : syntaxe retirée, styles et liens gardés, coupé aux espaces."""
    return [LigneRiche(m) for m in texte_riche.envelopper(str(texte), n, prefixe)]


def liens_fiche(t, cible=None):
    """[(texte, adresse, provenance)] des liens d'une fiche (4.88.0), ceux de l'élément `cible` d'abord, sans doublon."""
    sources_ = [(("description", None), "description", t.get("description") or "")]
    sources_ += [(("etape", i), f"étape {i + 1}", e.get("texte") or "") for i, e in enumerate(t.get("etapes") or [])]
    sources_ += [(("note", k), f"note {k}", n.get("texte") or "") for k, n in enumerate(t.get("notes") or [], 1)]
    sources_ += [(("temps", k), f"temps {k}", x.get("note") or "") for k, x in enumerate(t.get("temps") or [], 1)]
    sources_.sort(key=lambda x: x[0] != cible)
    vus, sortie = set(), []
    for _, provenance, texte in sources_:
        for libelle, url in texte_riche.liens(texte):
            if url not in vus:
                vus.add(url)
                sortie.append((libelle, url, provenance))
    return sortie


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
        debut = ("▸ " if i == sel else "  ") + ("☑" if e["fait"] else "☐") + f" {i + 1:>2}  "
        L.append((riche_tronque(debut, texte_riche.morceaux_ligne(e["texte"]), largeur(debut) + max(n - 10, 10)),
                  "dim" if e["fait"] else "gras" if i == sel else "normal"))
    return L


SECTIONS = ("Détails", "Étapes", "Description", "Notes", "Pièces jointes", "Temps passé")    # touches 1 à 6 de la fiche (4.83.0)


def taille_lisible(octets):
    for unite in ("o", "Ko", "Mo"):
        if octets < 1024 or unite == "Mo":
            return f"{octets:.0f} {unite}" if unite == "o" else f"{octets:.1f} {unite}"
        octets /= 1024


def elements_fiche(t, n, sel=None):
    """Lignes de la fiche : [(texte, style, cible, section)].

    `cible` dit sur quoi porte la ligne, pour le curseur de la fiche (4.83.0) : ("champ", nom), ("etape", index), ("description", None),
    ("note", numéro), ("piece", numéro), ("temps", numéro) — numéros à partir de 1, comme l'API —, ("vide", section) pour une section
    vide ; None pour une ligne qu'on ne peut pas choisir (titres de section, lignes blanches). Plusieurs lignes peuvent porter la même
    cible (texte sur plusieurs lignes). `section` : 1 à 6 (`SECTIONS`). `sel` : étape sélectionnée (marquée ▸)."""
    L = []

    def ligne(texte, style="normal", cible=None, section=1):
        L.append((texte, style, cible, section))

    def entete(k, suffixe=""):
        ligne("", section=k)
        ligne(f"{k} · {SECTIONS[k - 1]}{suffixe}", "gras", section=k)

    for x in _paragraphe(t["titre"], n):
        ligne(x, "gras", ("champ", "titre"))
    ligne("")
    etat = etat_de(t)
    suspendue = next((x["instant"] for x in reversed(t.get("transitions") or []) if x.get("vers") == "paused"), None)
    texte_etat = {"todo": "à faire", "doing": "en cours depuis " + (t.get("demarree") or "?"),
                  "paused": "suspendue" + (f" depuis {suspendue}" if suspendue else ""), "done": "terminée", "cancelled": "annulée"}[etat]
    ligne(f"État        {texte_etat}", "vert" if etat == "done" else "dim" if etat == "cancelled" else "cyan" if etat in ("doing", "paused") else "normal",
          ("champ", "etat"))
    ligne(f"Priorité    {t['priorite']}", "rouge" if t["priorite"] == "high" else "normal", ("champ", "priorite"))
    ligne(f"Échéance    {t.get('date_echeance') or '—'}", "normal", ("champ", "date_echeance"))
    ligne(f"Masquée     jusqu'au {t['date_debut']}" if t.get("date_debut") else "Masquée     —", "dim", ("champ", "date_debut"))
    ligne(f"Récurrence  {t.get('recurrence') or '—'}", "normal", ("champ", "recurrence"))
    passe, estime, reste = t.get("passe_minutes") or 0, t.get("estimation"), t.get("reste")
    if passe or estime or reste is not None:
        morceaux = ([f"estimé {duree(estime)}"] if estime else []) + [f"passé {duree(passe)}"] + ([f"reste {duree(reste)}"] if reste is not None else [])
        depasse = estime and passe > estime
        ligne("Temps       " + " · ".join(morceaux) + (f" · dépassement {duree(passe - estime)}" if depasse else ""), "rouge" if depasse else "normal",
              ("champ", "estimation"))
    else:
        ligne("Temps       —", "normal", ("champ", "estimation"))
    ligne("Tags        " + (" ".join("#" + x for x in t["tags"]) if t.get("tags") else "—"), "cyan" if t.get("tags") else "normal", ("champ", "tags"))
    apres = t.get("apres") or []
    ligne("Après       " + (", ".join(b[:8] for b in apres) if apres else "—"), "normal", ("champ", "apres"))
    if t.get("bloquee_par"):
        ligne("Bloquée par " + ", ".join(b[:8] for b in t["bloquee_par"]), "jaune", ("champ", "apres"))
    if t.get("suivante"):
        ligne(f"Suivante    {t['suivante'][:8]}", "dim", ("champ", "suivante"))
    ligne(f"Créée       {t.get('date_creation') or '—'}", "dim", ("champ", "date_creation"))
    if t.get("source"):
        ligne(tronquer("Source      " + sources.libelle(t["source"]), n), "dim", ("champ", "source"))
    if t.get("date_terminee"):
        ligne(f"{'Annulée ' if etat == 'cancelled' else 'Terminée'}    {t['date_terminee']}", "dim", ("champ", "date_terminee"))
    ligne(f"Identifiant {t['id']}", "dim", ("champ", "id"))

    etapes = t.get("etapes") or []
    entete(2, f" ({sum(1 for e in etapes if e['fait'])}/{len(etapes)})" if etapes else "")
    for i, (texte, style) in enumerate(lignes_etapes(t, n, sel)[2:]):
        ligne(texte, style, ("etape", i), 2)
    if not etapes:
        ligne("  aucune — + pour en ajouter", "dim", ("vide", 2), 2)

    entete(3)
    if t.get("description"):
        for x in _paragraphe_riche(t["description"], n, "  "):      # Markdown léger mis en forme (4.88.0)
            ligne(x, "normal", ("description", None), 3)
    else:
        ligne("  vide — Entrée pour l'écrire (dans l'éditeur)", "dim", ("vide", 3), 3)

    notes = t.get("notes") or []
    entete(4, f" ({len(notes)})" if notes else "")
    for k, note in enumerate(notes, 1):
        ligne(f"  {note.get('date', '')}" + (f" · {note['action']}" if note.get("action") not in (None, "note") else ""), "dim", ("note", k), 4)
        for x in _paragraphe_riche(note.get("texte", ""), n, "    "):
            ligne(x, "normal", ("note", k), 4)
    if not notes:
        ligne("  aucune — n pour en ajouter une, + pour l'écrire dans l'éditeur", "dim", ("vide", 4), 4)

    pieces = t.get("pieces_jointes") or []
    entete(5, f" ({len(pieces)})" if pieces else "")
    for k, p in enumerate(pieces, 1):
        if isinstance(p, dict):
            details = " · ".join(x for x in (taille_lisible(p["taille"]) if isinstance(p.get("taille"), int) else "", p.get("date") or "") if x)
            texte = f"  {p.get('nom', '?')}" + (f"  ({details})" if details else "") + (f" — {p['commentaire']}" if p.get("commentaire") else "")
        else:
            texte = f"  {p}"
        ligne(tronquer(texte, n), "normal", ("piece", k), 5)
    if not pieces:
        ligne("  aucune — + pour joindre un fichier", "dim", ("vide", 5), 5)

    temps = t.get("temps") or []
    entete(6, f" ({len(temps)} entrée{'s' if len(temps) > 1 else ''})" if temps else "")
    for k, x in enumerate(temps, 1):
        ligne(riche_tronque(f"  {x['date']}  {duree(x['minutes']):>6}  ", texte_riche.morceaux_ligne(x.get("note") or ""), n),
              "normal", ("temps", k), 6)
    if not temps:
        ligne("  aucun — T pour en noter", "dim", ("vide", 6), 6)
    return L


def lignes_fiche(t, n, sel=None):
    """[(texte, style)] de la fiche d'une tâche ; `sel` : étape sélectionnée (voir `lignes_etapes`)."""
    return [(texte, style) for texte, style, _, _ in elements_fiche(t, n, sel)]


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


FILTRES_PANNEAU = (                                          # panneau des filtres (4.85.0) : (clé, nom, valeurs ou None = saisie, libellés)
    ("statut", "État", STATUTS, LIBELLES_STATUT),
    ("prio", "Priorité", ("", "high", "medium", "low"), LIBELLES_PRIO),
    ("echeance", "Échéance", ECHEANCES, LIBELLES_ECHEANCE),
    ("blocage", "Dépendances", BLOCAGES, LIBELLES_BLOCAGE),
    ("tag", "Tag", None, None),
    ("recherche", "Recherche", None, None),
)


def lignes_groupees(taches, aujourdhui):
    """Lignes de la vue groupée : [("groupe", index du groupe, nombre) ou ("tache", index dans taches)], dans l'ordre de `taches`."""
    jour = datetime.date.fromisoformat(aujourdhui)
    groupes = [groupe_echeance(t, jour) for t in taches]
    L, precedent = [], None
    for i, g in enumerate(groupes):
        if g != precedent:
            L.append(("groupe", g, groupes.count(g)))
            precedent = g
        L.append(("tache", i))
    return L


def carte_tableau(t, n, aujourdhui):
    """(texte, style) d'une tâche dans une colonne du tableau : priorité, titre, échéance."""
    echeance = (t.get("date_echeance") or "")[:10]
    marque = "!" if t.get("priorite") == "high" else "·" if t.get("priorite") == "low" else " "
    fin = f" {echeance[5:]}" if echeance else ""
    texte = f"{marque} {tronquer(t['titre'], max(n - 2 - len(fin), 4))}{fin}"
    return texte, "rouge" if echeance and echeance < aujourdhui and etat_de(t) not in ("done", "cancelled") else "normal"


def lignes_journal(journal, n):
    """[(texte, style)] du journal des erreurs (la plus récente d'abord) — 4.84.0."""
    if not journal:
        return [("Aucune erreur depuis le lancement de la TUI.", "dim")]
    L = [("Erreurs depuis le lancement de la TUI, la plus récente d'abord :", "gras"), ("", "normal")]
    for x in journal:
        L.append((x["heure"] + "  " + " ".join(str(v) for v in (x.get("statut"), x.get("code")) if v), "jaune"))
        L += [(y, "normal") for y in _paragraphe(x["explication"], n, "  ")]
        if x.get("detail"):
            L += [(y, "dim") for y in _paragraphe("Serveur : " + x["detail"], n, "  ")]
        L.append(("", "normal"))
    return L


def indicateurs(etat):
    """Ce qui s'affiche à droite de la barre de titre : jeton de lecture seule, erreurs pas encore lues."""
    parties = ["lecture seule"] if etat.lecture_seule else []
    if etat.non_lues:
        parties.append(f"⚠ {etat.non_lues} erreur{'s' if etat.non_lues > 1 else ''} (L)")
    return " · ".join(parties)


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


def hyperliens_actifs():
    """Liens cliquables OSC 8 (4.88.0) : `[tui] hyperlinks` (auto, on, off). auto : oui, sauf sur la console Linux
    (TERM=linux), un terminal « dumb » ou vt100, et GNU screen hors tmux, qui pourraient afficher la séquence."""
    choix = reglages.obtenir("tui", "hyperlinks")
    if choix != "auto":
        return choix == "on"
    terme = os.environ.get("TERM", "")
    return not (terme in ("linux", "dumb", "") or terme.startswith("vt") or (terme.startswith("screen") and not os.environ.get("TMUX")))


def ecrire_terminal(sequence):
    """Envoie une séquence au terminal, à côté de curses (qui a déjà vidé sa sortie au rafraîchissement)."""
    try:
        os.write(sys.__stdout__.fileno(), sequence.encode("utf-8", "replace"))
    except (OSError, ValueError, AttributeError):
        pass


def copier_presse_papiers(texte):
    """OSC 52 : demande au terminal de copier `texte` dans le presse-papiers ; marche aussi par SSH, si le terminal
    l'autorise (kitty, WezTerm, iTerm2, Windows Terminal, xterm avec allowWindowOps ; tmux : set-clipboard on)."""
    import base64
    ecrire_terminal("\x1b]52;c;" + base64.b64encode(texte.encode("utf-8")).decode("ascii") + "\x07")


def ouvrir_navigateur(url):
    """Ouvre `url` dans le navigateur de la machine, seulement s'il y a un affichage graphique (pas par SSH) : True si
    lancé. Jamais un navigateur en mode texte, qui prendrait le terminal de la TUI."""
    if sys.platform == "darwin":
        commande = ["open", url]
    elif sys.platform.startswith("win"):
        os.startfile(url)  # noqa: S606
        return True
    elif os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        commande = ["xdg-open", url]
    else:
        return False
    try:
        subprocess.Popen(commande, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError:
        return False
    return True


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
        self.panneau, self.ligne_panneau = {}, 0              # panneau des filtres (4.85.0)
        self.carte_id, self.colonne, self.ligne_colonne = None, 0, {}   # tableau : tâche et colonne choisies
        self.retour_fiche = "liste"                          # écran où ramène Esc depuis la fiche (liste ou tableau)
        self.pile = []                                       # écrans sous l'aide et le journal : (mode, défilement, titre, page)
        self.elements = []                                   # fiche : lignes dessinées (`elements_fiche`), pour le curseur
        self.curseur, self.curseur_ligne = ("champ", "titre"), 0     # fiche : cible de la ligne choisie, et sa position (repli)
        self.touche_nom = ""                                 # nom de la dernière touche (les touches 1 à 6 de la fiche)
        self.styles = {}
        self.liens_ecran, self.liens_emis = [], None          # liens dessinés (OSC 8, 4.88.0) et ceux déjà envoyés au terminal
        self.hyperliens = hyperliens_actifs()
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
        self.styles_riches = {texte_riche.GRAS: curses.A_BOLD, texte_riche.ITALIQUE: getattr(curses, "A_ITALIC", 0),
                              texte_riche.CODE: base["cyan"] or curses.A_BOLD}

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

    def ecrire_ligne(self, y, x, texte, attr=0):
        """Écrit une ligne de la fiche ; une LigneRiche (4.88.0) morceau par morceau : gras, italique, code en couleur, liens
        soulignés (et notés pour OSC 8)."""
        morceaux = getattr(texte, "morceaux", None)
        if morceaux is None:
            self.ecrire(y, x, texte, attr)
            return
        h, w = self.scr.getmaxyx()
        for p in morceaux:
            place = w - x - (1 if y == h - 1 else 0)
            if place <= 0:
                break
            bout = tronquer(p.texte, place) if largeur(p.texte) > place else p.texte
            extra = 0
            for style in p.styles:
                extra |= self.styles_riches.get(style, 0)
            if p.url:
                extra |= curses.A_UNDERLINE
                self.liens_ecran.append((y, x, bout, p.url, attr | extra))
            self.ecrire(y, x, bout, attr | extra)
            x += largeur(bout)

    def emettre_liens(self):
        """OSC 8 (4.88.0) : après le rafraîchissement de curses, réécrit chaque lien visible entouré de la séquence qui le rend
        cliquable dans les terminaux qui la connaissent (les autres l'ignorent). Mêmes caractères, mêmes attributs : curses ne
        voit pas la différence. ESC 7 / ESC 8 gardent et rendent la position et les attributs de curses. Rien n'est envoyé si
        les liens n'ont pas changé depuis le dernier envoi (le dessin tourne toutes les 400 ms)."""
        if not self.hyperliens or self.liens_ecran == self.liens_emis:
            return
        self.liens_emis = list(self.liens_ecran)
        if not self.liens_ecran:
            return
        morceaux = ["\x1b7"]
        for y, x, texte, url, attr in self.liens_ecran:
            if not (texte.isprintable() and url.isprintable()):     # un caractère de contrôle casserait la séquence
                continue
            sgr = ["0", "4"] + (["1"] if attr & curses.A_BOLD else []) + (["7"] if attr & curses.A_REVERSE else []) \
                + (["3"] if attr & getattr(curses, "A_ITALIC", 0) else []) + (["2"] if attr & curses.A_DIM else [])
            morceaux.append(f"\x1b[{y + 1};{x + 1}H\x1b[{';'.join(sgr)}m\x1b]8;;{url}\x1b\\{texte}\x1b]8;;\x1b\\")
        morceaux.append("\x1b[0m\x1b8")
        ecrire_terminal("".join(morceaux))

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
        self.liens_ecran = []
        h, w = s.getmaxyx()
        if h < 6 or w < 30:
            self.ecrire(0, 0, "Terminal trop petit")
            s.refresh()
            return
        cochees = f" · {len(e.cochees)} cochée{'s' if len(e.cochees) > 1 else ''}" if e.cochees else ""
        titre = {"liste": f" todo · {e.nom_projet()} · {e.libelle_filtres()} · {self.compte_taches()}{cochees}",
                 "fiche": f" todo · {e.nom_projet()} · fiche", "page": f" todo · {self.titre_page}",
                 "aide": f" todo · {self.titre_page}", "journal": f" todo · {self.titre_page}",
                 "tableau": f" todo · {e.nom_projet()} · tableau · {e.libelle_filtres()} · {len(e.taches)} tâche(s)",
                 "filtres": f" todo · {e.nom_projet()} · filtres",
                 "historique": f" todo · {e.nom_projet()} · historique"}[self.mode]
        droite = indicateurs(e)
        if droite:                                          # à droite : lecture seule, erreurs non lues (4.84.0)
            titre = ajuster(titre, max(w - largeur(droite) - 3, 10)) + "  " + droite
        s.attron(curses.A_REVERSE)
        self.ecrire(0, 0, ajuster(titre, w))
        s.attroff(curses.A_REVERSE)
        if self.mode == "liste":
            self.dessiner_liste(h, w)
        elif self.mode == "tableau":
            self.dessiner_tableau(h, w)
        else:
            surligne = (-1, -1)
            if self.mode == "historique":
                lignes = lignes_historique(e.versions, e.version_sel, e.comparer_version(), w - 2)
            elif self.mode == "filtres":
                lignes, k = self.lignes_panneau(w - 2)
                surligne = (k, k)
            elif self.mode == "fiche" and e.fiche:
                self.elements = elements_fiche(e.fiche, w - 2, e.etape)
                lignes = [(texte, style) for texte, style, _, _ in self.elements]
                surligne = self.placer_curseur(h - 3)
            else:
                lignes = self.page
            visibles = h - 3
            self.defilement, place, dessus, dessous = fenetre_lignes(len(lignes), self.defilement, visibles)
            y = 1
            if dessus:
                self.ecrire(y, 1, f"↑ {pluriel(dessus, 'ligne')} au-dessus", self.styles["dim"])
                y += 1
            for i, (texte, style) in enumerate(lignes[self.defilement:self.defilement + place]):
                if surligne[0] <= self.defilement + i <= surligne[1]:      # ligne choisie (curseur de la fiche) : toute la largeur
                    self.ecrire(y + i, 0, " " * (w - 1), curses.A_REVERSE)
                    self.ecrire_ligne(y + i, 1, texte, self.styles.get(style, 0) | curses.A_REVERSE)
                else:
                    self.ecrire_ligne(y + i, 1, texte, self.styles.get(style, 0))
            if dessous:
                self.ecrire(y + place, 1, f"↓ {pluriel(dessous, 'ligne')} en dessous", self.styles["dim"])
        niveau, texte = e.message
        if self.attente:
            niveau, texte = "info", self.attente
        style = {"erreur": "rouge", "ok": "vert", "info": "jaune"}.get(niveau, "normal")
        self.ecrire(h - 2, 0, ajuster(" " + texte, w), self.styles[style])
        self.ecrire(h - 1, 0, " " + tui_raccourcis.barre(self.mode, w - 2), self.styles["dim"])
        s.refresh()
        self.emettre_liens()

    def dessiner_liste(self, h, w):
        e = self.etat
        visibles = h - 3
        if not e.taches:
            self.ecrire(2, 2, "Boîte vide : rien à trier (i : capturer · I : retour aux tâches)." if e.boite
                        else "Aucune tâche (a : ajouter · c : réinitialiser les filtres).", self.styles["dim"])
            return
        aujourdhui = datetime.date.today().isoformat()
        lignes = lignes_groupees(e.taches, aujourdhui) if e.groupee else [("tache", i) for i in range(len(e.taches))]
        rang = next((k for k, x in enumerate(lignes) if x == ("tache", e.sel)), 0)
        haut, place, dessus, dessous = fenetre(len(lignes), rang, visibles)
        y0 = 1
        if dessus:
            self.ecrire(y0, 2, f"↑ {dessus} au-dessus", self.styles["dim"])
            y0 += 1
        for k, ligne in enumerate(lignes[haut:haut + place]):
            y = y0 + k
            if ligne[0] == "groupe":                         # vue groupée : titre du groupe, pas choisissable
                self.ecrire(y, 1, f"{GROUPES[ligne[1]]} ({ligne[2]})", self.styles["gras"])
                continue
            t, choisi = e.taches[ligne[1]], ligne[1] == e.sel
            if choisi:
                self.ecrire(y, 0, " " * (w - 1), curses.A_REVERSE)
            if t["id"] in e.cochees:                         # sélection multiple (4.86.0)
                self.ecrire(y, 0, "●", self.styles.get("cyan", 0) | (curses.A_REVERSE if choisi else 0))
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
        self.liens_emis = None                               # l'écran est redessiné : les liens seront renvoyés (OSC 8)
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
        self.touche_nom = nom_touche(c)
        r = tui_raccourcis.trouver(self.mode, self.touche_nom)
        if r is None:
            return True
        resultat = getattr(self, "a_" + r.action)()
        if self.mode == "fiche" and not self.etat.fiche:     # fiche fermée par un déplacement ou une suppression
            self.mode = self.retour_fiche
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
            self.mode, self.defilement, self.retour_fiche = "fiche", 0, "liste"
            self.curseur, self.curseur_ligne = ("champ", "titre"), 0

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
        if self._lot("done"):
            return
        e = self.etat
        if not self.faire(e.basculer_termine) and e.refus_etapes and self.confirmer("Des étapes restent à cocher. Terminer quand même ?"):
            self.faire(e.basculer_termine, True)

    def a_demarrer(self):
        if self.lot_actif():
            choix = self.choisir("Tâches cochées…", ["Démarrer", "Suspendre", "Reprendre"])
            if choix:
                self._lot({"Démarrer": "start", "Suspendre": "pause", "Reprendre": "resume"}[choix])
            return
        self.faire(self.etat.basculer_demarrage)

    def a_arreter(self):
        if self._lot("unstart"):
            return
        if self.tache_cible():
            self.faire(self.etat.annuler_demarrage)

    def a_annuler_tache(self):
        if self._lot("cancel"):
            return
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
        if self.lot_actif():
            to = self.saisir(f"Reporter les {len(self.etat.cochees)} tâches cochées à (date) : ")
            if to and to.strip():
                self._lot("postpone", to=to.strip())
            return
        if not self.tache_cible():
            return
        to = self.saisir("Reporter à (date) : ")
        if to and to.strip():
            self.faire(self.etat.action, "postpone", {"to": to.strip()})

    def a_deplacer(self):
        e = self.etat
        if not self.lot_actif() and not self.tache_cible():
            return
        autres = [p["projet"] for p in e.projets if p["projet"] != e.nom_projet()]
        if not autres:
            e.dire("Aucun autre projet.", "info")
            return
        cible = self.choisir("Déplacer vers le projet…", autres)
        if cible and self.lot_actif():
            self._lot("move", to=cible)
        elif cible:
            self.faire(e.action, "move", {"to": cible})

    def a_supprimer(self):
        if self._lot("remove"):
            return
        t = self.tache_cible()
        if t and self.confirmer(f"Supprimer « {tronquer(t['titre'], 40)} » ?"):
            self.faire(self.etat.supprimer)
            if not self.etat.fiche:
                self.mode = "liste"

    def a_trier(self):
        if self._lot("clear"):
            return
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
        if self.lot_actif():
            choix = self.choisir(f"Priorité des {len(self.etat.cochees)} tâches cochées…", ["haute", "moyenne", "basse"])
            if choix:
                self._lot("prio", prio={"haute": "high", "moyenne": "medium", "basse": "low"}[choix])
            return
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
        actuel = t.get("description") or ""
        texte = self.editer(actuel, "description.md")
        if texte is not None and texte != actuel:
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

    def a_liens(self):
        """o (4.88.0) : choisir un lien de la fiche ; l'ouvrir si possible, et toujours copier son adresse."""
        t = self.etat.fiche
        liens = liens_fiche(t, self.curseur) if t else []
        if not liens:
            self.etat.dire("Aucun lien dans cette fiche (adresses http(s), www., [texte](adresse)).", "info")
            return
        if len(liens) == 1:
            _, url, _ = liens[0]
        else:
            options = [f"{i}. {url}" + (f"  « {libelle} »" if libelle != url else "") + f"  ({provenance})"
                       for i, (libelle, url, provenance) in enumerate(liens, 1)]
            choix = self.choisir("Liens de la fiche : Entrée ouvre (ou copie) l'adresse", options)
            if choix is None:
                return
            _, url, _ = liens[options.index(choix)]
        copier_presse_papiers(url)
        if ouvrir_navigateur(url):
            self.etat.dire(f"Ouvert dans le navigateur (adresse copiée) : {url}")
        else:
            self.etat.dire(f"Adresse copiée (si le terminal le permet) : {url}")

    def a_historique(self):
        if self.faire(self.etat.ouvrir_historique):
            self.mode, self.defilement = "historique", 0

    def a_retour_liste(self):
        if self.etat.fiche:
            self.etat.fermer_fiche()
        self.mode = self.retour_fiche if self.mode == "fiche" else "liste"

    # --- fiche : étapes
    def a_etape_precedente(self):
        self.etat.bouger_etape(-1)
        self.suivre_etape = True

    def a_etape_suivante(self):
        self.etat.bouger_etape(1)
        self.suivre_etape = True

    def a_cocher_etape(self):
        if self.curseur[0] == "etape":
            self.etat.etape = self.curseur[1]
        self.faire(self.etat.basculer_etape)
        self.suivre_etape = True

    def _ajouter_etape(self):
        if len(self.etat.etapes()) >= 20:
            self.etat.dire("Limite atteinte : 20 étapes par tâche.", "info")
            return
        texte = self.saisir("Nouvelle étape : ")
        if texte is not None:
            self.faire(self.etat.ajouter_etape, texte)
            self.suivre_etape = True

    def a_modifier_etape(self):
        e = self.etat
        if self.curseur[0] == "etape":
            e.etape = self.curseur[1]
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

    def _supprimer_etape(self):
        e = self.etat
        if e.etapes() and self.confirmer(f"Supprimer l'étape « {tronquer(e.etapes()[e.etape]['texte'], 40)} » ?"):
            self.faire(e.supprimer_etape)

    # --- fiche : curseur de ligne (4.83.0)
    def _items(self):
        """[(première ligne, dernière ligne, cible)] des éléments qu'on peut choisir dans la fiche dessinée, dans l'ordre."""
        items = []
        for i, (_, _, cible, _) in enumerate(self.elements):
            if cible is None:
                continue
            if items and items[-1][2] == cible and items[-1][1] == i - 1:
                items[-1] = (items[-1][0], i, cible)
            else:
                items.append((i, i, cible))
        return items

    def _poser_curseur(self, item):
        self.curseur_ligne, _, self.curseur = item
        if self.curseur[0] == "etape":                      # la ligne choisie est une étape : c'est l'étape sélectionnée
            self.etat.etape = self.curseur[1]

    def placer_curseur(self, visibles):
        """Valide le curseur après un dessin (la fiche a pu changer) et fait défiler pour le montrer ; -> (première, dernière) ligne."""
        items = self._items()
        if not items:
            return (-1, -1)
        if self.suivre_etape:                                # [ ] + < > : la ligne suit l'étape sélectionnée
            self.suivre_etape = False
            self.curseur = ("etape", self.etat.etape)
        item = next((x for x in items if x[2] == self.curseur), None)
        if item is None:                                     # élément disparu (supprimé, fiche relue) : le plus proche de l'ancienne place
            item = next((x for x in items if x[0] >= self.curseur_ligne), items[-1])
        self._poser_curseur(item)
        premiere, derniere = item[0], item[1]
        place = max(visibles - 2, 1)                         # indicateurs de défilement compris
        if premiere < self.defilement:                       # en remontant : deux lignes de contexte (le titre de la section)
            self.defilement = max(premiere - 2, 0)
        elif derniere >= self.defilement + place:
            self.defilement = min(derniere - place + 1, premiere)
        return (premiere, derniere)

    def _index_curseur(self, items):
        return next((k for k, x in enumerate(items) if x[2] == self.curseur), 0)

    def _bouger_curseur(self, delta):
        items = self._items()
        if items:
            self._poser_curseur(items[max(0, min(len(items) - 1, self._index_curseur(items) + delta))])

    def _bouger_curseur_lignes(self, delta):
        """Déplace la ligne choisie d'environ `delta` lignes d'écran (pages, demi-pages)."""
        items = self._items()
        if not items:
            return
        cible = items[self._index_curseur(items)][0] + delta
        if delta > 0:
            item = next((x for x in items if x[0] >= cible), items[-1])
        else:
            item = next((x for x in reversed(items) if x[0] <= cible), items[0])
        self._poser_curseur(item)

    def a_curseur_bas(self):
        self._bouger_curseur(1)

    def a_curseur_haut(self):
        self._bouger_curseur(-1)

    def a_curseur_demi_bas(self):
        self._bouger_curseur_lignes(max(1, self.hauteur_utile() // 2))

    def a_curseur_demi_haut(self):
        self._bouger_curseur_lignes(-max(1, self.hauteur_utile() // 2))

    def a_curseur_page_bas(self):
        self._bouger_curseur_lignes(max(1, self.hauteur_utile() - 1))

    def a_curseur_page_haut(self):
        self._bouger_curseur_lignes(-max(1, self.hauteur_utile() - 1))

    def a_curseur_debut(self):
        items = self._items()
        if items:
            self._poser_curseur(items[0])
            self.defilement = 0

    def a_curseur_fin(self):
        items = self._items()
        if items:
            self._poser_curseur(items[-1])

    def a_section(self):
        """Touches 1 à 6 : la première ligne de la section (le titre pour 1)."""
        k = int(self.touche_nom)
        sections = {i: sec for i, (_, _, _, sec) in enumerate(self.elements)}
        item = next((x for x in self._items() if sections.get(x[0]) == k), None)
        if item:
            self._poser_curseur(item)

    def cible_choisie(self):
        return self.curseur if self.etat.fiche else (None, None)

    def a_modifier_ligne(self):
        """Entrée / e dans la fiche : agit sur la ligne choisie."""
        genre, cle = self.cible_choisie()
        champs = {"titre": self.a_modifier_titre, "priorite": self.a_changer_priorite, "date_echeance": self.a_modifier_echeance,
                  "date_debut": self.a_modifier_debut, "recurrence": self._modifier_recurrence, "estimation": self.a_modifier_estimation,
                  "tags": self.a_modifier_tags, "apres": self._modifier_dependances}
        if genre == "champ" and cle in champs:
            champs[cle]()
        elif genre == "champ" and cle == "etat":
            self.etat.dire("État : s démarrer / suspendre / reprendre · d terminer · z arrêter · C annuler.", "info")
        elif genre == "champ":
            self.etat.dire("Ligne en lecture seule.", "info")
        elif genre == "etape":
            self.a_modifier_etape()
        elif genre == "description" or (genre, cle) == ("vide", 3):
            self.a_modifier_description()
        elif genre == "note":
            self._modifier_note(cle)
        elif genre == "piece":
            self._enregistrer_piece(cle)
        elif genre == "temps":
            self.etat.dire("Entrée de temps : X la supprime ; T en note une autre.", "info")
        elif genre == "vide":
            self.a_ajouter_ici()

    def a_ajouter_ici(self):
        """+ dans la fiche : ajoute dans la section de la ligne choisie (une étape ailleurs)."""
        section = self.elements[self.curseur_ligne][3] if self.curseur_ligne < len(self.elements) else 1
        if section == 4:
            texte = self.editer("", "note.txt")
            if texte and texte.strip():
                self.faire(self.etat.noter, texte)
        elif section == 5:
            self._joindre()
        elif section == 6:
            self.a_noter_temps()
        else:
            self._ajouter_etape()

    def a_supprimer_ligne(self):
        """X dans la fiche : supprime l'élément choisi (étape, note, pièce jointe, entrée de temps), après confirmation."""
        genre, cle = self.cible_choisie()
        t = self.etat.fiche
        if genre == "etape":
            self.etat.etape = cle
            self._supprimer_etape()
        elif genre == "note":
            note = (t.get("notes") or [])[cle - 1]
            if self.confirmer(f"Supprimer la note du {note.get('date', '?')} ?"):
                self.faire(self.etat.supprimer_note, cle)
        elif genre == "piece":
            piece = (t.get("pieces_jointes") or [])[cle - 1]
            nom = piece.get("nom", "?") if isinstance(piece, dict) else str(piece)
            if self.confirmer(f"Détacher « {tronquer(nom, 40)} » ?"):
                self.faire(self.etat.detacher, cle)
        elif genre == "temps":
            x = (t.get("temps") or [])[cle - 1]
            if self.confirmer(f"Supprimer l'entrée du {x['date']} ({duree(x['minutes'])}) ?"):
                self.faire(self.etat.supprimer_temps, cle)
        else:
            self.etat.dire("Rien à supprimer sur cette ligne (x supprime la tâche).", "info")

    def _modifier_recurrence(self):
        actuel = self.etat.fiche.get("recurrence") or ""
        texte = self.saisir("Récurrence (daily, weekly, monthly, yearly, 3d, 2w… ; vide = aucune) : ", actuel)
        if texte is not None and texte.strip() != actuel:
            self.faire(self.etat.definir_recurrence, texte)

    def _modifier_dependances(self):
        actuel = " ".join(x[:8] for x in self.etat.fiche.get("apres") or [])
        texte = self.saisir("À faire après (identifiants, séparés par des espaces ; vide = aucune) : ", actuel)
        if texte is not None and texte.split() != actuel.split():
            self.faire(self.etat.definir_dependances, texte)

    def _modifier_note(self, numero):
        note = (self.etat.fiche.get("notes") or [])[numero - 1]
        texte = self.editer(note.get("texte", ""), "note.txt")
        if texte is not None and texte.strip() != note.get("texte", "").strip():
            self.faire(self.etat.modifier_note, numero, texte)

    def _enregistrer_piece(self, numero):
        piece = (self.etat.fiche.get("pieces_jointes") or [])[numero - 1]
        nom = os.path.basename(piece.get("nom") or "piece") if isinstance(piece, dict) else "piece"
        dossier = os.path.expanduser("~/Téléchargements")
        dossier = dossier if os.path.isdir(dossier) else os.getcwd()
        chemin = self.saisir("Enregistrer sous : ", os.path.join(dossier, nom))
        if not chemin or not chemin.strip():
            return
        chemin = os.path.expanduser(chemin.strip())
        if os.path.isdir(chemin):
            chemin = os.path.join(chemin, nom)
        if os.path.exists(chemin) and not self.confirmer(f"{tronquer(chemin, 50)} existe déjà. Le remplacer ?"):
            return
        contenu = self.faire(self.etat.telecharger, numero)
        if contenu is None:
            return
        try:
            with open(chemin, "wb") as f:
                f.write(contenu)
        except OSError as e:
            self.etat.dire(f"Impossible d'écrire {chemin} : {e.strerror or e}", "erreur")
            return
        self.etat.dire(f"Enregistrée : {chemin}")

    def _joindre(self):
        chemin = self.saisir("Fichier à joindre (chemin) : ")
        if not chemin or not chemin.strip():
            return
        chemin = os.path.expanduser(chemin.strip())
        if not os.path.isfile(chemin):
            self.etat.dire(f"Fichier introuvable : {chemin}", "erreur")
            return
        commentaire = self.saisir("Commentaire (facultatif) : ")
        if commentaire is not None:
            self.faire(self.etat.joindre, chemin, commentaire.strip())

    def editer(self, texte, nom="texte.txt"):
        """Ouvre `texte` dans l'éditeur ($VISUAL, $EDITOR, sinon vi) en quittant l'écran curses le temps de l'édition.

        Retourne le nouveau texte (sans le retour à la ligne final que les éditeurs ajoutent), ou None si l'éditeur a échoué."""
        commande = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
        dossier = tempfile.mkdtemp(prefix="todo-tui-")
        chemin = os.path.join(dossier, nom)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(texte + ("\n" if texte and not texte.endswith("\n") else ""))
        curses.def_prog_mode()
        curses.endwin()
        try:
            code = subprocess.run(commande + [chemin]).returncode
        except OSError as e:
            code, erreur = None, e
        finally:
            curses.reset_prog_mode()
            self.scr.clear()
            self.liens_emis = None
        try:
            if code is None:
                self.etat.dire(f"Éditeur introuvable ({commande[0]}) : réglez $EDITOR. {erreur.strerror or ''}".strip(), "erreur")
                return None
            if code != 0:
                self.etat.dire(f"L'éditeur s'est terminé en erreur (code {code}) : rien de changé.", "erreur")
                return None
            with open(chemin, encoding="utf-8") as f:
                return f.read().rstrip("\n")
        finally:
            for x in os.listdir(dossier):
                os.remove(os.path.join(dossier, x))
            os.rmdir(dossier)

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
    def _empiler(self, mode, titre, lignes):
        """Ouvre l'aide ou le journal par-dessus l'écran courant, qui sera rétabli tel quel à la fermeture."""
        self.pile.append((self.mode, self.defilement, self.titre_page, self.page))
        self.mode, self.titre_page, self.page, self.defilement = mode, titre, lignes, 0

    def a_aide(self):
        """Ouvre l'aide de l'écran courant (générée depuis la table des raccourcis)."""
        self._empiler("aide", "aide · " + tui_raccourcis.NOMS_ECRANS[self.mode], lignes_aide(self.mode, self.scr.getmaxyx()[1] - 2))

    def a_journal(self):
        """Ouvre le journal des erreurs (et les marque comme lues)."""
        self._empiler("journal", "journal des erreurs", lignes_journal(self.etat.lire_journal(), self.scr.getmaxyx()[1] - 2))

    def a_fermer_page(self):
        if self.pile:
            self.mode, self.defilement, self.titre_page, self.page = self.pile.pop()
        else:
            self.mode, self.defilement = "liste", 0

    # --- sélection multiple (4.86.0)
    def lot_actif(self):
        """Des tâches cochées, dans la liste : les touches d'action agissent sur elles toutes."""
        return self.mode == "liste" and bool(self.etat.cochees)

    def _lot(self, action, confirmer=True, **champs):
        """Action groupée sur les cochées, après confirmation ; False s'il n'y a rien de coché (l'action simple s'applique alors)."""
        if not self.lot_actif():
            return False
        n = len(self.etat.cochees)
        if not confirmer or self.confirmer(f"{ACTIONS_LOT[action][0]} {n} tâche{'s' if n > 1 else ''} cochée{'s' if n > 1 else ''} ?"):
            self.faire(self.etat.action_lot, action, **champs)
        return True

    def a_cocher(self):
        self.etat.basculer_cochee()
        self.etat.bouger(1)                                  # comme dans un gestionnaire de fichiers : on enchaîne
        self.suite_si_besoin()

    def a_tout_cocher(self):
        self.etat.tout_cocher()

    def a_vider_selection(self):
        self.etat.vider_cochees()

    def a_tags_lot(self):
        e = self.etat
        cible = e.ids_cochees() or ([e.courante()["id"]] if e.courante() else [])
        if not cible:
            return
        choix = self.choisir(f"Tags de {len(cible)} tâche{'s' if len(cible) > 1 else ''}…", ["Ajouter un tag", "Retirer un tag"])
        if not choix:
            return
        tags = self.saisir("Tag(s), séparés par des virgules : ")
        tags = [x.strip().lstrip("#") for x in (tags or "").split(",") if x.strip()]
        if tags:
            self.faire(e.action_lot, "add_tag" if choix.startswith("Ajouter") else "remove_tag", cible, tags=tags)

    # --- vues (4.85.0) : liste groupée, tableau par état, panneau des filtres
    def a_vue_groupee(self):
        self.faire(self.etat.basculer_groupee)

    def a_filtres(self):
        e = self.etat
        self.panneau = {"statut": e.statut, "prio": e.prio, "echeance": e.echeance, "blocage": e.blocage, "tag": e.tag,
                        "recherche": e.recherche}
        self.ligne_panneau = 0
        self.mode = "filtres"

    def _filtre_courant(self):
        return FILTRES_PANNEAU[self.ligne_panneau][0]

    def a_filtre_suivant(self):
        self.ligne_panneau = min(self.ligne_panneau + 1, len(FILTRES_PANNEAU) - 1)

    def a_filtre_precedent(self):
        self.ligne_panneau = max(self.ligne_panneau - 1, 0)

    def _cycler_filtre(self, sens):
        cle, nom, valeurs, _ = FILTRES_PANNEAU[self.ligne_panneau]
        if valeurs is None:                                  # tag, recherche : saisie
            texte = self.saisir(f"{nom} : ", self.panneau[cle])
            if texte is not None:
                self.panneau[cle] = texte.strip()
            return
        k = valeurs.index(self.panneau[cle]) if self.panneau[cle] in valeurs else 0
        self.panneau[cle] = valeurs[(k + sens) % len(valeurs)]

    def a_changer_filtre(self):
        self._cycler_filtre(1)

    def a_filtre_arriere(self):
        self._cycler_filtre(-1)

    def a_effacer_filtres(self):
        self.panneau = {"statut": "todo", "prio": "", "echeance": "", "blocage": "", "tag": "", "recherche": ""}

    def a_fermer_filtres(self):
        self.mode = "liste"
        p = self.panneau
        e = self.etat
        if (p["statut"], p["prio"], p["echeance"], p["blocage"], p["tag"], p["recherche"]) != (
                e.statut, e.prio, e.echeance, e.blocage, e.tag, e.recherche):
            self.faire(e.appliquer_filtres, p["statut"], p["prio"], p["echeance"], p["blocage"], p["tag"], p["recherche"])

    def a_abandonner_filtres(self):
        self.mode = "liste"
        self.etat.dire("Filtres inchangés.", "info")

    def a_tableau(self):
        e = self.etat
        e.tout = True                                        # toutes les tâches du filtre, pour des colonnes complètes
        if e.reste() and not self.faire(e.charger_suite, True):
            return
        self.carte_id = (e.courante() or {}).get("id")
        self.colonne = 0
        self.mode = "tableau"

    def a_fermer_tableau(self):
        self.etat.tout = self.etat.groupee
        self.mode = "liste"

    def _colonnes(self):
        return colonnes_tableau(self.etat.taches, self.etat.statut)

    def placer_carte(self):
        """Après un dessin ou une relecture : colonne et tâche choisies, retrouvées par l'identifiant ; synchronise etat.sel."""
        e, cols = self.etat, self._colonnes()
        if not cols:
            return cols, 0, -1
        for k, (_, indices) in enumerate(cols):
            for j, i in enumerate(indices):
                if e.taches[i]["id"] == self.carte_id:
                    self.colonne = k
                    e.sel = i
                    return cols, k, j
        self.colonne = max(0, min(self.colonne, len(cols) - 1))
        indices = cols[self.colonne][1]
        if indices:
            j = min(self.ligne_colonne.get(cols[self.colonne][0], 0), len(indices) - 1)
            e.sel, self.carte_id = indices[j], e.taches[indices[j]]["id"]
            return cols, self.colonne, j
        self.carte_id = None
        e.sel = -1                                           # colonne vide : aucune tâche visée par les actions
        return cols, self.colonne, -1

    def _poser_carte(self, k, j):
        cols = self._colonnes()
        self.colonne = k
        indices = cols[k][1]
        if indices:
            j = max(0, min(j, len(indices) - 1))
            self.ligne_colonne[cols[k][0]] = j
            self.carte_id = self.etat.taches[indices[j]]["id"]
            self.etat.sel = indices[j]
        else:
            self.carte_id = None
            self.etat.sel = -1

    def _bouger_colonne(self, delta):
        cols, k, _ = self.placer_carte()
        if cols:
            k = max(0, min(len(cols) - 1, k + delta))
            self._poser_carte(k, self.ligne_colonne.get(cols[k][0], 0))

    def _bouger_carte(self, delta, absolu=None):
        cols, k, j = self.placer_carte()
        if cols and j >= 0:
            self._poser_carte(k, absolu if absolu is not None else j + delta)

    def a_colonne_gauche(self):
        self._bouger_colonne(-1)

    def a_colonne_droite(self):
        self._bouger_colonne(1)

    def a_carte_bas(self):
        self._bouger_carte(1)

    def a_carte_haut(self):
        self._bouger_carte(-1)

    def a_carte_debut(self):
        self._bouger_carte(0, 0)

    def a_carte_fin(self):
        self._bouger_carte(0, 10 ** 9)

    def a_ouvrir_carte(self):
        self.placer_carte()
        if self.etat.courante() and self.faire(self.etat.ouvrir_fiche):
            self.mode, self.defilement, self.retour_fiche = "fiche", 0, "tableau"
            self.curseur, self.curseur_ligne = ("champ", "titre"), 0

    def _deplacer_carte(self, delta):
        cols, k, j = self.placer_carte()
        if j < 0 or not 0 <= k + delta < len(cols):
            self.etat.dire("Pas de colonne de ce côté." if j >= 0 else "Colonne vide.", "info")
            return
        if self.faire(self.etat.deplacer_vers, cols[k + delta][0]):
            self.colonne = k + delta                         # la tâche suit : on la retrouve par son identifiant

    def a_deplacer_gauche(self):
        self._deplacer_carte(-1)

    def a_deplacer_droite(self):
        self._deplacer_carte(1)

    def dessiner_tableau(self, h, w):
        cols, k, j = self.placer_carte()
        e = self.etat
        if not cols:
            return
        largeur_col = max((w - 1) // len(cols), 14)
        nb = max(1, min(len(cols), (w - 1) // largeur_col))  # colonnes qui tiennent : celles autour de la colonne choisie
        premiere = max(0, min(k - nb // 2, len(cols) - nb))
        visibles = h - 4
        aujourdhui = datetime.date.today().isoformat()
        for c, (etat_col, indices) in enumerate(cols[premiere:premiere + nb]):
            x = c * largeur_col
            courante = premiere + c == k
            entete = ajuster(f" {LIBELLES_COLONNE[etat_col]} ({len(indices)})", largeur_col - 1)
            self.ecrire(1, x, entete, (curses.A_REVERSE if courante else 0) | curses.A_BOLD)
            sel = j if courante else self.ligne_colonne.get(etat_col, 0)
            haut, place, dessus, dessous = fenetre(len(indices), max(sel, 0), visibles)
            y = 2
            if dessus:
                self.ecrire(y, x + 1, ajuster(f"↑ {dessus}", largeur_col - 2), self.styles["dim"])
                y += 1
            for n, i in enumerate(indices[haut:haut + place]):
                texte, style = carte_tableau(e.taches[i], largeur_col - 2, aujourdhui)
                choisie = courante and haut + n == j
                attr = curses.A_REVERSE if choisie else self.styles.get(style, 0)
                self.ecrire(y + n, x + 1, ajuster(texte, largeur_col - 2), attr)
            if dessous:
                self.ecrire(y + place, x + 1, ajuster(f"↓ {dessous}", largeur_col - 2), self.styles["dim"])
            if not indices:
                self.ecrire(2, x + 1, ajuster("(aucune)", largeur_col - 2), self.styles["dim"])
        if nb < len(cols):
            self.ecrire(h - 3, 1, f"colonnes {premiere + 1}-{premiere + nb} sur {len(cols)} (h/l pour les autres)", self.styles["dim"])

    def lignes_panneau(self, n):
        """Lignes du panneau des filtres et index de la ligne choisie."""
        L = [("Filtres de la liste : appliqués ensemble en quittant le panneau (Esc).", "dim"), ("", "normal")]
        for cle, nom, valeurs, libelles in FILTRES_PANNEAU:
            v = self.panneau[cle]
            texte = (libelles or {}).get(v, v) if valeurs is not None else (v or "—")
            L.append((ajuster(f"  {nom:<12}{texte}", n), "normal"))
        L += [("", "normal"), ("Tri : o dans la liste (l'API ne permet pas d'inverser l'ordre).", "dim")]
        return L, self.ligne_panneau + 2

    # --- annuler (4.84.0)
    def a_annuler(self):
        """u : montre la dernière modification du projet et l'annule après confirmation (`POST /undo`, gardé par last_seq)."""
        e = self.etat
        prete = self.faire(e.preparer_annulation)
        if not prete:
            return
        n, entree = prete
        quoi = e.decrire_changement(entree)
        verbe = "Rétablir ce qui a été annulé" if entree.get("type") == "undo" else f"Annuler la dernière modification : {quoi}"
        if self.confirmer(f"{verbe} ?"):
            self.faire(e.annuler, n)
            if self.mode == "fiche" and not e.fiche:
                self.mode = "liste"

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
            except ErreurClient as e:                        # serveur sans journal, trop de flux… : la TUI reste utilisable sans
                if not arret.is_set():
                    self.etat.noter_au_journal("Mises à jour en direct interrompues : la liste ne suivra plus les changements faits "
                                               "ailleurs (r la recharge).", e.statut, e.code, e.message)
            except Exception as e:                           # noqa: BLE001 : la TUI reste utilisable sans le suivi en direct
                if not arret.is_set():
                    self.etat.noter_au_journal("Mises à jour en direct interrompues (r recharge la liste).", None, type(e).__name__, str(e))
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
                self.liens_emis = None
                continue
            self.etat.message = ("", "")
            try:
                if not self.touche(c):
                    return
            except ErreurClient as e:
                self.etat.signaler(e)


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
        print(f" ❌ {client.base} : {expliquer(e)[1]}", file=sys.stderr)
        return 1
    if not sys.stdout.isatty() or not sys.stdin.isatty():
        print(" ❌ Erreur : la TUI demande un terminal interactif.", file=sys.stderr)
        return 1
    locale.setlocale(locale.LC_ALL, "")

    def corps(scr):
        Ecran(scr, Etat(client, projet, bloc=reglages.obtenir("tui", "chunk"))).boucle()
    curses.wrapper(corps)
    return 0
