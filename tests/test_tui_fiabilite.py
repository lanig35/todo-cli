"""TUI 4.84.0 : erreurs expliquées et gardées dans un journal, jeton de lecture seule signalé, `u` pour annuler.

Côté serveur : l'en-tête `X-Todo-Access` (niveau du jeton) sur chaque réponse authentifiée.
"""
import time

import pytest

pytest.importorskip("curses")

from test_api_lecture_seule import LECTURE, lancer  # noqa: F401, E402  (fixture : serveur avec un jeton de lecture)
from test_tui import JETON, Terminal, une  # noqa: E402
from todo_cli import tui  # noqa: E402
from todo_cli.client import ErreurClient  # noqa: E402
from todo_cli.tui_modele import Etat, expliquer  # noqa: E402


@pytest.fixture
def hote(lancer):  # noqa: F811
    return lancer()


# ---------------------------------------------------------------- serveur : X-Todo-Access
def test_en_tete_du_niveau_du_jeton(hote):
    une(hote.todo, "Lire")
    complet, lecture = hote.client(), hote.client(LECTURE)
    assert complet.acces is None                                    # rien de connu avant la première réponse
    complet.taches()
    lecture.taches()
    assert (complet.acces, complet.lecture_seule) == ("full", False)
    assert (lecture.acces, lecture.lecture_seule) == ("read", True)
    s = complet.session
    assert "X-Todo-Access" not in s.get(hote.url + "/api/v1/health").headers                  # publique : pas de niveau
    assert "X-Todo-Access" not in s.get(hote.url + "/api/v1/tasks", headers={"Authorization": "Bearer faux"}).headers
    refus = lecture.session.post(hote.url + "/api/v1/tasks", json={"titre": "Non"})
    assert refus.status_code == 403 and "X-Todo-Access" not in refus.headers                    # refusée avant d'être servie


# ---------------------------------------------------------------- explications (sans serveur)
@pytest.mark.parametrize("erreur, court, remede", [
    (ErreurClient(403, "read_only_token", "ce jeton ne permet que la lecture ([server] read_token)"), "Jeton de lecture seule",
     "TODO_CLIENT_TOKEN"),
    (ErreurClient(429, "too_many_attempts", "trop d'échecs ; réessayer dans 240 s"), "(240 s)", "todo redis logins --unblock"),
    (ErreurClient(401, "unauthorized", "jeton manquant ou invalide"), "Jeton refusé", "TODO_CLIENT_TOKEN"),
    (ErreurClient(0, "unreachable", "serveur injoignable : ConnectionError"), "Serveur injoignable", "todo serve"),
])
def test_expliquer(erreur, court, remede):
    c, long = expliquer(erreur, "http://pi:8765")
    assert court in c and "(L" in c and len(c) < 100                 # tient sur la ligne d'état
    assert remede in long


def test_expliquer_autre_erreur_garde_le_message():
    assert expliquer(ErreurClient(422, "invalid_date", "date invalide : « demian »")) == ("date invalide : « demian »",) * 2


def test_journal_et_indicateurs():
    class Faux:
        lecture_seule, base = True, "http://x"
    e = Etat(Faux())
    assert tui.indicateurs(e) == "lecture seule"
    assert tui.lignes_journal(e.journal, 60) == [("Aucune erreur depuis le lancement de la TUI.", "dim")]
    for _ in range(3):
        e.signaler(ErreurClient(403, "read_only_token", "ce jeton ne permet que la lecture"))
    assert e.message[1].startswith("Jeton de lecture seule") and e.non_lues == 3
    assert tui.indicateurs(e) == "lecture seule · ⚠ 3 erreurs (L)"
    texte = "\n".join(x for x, _ in tui.lignes_journal(e.lire_journal(), 60))
    assert "403 read_only_token" in texte and "TODO_CLIENT_TOKEN" in texte and "Serveur : ce jeton" in texte
    assert e.non_lues == 0 and tui.indicateurs(e) == "lecture seule"
    for _ in range(60):
        e.noter_au_journal("x")
    assert len(e.journal) == 50                                      # borné


# ---------------------------------------------------------------- modèle, contre un vrai serveur
def test_modele_lecture_seule(hote):
    une(hote.todo, "Lire seulement")
    e = Etat(hote.client(LECTURE))
    e.charger()
    assert e.lecture_seule
    assert not e.ajouter("Non") and e.message[1].startswith("Jeton de lecture seule") and e.non_lues == 1


def test_modele_annuler(hote):
    t = une(hote.todo, "Essai")
    e = Etat(hote.client())
    e.charger()
    assert e.ouvrir_fiche(t["id"]) and e.basculer_termine()
    n, entree = e.preparer_annulation()
    assert entree["type"] == "done" and e.decrire_changement(entree).startswith("tâche terminée « Essai » (")
    hote.todo("add", "Ailleurs")                                     # quelqu'un d'autre écrit entre-temps
    assert not e.annuler(n) and "a changé entre-temps" in e.message[1]
    assert hote.todo("show", t["id"], "--format", "json").json()["statut"] != "A FAIRE"   # rien n'a été annulé
    n, entree = e.preparer_annulation()
    assert e.decrire_changement(entree).startswith("ajout « Ailleurs »")
    assert e.annuler(n)                                              # annule l'ajout d'« Ailleurs »
    assert "Ailleurs" not in [x["titre"] for x in hote.todo("list", "--format", "json").json()]
    n, entree = e.preparer_annulation()
    assert entree["type"] == "undo" and e.annuler(n)                 # u de nouveau : rétablit
    assert "Ailleurs" in [x["titre"] for x in hote.todo("list", "--format", "json").json()]


def test_modele_annuler_un_ajout_ferme_la_fiche(hote):
    une(hote.todo, "Avant")                                          # todo undo restaure une sauvegarde : il en faut une avant l'ajout
    e = Etat(hote.client())
    e.charger()
    assert e.ajouter("Éphémère")
    t = next(x for x in e.taches if x["titre"] == "Éphémère")
    assert e.ouvrir_fiche(t["id"])
    n, _ = e.preparer_annulation()
    ok = e.annuler(n)
    assert ok and e.fiche is None, e.message


def test_modele_rien_a_annuler(hote):
    e = Etat(hote.client())
    e.charger()
    assert e.preparer_annulation() is None and "Rien à annuler" in e.message[1]


# ---------------------------------------------------------------- pseudo-terminal
def test_tui_lecture_seule_et_journal(hote):
    une(hote.todo, "Consulter")
    term = Terminal({**hote.todo.env, "TODO_CLIENT_TOKEN": LECTURE}, hote.url)
    try:
        assert term.attendre("lecture seule")                        # dès le démarrage, dans la barre de titre
        time.sleep(0.8)
        term.envoyer("a")
        assert term.attendre("Nouvelle tâche :")
        term.envoyer("Refusée\r")
        assert term.attendre("Jeton de lecture seule")
        assert term.attendre("1 erreur (L)")
        term.sortie = b""
        term.envoyer("L")
        assert term.attendre("journal des erreurs")
        assert term.attendre("TODO_CLIENT_TOKEN")
        term.envoyer("q")
        term.envoyer("q")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
    assert "Refusée" not in [x["titre"] for x in hote.todo("list", "--format", "json").json()]


def test_tui_u_annule_puis_retablit(hote):
    une(hote.todo, "Garder")
    term = Terminal({**hote.todo.env, "TODO_CLIENT_TOKEN": JETON}, hote.url)
    try:
        assert term.attendre("Garder")
        time.sleep(0.8)
        term.envoyer("a")
        assert term.attendre("Nouvelle tâche :")
        term.envoyer("Par erreur\r")
        assert term.attendre("Tâche ajoutée.")
        term.envoyer("u")
        assert term.attendre("ajout « Par erreur »")                 # ce qui va être annulé, avant de confirmer
        term.envoyer("o")
        assert term.attendre("Patientez")
        time.sleep(1.5)
        assert "Par erreur" not in [x["titre"] for x in hote.todo("list", "--format", "json").json()]
        term.envoyer("u")
        assert term.attendre("Rétablir ce qui a été annulé")
        term.envoyer("o")
        time.sleep(1.5)
        term.envoyer("q")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
    assert "Par erreur" in [x["titre"] for x in hote.todo("list", "--format", "json").json()]
