"""API REST (4.70.0) : pièces jointes, archive, vues enregistrées."""
import io

import pytest

from test_api import EN_TETE, P, ajouter, api  # noqa: F401  (fixture)

pytest.importorskip("flask")


def televerser(api, id_, nom="note.txt", contenu=b"bonjour", **champs):  # noqa: F811
    r = api.c.open(f"{P}/tasks/{id_}/attachments", method="POST", headers=EN_TETE,
                   data={"fichier": (io.BytesIO(contenu), nom), **champs}, content_type="multipart/form-data")
    return r.status_code, r.get_json(silent=True), r.headers


def test_pieces_jointes_cycle(api):  # noqa: F811
    t = ajouter(api, "avec fichier")
    s, r, h = televerser(api, t["id"], commentaire="le premier")
    assert s == 201 and r["total"] == 1 and r["ajoutees"][0]["nom"] == "note.txt" and r["ajoutees"][0]["commentaire"] == "le premier"
    assert h["ETag"] and h["Location"].endswith("/attachments/1")
    s, r, _ = api.get(f"/tasks/{t['id']}/attachments")
    assert s == 200 and [p["nom"] for p in r["pieces_jointes"]] == ["note.txt"]
    rep = api.c.get(f"{P}/tasks/{t['id']}/attachments/1", headers=EN_TETE)
    assert rep.status_code == 200 and rep.data == b"bonjour"
    assert rep.headers["Content-Type"] == "application/octet-stream" and rep.headers["X-Content-Type-Options"] == "nosniff"
    assert "attachment" in rep.headers["Content-Disposition"] and "note.txt" in rep.headers["Content-Disposition"]
    s, r, _ = api.delete(f"/tasks/{t['id']}/attachments/1")
    assert s == 200 and r["detachee"]["nom"] == "note.txt"
    assert api.get(f"/tasks/{t['id']}/attachments")[1]["pieces_jointes"] == []


def test_pieces_jointes_refus(api):  # noqa: F811
    t = ajouter(api, "x")
    assert televerser(api, "zzzzzz")[0] == 404
    assert api.post(f"/tasks/{t['id']}/attachments", {"a": 1})[0] == 400          # pas de multipart
    assert televerser(api, t["id"], commentaire="x" * 201)[0] == 422
    assert api.get(f"/tasks/{t['id']}/attachments/1")[0] == 404
    assert api.get(f"/tasks/{t['id']}/attachments/abc")[0] == 404
    assert api.delete(f"/tasks/{t['id']}/attachments/1")[0] == 404
    # If-Match périmé
    s, r, _ = api.delete(f"/tasks/{t['id']}/attachments/1", entetes={"If-Match": '"autre"'})
    assert s == 412


def test_archive_cycle(api):  # noqa: F811
    a, b, c = (ajouter(api, n) for n in "abc")
    api.post(f"/tasks/{a['id']}/done")
    api.post(f"/tasks/{b['id']}/done")
    s, r, _ = api.post("/archive", {"ids": [a["id"]]})
    assert s == 200 and r["action"] == "archive" and r["operation"] == "add" and r["count"] == 1
    assert api.get("/archive")[1]["total"] == 1
    s, r, _ = api.post("/archive", {})                                   # sans ids : toutes les terminées
    assert s == 200 and r["count"] == 1 and api.get("/archive")[1]["total"] == 2
    s, r, _ = api.post("/archive/restore", {"ids": [a["id"]]})
    assert s == 200 and r["action"] == "unarchive" and r["tasks"][0]["titre"] == "a"
    s, r, _ = api.post("/archive/purge", {"ids": [b["id"]]})
    assert s == 200 and r["operation"] == "purge" and api.get("/archive")[1]["total"] == 0


def test_archive_refus(api):  # noqa: F811
    t = ajouter(api, "pas finie")
    s, r, _ = api.post("/archive", {"ids": [t["id"]]})
    assert s == 409 and r["error"]["code"] == "not_done" and r["result"]["operation"] == "add"
    assert api.post("/archive", {"older_than": "bof"})[0] == 422
    assert api.post("/archive", {"ids": "x"})[0] == 400
    assert api.post("/archive", {"x": 1})[0] == 400
    assert api.post("/archive/restore", {})[0] == 422
    assert api.post("/archive/restore", {"ids": ["abcdef"]})[0] == 404
    s, r, _ = api.post("/archive/purge", {})                              # jamais la purge totale
    assert s == 422 and r["error"]["code"] == "selection_required"
    assert api.post("/archive/purge", {"ids": ["abcdef"]})[0] == 404


def test_vues_cycle(api):  # noqa: F811
    ajouter(api, "urgente", priorite="high")
    s, r, h = api.post("/views", {"nom": "urgentes", "args": ["list", "--prio", "high"]})
    assert s == 201 and r["vue"] == "urgentes" and r["remplacee"] is False and h["Location"].endswith("/views/urgentes")
    assert api.post("/views", {"nom": "urgentes", "args": ["list"]})[0] == 409
    s, r, _ = api.post("/views", {"nom": "urgentes", "args": ["list", "--prio", "low"], "replace": True})
    assert s == 200 and r["remplacee"] is True
    s, r, _ = api.patch("/views/urgentes", {"nom": "faibles"})
    assert s == 200 and r["vue"] == "faibles" and r["ancien"] == "urgentes"
    assert [v["vue"] for v in api.get("/views")[1]["vues"]] == ["faibles"]
    s, r, _ = api.delete("/views/faibles")
    assert s == 200 and r["supprimee"] is True
    assert api.get("/views")[1]["vues"] == []


def test_vues_refus(api):  # noqa: F811
    assert api.post("/views", {"nom": "a b", "args": ["list"]})[0] == 422
    assert api.post("/views", {"nom": "--x", "args": ["list"]})[0] == 422
    assert api.post("/views", {"nom": "v", "args": []})[0] == 422
    assert api.post("/views", {"nom": "v", "args": "list"})[0] == 422
    assert api.post("/views", {"nom": "v", "args": ["done", "abc"]})[0] == 422   # pas une lecture
    assert api.patch("/views/inconnue", {"nom": "x"})[0] == 404
    assert api.delete("/views/inconnue")[0] == 404
    assert api.delete("/views/a%20b")[0] == 404
