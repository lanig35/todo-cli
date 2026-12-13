"""Pagination : total de `list`, champ `total` de l'API, pages de l'interface web, blocs de la TUI."""
import json
import re

import pytest

from test_web import web, une as une_web  # noqa: F401
from test_tui import JETON, hote  # noqa: F401
from todo_cli.tui_modele import Etat


def _creer(todo, n):
    todo.seed(*({"cle": f"k{i:03d}", "titre": f"Tâche {i:03d}", "creation": f"2026-01-01 10:{i // 60:02d}"} for i in range(n)))


def _titres(page):
    # le texte des liens seulement : depuis 4.38.0, la case à cocher de chaque ligne répète le titre dans son aria-label
    return re.findall(r">(Tâche \d{3})<", re.sub(r"<(nav|form)\b.*?</\1>", "", page, flags=re.S))


# ---------------------------------------------------------------- CLI
def test_list_with_total_donne_le_total_avant_decoupage(todo):
    _creer(todo, 5)
    d = todo("list", "--format", "json", "--limit", "2", "--start", "2", "--with-total").json()
    assert d["total"] == 5 and d["start"] == 2 and len(d["tasks"]) == 2
    assert todo("list", "--format", "json", "--limit", "2").json().__class__ is list      # sans l'option : tableau nu


def test_list_with_total_au_dela_de_la_fin_et_liste_vide(todo):
    _creer(todo, 3)
    assert todo("list", "--format", "json", "--start", "9", "--with-total").json() == {"total": 3, "start": 9, "tasks": []}
    assert todo("list", "--format", "json", "--search", "zzz", "--with-total").json() == {"total": 0, "start": 1, "tasks": []}


def test_list_with_total_compte_apres_filtres(todo):
    _creer(todo, 4)
    assert todo("add", "Autre", "--tag", "x").code == 0
    d = todo("list", "--format", "json", "--tag", "x", "--limit", "1", "--with-total").json()
    assert d["total"] == 1 and d["tasks"][0]["titre"] == "Autre"


# ---------------------------------------------------------------- API
def test_api_total(hote):
    _creer(hote.todo, 5)
    c = hote.client()
    taches, total = c.taches_page(limit=2, start=3)
    assert total == 5 and [t["titre"] for t in taches] == ["Tâche 002", "Tâche 003"]
    assert len(c.taches()) == 5                      # `taches` reste une simple liste


# ---------------------------------------------------------------- web
def test_web_pages(web, monkeypatch):
    _creer(web.todo, 7)
    monkeypatch.setenv("TODO_WEB_PAGE_SIZE", "3")
    p1 = web.get("/").text
    assert _titres(p1) == ["Tâche 000", "Tâche 001", "Tâche 002"]
    assert "Page 1 sur 3" in p1 and "7 tâches" in p1 and "Suivant" in p1 and 'rel="next"' in p1 and 'rel="prev"' not in p1
    p3 = web.get("/?page=3").text
    assert _titres(p3) == ["Tâche 006"] and 'rel="next"' not in p3 and 'rel="prev"' in p3


def test_web_page_hors_limites_ramenee_a_la_derniere(web, monkeypatch):
    _creer(web.todo, 7)
    monkeypatch.setenv("TODO_WEB_PAGE_SIZE", "3")
    assert _titres(web.get("/?page=99").text) == ["Tâche 006"]
    assert _titres(web.get("/?page=abc").text)[0] == "Tâche 000"
    assert _titres(web.get("/?page=0").text)[0] == "Tâche 000"


def test_web_navigation_conserve_les_filtres(web, monkeypatch):
    _creer(web.todo, 7)
    monkeypatch.setenv("TODO_WEB_PAGE_SIZE", "3")
    page = web.get("/?q=Tâche&prio=medium").text
    lien = re.search(r'rel="next" href="([^"]+)"', page).group(1).replace("&amp;", "&")
    assert "page=2" in lien and "q=T" in lien and "prio=medium" in lien


def test_web_sans_pagination_si_une_seule_page_ou_zero(web, monkeypatch):
    _creer(web.todo, 4)
    monkeypatch.setenv("TODO_WEB_PAGE_SIZE", "10")
    p = web.get("/").text
    assert len(_titres(p)) == 4 and "Pagination" not in p and "4 tâches" in p
    monkeypatch.setenv("TODO_WEB_PAGE_SIZE", "0")
    p = web.get("/").text
    assert len(_titres(p)) == 4 and "Pagination" not in p


def test_web_les_actions_ramenent_a_la_meme_page(web, monkeypatch):
    _creer(web.todo, 7)
    monkeypatch.setenv("TODO_WEB_PAGE_SIZE", "3")
    p2 = web.get("/?page=2").text
    assert 'name="next" value="/?page=2"' in p2


# ---------------------------------------------------------------- TUI
def test_tui_blocs(hote):
    _creer(hote.todo, 10)
    e = Etat(hote.client(), bloc=4)
    assert e.charger()
    assert len(e.taches) == 4 and e.total == 10 and e.reste() == 6
    e.sel = 3
    assert e.besoin_suite() and e.charger_suite()
    assert len(e.taches) == 8 and e.reste() == 2
    assert [t["titre"] for t in e.taches] == [f"Tâche {i:03d}" for i in range(8)]       # ni doublon ni trou
    assert e.charger_suite() and len(e.taches) == 10 and not e.besoin_suite()


def test_tui_pas_de_suite_inutile_en_haut_de_liste(hote):
    _creer(hote.todo, 30)
    e = Etat(hote.client(), bloc=20)
    e.charger()
    e.sel = 2
    assert not e.besoin_suite()
    e.sel = 16
    assert e.besoin_suite()


def test_tui_fin_charge_tout(hote):
    _creer(hote.todo, 10)
    e = Etat(hote.client(), bloc=3)
    e.charger()
    e.aller(True)
    assert len(e.taches) == 10 and e.sel == 9
    e.aller(False)
    assert e.sel == 0


def test_tui_rechargement_garde_les_blocs_charges(hote):
    _creer(hote.todo, 10)
    e = Etat(hote.client(), bloc=4)
    e.charger()
    e.charger_suite()
    e.sel = 5
    cible = e.courante()["id"]
    assert e.charger() and len(e.taches) == 8 and e.courante()["id"] == cible


def test_tui_changer_de_filtre_repart_du_premier_bloc(hote):
    _creer(hote.todo, 10)
    e = Etat(hote.client(), bloc=4)
    e.charger()
    e.charger_suite()
    assert len(e.taches) == 8
    e.definir_recherche("Tâche")
    assert len(e.taches) == 4 and e.total == 10


def test_tui_sans_bloc_tout_est_charge(hote):
    _creer(hote.todo, 10)
    e = Etat(hote.client())
    e.charger()
    assert len(e.taches) == 10 and e.total == 10 and e.reste() == 0


def test_tui_action_garde_la_position_dans_un_bloc_suivant(hote):
    for i in range(10):
        assert hote.todo("add", f"Tâche {i:03d}").code == 0
    e = Etat(hote.client(), bloc=4)
    e.charger()
    e.charger_suite()
    e.sel = 6
    titre = e.courante()["titre"]
    assert e.basculer_termine()                         # sort de la liste « à faire »
    assert titre not in [t["titre"] for t in e.taches] and e.total == 9 and len(e.taches) == 8


def test_tui_pseudo_terminal_charge_par_blocs(hote):
    import time
    from test_tui import Terminal
    _creer(hote.todo, 30)
    env = {**hote.todo.env, "TODO_CLIENT_TOKEN": JETON, "TODO_TUI_CHUNK": "10"}
    term = Terminal(env, hote.url)
    try:
        assert term.attendre("10 sur 30 tâches")
        time.sleep(0.8)
        term.envoyer("\x1bOF")                  # End : tout charger
        assert term.attendre("30 tâche(s)")
        term.envoyer("q")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
