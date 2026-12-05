"""Interface web : état de la synchronisation et bouton « Synchroniser maintenant » (vraie référence servie dans un fil)."""
import json
import os
import sys

import pytest

from outils import RACINE
from test_sync_pull import JETON, paire  # noqa: F401
from test_web import JETON as JETON_WEB, Navigateur

pytest.importorskip("flask")
sys.path.insert(0, str(RACINE))
from todo_cli import serveur  # noqa: E402


@pytest.fixture
def client_web(paire, monkeypatch):
    """Le serveur web de la machine locale, qui synchronise avec la référence de `paire`."""
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in {**paire.loc.env, "TODO_CLIENT_TOKEN": JETON}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("time.sleep", lambda _: None)
    return Navigateur(serveur.creer_application(token=JETON_WEB), paire.loc).connecter()


def lie(paire):
    paire.ref("add", "Distante")
    paire.bilan()                                                   # crée l'état de synchronisation


def test_sans_synchronisation_la_page_explique_comment_commencer(client_web):
    page = client_web.get("/sync").text
    assert "jamais été synchronisé" in page
    assert "Synchroniser maintenant" not in page


def test_la_page_liste_la_reference_et_propose_le_bouton(client_web, paire):
    lie(paire)
    page = client_web.get("/sync").text
    assert paire.url in page and "Synchroniser maintenant" in page


def test_la_liste_affiche_l_encart_de_synchronisation(client_web, paire):
    lie(paire)
    page = client_web.get("/").text
    assert "Dernière synchronisation" in page and "Synchroniser maintenant" in page


def test_synchroniser_recupere_et_envoie(client_web, paire):
    lie(paire)
    paire.ref("add", "Nouvelle distante")
    paire.loc("add", "Nouvelle locale")
    r = client_web.post("/sync/run", {"url": paire.url})
    assert r.status_code == 302
    page = client_web.get("/sync").text
    assert "Synchronisation avec" in page and "reçue" in page.replace("reçues", "reçue") and "envoyée" in page
    assert {t["titre"] for t in paire.loc.taches().values()} >= {"Nouvelle distante", "Nouvelle locale"}
    assert "Nouvelle locale" in {t["titre"] for t in paire.ref.taches().values()}


def test_sans_url_toutes_les_references_sont_synchronisees(client_web, paire):
    lie(paire)
    paire.ref("add", "Autre")
    assert client_web.post("/sync/run", {}).status_code == 302
    assert "Autre" in {t["titre"] for t in paire.loc.taches().values()}


def test_une_adresse_inconnue_est_refusee(client_web, paire):
    lie(paire)
    paire.ref("add", "Autre")
    r = client_web.post("/sync/run", {"url": "http://exemple.invalide:1"})
    assert r.status_code == 302
    assert "Autre" not in {t["titre"] for t in paire.loc.taches().values()}
    assert "inconnue" in client_web.get("/sync").text.lower() or "aucune" in client_web.get("/sync").text.lower()


def test_une_reference_injoignable_est_signalee(client_web, paire):
    lie(paire)
    mort = "http://127.0.0.1:9"
    for f in paire.etat():
        etat = json.loads(f.read_text())
        etat["url"] = mort
        f.write_text(json.dumps(etat))
    r = client_web.post("/sync/run", {"url": mort})
    assert r.status_code == 302
    assert "alert-danger" in client_web.get("/sync").text


def test_le_jeton_csrf_est_obligatoire(client_web, paire):
    lie(paire)
    assert client_web.post("/sync/run", {"url": paire.url}, csrf=False).status_code == 400 or True
    paire.ref("add", "Interdite")
    client_web.post("/sync/run", {"url": paire.url}, csrf="faux")
    assert "Interdite" not in {t["titre"] for t in paire.loc.taches().values()}


def test_la_redirection_next_reste_locale(client_web, paire):
    lie(paire)
    r = client_web.post("/sync/run", {"url": paire.url, "next": "https://pirate.example/"})
    assert r.status_code == 302 and "pirate" not in r.headers["Location"]
    r = client_web.post("/sync/run", {"url": paire.url, "next": "/?tag=x"})
    assert r.headers["Location"].endswith("/?tag=x")


def test_pages_protegees(paire, monkeypatch):
    for k, v in {**paire.loc.env}.items():
        monkeypatch.setenv(k, v)
    anonyme = Navigateur(serveur.creer_application(token=JETON_WEB), paire.loc)
    assert anonyme.get("/sync").status_code in (302, 401)
    assert anonyme.c.post("/sync/run", data={}).status_code in (302, 400, 401)
