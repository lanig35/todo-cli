"""API REST : boîte de capture (`GET /inbox`, `POST /inbox`, `POST /inbox/{id}/clear`) et méthodes du client Python."""
import pytest

pytest.importorskip("flask")
from test_api import P, api  # noqa: E402,F401  (fixture `api`)


def capturer(api, texte, **plus):
    return api.post("/inbox", {"texte": texte, **plus})


def test_capture_d_une_tache(api):
    statut, corps, h = capturer(api, "Appeler Paul demain !high")
    assert statut == 201 and corps["count"] == 1
    t = corps["tasks"][0]
    assert t["titre"] == "Appeler Paul" and t["priorite"] == "high" and t["tags"] == ["inbox"] and t["date_echeance"]
    assert h["Location"] == f"{P}/tasks/{t['id']}" and h["ETag"]


def test_capture_en_lot_une_ligne_une_tache_indentee_description(api):
    statut, corps, h = capturer(api, "Un\n  détail du un\n\nDeux #maison\n")
    assert statut == 201 and corps["count"] == 2 and "Location" not in h
    un, deux = corps["tasks"]
    assert un["description"] == "détail du un" and deux["tags"] == ["inbox", "maison"]


def test_un_lot_est_une_seule_sauvegarde(api):
    api.todo("add", "Existante")
    capturer(api, "A\nB\nC")
    assert len(api.get("/inbox")[1]["tasks"]) == 3
    api.todo("undo")
    assert api.get("/inbox")[1]["tasks"] == []


def test_saisie_rapide_desactivable(api):
    _, corps, _ = capturer(api, "Appeler demain #maison", saisie_rapide=False)
    t = corps["tasks"][0]
    assert t["titre"] == "Appeler demain #maison" and t["date_echeance"] is None and t["tags"] == ["inbox"]


def test_doublons_ignores_puis_acceptes_sur_demande(api):
    capturer(api, "Idée")
    statut, corps, _ = capturer(api, "Idée")
    assert statut == 200 and corps["count"] == 0 and corps["tasks"] == []
    statut, corps, _ = capturer(api, "Idée", doublons=True)
    assert statut == 201 and corps["count"] == 1


def test_liste_de_la_boite_avec_age(api):
    assert api.get("/inbox")[1] == {"tasks": []}
    capturer(api, "Vieille idée")
    api.post("/tasks", {"titre": "Hors boîte"})
    statut, corps, _ = api.get("/inbox")
    assert statut == 200 and [t["titre"] for t in corps["tasks"]] == ["Vieille idée"] and corps["tasks"][0]["age_jours"] == 0


def test_trier_retire_le_tag(api):
    t = capturer(api, "À trier")[1]["tasks"][0]
    statut, corps, h = api.post(f"/inbox/{t['id']}/clear")
    assert statut == 200 and corps["tasks"][0]["tags"] == [] and h["ETag"]
    assert api.get("/inbox")[1]["tasks"] == []
    statut, corps, _ = api.post(f"/inbox/{t['id']}/clear")                   # déjà trié : sans effet
    assert statut == 200 and corps["count"] == 0


def test_trier_respecte_if_match(api):
    t = capturer(api, "À trier")[1]["tasks"][0]
    statut, corps, _ = api.post(f"/inbox/{t['id']}/clear", entetes={"If-Match": '"autre"'})
    assert statut == 412 and corps["error"]["code"] == "precondition_failed"
    assert len(api.get("/inbox")[1]["tasks"]) == 1


def test_trier_id_inconnu_ou_invalide(api):
    assert api.post("/inbox/abcdef12/clear")[0] == 404
    assert api.post("/inbox/pas-un-id!/clear")[0] == 404


@pytest.mark.parametrize("corps, statut, code", [
    ({}, 422, "empty_title"), ({"texte": "  \n "}, 422, "empty_title"), ({"texte": 3}, 422, "empty_title"),
    ({"texte": "x", "inconnu": 1}, 400, "invalid_body"), ({"texte": "x", "saisie_rapide": "oui"}, 400, "invalid_body"),
    ({"texte": "x", "doublons": 1}, 400, "invalid_body"),
])
def test_corps_invalides(api, corps, statut, code):
    s, c, _ = api.post("/inbox", corps)
    assert (s, c["error"]["code"]) == (statut, code)
    assert api.get("/inbox")[1]["tasks"] == []


def test_corps_absent_ou_pas_json(api):
    assert api.post("/inbox")[0] == 400
    assert api.post("/inbox", brut="Appeler Paul", entetes={"Content-Type": "text/plain"})[0] == 400


def test_trop_de_lignes_ne_cree_rien(api):
    api.todo("config", "set", "inbox.max_per_run", "2")
    statut, corps, _ = capturer(api, "A\nB\nC")
    assert statut == 422 and corps["error"]["code"] == "too_many_lines"
    assert api.get("/inbox")[1]["tasks"] == []


def test_projet_et_parametre_inconnu(api):
    api.todo("project", "create", "perso")
    statut, corps, _ = api.post("/inbox?project=perso", {"texte": "Dans perso"})
    assert statut == 201 and corps["project"] == "perso"
    assert api.get("/inbox")[1]["tasks"] == []
    assert [t["titre"] for t in api.get("/inbox?project=perso")[1]["tasks"]] == ["Dans perso"]
    assert api.get("/inbox?x=1")[0] == 400
    assert api.post("/inbox?project=fantome", {"texte": "x"})[0] == 404


def test_projet_de_la_boite_reglage(api):
    api.todo("project", "create", "capture")
    api.todo("config", "set", "inbox.project", "capture")
    capturer(api, "Va dans capture")
    assert api.get("/inbox")[1]["tasks"][0]["titre"] == "Va dans capture"
    assert [t["titre"] for t in api.get("/tasks?project=capture")[1]["tasks"]] == ["Va dans capture"]


def test_hook_before_add_refuse(api):
    hook = api.todo.dossier / "refus.sh"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    api.todo("config", "set", "hooks.before_add", str(hook))
    statut, corps, _ = capturer(api, "Refusée")
    assert statut == 409 and api.get("/inbox")[1]["tasks"] == []


def test_authentification_exigee(api):
    r = api.c.post(P + "/inbox", json={"texte": "x"})
    assert r.status_code == 401
    assert api.c.get(P + "/inbox").status_code == 401


def test_le_client_python(api, monkeypatch):
    """Les méthodes du client appellent les bonnes routes (session branchée sur le client de test de Flask)."""
    from todo_cli import client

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
        "Timeout": TimeoutError, "RequestException": OSError})}))
    c = client.Client("http://x", "jeton-de-test")
    creees = c.capturer("Une\nDeux")
    assert [t["titre"] for t in creees] == ["Une", "Deux"]
    assert c.capturer("Une") == []                                             # doublon
    assert sorted(t["titre"] for t in c.boite()) == ["Deux", "Une"]               # même minute : l'ordre entre elles n'est pas garanti
    tache, etag = c.trier(creees[0]["id"])
    assert tache["tags"] == [] and etag
    assert [t["titre"] for t in c.boite()] == ["Deux"]
