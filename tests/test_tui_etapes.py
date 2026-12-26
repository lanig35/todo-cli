"""TUI : checklist dans la liste et la fiche (modèle, mise en page, pseudo-terminal)."""
import time

import pytest

from test_tui import JETON, Terminal, hote, une  # noqa: F401  (fixture : serveur réel dans un fil)
from todo_cli import tui
from todo_cli.tui_modele import Etat


def _fiche(hote, titre="Voyage", *textes):
    t = une(hote.todo, titre)
    for texte in textes:
        assert hote.todo("step", "add", t["id"], texte).code == 0
    e = Etat(hote.client())
    e.charger()
    assert e.ouvrir_fiche(t["id"])
    return e, t


def _textes(hote, t):
    return [(x["texte"], x["fait"]) for x in hote.todo("show", t["id"], "--format", "json").json()["etapes"]]


# ---------------------------------------------------------------- mise en page
ETAPES = [{"id": "s1", "texte": "Billets", "fait": True, "date_fait": "x"}, {"id": "s2", "texte": "Valises", "fait": False, "date_fait": None}]
BASE = {"id": "i" * 36, "titre": "Voyage", "statut": "A FAIRE", "priorite": "medium", "date_creation": "d", "tags": [], "notes": []}


def test_ligne_tache_montre_la_progression():
    segs = tui.ligne_tache({**BASE, "etapes": ETAPES}, 80, "2026-01-01")
    assert " [1/2]" in [s for s, _ in segs]
    assert sum(tui.largeur(s) for s, _ in segs) <= 80
    assert all("[" not in s for s, _ in tui.ligne_tache({**BASE, "etapes": []}, 80, "2026-01-01"))
    assert all("[" not in s for s, _ in tui.ligne_tache(BASE, 80, "2026-01-01"))          # tâche sans clé `etapes`
    for n in (0, 5, 24, 30):
        tui.ligne_tache({**BASE, "etapes": ETAPES}, n, "2026-01-01")                    # étroit : ne plante pas


def test_ligne_tache_termine_en_vert():
    faites = [{**e, "fait": True} for e in ETAPES]
    assert ("[2/2]", "vert") in [(s.strip(), st) for s, st in tui.ligne_tache({**BASE, "etapes": faites}, 80, "2026-01-01")]


def test_lignes_fiche_avec_etapes_et_selection():
    texte = [x for x, _ in tui.lignes_fiche({**BASE, "etapes": ETAPES}, 60, 1)]
    assert "2 · Étapes (1/2)" in texte                               # sections numérotées (touches 1 à 6, 4.83.0)
    assert any(x.startswith("  ☑") and "Billets" in x for x in texte)
    assert any(x.startswith("▸ ☐") and "Valises" in x for x in texte)
    assert not any(x.startswith("▸") for x in [x for x, _ in tui.lignes_fiche({**BASE, "etapes": ETAPES}, 60)])      # sans sélection
    sans = [x for x, _ in tui.lignes_fiche({**BASE, "etapes": []}, 60)]
    assert "2 · Étapes" in sans and "  aucune — + pour en ajouter" in sans           # section vide : montrée, avec ce qu'on peut y faire


# ---------------------------------------------------------------- modèle
def test_modele_cocher_et_decocher(hote):
    e, t = _fiche(hote, "Voyage", "a", "b")
    assert e.basculer_etape() and e.message == ("ok", "Étape cochée.")
    assert _textes(hote, t) == [("a", True), ("b", False)] and e.fiche["progression"] == {"faits": 1, "total": 2}
    e.bouger_etape(1)
    assert e.etape == 1 and e.basculer_etape()
    assert e.basculer_etape() is True and e.message == ("ok", "Étape décochée.")
    assert _textes(hote, t) == [("a", True), ("b", False)]
    e.bouger_etape(5)
    assert e.etape == 1                                    # borné
    e.bouger_etape(-9)
    assert e.etape == 0


def test_modele_ajouter_modifier_supprimer(hote):
    e, t = _fiche(hote, "Voyage", "a")
    assert e.ajouter_etape("b") and e.etape == 1 and e.message == ("ok", "Étape ajoutée.")
    assert e.modifier_etape("b bis")
    assert _textes(hote, t) == [("a", False), ("b bis", False)]
    assert e.supprimer_etape() and _textes(hote, t) == [("a", False)] and e.etape == 0
    assert e.ajouter_etape("  ") is False and e.message == ("info", "Étape vide.")
    assert e.modifier_etape("") is False


def test_modele_deplacer_suit_la_selection(hote):
    e, t = _fiche(hote, "Voyage", "a", "b", "c")
    assert e.deplacer_etape(-1) is False and "première" in e.message[1]
    assert e.deplacer_etape(1) and e.etape == 1
    assert [x for x, _ in _textes(hote, t)] == ["b", "a", "c"]
    e.etape = 2
    assert e.deplacer_etape(1) is False and "dernière" in e.message[1]
    e.etape = 2
    assert e.deplacer_etape(-1) and e.etape == 1 and [x for x, _ in _textes(hote, t)] == ["b", "c", "a"]


def test_modele_sans_etape_ni_fiche(hote):
    e = Etat(hote.client())
    e.charger()
    assert e.basculer_etape() is False and e.ajouter_etape("x") is False
    e, _ = _fiche(hote, "Seule")
    assert e.basculer_etape() is False and e.message[0] == "info"
    assert e.supprimer_etape() is False and e.deplacer_etape(1) is False


def test_modele_limite_de_20(hote):
    e, t = _fiche(hote, "Pleine", *[f"e{i}" for i in range(20)])
    assert e.ajouter_etape("de trop") is False and e.message[0] == "erreur"
    assert len(_textes(hote, t)) == 20


def test_modele_conflit_sur_etape(hote):
    e, t = _fiche(hote, "Voyage", "a")
    hote.todo("task", "edit", t["id"], "--title", "Changée ailleurs")
    assert e.basculer_etape() is False and "modifiée ailleurs" in e.message[1]
    assert _textes(hote, t) == [("a", False)]
    assert e.fiche["titre"] == "Changée ailleurs" and e.basculer_etape()                  # fiche relue : on peut recommencer


def test_modele_terminer_avec_etapes_ouvertes(hote):
    hote.todo("config", "set", "steps.on_done", "refuse")
    e, t = _fiche(hote, "Voyage", "a")
    assert e.basculer_termine() is False and e.refus_etapes is True
    assert hote.todo("show", t["id"], "--format", "json").json()["statut"] == "A FAIRE"
    assert e.basculer_termine(True) is True and e.refus_etapes is False
    assert hote.todo("show", t["id"], "--format", "json").json()["statut"] == "TERMINE"


def test_modele_refus_etapes_remis_a_zero(hote):
    hote.todo("config", "set", "steps.on_done", "refuse")
    e, t = _fiche(hote, "Voyage", "a")
    assert e.basculer_termine() is False and e.refus_etapes
    assert e.basculer_etape()                              # toutes les étapes cochées : plus de refus
    assert e.basculer_termine() is True and e.refus_etapes is False


def test_modele_la_liste_porte_la_progression(hote):
    e, t = _fiche(hote, "Voyage", "a", "b")
    hote.todo("step", "done", t["id"], "1")
    e.charger()
    assert e.courante()["progression"] == {"faits": 1, "total": 2}


# ---------------------------------------------------------------- pseudo-terminal
def _chargee(term):
    """La liste s'affiche avant la fin du chargement (projets) : pendant l'attente, la TUI ignore le clavier."""
    time.sleep(0.8)


def test_tui_etapes_dans_un_pseudo_terminal(hote):
    t = une(hote.todo, "Préparer le voyage")
    hote.todo("step", "add", t["id"], "Billets")
    hote.todo("step", "add", t["id"], "Valises")
    env = {**hote.todo.env, "TODO_CLIENT_TOKEN": JETON}
    term = Terminal(env, hote.url)
    try:
        assert term.attendre("Préparer le voyage") and term.attendre("[0/2]")
        _chargee(term)
        term.envoyer("\r")
        assert term.attendre("Étapes (0/2)") and term.attendre("Billets")
        term.envoyer(" ")                                    # coche la première étape
        assert term.attendre("Étape cochée.")                 # curses ne réécrit que les cellules modifiées : l'état est vérifié à la fin
        term.envoyer("]")
        term.envoyer("+")
        assert term.attendre("Nouvelle étape :")
        term.envoyer("Passeport\r")
        assert term.attendre("Étape ajoutée.")
        term.envoyer("\x1b")
        term.envoyer("q")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
    assert [(e["texte"], e["fait"]) for e in hote.todo("show", t["id"], "--format", "json").json()["etapes"]] == \
           [("Billets", True), ("Valises", False), ("Passeport", False)]


def test_tui_terminer_avec_etapes_propose_de_forcer(hote):
    hote.todo("config", "set", "steps.on_done", "refuse")
    t = une(hote.todo, "Avec étape")
    hote.todo("step", "add", t["id"], "Reste à faire")
    env = {**hote.todo.env, "TODO_CLIENT_TOKEN": JETON}
    term = Terminal(env, hote.url)
    try:
        assert term.attendre("Avec étape")
        _chargee(term)
        term.envoyer("d")
        assert term.attendre("Terminer quand même ?")
        term.envoyer("o")
        assert term.attendre("Tâche terminée")
        term.envoyer("q")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
    assert hote.todo("show", t["id"], "--format", "json").json()["statut"] == "TERMINE"
