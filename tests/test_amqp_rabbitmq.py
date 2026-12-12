"""RabbitMQ : les mêmes commandes contre un **vrai** broker, avec le vrai pika.

Ignorés sauf si TODO_TEST_AMQP_URL désigne un vhost de test (amqp://utilisateur:mot_de_passe@hote/vhost), où l'utilisateur
peut déclarer et supprimer les exchanges et files `todo.*` : chaque test les supprime en partant.

    TODO_TEST_AMQP_URL=amqp://todo:secret@serveur/todo-test pytest -m rabbitmq
"""
import os
import warnings

import pytest

URL = os.environ.get("TODO_TEST_AMQP_URL", "")
pytestmark = [pytest.mark.rabbitmq, pytest.mark.skipif(not URL, reason="TODO_TEST_AMQP_URL non défini (aucun RabbitMQ de test)")]

EXCHANGES = ("todo.taches", "todo.inconnu", "todo.rejets")


@pytest.fixture
def broker():
    """Un canal pika sur le vhost de test ; à la fin, supprime tout ce que todo a pu déclarer."""
    pika = pytest.importorskip("pika")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        connexion = pika.BlockingConnection(pika.URLParameters(URL))
    canal = connexion.channel()
    files = ["todo.inconnu", "todo.rejets", "todo.taches.default", "todo.taches.maison"]

    def nettoyer():
        c = connexion.channel()
        for f in files:
            c.queue_delete(f)
        for e in EXCHANGES:
            c.exchange_delete(e)

    nettoyer()
    yield canal
    nettoyer()
    connexion.close()


def env(**autres):
    return {"TODO_AMQP_ENABLED": "1", "TODO_AMQP_URL": URL, **autres}


def test_setup_check_status_de_bout_en_bout(todo, broker):
    todo("project", "create", "maison")
    d = todo("amqp", "check", "--format", "json", env=env()).json()
    assert d["ok"] and d["server"]["product"] == "RabbitMQ" and d["server"]["supported"]
    assert d["topology"]["declared"] == 0
    r = todo("amqp", "setup", env=env())
    assert r.code == 0, r.texte
    assert "7 élément(s) créé(s), 0 refus, sur 11" in r.sortie
    r = todo("amqp", "setup", "--format", "json", env=env())
    assert r.code == 0 and {x["result"] for x in r.json()} == {"existing", "bound"}
    assert todo("amqp", "check", "--format", "json", env=env()).json()["topology"]["missing"] == []


def test_routage_par_projet_et_projet_inconnu(todo, broker):
    assert todo("amqp", "setup", env=env()).code == 0
    broker.basic_publish("todo.taches", "default", b"Acheter du pain")
    broker.basic_publish("todo.taches", "nulle-part", b"Projet qui n'existe pas")        # -> alternate-exchange
    d = {x["queue"]: x for x in todo("amqp", "status", "--format", "json", env=env()).json()}
    assert d["todo.taches.default"]["messages"] == 1
    assert d["todo.inconnu"]["messages"] == 1
    assert d["todo.rejets"]["messages"] == 0


def test_conflit_signale(todo, broker):
    broker.exchange_declare("todo.inconnu", "fanout", durable=True)
    broker.queue_declare("todo.inconnu", durable=False)                    # même nom, autres réglages
    r = todo("amqp", "setup", env=env())
    assert r.code == 1 and "file todo.inconnu : existe déjà avec d'autres réglages" in r.sortie
