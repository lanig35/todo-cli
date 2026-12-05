"""TUI : historique d'une tâche (modèle, mise en page, pseudo-terminal)."""
import pytest

from test_tui import JETON, Terminal, hote, une  # noqa: F401  (fixture : serveur réel dans un fil)
from test_tui_etapes import _chargee
from todo_cli import tui
from todo_cli.tui_modele import Etat


def _fiche(hote, titre="Doc", *descriptions):
    t = une(hote.todo, titre)
    for d in descriptions:
        assert hote.todo("task", "edit", t["id"], "--desc", d).code == 0
    e = Etat(hote.client())
    e.charger()
    assert e.ouvrir_fiche(t["id"])
    return e, t


def _description(hote, t):
    return hote.todo("show", t["id"], "--format", "json").json()["description"]


VERSIONS = [{"n": 3, "date": "d3", "origine": "m", "commande": "edit", "champs": ["description"]},
            {"n": 2, "date": "d2", "origine": "m", "commande": "edit", "champs": ["titre", "tags"]},
            {"n": 1, "date": "d1", "origine": "m", "commande": "add", "champs": None}]


# ---------------------------------------------------------------- mise en page
def test_lignes_historique_selection_et_comparaison():
    texte = [x for x, _ in tui.lignes_historique(VERSIONS, 1, [("description", "a", "b")], 80)]
    assert any(x.startswith("  v3") for x in texte) and any(x.startswith("▸ v2") for x in texte)
    assert any("titre, tags" in x for x in texte) and any("(version initiale)" in x for x in texte)
    assert "Version 2 → état actuel" in texte and any("description" in x and "a → b" in x for x in texte)


def test_lignes_historique_etat_actuel_et_identique():
    assert "C'est l'état actuel de la tâche." in [x for x, _ in tui.lignes_historique(VERSIONS, 0, None, 80)]
    assert any("rien à restaurer" in x for x, _ in tui.lignes_historique(VERSIONS, 1, [], 80))
    for n in (0, 5, 30):
        tui.lignes_historique(VERSIONS, 2, [("c", "x" * 90, "y")], n)                  # étroit : ne plante pas


# ---------------------------------------------------------------- modèle
def test_modele_liste_les_versions_la_plus_recente_d_abord(hote):
    e, _ = _fiche(hote, "Doc", "Un", "Deux")
    assert e.ouvrir_historique()
    assert [v["n"] for v in e.versions] == [3, 2, 1] and e.version_sel == 0
    e.bouger_version(5)
    assert e.version_sel == 2
    e.bouger_version(-9)
    assert e.version_sel == 0


def test_modele_sans_historique(hote):
    hote.todo("config", "set", "history.enabled", "false")
    e, _ = _fiche(hote, "Neuve")
    assert not e.ouvrir_historique() and e.message[0] == "info"


def test_modele_comparaison(hote):
    e, _ = _fiche(hote, "Doc", "Un", "Deux")
    e.ouvrir_historique()
    assert e.comparer_version() is None                                              # l'état actuel
    e.bouger_version(1)                                                              # v2 : description « Un »
    assert e.comparer_version() == [("description", "Un", "Deux")]
    e.bouger_version(1)                                                              # v1 : sans description
    assert ("description", "—", "Deux") in e.comparer_version()


def test_modele_restaurer(hote):
    e, t = _fiche(hote, "Doc", "Un", "Deux")
    e.ouvrir_historique()
    assert not e.restaurer_version() and _description(hote, t) == "Deux"             # l'état actuel : rien à faire
    e.bouger_version(1)
    assert e.restaurer_version() and e.message == ("ok", "Version 2 restaurée.")
    assert _description(hote, t) == "Un" and e.fiche["description"] == "Un"


def test_modele_restaurer_refuse_si_modifiee_ailleurs(hote):
    e, t = _fiche(hote, "Doc", "Un", "Deux")
    e.ouvrir_historique()
    e.bouger_version(1)
    hote.todo("task", "edit", t["id"], "--desc", "Ailleurs")
    assert not e.restaurer_version()
    assert _description(hote, t) == "Ailleurs"


# ---------------------------------------------------------------- pseudo-terminal
def test_tui_historique_dans_un_pseudo_terminal(hote):
    t = une(hote.todo, "Rapport")
    hote.todo("task", "edit", t["id"], "--desc", "Premier jet")
    hote.todo("task", "edit", t["id"], "--desc", "Version finale")
    env = {**hote.todo.env, "TODO_CLIENT_TOKEN": JETON}
    term = Terminal(env, hote.url)
    try:
        assert term.attendre("Rapport")
        _chargee(term)
        term.envoyer("\r")
        assert term.attendre("Version finale")
        term.envoyer("H")
        assert term.attendre("Versions (la première est l'état actuel)")
        term.envoyer("j")
        assert term.attendre("Version 2 → état actuel")
        term.envoyer("R")
        assert term.attendre("Restaurer la version 2 ?")
        term.envoyer("o")
        assert term.attendre("Version 2 restaurée.")
        term.envoyer("\x1b")
        term.envoyer("q")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
    assert _description(hote, t) == "Premier jet"
