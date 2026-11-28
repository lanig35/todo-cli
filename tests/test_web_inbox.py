"""Interface web : boîte de capture (page /inbox, champ de capture, bouton « Trié », badge du menu)."""
import pytest

pytest.importorskip("flask")
from test_web import web  # noqa: E402,F401  (fixture `web`)


def boite(web):
    return web.todo("inbox", "list", "--format", "json").json()


def test_page_vide(web):
    r = web.get("/inbox")
    assert r.status_code == 200 and "la boîte est vide" in r.text and 'name="texte"' in r.text


def test_page_protegee(web):
    from test_web import Navigateur
    r = Navigateur(web.c.application, web.todo).get("/inbox")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_capture_depuis_la_page(web):
    r = web.post("/inbox", {"texte": "Appeler Paul demain !high\n  à propos du devis\nIdée B #lecture"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/inbox")
    par_titre = {t["titre"]: t for t in boite(web)}                            # même minute : l'ordre entre elles n'est pas garanti
    un, deux = par_titre["Appeler Paul"], par_titre["Idée B"]
    assert un["priorite"] == "high" and un["description"] == "à propos du devis"
    assert deux["tags"] == ["inbox", "lecture"]
    page = web.get("/inbox").text
    assert "2 tâches ajoutées à la boîte" in page and "Appeler Paul" in page and "Idée B" in page


def test_capture_litterale(web):
    web.post("/inbox", {"texte": "Appeler demain !high #x", "litteral": "1"})
    t = boite(web)[0]
    assert t["titre"] == "Appeler demain !high #x" and t["priorite"] == "medium" and t["tags"] == ["inbox"]


def test_capture_depuis_la_page_des_taches_revient_a_la_page(web):
    r = web.post("/inbox", {"texte": "Idée rapide", "next": "/?status=todo"})
    assert r.headers["Location"].endswith("/?status=todo") and len(boite(web)) == 1
    assert 'action="/inbox"' in web.get("/").text                              # le champ de capture est sur la page d'accueil


def test_next_hors_site_ignore(web):
    r = web.post("/inbox", {"texte": "X", "next": "https://mal.example/"})
    assert r.headers["Location"].endswith("/inbox")


def test_capture_vide_et_doublon(web):
    web.post("/inbox", {"texte": "  \n "})
    assert boite(web) == []
    assert "saisissez un texte" in web.get("/inbox").text
    web.post("/inbox", {"texte": "Idée"})
    web.post("/inbox", {"texte": "Idée"})
    assert len(boite(web)) == 1 and "Rien à ajouter" in web.get("/inbox").text


def test_csrf_obligatoire(web):
    assert web.post("/inbox", {"texte": "X"}, csrf=False).status_code == 400
    assert boite(web) == []


def test_trier(web):
    web.post("/inbox", {"texte": "À trier"})
    t = boite(web)[0]
    r = web.post(f"/inbox/{t['id']}/clear")
    assert r.status_code == 302
    assert boite(web) == []
    assert web.todo("show", t["id"][:8], "--format", "json").json()["tags"] == []
    assert "marquée comme triée" in web.get("/inbox").text


def test_trier_conflit_etag_et_id_inconnu(web):
    web.post("/inbox", {"texte": "À trier"})
    t = boite(web)[0]
    web.post(f"/inbox/{t['id']}/clear", {"etag": '"autre"'})
    assert len(boite(web)) == 1 and "modifiée" in web.get("/inbox").text
    assert web.post("/inbox/pas-un-id!/clear").status_code == 404


def test_badge_du_menu(web):
    assert "badge text-bg-secondary" not in web.get("/inbox").text.split("</nav>")[0]
    web.post("/inbox", {"texte": "A\nB\nC"})
    web.post("/project", {"projet": ""})                                       # vide le cache de navigation
    menu = web.get("/inbox").text.split("</nav>")[0]
    assert "Boîte" in menu and ">3</span>" in menu


def test_echappement_xss(web):
    web.post("/inbox", {"texte": "<script>alert(1)</script>", "litteral": "1"})
    page = web.get("/inbox").text
    assert "<script>alert(1)" not in page and "&lt;script&gt;" in page
