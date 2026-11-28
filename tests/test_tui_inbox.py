"""TUI : boîte de capture (capturer, afficher la boîte, « c'est trié ») : modèle sans écran, mise en page et pseudo-terminal."""
import sys

import pytest

from outils import RACINE

pytest.importorskip("flask")
pytest.importorskip("requests")
sys.path.insert(0, str(RACINE))
from todo_cli import tui  # noqa: E402
from todo_cli.tui_modele import Etat  # noqa: E402
from test_tui import JETON, Terminal, hote, une  # noqa: E402,F401


def boite(hote):
    return hote.todo("inbox", "list", "--format", "json").json()


def test_modele_capture_et_boite(hote):
    e = Etat(hote.client())
    assert e.capturer("Appeler Paul demain !high\nIdée B") is True
    assert "2 captures ajoutées" in e.message[1]
    assert sorted(t["titre"] for t in boite(hote)) == ["Appeler Paul", "Idée B"]       # même minute : l'ordre entre elles n'est pas garanti
    assert e.basculer_boite() is True and e.boite
    assert sorted(t["titre"] for t in e.taches) == ["Appeler Paul", "Idée B"] and e.libelle_filtres() == "boîte à trier"
    assert e.taches[0]["age_jours"] == 0
    assert e.basculer_boite() is True and not e.boite
    assert len(e.taches) == 2 and e.libelle_filtres() == "à faire"              # la liste habituelle montre aussi ces tâches


def test_modele_capture_vide_et_doublon(hote):
    e = Etat(hote.client())
    assert e.capturer("  ") is False and e.message[1] == "Rien à capturer."
    e.capturer("Idée")
    assert e.capturer("Idée") is True and "Déjà dans la boîte" in e.message[1]
    assert len(boite(hote)) == 1


def test_modele_trier_depuis_la_boite_et_la_fiche(hote):
    e = Etat(hote.client())
    e.capturer("Un\nDeux")
    e.basculer_boite()
    premiere, autre = [t["titre"] for t in e.taches]
    assert e.trier() is True and "Tâche triée" in e.message[1]
    assert [t["titre"] for t in e.taches] == [autre] and [t["titre"] for t in boite(hote)] == [autre]
    assert e.ouvrir_fiche() and e.trier() is True and e.taches == []             # depuis la fiche (If-Match)
    assert boite(hote) == []


def test_modele_trier_sans_tache_et_projet(hote):
    e = Etat(hote.client())
    e.basculer_boite()
    assert e.trier() is False and "Aucune tâche" in e.message[1]
    hote.todo("project", "create", "perso")
    e2 = Etat(hote.client(), projet="perso")
    e2.capturer("Chez perso")
    assert boite(hote) == [] and [t["titre"] for t in hote.todo("inbox", "list", "-p", "perso", "--format", "json").json()] == ["Chez perso"]


def test_modele_boite_serveur_hs(hote):
    e = Etat(hote.client(jeton="mauvais"))
    assert e.basculer_boite() is False and not e.boite and e.message[0] == "erreur"
    assert e.capturer("X") is False


def test_ligne_tache_avec_age_largeur_exacte():
    t = {"id": "0123456789abcdef", "titre": "Une capture " * 6, "statut": "A FAIRE", "priorite": "medium", "date_echeance": None,
         "tags": ["inbox", "mail"], "demarree": None, "bloquee_par": [], "age_jours": 5}
    for n in (30, 60, 100, 200):
        segs = tui.ligne_tache(t, n, "2026-06-01")
        assert sum(tui.largeur(s) for s, _ in segs) <= n
    segs = tui.ligne_tache(t, 100, "2026-06-01")
    assert ("5j", "jaune") in [(s.strip(), st) for s, st in segs]                 # trois jours ou plus : mis en évidence
    t["age_jours"] = 1
    assert ("1j", "dim") in [(s.strip(), st) for s, st in tui.ligne_tache(t, 100, "2026-06-01")]


def calmer(t, repos=0.6, delai=15):
    """Lit l'écran jusqu'à ce qu'il soit resté immobile `repos` secondes : la TUI ignore les touches tant qu'elle attend le serveur."""
    import os
    import select
    import time
    fin, dernier = time.time() + delai, time.time()
    while time.time() < fin and time.time() - dernier < repos:
        if select.select([t.fd], [], [], 0.1)[0]:
            try:
                t.sortie += os.read(t.fd, 65536)
            except OSError:
                return
            dernier = time.time()


def test_tui_capture_et_boite_dans_un_pseudo_terminal(hote):
    env = {**hote.todo.env, "TODO_CLIENT_TOKEN": JETON}
    t = Terminal(env, hote.url)
    try:
        assert t.attendre("default")                           # chargement terminé (les touches sont ignorées pendant l'attente)
        t.envoyer("i")
        assert t.attendre("Capturer (une idée")
        t.envoyer("Idée depuis la TUI !high\r")
        assert t.attendre("1 capture ajoutée")
        assert [x["titre"] for x in boite(hote)] == ["Idée depuis la TUI"]
        t.envoyer("I")
        assert t.attendre("1 à trier.")                     # message posé une fois la boîte chargée (les touches sont ignorées avant)
        t.envoyer("v")
        assert t.attendre("Boîte vide")                     # la boîte s'est vidée (le message d'état se superpose à l'ancien)
        assert boite(hote) == []
        calmer(t)
        t.envoyer("I")
        assert t.attendre("Retour aux tâches")
        t.envoyer("q")
        assert t.code_de_sortie() == 0
    finally:
        t.fermer()
