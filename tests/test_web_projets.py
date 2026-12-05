"""Interface web : gestion des projets (liste avec compteurs et liaisons de synchronisation, création, renommage, suppression confirmée)."""
import json

import pytest

pytest.importorskip("flask")
from test_web import web  # noqa: E402,F401  (fixture `web`)


def noms(web):
    return sorted(p["projet"] for p in web.todo("project", "list", "--format", "json").json()["projets"])


def dossier(web, nom):
    return web.todo.db_dir / "projects" / nom


def lier(web, nom, url="https://ref.example", distant=None, derniere="2026-12-04T21:30:00"):
    """Dépose un état de synchronisation (comme le fait `todo sync`) dans le dossier du projet."""
    (dossier(web, nom) / "sync_0123456789.json").write_text(
        json.dumps({"url": url, "projet": distant or nom, "last_seq": 3, "base": {}, "derniere": derniere}), encoding="utf-8")


def test_page_et_menu(web):
    web.todo("project", "create", "perso")
    web.todo("-p", "perso", "add", "Une tâche")
    page = web.get("/projects").text
    assert 'href="/projects"' in web.get("/").text
    assert "default" in page and "perso" in page and "affiché" in page and "Une tâche" not in page


def test_page_protegee(web):
    from test_web import Navigateur
    r = Navigateur(web.c.application, web.todo).get("/projects")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_creer(web):
    r = web.post("/projects", {"nom": "courses"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/projects")
    assert "courses" in noms(web) and "créé" in web.get("/projects").text


def test_creer_et_ouvrir(web):
    r = web.post("/projects", {"nom": "courses", "ouvrir": "1"})
    assert r.headers["Location"].endswith("/")
    assert "courses" in noms(web)
    assert '<option value="courses" selected' in web.get("/").text            # le projet affiché est le nouveau


@pytest.mark.parametrize("nom", ["", "Majuscules", "avec espace", "../evasion", "x" * 40, "-tiret"])
def test_creer_nom_invalide(web, nom):
    r = web.post("/projects", {"nom": nom})
    assert r.status_code == 302
    assert noms(web) == ["default"] and "alert-danger" in web.get("/projects").text


def test_creer_doublon(web):
    web.post("/projects", {"nom": "perso"})
    web.post("/projects", {"nom": "perso"})
    assert noms(web).count("perso") == 1 and "existe déjà" in web.get("/projects").text


def test_renommer(web):
    web.todo("project", "create", "perso")
    web.todo("-p", "perso", "add", "Garde-moi")
    r = web.post("/projects/perso/rename", {"nouveau": "maison"})
    assert r.status_code == 302
    assert noms(web) == ["default", "maison"]
    assert [t["titre"] for t in web.todo("-p", "maison", "list", "--format", "json").json()] == ["Garde-moi"]
    assert "renommé" in web.get("/projects").text


def test_renommer_le_projet_affiche_le_suit(web):
    web.post("/projects", {"nom": "perso", "ouvrir": "1"})
    web.post("/projects/perso/rename", {"nouveau": "maison"})
    assert '<option value="maison" selected' in web.get("/").text


def test_renommer_erreurs(web):
    web.todo("project", "create", "perso")
    web.post("/projects/perso/rename", {"nouveau": "Mauvais Nom"})
    assert noms(web) == ["default", "perso"] and "alert-danger" in web.get("/projects").text
    web.post("/projects/perso/rename", {"nouveau": "default"})                 # cible déjà prise
    assert noms(web) == ["default", "perso"]
    assert web.post("/projects/%2e%2e/rename", {"nouveau": "x"}).status_code == 404


def test_liaison_de_synchronisation_affichee_et_conservee_au_renommage(web):
    web.todo("project", "create", "perso")
    lier(web, "perso", "https://ref.example", "perso")
    page = web.get("/projects").text
    assert "https://ref.example" in page and "2026-12-04 21:30" in page
    web.post("/projects/perso/rename", {"nouveau": "maison"})
    page = web.get("/projects").text
    assert "https://ref.example" in page and "<code>perso</code>" in page       # nom distant conservé, nom local changé


def test_supprimer_demande_le_nom_exact(web):
    web.todo("project", "create", "perso")
    web.todo("-p", "perso", "add", "Une tâche")
    web.post("/projects/perso/delete", {"confirmation": "autre"})
    assert "perso" in noms(web) and "tapez exactement" in web.get("/projects").text
    web.post("/projects/perso/delete", {})
    assert "perso" in noms(web)


def test_supprimer_un_projet_non_vide(web):
    web.todo("project", "create", "perso")
    web.todo("-p", "perso", "add", "Une tâche")
    r = web.post("/projects/perso/delete", {"confirmation": "perso"})
    assert r.status_code == 302 and noms(web) == ["default"]
    page = web.get("/projects").text                                           # un message s'affiche une seule fois
    assert "supprimé" in page and "corbeille" in page and "sur les machines synchronisées" in page


def test_supprimer_le_projet_affiche_revient_au_defaut(web):
    web.post("/projects", {"nom": "perso", "ouvrir": "1"})
    web.post("/projects/perso/delete", {"confirmation": "perso"})
    assert noms(web) == ["default"]
    assert web.get("/").status_code == 200 and '<option value="default" selected' in web.get("/").text


def test_le_projet_par_defaut_ne_se_supprime_pas(web):
    assert 'data-bs-target="#d-1"' not in web.get("/projects").text            # pas de bouton pour « default »
    web.post("/projects/default/delete", {"confirmation": "default"})
    assert noms(web) == ["default"] and "alert-danger" in web.get("/projects").text


def test_suppression_d_un_projet_lie_previent_que_le_distant_n_est_pas_touche(web):
    web.todo("project", "create", "perso")
    lier(web, "perso")
    assert "pas propagée" in web.get("/projects").text
    web.post("/projects/perso/delete", {"confirmation": "perso"})
    assert noms(web) == ["default"]


def test_csrf_obligatoire(web):
    web.todo("project", "create", "perso")
    for chemin, donnees in (("/projects", {"nom": "x"}), ("/projects/perso/rename", {"nouveau": "y"}),
                            ("/projects/perso/delete", {"confirmation": "perso"})):
        assert web.c.post(chemin, data=donnees).status_code in (400, 403)
    assert noms(web) == ["default", "perso"]


# ------------------------------------------------------------------ description
def decrit(web, nom):
    return next(p["description"] for p in web.todo("project", "list", "--format", "json").json()["projets"] if p["projet"] == nom)


def test_creation_avec_description_affichee_partout(web):
    web.post("/projects", {"nom": "perso", "description": "Ma vie privee", "ouvrir": "1"})
    assert decrit(web, "perso") == "Ma vie privee"
    assert "Ma vie privee" in web.get("/projects").text                 # page des projets
    assert "Ma vie privee" in web.get("/").text                         # en-tête de la liste du projet ouvert
    assert 'title="Ma vie privee"' in web.get("/").text                 # infobulle du sélecteur de projet


def test_creation_sans_description(web):
    web.post("/projects", {"nom": "vide"})
    assert decrit(web, "vide") == ""


def test_description_trop_longue_refusee_a_la_creation(web):
    web.post("/projects", {"nom": "long", "description": "a" * 201})
    assert "long" not in noms(web)
    assert "trop longue" in web.get("/projects").text


def test_modifier_puis_effacer_la_description(web):
    web.todo("project", "create", "perso")
    r = web.post("/projects/perso/describe", {"description": "Nouvelle"})
    assert r.status_code == 302 and decrit(web, "perso") == "Nouvelle"
    assert "Nouvelle" in web.get("/projects").text
    web.post("/projects/perso/describe", {"description": "  "})
    assert decrit(web, "perso") == ""


def test_description_commencant_par_un_tiret(web):
    web.todo("project", "create", "perso")
    web.post("/projects/perso/describe", {"description": "--clear ce n'est pas une option"})
    assert decrit(web, "perso") == "--clear ce n'est pas une option"


def test_description_exige_csrf_et_nom_valide(web):
    web.todo("project", "create", "perso")
    web.post("/projects/perso/describe", {"description": "X"}, csrf="faux")
    assert decrit(web, "perso") == ""
    assert web.post("/projects/Pas Bon/describe", {"description": "X"}).status_code == 404
    assert web.post("/projects/absent/describe", {"description": "X"}).status_code == 302
    assert "alert-danger" in web.get("/projects").text
