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
