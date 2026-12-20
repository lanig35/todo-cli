"""CouchDB : les mêmes commandes contre un **vrai** serveur, avec le vrai requests (4.71.0).

Ignorés sauf si TODO_TEST_COUCHDB_URL désigne un CouchDB de test et TODO_TEST_COUCHDB_ADMIN un administrateur du serveur
(`nom:mot_de_passe`). Les tests n'utilisent que des noms qui leur sont propres : bases `todotest-*`, comptes `todotest` et
`todotest-lecteur` ; tout est supprimé en partant. Ce sont eux qui vérifient ce que le faux serveur ne fait qu'imiter : la
fonction `validate_doc_update` (du vrai JavaScript) et les règles de sécurité de CouchDB.

    TODO_TEST_COUCHDB_URL=https://192.168.1.16:6984 TODO_TEST_COUCHDB_ADMIN='admin:…' pytest -m couchdb tests/test_couchdb_serveur.py
    (certificat auto-signé : TODO_TEST_COUCHDB_CA=/chemin/ca.pem)
"""
import os

import pytest

URL = os.environ.get("TODO_TEST_COUCHDB_URL", "").rstrip("/")
ADMIN, _, MDP_ADMIN = os.environ.get("TODO_TEST_COUCHDB_ADMIN", "").partition(":")
CA = os.environ.get("TODO_TEST_COUCHDB_CA", "")
PREFIXE = "todotest-"
COMPTE, LECTEUR = "todotest", "todotest-lecteur"
MDP_TODO, MDP_LECTEUR = "mdp-todotest-1", "mdp-todotest-lecteur-1"
pytestmark = [pytest.mark.couchdb,
              pytest.mark.skipif(not (URL and MDP_ADMIN), reason="TODO_TEST_COUCHDB_URL / TODO_TEST_COUCHDB_ADMIN non définis")]


@pytest.fixture
def admin():
    requests = pytest.importorskip("requests")
    session = requests.Session()
    session.auth = (ADMIN, MDP_ADMIN)
    session.verify = CA or True

    def nettoyer():
        for base in session.get(f"{URL}/_all_dbs", timeout=10).json():
            if base.startswith(PREFIXE):
                session.delete(f"{URL}/{base}", timeout=10)
        for nom in (COMPTE, LECTEUR):
            r = session.get(f"{URL}/_users/org.couchdb.user:{nom}", timeout=10)
            if r.status_code == 200:
                session.delete(f"{URL}/_users/org.couchdb.user:{nom}", params={"rev": r.json()["_rev"]}, timeout=10)

    nettoyer()
    yield session
    nettoyer()
    session.close()


def env(**autres):
    return {"TODO_COUCHDB_ENABLED": "1", "TODO_COUCHDB_URL": URL, "TODO_COUCHDB_USERNAME": COMPTE,
            "TODO_COUCHDB_PASSWORD": MDP_TODO, "TODO_COUCHDB_ADMIN_USERNAME": ADMIN, "TODO_COUCHDB_ADMIN_PASSWORD": MDP_ADMIN,
            "TODO_COUCHDB_READER_USERNAME": LECTEUR, "TODO_COUCHDB_READER_PASSWORD": MDP_LECTEUR,
            "TODO_COUCHDB_DB_PREFIX": PREFIXE, "TODO_COUCHDB_CA_FILE": CA, "TODO_SYNC_MACHINE": "essai",
            "TODO_COUCHDB_MACHINE": "essai", "TODO_COUCHDB_INCLUDE": "perso", **autres}


@pytest.fixture
def pret(todo, admin):
    assert todo("project", "create", "perso").code == 0
    r = todo("couchdb", "init", "--format", "json", env=env())
    assert r.code == 0, r.texte
    return todo


def _session(compte, mdp):
    import requests
    s = requests.Session()
    s.auth = (compte, mdp)
    s.verify = CA or True
    return s


def test_init_puis_status(pret, admin):
    d = pret("couchdb", "status", "--format", "json", env=env()).json()
    perso = next(p for p in d["projects"] if p["project"] == "perso")
    assert d["username"] == COMPTE and "todo" in d["roles"]
    assert (perso["exists"], perso["security"], perso["design"]) == (True, "ok", "ok")
    d = pret("couchdb", "init", "--format", "json", env=env()).json()                # idempotent
    assert [u["result"] for u in d["users"]] == ["inchangé", "inchangé"]
    assert d["databases"][0]["database_result"] == "existante" and d["databases"][0]["security_result"] == "conforme"


def test_droits_reels(pret, admin):
    """La vraie `validate_doc_update` (JavaScript) et la vraie sécurité de CouchDB."""
    base = f"{URL}/{PREFIXE}perso"
    with _session(COMPTE, MDP_TODO) as todo_:
        assert todo_.put(f"{base}/t1", json={"type": "task", "task": {"titre": "essai"}}, timeout=10).status_code == 201
        assert todo_.put(f"{URL}/{PREFIXE}autre", timeout=10).status_code in (401, 403)          # ne crée pas de base
    with _session(LECTEUR, MDP_LECTEUR) as lecteur:
        assert lecteur.get(f"{base}/t1", timeout=10).status_code == 200                          # lit
        r = lecteur.put(f"{base}/t2", json={"type": "task"}, timeout=10)
        assert r.status_code == 403 and "lecture seule" in r.json()["reason"]                    # n'écrit pas
        assert lecteur.get(f"{base}/_design/todo/_view/par_statut", timeout=10).status_code == 200


def test_drop(pret, admin):
    r = pret("couchdb", "drop", "perso", "--yes", env=env(TODO_COUCHDB_INCLUDE=""))
    assert r.code == 0, r.texte
    assert admin.get(f"{URL}/{PREFIXE}perso", timeout=10).status_code == 404


def test_push_ecrit_et_supprime(pret, admin):
    """`validate_doc_update` réelle : le compte de todo crée, modifie et supprime des documents (4.72.0)."""
    r = pret("-p", "perso", "add", "Envoyée au vrai CouchDB", "--format", "json", env=env())
    ident = r.json()["tasks"][0]["id"]
    d = pret("couchdb", "push", "--format", "json", env=env())
    assert d.code == 0, d.texte
    doc = admin.get(f"{URL}/{PREFIXE}perso/{ident}", timeout=10).json()
    assert doc["type"] == "task" and doc["task"]["titre"] == "Envoyée au vrai CouchDB" and doc["location"] == "list"
    assert pret("-p", "perso", "task", "edit", ident[:8], "--title", "Modifiée", env=env()).code == 0
    assert pret("couchdb", "push", env=env()).code == 0
    assert admin.get(f"{URL}/{PREFIXE}perso/{ident}", timeout=10).json()["task"]["titre"] == "Modifiée"
    assert pret("-p", "perso", "task", "remove", ident[:8], env=env()).code == 0
    assert pret("couchdb", "push", env=env()).code == 0
    assert admin.get(f"{URL}/{PREFIXE}perso/{ident}", timeout=10).status_code == 404
    d = pret("couchdb", "push", "--full", "--format", "json", env=env()).json()
    assert d["ok"] is True and d["projects"][0]["sent"] == 0 and d["projects"][0]["deleted"] == 0
