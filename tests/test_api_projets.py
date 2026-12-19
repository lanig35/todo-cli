"""API REST (4.68.0) : projets — créer, lire, décrire, renommer, supprimer (`todo project`)."""
import pytest

from test_api import ajouter, api  # noqa: F401  (fixture)

pytest.importorskip("flask")


def noms(api):  # noqa: F811
    return [p["projet"] for p in api.get("/projects")[1]["projets"]]


def test_creer_lire_decrire_renommer_supprimer(api):  # noqa: F811
    statut, corps, h = api.post("/projects", {"nom": "travail", "description": "Boulot"})
    assert statut == 201 and corps["cree"] is True and h["Location"].endswith("/projects/travail")
    assert noms(api) == ["default", "travail"]
    assert api.get("/projects/travail")[1] == {"projet": "travail", "description": "Boulot"}

    statut, corps, _ = api.patch("/projects/travail", {"description": "Autre"})
    assert statut == 200 and corps["description"] == "Autre"
    assert api.patch("/projects/travail", {"description": None})[1]["description"] == ""
    assert api.get("/projects/travail")[1]["description"] == ""

    statut, corps, _ = api.patch("/projects/travail", {"nom": "pro"})
    assert statut == 200 and (corps["ancien"], corps["nouveau"], corps["renomme"]) == ("travail", "pro", True)
    assert noms(api) == ["default", "pro"]

    statut, corps, _ = api.delete("/projects/pro")
    assert statut == 200 and corps["supprime"] is True and "/.trash/pro-" in corps["corbeille"].replace("\\", "/")
    assert noms(api) == ["default"]


def test_les_taches_suivent_le_projet(api):  # noqa: F811
    api.post("/projects", {"nom": "a"})
    statut, corps, _ = api.post("/tasks?project=a", {"titre": "dans a"})
    assert statut == 201
    assert api.get("/tasks?project=a")[1]["total"] == 1 and api.get("/tasks")[1]["total"] == 0
    api.patch("/projects/a", {"nom": "b"})
    assert api.get("/tasks?project=b")[1]["total"] == 1 and api.get("/tasks?project=a")[0] == 404


def test_suppression_d_un_projet_non_vide(api):  # noqa: F811
    api.post("/projects", {"nom": "plein"})
    api.post("/tasks?project=plein", {"titre": "x"})
    statut, corps, _ = api.delete("/projects/plein")
    assert statut == 409 and corps["error"]["code"] == "project_not_empty" and "plein" in noms(api)
    statut, corps, _ = api.delete("/projects/plein?force=1")
    assert statut == 200 and "plein" not in noms(api)
    assert api.delete("/projects/plein?force=oups")[0] == 400


def test_refus(api):  # noqa: F811
    api.post("/projects", {"nom": "pro"})
    assert api.post("/projects", {"nom": "pro"})[1]["error"]["code"] == "project_exists"
    assert api.post("/projects", {"nom": "pro"})[0] == 409
    statut, corps, _ = api.post("/projects", {"nom": "Pro Perso"})
    assert statut == 422 and corps["error"]["code"] == "invalid_project_name"
    assert api.post("/projects", {})[0] == 422 and api.post("/projects", {"nom": "x", "autre": 1})[0] == 400
    statut, corps, _ = api.post("/projects", {"nom": "ok", "description": "x" * 201})
    assert statut == 422 and corps["error"]["code"] == "invalid_description"
    for appel in (api.get("/projects/nope"), api.delete("/projects/nope"), api.patch("/projects/nope", {"nom": "zzz"}),
                  api.patch("/projects/nope", {"description": "a"})):
        assert appel[0] == 404 and appel[1]["error"]["code"] == "unknown_project"
    statut, corps, _ = api.delete("/projects/default")
    assert statut == 409 and corps["error"]["code"] == "reserved_project"
    assert api.patch("/projects/default", {"nom": "autre"})[1]["error"]["code"] == "reserved_project"
    assert api.patch("/projects/pro", {"nom": "default"})[1]["error"]["code"] in ("project_exists", "reserved_project")
    assert api.patch("/projects/pro", {})[0] == 400
    assert api.patch("/projects/pro", {"nom": "a", "description": "b"})[0] == 422


def test_projet_courant_non_supprimable(api, todo):  # noqa: F811
    api.post("/projects", {"nom": "courant"})
    todo("project", "use", "courant")
    statut, corps, _ = api.delete("/projects/courant")
    assert statut == 409 and corps["error"]["code"] == "current_project"
