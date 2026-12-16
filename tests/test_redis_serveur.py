"""Redis : les mêmes commandes contre un **vrai** serveur, avec le vrai redis-py.

Ignorés sauf si TODO_TEST_REDIS_URL désigne une base de test, où l'utilisateur peut créer et supprimer les clés `todotest:*`
(préfixe propre aux tests) : chaque test les supprime en partant.

    TODO_TEST_REDIS_URL=redis://todo:secret@pi.local:6379/15 pytest -m redis
"""
import os

import pytest

URL = os.environ.get("TODO_TEST_REDIS_URL", "")
PREFIXE = "todotest:"
pytestmark = [pytest.mark.redis, pytest.mark.skipif(not URL, reason="TODO_TEST_REDIS_URL non défini (aucun Redis de test)")]


@pytest.fixture
def serveur():
    redis = pytest.importorskip("redis")
    client = redis.Redis.from_url(URL, decode_responses=True)

    def nettoyer():
        for cle in client.scan_iter(f"{PREFIXE}*"):
            client.delete(cle)

    nettoyer()
    yield client
    nettoyer()
    client.close()


def env(**autres):
    return {"TODO_REDIS_ENABLED": "1", "TODO_REDIS_URL": URL, "TODO_REDIS_PREFIX": PREFIXE, **autres}


def test_ping(todo, serveur):
    d = todo("redis", "ping", "--format", "json", env=env()).json()
    assert d["ok"] is True and d["version"] == serveur.execute_command("HELLO")["version"]


def test_setup_puis_status(todo, serveur):
    todo("project", "create", "maison")
    assert todo("redis", "setup", env=env()).code == 0
    assert {g["name"] for g in serveur.xinfo_groups(f"{PREFIXE}inbox:maison")} == {"todo"}
    serveur.xadd(f"{PREFIXE}inbox:maison", {"task": '{"title": "Essai"}'})
    d = todo("redis", "status", "--format", "json", env=env()).json()
    flux = {f["project"]: f for f in d["streams"]}
    assert flux["maison"]["length"] == 1 and flux["maison"]["group"] is True and flux["maison"]["pending"] == 0
    assert todo("redis", "setup", "--format", "json", env=env()).json()["groups"][0]["result"] == "existing"


def test_mauvais_mot_de_passe(todo, serveur):
    r = todo("redis", "ping", env=env(TODO_REDIS_USERNAME="todo-inexistant", TODO_REDIS_PASSWORD="faux"))
    assert r.code == 1 and "identifiants refusés" in r.err


def test_send_listen_rejects(todo, serveur):
    """Bout en bout avec le vrai redis-py : un message envoyé, un autre invalide, l'écouteur, puis les rejets."""
    import json
    assert todo("redis", "setup", env=env()).code == 0
    assert todo("redis", "send", "Par un vrai Redis demain", env=env()).code == 0
    serveur.xadd(f"{PREFIXE}inbox:default", {"task": "{pas du json"})
    r = todo("redis", "listen", "--count", "2", "--format", "json", env=env())
    assert r.code == 0, r.texte
    evenements = [json.loads(ligne)["event"] for ligne in r.out.splitlines()]
    assert "created" in evenements and "rejected" in evenements
    assert any(t["titre"] == "Par un vrai Redis" for t in todo("inbox", "list", "--format", "json").json())
    assert serveur.xlen(f"{PREFIXE}inbox:default") == 0
    assert serveur.xinfo_groups(f"{PREFIXE}inbox:default")[0]["pending"] == 0
    (rejet,) = todo("redis", "rejects", "--format", "json", env=env()).json()
    assert "JSON invalide" in rejet["reason"]
    assert todo("redis", "rejects", "--purge", env=env()).code == 0 and serveur.xlen(f"{PREFIXE}rejets") == 0


def test_exemple_users_acl_charge_par_redis(serveur, tmp_path):
    """Les règles de examples/redis/users.acl.exemple sont acceptées par le vrai Redis (ACL SETUSER, sans les appliquer)."""
    from outils import RACINE
    for ligne in (RACINE / "examples" / "redis" / "users.acl.exemple").read_text(encoding="utf-8").splitlines():
        mots = ligne.split()[1:]
        nom = "todotest-acl-" + mots[0]
        try:
            assert serveur.execute_command("ACL", "SETUSER", nom, *[m for m in mots[1:]]) in ("OK", True, b"OK")
        finally:
            serveur.execute_command("ACL", "DELUSER", nom)


def test_compteurs_ecriture_directe_puis_resync(todo, serveur):
    """Les compteurs partent après une écriture par le petit client RESP (sans redis-py), puis `resync` les réécrit."""
    e = env(TODO_REDIS_STATS="1")
    assert todo("add", "Compteur", env=e).code == 0
    assert serveur.hget(f"{PREFIXE}stats:default", "a_faire") == "1"
    serveur.hset(f"{PREFIXE}stats:fantome", "a_faire", "9")
    d = todo("redis", "resync", "--format", "json", env=e).json()
    assert d["removed"] == [f"{PREFIXE}stats:fantome"] and serveur.hget(f"{PREFIXE}stats:default", "projet") == "default"


def test_limitation_des_connexions(todo, serveur, monkeypatch):
    """Échecs comptés dans le vrai Redis (INCR, EXPIRE NX, TTL), puis 429 ; `todo redis logins --unblock` débloque."""
    for k, v in {**todo.env, **env(TODO_REDIS_LOGIN_LIMIT="2", TODO_REDIS_LOGIN_WINDOW="120")}.items():
        monkeypatch.setenv(k, v)
    from todo_cli import serveur as module
    c = module.creer_application(token="bon").test_client()

    def essai(jeton):
        return c.get("/api/v1/tasks", headers={"Authorization": f"Bearer {jeton}"}, environ_base={"REMOTE_ADDR": "192.0.2.50"})
    assert [essai("faux").status_code for _ in range(2)] == [401, 401]
    r = essai("bon")
    assert r.status_code == 429 and 100 < int(r.headers["Retry-After"]) <= 120
    assert 100 < serveur.ttl(f"{PREFIXE}login:192.0.2.50") <= 120
    assert todo("redis", "logins", "--unblock", "192.0.2.50", env=env()).code == 0
    assert essai("bon").status_code == 200
