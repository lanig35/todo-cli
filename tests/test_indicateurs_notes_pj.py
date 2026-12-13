"""Web et TUI : indicateurs du nombre de notes et de pièces jointes (liste, agenda, fiche)."""
import re
import time

import pytest

from test_web import web, une as une_web, _etag  # noqa: F401
from test_tui import JETON, Terminal, hote, une as une_tui  # noqa: F401
from todo_cli import tui
from todo_cli.tui_modele import Etat


@pytest.fixture
def fichiers(tmp_path):
    for nom in ("a.txt", "b.txt"):
        (tmp_path / nom).write_text(nom)
    return tmp_path


def _garnir(todo, titre, notes=0, pieces=(), dossier=None):
    """Crée une tâche (`todo` : l'assistant `Todo`) avec `notes` notes et les pièces jointes `pieces` prises dans `dossier`."""
    assert todo("add", titre).code == 0
    t = todo.une(titre)
    for i in range(notes):
        assert todo("note", "add", t["id"], f"note {i}").code == 0
    for nom in pieces:
        assert todo("attachment", "add", t["id"], dossier / nom).code == 0
    return t


# ---------------------------------------------------------------- web
def test_web_liste_montre_les_nombres(web, fichiers):
    _garnir(web.todo, "Riche", 2, ("a.txt", "b.txt"), fichiers)
    _garnir(web.todo, "Notes seules", 1)
    _garnir(web.todo, "Pj seule", 0, ("a.txt",), fichiers)
    une_web(web, "Vide")
    page = web.get("/").text
    ligne = {t: re.search(rf"<tr[^>]*>(?:(?!</tr>).)*{t}(?:(?!</tr>).)*</tr>", page, re.S).group(0) for t in ("Riche", "Notes seules", "Pj seule", "Vide")}
    note, pj = '<use href="#i-note"></use></svg>', '<use href="#i-trombone"></use></svg>'                 # icônes SVG depuis 4.40.0 (📝 et 📎 avant)
    assert note + " 2" in ligne["Riche"] and pj + " 2" in ligne["Riche"]
    assert note + " 1" in ligne["Notes seules"] and pj not in ligne["Notes seules"]
    assert pj + " 1" in ligne["Pj seule"] and note not in ligne["Pj seule"]
    assert note not in ligne["Vide"] and pj not in ligne["Vide"]
    assert 'title="2 notes"' in ligne["Riche"] and 'title="1 note"' in ligne["Notes seules"]
    assert 'title="2 pièces jointes"' in ligne["Riche"] and 'title="1 pièce jointe"' in ligne["Pj seule"]


def test_web_les_indicateurs_pointent_vers_la_fiche(web, fichiers):
    t = _garnir(web.todo, "Riche", 1, ("a.txt",), fichiers)
    page = web.get("/").text
    assert f"/tasks/{t['id']}#notes" in page and f"/tasks/{t['id']}#pieces" in page
    fiche = web.get(f"/tasks/{t['id']}").text
    assert 'id="notes"' in fiche and 'id="pieces"' in fiche


def test_web_fiche_nombres_dans_les_titres(web, fichiers):
    t = _garnir(web.todo, "Riche", 3, ("a.txt", "b.txt"), fichiers)
    fiche = web.get(f"/tasks/{t['id']}").text
    assert re.search(r'id="notes">Notes <span[^>]*>3</span>', fiche) and re.search(r'id="titre-pieces">Pièces jointes <span[^>]*>2</span>', fiche)
    v = une_web(web, "Vide")
    fiche = web.get(f"/tasks/{v['id']}").text
    # 4.43.0 : la section des pièces jointes est toujours là (pour en joindre), sans compteur quand elle est vide
    assert re.search(r'id="notes">Notes\s*</h2>', fiche) and re.search(r'id="titre-pieces">Pièces jointes</h2>', fiche)


def test_web_agenda_et_vues_montrent_aussi_les_indicateurs(web):
    t = une_web(web, "Demain")
    web.todo("task", "edit", t["id"], "--due", "today")
    web.todo("note", "add", t["id"], "x")
    assert '<use href="#i-note"></use></svg> 1' in web.get("/agenda").text


def test_web_note_ajoutee_depuis_la_fiche_met_a_jour_l_indicateur(web):
    t = une_web(web, "T")
    web.post(f"/tasks/{t['id']}/note", {"note": "bonjour", "etag": _etag(web, t)})
    assert '<use href="#i-note"></use></svg> 1' in web.get("/").text


# ---------------------------------------------------------------- TUI : mise en page
BASE = {"id": "i" * 36, "titre": "Une tâche", "statut": "A FAIRE", "priorite": "medium", "date_creation": "d", "tags": []}


def _ligne(t, n=80):
    return "".join(s for s, _ in tui.ligne_tache(t, n, "2026-01-01"))


def test_tui_ligne_montre_les_nombres():
    assert " ✎2 ⧉1" in _ligne({**BASE, "notes": [{}, {}], "pieces_jointes": [{}]})
    seule = _ligne({**BASE, "notes": [{}], "pieces_jointes": []})
    assert " ✎1" in seule and "⧉" not in seule
    seule = _ligne({**BASE, "notes": [], "pieces_jointes": [{}, {}, {}]})
    assert " ⧉3" in seule and "✎" not in seule
    for t in ({**BASE, "notes": [], "pieces_jointes": []}, BASE):                       # aucune note ni pièce, ou clés absentes
        assert "✎" not in _ligne(t) and "⧉" not in _ligne(t)


def test_tui_ligne_combine_etapes_notes_et_pieces_sans_deborder():
    t = {**BASE, "titre": "Titre assez long pour être tronqué proprement", "tags": ["a"], "notes": [{}] * 12,
         "pieces_jointes": [{}] * 3, "etapes": [{"fait": True}, {"fait": False}]}
    for n in (80, 50, 40, 30):
        segs = tui.ligne_tache(t, n, "2026-01-01")
        assert sum(tui.largeur(s) for s, _ in segs) <= n, n
    assert not any("✎" in s for s, _ in tui.ligne_tache(t, 30, "2026-01-01"))          # trop étroit : le titre passe d'abord
    ligne = _ligne(t)
    assert " [1/2]" in ligne and " ✎12 ⧉3" in ligne


def test_tui_fiche_compte_les_pieces():
    t = {**BASE, "notes": [], "pieces_jointes": [{"nom": "a.txt"}, {"nom": "b.txt"}]}
    assert "Pièces jointes (2)" in [x for x, _ in tui.lignes_fiche(t, 60)]


# ---------------------------------------------------------------- TUI : bout en bout
def test_tui_liste_recue_du_serveur_porte_les_compteurs(hote, fichiers):
    t = _garnir(hote.todo, "Riche", 2, ("a.txt",), fichiers)
    e = Etat(hote.client())
    e.charger()
    courante = e.courante()
    assert len(courante["notes"]) == 2 and len(courante["pieces_jointes"]) == 1
    assert " ✎2 ⧉1" in _ligne(courante)


def test_tui_pseudo_terminal(hote, fichiers):
    _garnir(hote.todo, "Riche", 2, ("a.txt",), fichiers)
    env = {**hote.todo.env, "TODO_CLIENT_TOKEN": JETON}
    term = Terminal(env, hote.url)
    try:
        assert term.attendre("Riche") and term.attendre("✎2") and term.attendre("⧉1")
        time.sleep(0.8)                                       # la TUI ignore le clavier tant que le chargement n'est pas fini
        term.envoyer("q")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
