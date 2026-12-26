"""TUI 4.85.0 : liste groupée par échéance (V), tableau par état (b), panneau des filtres (F)."""
import datetime
import time

import pytest

pytest.importorskip("curses")

from test_tui import JETON, Terminal, hote, une  # noqa: F401, E402  (fixture : serveur réel dans un fil)
from todo_cli import tui  # noqa: E402
from todo_cli.tui_modele import (COLONNES, ECHEANCES, BLOCAGES, Etat, colonnes_tableau, groupe_echeance,  # noqa: E402
                                 passage)

AUJ = datetime.date(2026, 12, 26)


def jour(n):
    return (datetime.date.today() + datetime.timedelta(days=n)).isoformat()


# ---------------------------------------------------------------- fonctions pures
@pytest.mark.parametrize("echeance, groupe", [("2026-12-20", 0), ("2026-12-25", 0), ("2026-12-26", 1), ("2026-12-27", 2),
                                              ("2027-01-02", 3), ("2027-01-03", 4), ("", 5), ("pas une date", 5),
                                              ("2026-12-26 18:00", 1)])
def test_groupe_echeance(echeance, groupe):
    assert groupe_echeance({"date_echeance": echeance}, AUJ) == groupe


def test_lignes_groupees():
    taches = [{"date_echeance": d} for d in (jour(-2), jour(-1), jour(0), "", "")]
    lignes = tui.lignes_groupees(taches, datetime.date.today().isoformat())
    assert lignes == [("groupe", 0, 2), ("tache", 0), ("tache", 1), ("groupe", 1, 1), ("tache", 2), ("groupe", 5, 2), ("tache", 3),
                      ("tache", 4)]


def _t(etat):
    return {"etat": etat, "statut": "TERMINE" if etat in ("done", "cancelled") else "A FAIRE"}


def test_colonnes_selon_le_filtre_d_etat():
    taches = [_t(x) for x in ("todo", "doing", "paused", "done", "cancelled", "todo")]
    assert colonnes_tableau(taches, "todo") == [("todo", [0, 5]), ("doing", [1]), ("paused", [2])]
    assert colonnes_tableau(taches, "done") == [("done", [3]), ("cancelled", [4])]
    assert [c for c, _ in colonnes_tableau(taches, "")] == list(COLONNES)
    assert colonnes_tableau(taches, "paused") == [("paused", [2])]


def test_passages():
    assert passage("todo", "doing") == "start" and passage("doing", "todo") == "unstart"
    assert passage("doing", "paused") == "pause" and passage("paused", "doing") == "resume" and passage("paused", "done") == "done"
    assert passage("todo", "paused") is None and passage("done", "cancelled") is None


def test_carte_tableau():
    texte, style = tui.carte_tableau({"titre": "Appeler Paul", "priorite": "high", "date_echeance": "2020-01-02", "etat": "todo"}, 30,
                                     "2026-12-26")
    assert texte == "! Appeler Paul 01-02" and style == "rouge"
    texte, style = tui.carte_tableau({"titre": "x" * 50, "priorite": "low", "etat": "done", "date_echeance": "2020-01-02"}, 20, "2026-12-26")
    assert tui.largeur(texte) <= 20 and texte.startswith("·") and style == "normal"     # terminée : pas en retard


def test_panneau_utilise_les_valeurs_du_modele():
    valeurs = {cle: v for cle, _, v, _ in tui.FILTRES_PANNEAU}
    assert valeurs["echeance"] == ECHEANCES and valeurs["blocage"] == BLOCAGES and valeurs["tag"] is None


def test_parametres_des_filtres():
    e = Etat(client=None)
    e.echeance, e.blocage = "overdue", "blocked"
    f = e.filtres()
    assert f["overdue"] == "1" and f["blocked"] == "1" and "due_before" not in f
    e.echeance = "week"
    assert e.filtres()["due_before"] == jour(8) and "overdue" not in e.filtres()
    e.echeance = "none"
    assert e.filtres()["no_due"] == "1"
    assert "en retard" not in e.libelle_filtres() and "sans échéance" in e.libelle_filtres() and "bloquées" in e.libelle_filtres()


# ---------------------------------------------------------------- modèle, contre un vrai serveur
def test_modele_vue_groupee_charge_tout_et_trie(hote):
    for titre, echeance in (("Plus tard", jour(30)), ("Sans", None), ("Retard", jour(-3)), ("Demain", jour(1)), ("Ce jour", jour(0))):
        une(hote.todo, titre, *(("--due", echeance) if echeance else ()))
    e = Etat(hote.client(), bloc=2)
    e.charger()
    assert len(e.taches) == 2 and e.reste() == 3
    assert e.basculer_groupee() and e.reste() == 0
    assert [t["titre"] for t in e.taches] == ["Retard", "Ce jour", "Demain", "Plus tard", "Sans"]
    assert e.basculer_groupee() and not e.tout and not e.groupee


def test_modele_panneau_des_filtres(hote):
    autre = une(hote.todo, "Avant")
    une(hote.todo, "Retard", "--due", jour(-1), "--prio", "high")
    une(hote.todo, "Semaine", "--due", jour(5))
    une(hote.todo, "Loin", "--due", jour(40))
    bloquee = une(hote.todo, "Bloquée")
    hote.todo("task", "edit", bloquee["id"], "--after", autre["id"])
    e = Etat(hote.client())
    e.charger()

    def titres(**f):
        valeurs = {"statut": "todo", "prio": "", "echeance": "", "blocage": "", "tag": "", "recherche": "", **f}
        assert e.appliquer_filtres(valeurs["statut"], valeurs["prio"], valeurs["echeance"], valeurs["blocage"], valeurs["tag"],
                                   valeurs["recherche"])
        return sorted(t["titre"] for t in e.taches)
    assert titres(echeance="overdue") == ["Retard"]
    assert titres(echeance="week") == ["Retard", "Semaine"]
    assert titres(echeance="none") == ["Avant", "Bloquée"]
    assert titres(blocage="blocked") == ["Bloquée"]
    assert "Bloquée" not in titres(blocage="ready")
    assert titres(prio="high", echeance="overdue") == ["Retard"]
    assert titres(recherche="  loin ") == ["Loin"]
    assert e.reinitialiser_filtres() and (e.echeance, e.blocage) == ("", "")


def test_modele_deplacer_entre_colonnes(hote):
    t = une(hote.todo, "Carte")
    e = Etat(hote.client())
    e.charger()

    def etat():
        return hote.todo("show", t["id"], "--format", "json").json()["etat"]
    assert e.deplacer_vers("doing") and etat() == "doing"
    assert e.deplacer_vers("paused") and etat() == "paused"
    assert e.deplacer_vers("doing") and etat() == "doing"
    assert e.deplacer_vers("todo") and etat() == "todo"
    assert not e.deplacer_vers("paused") and "démarrez-la d'abord" in e.message[1] and etat() == "todo"


# ---------------------------------------------------------------- pseudo-terminal
def test_tui_tableau_panneau_et_vue_groupee(hote):
    une(hote.todo, "Une tâche en retard", "--due", jour(-2))
    une(hote.todo, "Une tâche lointaine", "--due", jour(60))
    term = Terminal({**hote.todo.env, "TODO_CLIENT_TOKEN": JETON}, hote.url)
    try:
        assert term.attendre("2 tâche(s)")
        time.sleep(0.8)
        term.envoyer("b")                                    # tableau
        assert term.attendre("À faire (2)") and term.attendre("En cours (0)") and term.attendre("Suspendues (0)")
        term.envoyer(">")                                    # la tâche choisie passe « en cours »
        assert term.attendre("Tâche démarrée")
        assert term.attendre("En cours (1)")
        term.envoyer("\r")                                   # sa fiche…
        assert term.attendre("1-6 section")
        term.envoyer("\x1b")                                 # … et retour au tableau
        assert term.attendre("b retour")
        term.envoyer("b")                                    # retour à la liste
        assert term.attendre("j/k naviguer")
        term.envoyer("F")                                    # panneau des filtres : Échéance → en retard
        assert term.attendre("Dépendances")
        term.envoyer("jj\r")
        assert term.attendre("en retard")
        term.envoyer("\x1b")                                 # appliquer (curses ne réécrit ensuite que le chiffre du nombre de tâches)
        assert term.attendre("à faire · en retard")
        time.sleep(1.2)
        term.envoyer("c")                                    # réinitialiser : les deux groupes ci-dessous le prouvent
        time.sleep(1.2)
        term.envoyer("V")                                    # vue groupée
        assert term.attendre("En retard (1)") and term.attendre("Plus tard (1)")
        time.sleep(1.0)                                      # les groupes s'affichent pendant le chargement : attendre sa fin
        term.envoyer("q")
        assert term.code_de_sortie() == 0
    finally:
        term.fermer()
