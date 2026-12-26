"""TUI 4.83.0 : la fiche avec une ligne choisie, six sections, l'éditeur ; notes, pièces jointes, temps, récurrence, dépendances."""
import sys
import time

import pytest

pytest.importorskip("curses")

from test_tui import JETON, Terminal, hote, une  # noqa: F401, E402  (fixture : serveur réel dans un fil)
from todo_cli import tui  # noqa: E402
from todo_cli.tui_modele import Etat  # noqa: E402

BASE = {"id": "i" * 36, "titre": "Voyage", "statut": "A FAIRE", "priorite": "medium", "date_creation": "d", "tags": [], "notes": []}
COMPLETE = {**BASE, "description": "ligne 1\nligne 2", "tags": ["pro"], "apres": ["abcdef1234"], "bloquee_par": ["abcdef1234"],
            "etapes": [{"id": "s1", "texte": "Billets", "fait": True}, {"id": "s2", "texte": "Valises", "fait": False}],
            "notes": [{"date": "2026-12-26 09:00", "texte": "une note " * 12, "action": "note"}],
            "pieces_jointes": [{"nom": "plan.pdf", "taille": 2048, "date": "2026-12-26 09:10"}],
            "temps": [{"date": "2026-12-26", "minutes": 30, "note": "fait"}], "passe_minutes": 30}


# ---------------------------------------------------------------- mise en page
def test_sections_numerotees_toujours_presentes():
    for t in (BASE, COMPLETE):
        textes = [x for x, _, _, _ in tui.elements_fiche(t, 60)]
        for k, nom in enumerate(tui.SECTIONS[1:], 2):
            assert any(x.startswith(f"{k} · {nom}") for x in textes), (k, nom)
        assert {sec for _, _, _, sec in tui.elements_fiche(t, 60)} == {1, 2, 3, 4, 5, 6}


def test_section_vide_dit_quoi_faire_et_peut_etre_choisie():
    vides = {c[1] for _, _, c, _ in tui.elements_fiche(BASE, 60) if c and c[0] == "vide"}
    assert vides == {2, 3, 4, 5, 6}
    assert not any(c and c[0] == "vide" for _, _, c, _ in tui.elements_fiche(COMPLETE, 60))


def test_cibles_de_la_fiche_complete():
    cibles = [c for _, _, c, _ in tui.elements_fiche(COMPLETE, 60)]
    for attendu in (("champ", "titre"), ("champ", "recurrence"), ("champ", "apres"), ("champ", "tags"), ("champ", "id"),
                    ("etape", 0), ("etape", 1), ("description", None), ("note", 1), ("piece", 1), ("temps", 1)):
        assert attendu in cibles, attendu
    assert cibles.count(("description", None)) == 2                 # deux lignes, un seul élément
    assert cibles.count(("note", 1)) >= 2                           # date + texte sur plusieurs lignes
    assert None in cibles                                           # titres de section : pas choisissables


def test_lignes_fiche_garde_son_contrat():
    assert tui.lignes_fiche(COMPLETE, 60, 1) == [(x, s) for x, s, _, _ in tui.elements_fiche(COMPLETE, 60, 1)]
    textes = [x for x, _ in tui.lignes_fiche(COMPLETE, 60)]
    assert "5 · Pièces jointes (1)" in textes and any("plan.pdf" in x and "2.0 Ko" in x for x in textes)
    assert any(x.startswith("Après       abcdef12") for x in textes) and any(x.startswith("Bloquée par") for x in textes)


@pytest.mark.parametrize("n", [30, 40, 60])
def test_fiche_etroite(n):
    for texte, _, _, _ in tui.elements_fiche(COMPLETE, n):
        assert tui.largeur(texte) <= max(n, 36 + 12), texte          # seul l'identifiant complet peut dépasser


def test_taille_lisible():
    assert tui.taille_lisible(8) == "8 o" and tui.taille_lisible(2048) == "2.0 Ko" and tui.taille_lisible(3 * 1024 * 1024) == "3.0 Mo"


# ---------------------------------------------------------------- modèle, contre un vrai serveur
def _ouverte(hote, titre="Voyage"):
    t = une(hote.todo, titre)
    e = Etat(hote.client())
    e.charger()
    assert e.ouvrir_fiche(t["id"])
    return e, t


def _montre(hote, t):
    return hote.todo("show", t["id"], "--format", "json").json()


def test_modele_recurrence_et_dependances(hote):
    autre = une(hote.todo, "Avant")
    e, t = _ouverte(hote)
    assert e.definir_recurrence("weekly") and _montre(hote, t)["recurrence"] == "1w"           # forme normalisée par todo
    assert e.definir_recurrence("") and _montre(hote, t)["recurrence"] is None
    assert e.definir_dependances(autre["id"][:8]) and _montre(hote, t)["apres"] == [autre["id"]]
    assert e.fiche["apres"] == [autre["id"]]                         # fiche relue après l'écriture
    assert e.definir_dependances("") and _montre(hote, t)["apres"] == []


def test_modele_notes(hote):
    e, t = _ouverte(hote)
    assert e.noter("première") and e.noter("seconde")
    assert e.modifier_note(2, "seconde, corrigée") and [n["texte"] for n in _montre(hote, t)["notes"]] == ["première", "seconde, corrigée"]
    assert not e.modifier_note(1, "   ") and e.message[0] == "info"
    assert e.supprimer_note(1) and [n["texte"] for n in _montre(hote, t)["notes"]] == ["seconde, corrigée"]


def test_modele_pieces_jointes(hote, tmp_path):
    fichier = tmp_path / "plan.txt"
    fichier.write_bytes(b"contenu\x00binaire")
    e, t = _ouverte(hote)
    assert e.joindre(str(fichier), "le plan") and e.message == ("ok", "Fichier joint.")
    assert [p["nom"] for p in e.fiche["pieces_jointes"]] == ["plan.txt"]
    assert e.telecharger(1) == b"contenu\x00binaire"
    assert e.telecharger(2) is None and e.message[0] == "erreur"
    assert e.detacher(1) and _montre(hote, t).get("pieces_jointes", []) == []
    assert not e.joindre(str(tmp_path / "absent.txt")) and "illisible" in e.message[1]


def test_modele_supprimer_temps(hote):
    e, t = _ouverte(hote)
    assert e.noter_temps("30m", "un") and e.noter_temps("15m", "deux")
    assert e.supprimer_temps(1) and [x["note"] for x in _montre(hote, t)["temps"]] == ["deux"]


def test_modele_sans_fiche_ouverte(hote):
    une(hote.todo, "Seule")
    e = Etat(hote.client())
    e.charger()
    assert not e.supprimer_note(1) and not e.joindre("/etc/hostname") and e.telecharger(1) is None
    assert "Ouvrez d'abord la fiche" in e.message[1]


# ---------------------------------------------------------------- pseudo-terminal
def _editeur(tmp_path, texte):
    """Un « éditeur » non interactif : remplace le fichier par `texte` (comme si on l'avait tapé puis enregistré)."""
    script = tmp_path / "editeur.py"
    script.write_text("import sys\nopen(sys.argv[1], 'w', encoding='utf-8').write(" + repr(texte + "\n") + ")\n", encoding="utf-8")
    return f"{sys.executable} {script}"


def test_tui_fiche_curseur_sections_et_editeur(hote, tmp_path):
    t = une(hote.todo, "Fiche complète")
    hote.todo("step", "add", t["id"], "Billets")
    env = {**hote.todo.env, "TODO_CLIENT_TOKEN": JETON, "EDITOR": _editeur(tmp_path, "Écrit dans l'éditeur"), "VISUAL": ""}
    term = Terminal(env, hote.url)
    try:
        assert term.attendre("Fiche complète")
        time.sleep(0.8)
        term.envoyer("\r")
        assert term.attendre("1-6 section")                  # barre de la fiche
        term.envoyer("4")                                    # section Notes (vide)
        term.envoyer("+")                                    # note dans l'éditeur
        assert term.attendre("Note ajoutée.")
        term.envoyer("3")                                    # section Description (vide)
        term.envoyer("\r")                                   # Entrée : la description dans l'éditeur
        assert term.attendre("Tâche modifiée.")
        term.envoyer("1")                                    # retour au titre ; j descend sur « État », puis « Priorité »
        term.envoyer("jj\r")                                 # Entrée sur la priorité : la change
        assert term.attendre("Priorité : high.")
        term.envoyer("2 ")                                   # section Étapes : Espace coche l'étape choisie
        assert term.attendre("Étape cochée.")
        term.envoyer("4X")                                   # la note : X la supprime, après confirmation
        assert term.attendre("(o/N)")
        term.envoyer("o")
        assert term.attendre("Note supprimée")
        term.envoyer("\x1b")
        term.envoyer("q")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
    fiche = _montre(hote, t)
    assert fiche["description"] == "Écrit dans l'éditeur" and fiche["priorite"] == "high"
    assert fiche["notes"] == [] or all(n.get("action") != "note" for n in fiche["notes"])
    assert [e["fait"] for e in fiche["etapes"]] == [True]


def test_tui_editeur_introuvable(hote):
    une(hote.todo, "Sans éditeur")
    env = {**hote.todo.env, "TODO_CLIENT_TOKEN": JETON, "EDITOR": "/nulle/part/editeur", "VISUAL": ""}
    term = Terminal(env, hote.url)
    try:
        assert term.attendre("Sans éditeur")
        time.sleep(0.8)
        term.envoyer("\r")
        assert term.attendre("1-6 section")
        term.envoyer("D")
        assert term.attendre("Éditeur introuvable")
        term.envoyer("\x1b")
        term.envoyer("q")
        assert term.code_de_sortie() == 0                    # la TUI continue, l'écran est rétabli
    finally:
        term.fermer()
