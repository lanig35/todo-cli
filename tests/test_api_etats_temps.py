"""API REST (4.62.0) : actions pause / resume / cancel, filtre `state`, estimation, journal du temps et reste à faire."""
import pytest

from test_api import ajouter, api  # noqa: F401  (fixture)

pytest.importorskip("flask")


# ---------------------------------------------------------------- états
def test_pause_resume_cancel(api):  # noqa: F811
    t = ajouter(api, "A")
    assert api.post(f"/tasks/{t['id']}/start")[0] == 200
    statut, corps, h = api.post(f"/tasks/{t['id']}/pause", {"note": "attente client"})
    assert statut == 200 and corps["tasks"][0]["etat"] == "paused" and h.get("ETag")
    assert corps["tasks"][0]["notes"][-1]["texte"] == "attente client"
    statut, corps, _ = api.post(f"/tasks/{t['id']}/resume")
    assert statut == 200 and corps["tasks"][0]["etat"] == "doing"
    statut, corps, _ = api.post(f"/tasks/{t['id']}/cancel", {"note": "plus utile"})
    assert statut == 200 and corps["tasks"][0]["etat"] == "cancelled" and corps["tasks"][0]["statut"] == "TERMINE"
    statut, corps, _ = api.post(f"/tasks/{t['id']}/undone", {"note": "finalement si"})
    assert statut == 200 and corps["tasks"][0]["etat"] == "todo"


def test_transitions_refusees_en_409(api):  # noqa: F811
    t = ajouter(api, "A")
    statut, corps, _ = api.post(f"/tasks/{t['id']}/pause")
    assert statut == 409 and corps["error"]["code"] == "not_started"
    assert api.post(f"/tasks/{t['id']}/resume")[1]["error"]["code"] == "not_paused"
    api.post(f"/tasks/{t['id']}/done")
    statut, corps, _ = api.post(f"/tasks/{t['id']}/cancel")
    assert statut == 409 and corps["error"]["code"] == "task_done"
    u = ajouter(api, "B")
    api.post(f"/tasks/{u['id']}/cancel")
    statut, corps, _ = api.post(f"/tasks/{u['id']}/done")
    assert statut == 409 and corps["error"]["code"] == "task_cancelled"
    assert api.post(f"/tasks/{u['id']}/cancel", {"at": "9:00"})[0] == 400


def test_filtre_state(api):  # noqa: F811
    a, b = ajouter(api, "A"), ajouter(api, "B")
    api.post(f"/tasks/{a['id']}/start")
    api.post(f"/tasks/{a['id']}/pause")
    api.post(f"/tasks/{b['id']}/cancel")
    _, corps, _ = api.get("/tasks?state=paused")
    assert [t["titre"] for t in corps["tasks"]] == ["A"]
    _, corps, _ = api.get("/tasks?state=paused,cancelled")
    assert sorted(t["titre"] for t in corps["tasks"]) == ["A", "B"]
    assert api.get("/tasks?state=bidule")[0] == 400


# ---------------------------------------------------------------- estimation
def test_estimation_a_la_creation_et_par_patch(api):  # noqa: F811
    t = ajouter(api, "A", estimation=90)
    assert t["estimation"] == 90
    u = ajouter(api, "B", estimation="2h")
    assert u["estimation"] == 120
    statut, corps, _ = api.patch(f"/tasks/{u['id']}", {"estimation": "1h30"})
    assert statut == 200 and corps["tasks"][0]["estimation"] == 90
    statut, corps, _ = api.patch(f"/tasks/{u['id']}", {"estimation": None})
    assert statut == 200 and corps["tasks"][0]["estimation"] is None
    assert api.post("/tasks", {"titre": "C", "estimation": "2d"})[0] == 422
    assert api.post("/tasks", {"titre": "C", "estimation": 0})[0] == 422
    assert api.post("/tasks", {"titre": "C", "estimation": True})[0] == 400


# ---------------------------------------------------------------- journal du temps et reste
def test_noter_lister_supprimer_du_temps(api):  # noqa: F811
    t = ajouter(api, "A", estimation=120)
    statut, corps, h = api.post(f"/tasks/{t['id']}/time", {"minutes": 45, "note": "plan", "date": "hier"})
    assert statut == 201 and h.get("ETag")
    assert corps["tasks"][0]["passe_minutes"] == 45
    statut, corps, _ = api.post(f"/tasks/{t['id']}/time", {"duree": "1h30", "reste": "30m"})
    assert statut == 201 and corps["tasks"][0]["passe_minutes"] == 135 and corps["tasks"][0]["reste"] == 30
    statut, corps, _ = api.get(f"/tasks/{t['id']}/time")
    assert statut == 200 and [e["minutes"] for e in corps["temps"]] == [45, 90] and corps["passe_minutes"] == 135
    assert corps["reste"] == 30 and corps["estimation"] == 120
    statut, corps, _ = api.delete(f"/tasks/{t['id']}/time/1")
    assert statut == 200 and corps["tasks"][0]["passe_minutes"] == 90
    assert api.delete(f"/tasks/{t['id']}/time/9")[0] == 404
    assert api.delete(f"/tasks/{t['id']}/time/x")[0] == 404


def test_noter_du_temps_valide_le_corps(api):  # noqa: F811
    t = ajouter(api, "A")
    assert api.post(f"/tasks/{t['id']}/time", {})[0] == 422
    assert api.post(f"/tasks/{t['id']}/time", {"minutes": 10, "duree": "1h"})[0] == 422
    assert api.post(f"/tasks/{t['id']}/time", {"minutes": 0})[0] == 422
    assert api.post(f"/tasks/{t['id']}/time", {"duree": "90"})[0] == 422
    assert api.post(f"/tasks/{t['id']}/time", {"minutes": 10, "x": 1})[0] == 400
    assert api.post(f"/tasks/{t['id']}/time", {"minutes": 10, "date": "demain"})[0] in (400, 422)


def test_saisir_le_reste(api):  # noqa: F811
    t = ajouter(api, "A")
    statut, corps, _ = api.appeler("PUT", f"/tasks/{t['id']}/remaining", {"reste": 60})
    assert statut == 200 and corps["tasks"][0]["reste"] == 60
    statut, corps, _ = api.appeler("PUT", f"/tasks/{t['id']}/remaining", {"reste": "0m"})
    assert statut == 200 and [h["minutes"] for h in corps["tasks"][0]["reste_historique"]] == [60, 0]
    assert api.appeler("PUT", f"/tasks/{t['id']}/remaining", {})[0] == 400
    assert api.appeler("PUT", f"/tasks/{t['id']}/remaining", {"reste": -1})[0] == 422


def test_if_match_protege_les_ecritures_du_temps(api):  # noqa: F811
    t = ajouter(api, "A")
    entetes = {"If-Match": '"perime"'}
    assert api.appeler("POST", f"/tasks/{t['id']}/time", {"minutes": 5}, entetes=entetes)[0] == 412
    assert api.appeler("PUT", f"/tasks/{t['id']}/remaining", {"reste": 5}, entetes=entetes)[0] == 412


def test_jeton_de_lecture_refuse_les_ecritures_du_temps(todo, monkeypatch):
    import os
    from test_api import Client, JETON
    from todo_cli import serveur
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    todo("add", "A")
    ident = todo.id_de("A")
    lecteur = Client(serveur.creer_application(token=JETON, jeton_lecture="lecture", delai=30))
    lecteur_h = {"Authorization": "Bearer lecture"}
    assert lecteur.appeler("GET", f"/tasks/{ident}/time", entetes=lecteur_h)[0] == 200
    statut, corps, _ = lecteur.appeler("POST", f"/tasks/{ident}/time", {"minutes": 5}, entetes=lecteur_h)
    assert statut == 403 and corps["error"]["code"] == "read_only_token"


# ---------------------------------------------------------------- client Python
def test_client_python(api, monkeypatch):  # noqa: F811
    from todo_cli import client, serveur
    P = serveur.PREFIXE

    class Reponse:
        def __init__(self, r):
            self.status_code, self.headers, self._r = r.status_code, r.headers, r

        def json(self):
            return self._r.get_json()

    class Session:
        headers = {}

        def request(self, methode, url, params=None, json=None, headers=None, timeout=None):
            chemin = url.split(P, 1)[1]
            return Reponse(api.c.open(P + chemin, method=methode, query_string=params or None, json=json,
                                      headers={"Authorization": "Bearer jeton-de-test", **(headers or {})}))

    monkeypatch.setattr(client, "importer_requests", lambda: type("R", (), {"Session": Session, "exceptions": type("E", (), {
        "Timeout": TimeoutError, "RequestException": OSError, "InvalidURL": ValueError, "InvalidSchema": ValueError,
        "MissingSchema": ValueError})}))
    c = client.Client("http://x", "jeton-de-test")
    tache, _ = c.ajouter({"titre": "A", "estimation": "2h"})
    tache, etag = c.noter_temps(tache["id"], 30, note="début", reste="1h")
    assert tache["passe_minutes"] == 30 and tache["reste"] == 60 and etag
    tache, etag = c.noter_temps(tache["id"], "1h", etag=etag)
    tache, etag = c.saisir_reste(tache["id"], 15, etag=etag)
    assert c.journal_temps(tache["id"])["passe_minutes"] == 90 and tache["reste"] == 15
    tache, etag = c.supprimer_temps(tache["id"], 1, etag=etag)
    assert tache["passe_minutes"] == 60
    c.action(tache["id"], "start")
    tache, _ = c.action(tache["id"], "pause", {"note": "attente"})
    assert tache["etat"] == "paused"
