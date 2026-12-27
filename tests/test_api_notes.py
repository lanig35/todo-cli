"""API REST (4.67.0) : notes d'une tâche — lire, ajouter, modifier, supprimer (`todo note`)."""
import pytest

from test_api import ajouter, api  # noqa: F401  (fixture)

pytest.importorskip("flask")


def test_ajouter_lire_modifier_supprimer(api):  # noqa: F811
    t = ajouter(api, "A")
    base = f"/tasks/{t['id']}/notes"
    statut, corps, h = api.post(base, {"texte": "première"})
    assert statut == 201 and h.get("ETag") and h["Location"].endswith(base)
    assert (corps["operation"], corps["numero"], corps["total"], corps["note"]["texte"]) == ("add", 1, 1, "première")
    assert corps["tasks"][0]["notes"][0]["action"] == "note"
    assert api.post(base, {"texte": "deuxième"})[1]["numero"] == 2

    statut, corps, _ = api.get(base)
    assert statut == 200 and [n["texte"] for n in corps["notes"]] == ["première", "deuxième"]

    statut, corps, _ = api.patch(base + "/1", {"texte": "corrigée"})
    assert statut == 200 and corps["operation"] == "edit" and corps["note"]["texte"] == "corrigée" and corps["note"]["modifiee"]
    assert corps["tasks"][0]["notes"][0]["date"] == corps["note"]["date"]                 # la date d'origine est gardée

    statut, corps, _ = api.delete(base + "/1")
    assert statut == 200 and corps["operation"] == "delete" and corps["supprimee"]["texte"] == "corrigée" and corps["total"] == 1
    assert [n["texte"] for n in corps["tasks"][0]["notes"]] == ["deuxième"]               # renumérotation


def test_note_modifiable_aussi_quand_elle_vient_d_une_action(api):  # noqa: F811
    t = ajouter(api, "A")
    api.post(f"/tasks/{t['id']}/done", {"note": "fini"})
    statut, corps, _ = api.patch(f"/tasks/{t['id']}/notes/1", {"texte": "terminé hier"})
    assert statut == 200 and corps["note"]["action"] == "done" and corps["note"]["texte"] == "terminé hier"


def test_erreurs(api):  # noqa: F811
    t = ajouter(api, "A")
    base = f"/tasks/{t['id']}/notes"
    statut, corps, _ = api.post(base, {"texte": "   "})
    assert statut == 422 and corps["error"]["code"] == "empty_note"
    statut, corps, _ = api.post(base, {"texte": "x" * 2001})
    assert statut == 422 and corps["error"]["code"] == "note_too_long"
    assert api.post(base, {})[0] == 400 and api.post(base, {"texte": "a", "autre": 1})[0] == 400
    assert api.post(base, {"texte": 5})[0] == 400
    for numero in ("1", "0", "x"):                                                         # aucune note encore
        statut, corps, _ = api.delete(f"{base}/{numero}")
        assert statut == 404 and corps["error"]["code"] == "invalid_note_number"
    assert api.patch(base + "/1", {"texte": "a"})[0] == 404
    api.post(base, {"texte": "une"})
    assert api.patch(base + "/2", {"texte": "a"})[0] == 404
    assert api.patch(base + "/1", {})[0] == 400
    assert api.get("/tasks/inconnu/notes")[0] == 404
    assert api.post(f"/tasks/{'0' * 8}/notes", {"texte": "a"})[0] == 404


def test_if_match_protege_les_ecritures(api):  # noqa: F811
    t = ajouter(api, "A")
    etag = api.get(f"/tasks/{t['id']}")[2]["ETag"]
    assert api.post(f"/tasks/{t['id']}/notes", {"texte": "a"}, entetes={"If-Match": etag})[0] == 201
    statut, corps, _ = api.post(f"/tasks/{t['id']}/notes", {"texte": "b"}, entetes={"If-Match": etag})
    assert statut == 412 and corps["error"]["code"] == "precondition_failed"


def test_projet_demande(api):  # noqa: F811
    api.post("/tasks", {"titre": "ici"})
    t = ajouter(api, "A")
    statut, corps, _ = api.post(f"/tasks/{t['id']}/notes?project=inexistant", {"texte": "a"})
    assert statut == 404


def test_note_multiligne(api):  # noqa: F811
    """4.87.0 : les retours à la ligne d'une note sont gardés (Markdown léger), 2000 caractères au plus."""
    t = ajouter(api, "A")
    statut, corps, _ = api.post(f"/tasks/{t['id']}/notes", {"texte": "Bilan :\n- **ok**\n- https://a.fr"})
    assert statut == 201 and corps["note"]["texte"] == "Bilan :\n- **ok**\n- https://a.fr"
    statut, corps, _ = api.patch(f"/tasks/{t['id']}/notes/1", {"texte": "x" * 2000})
    assert statut == 200
