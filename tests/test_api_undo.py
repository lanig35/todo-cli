"""POST /api/v1/undo : annuler / rétablir la dernière modification, gardé par `last_seq`."""
import pytest

from test_api import ajouter, api  # noqa: F401  (fixture)

pytest.importorskip("flask")


def seq(api):
    return api.get("/changes")[1]["last_seq"]


def test_annuler_puis_retablir(api):
    ajouter(api, "garder")
    ajouter(api, "oups")
    s, r, _ = api.post("/undo", {"last_seq": seq(api)})
    assert s == 200 and r["ok"] and r["action"] == "undo" and "oups" in r["message"]
    assert [t["titre"] for t in api.get("/tasks")[1]["tasks"]] == ["garder"]
    # un second appel, avec le last_seq renvoyé, rétablit
    s, r2, _ = api.post("/undo", {"last_seq": r["last_seq"]})
    assert s == 200
    assert sorted(t["titre"] for t in api.get("/tasks")[1]["tasks"]) == ["garder", "oups"]


def test_journal_avance_refuse(api):
    ajouter(api, "a")
    vu = seq(api)
    ajouter(api, "b")                           # quelqu'un d'autre a écrit depuis
    s, r, _ = api.post("/undo", {"last_seq": vu})
    assert s == 412 and r["error"]["code"] == "precondition_failed" and r["result"]["last_seq"] == seq(api)
    assert len(api.get("/tasks")[1]["tasks"]) == 2


def test_rien_a_annuler(api):
    s, r, _ = api.post("/undo", {"last_seq": seq(api)})
    assert s == 409 and r["error"]["code"] == "nothing_to_undo"


def test_corps_invalide(api):
    assert api.post("/undo", {})[0] == 422
    assert api.post("/undo", {"last_seq": "3"})[0] == 422
    assert api.post("/undo", {"last_seq": True})[0] == 422
    assert api.post("/undo", {"last_seq": 1, "x": 1})[0] == 400
    assert api.post("/undo?project=inconnu", {"last_seq": 0})[0] == 404
