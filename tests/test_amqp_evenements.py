"""RabbitMQ : les événements (`[amqp] events`, `events_ttl`, `events_payload`) et `todo amqp publish` (4.33.0).

Même faux pika que `test_amqp.py` ; il retire les messages dont la propriété `expiration` est dépassée, comme RabbitMQ.
"""
import json
import time

import pytest

from test_amqp import FauxRabbit
from test_amqp_entree import contenu


@pytest.fixture
def rabbit(todo, tmp_path):
    """Faux broker, événements activés, topologie déclarée, et une file d'abonné liée à tout (`#`)."""
    r = FauxRabbit(tmp_path / "rabbit.json")
    base = r.env

    def env(**autres):
        return base(**{"TODO_AMQP_EVENTS": "1", **autres})
    r.env = env
    assert todo("amqp", "setup", env=r.env()).code == 0
    assert todo("amqp", "watch", "-e", "events", "--durable", "abonne", "--seconds", "0.1", env=r.env()).code == 0
    return r


def evenements(rabbit):
    return [p for p in rabbit.etat()["publications"] if p["exchange"] == "todo.events"]


def test_setup_declare_l_exchange(todo, rabbit):
    assert rabbit.etat()["exchanges"]["todo.events"] == {"type": "topic", "durable": True, "arguments": {}}
    assert ["todo.watch.abonne", "todo.events", "#"] in rabbit.etat()["liaisons"]


def test_chaque_modification_publie_un_evenement(todo, rabbit):
    todo("add", "Acheter du pain #courses", env=rabbit.env())
    t = todo.une("Acheter du pain")
    todo("done", t["id"][:8], env=rabbit.env())
    ajout, fait = evenements(rabbit)
    assert (ajout["cle"], fait["cle"]) == ("default.add", "default.done")
    corps = json.loads(ajout["corps"])
    assert corps["event"] == "add" and corps["project"] == "default" and corps["ids"] == [t["id"]] and corps["count"] == 1
    assert corps["tasks"][0]["titre"] == "Acheter du pain" and corps["tasks"][0]["tags"] == ["courses"]
    assert corps["titles"] == ["Acheter du pain"] and corps["version"] and corps["time"]
    pr = ajout["proprietes"]
    assert pr["message_id"] == corps["delivery"] and pr["type"] == "add" and pr["app_id"] == "todo-cli"
    assert pr["expiration"] == "43200000" and pr["delivery_mode"] == 2 and pr["headers"] == {"x-todo-project": "default"}
    assert ajout["confirme"]
    assert len(contenu(rabbit, "todo.watch.abonne")) == 2                       # l'abonné a sa copie


def test_duree_de_vie_reglable(todo, rabbit):
    todo("add", "Courte", env=rabbit.env(TODO_AMQP_EVENTS_TTL="1"))
    todo("add", "Sans limite", env=rabbit.env(TODO_AMQP_EVENTS_TTL="0"))
    courte, sans = evenements(rabbit)
    assert courte["proprietes"]["expiration"] == "1000" and "expiration" not in sans["proprietes"]
    time.sleep(1.2)
    r = todo("amqp", "watch", "-e", "events", "--durable", "abonne", "--seconds", "0.3", "--format", "json", env=rabbit.env())
    assert [json.loads(l)["body"]["tasks"][0]["titre"] for l in r.out.splitlines()] == ["Sans limite"]   # l'autre a expiré


def test_payload_ids_sans_contenu(todo, rabbit):
    todo("add", "Secret", env=rabbit.env(TODO_AMQP_EVENTS_PAYLOAD="ids"))
    (e,) = evenements(rabbit)
    corps = json.loads(e["corps"])
    assert "tasks" not in corps and "titles" not in corps and "Secret" not in e["corps"] and len(corps["ids"]) == 1


def test_desactive_par_defaut(todo, rabbit):
    todo("add", "Rien", env=rabbit.env(TODO_AMQP_EVENTS=None))
    assert evenements(rabbit) == []


def test_commande_sans_tache_et_projet(todo, rabbit):
    todo("project", "create", "maison", env=rabbit.env())
    todo("-p", "maison", "add", "Tondre", env=rabbit.env())
    cles = [e["cle"] for e in evenements(rabbit)]
    assert "maison.add" in cles


def test_broker_absent_puis_flush(todo, rabbit):
    rabbit.regler(mode="injoignable")
    r = todo("add", "Hors ligne", env=rabbit.env())
    assert r.code == 0 and "1 message(s) en file d'attente" in r.err
    rabbit.regler(mode="ok")
    assert todo("amqp", "flush", env=rabbit.env()).code == 0
    (e,) = evenements(rabbit)
    assert e["cle"] == "default.add"


def test_publish_resync(todo, rabbit):
    todo("add", "Une", env=rabbit.env(TODO_AMQP_EVENTS=None))
    todo("add", "Deux", env=rabbit.env(TODO_AMQP_EVENTS=None))
    todo("project", "create", "maison", env=rabbit.env(TODO_AMQP_EVENTS=None))
    r = todo("amqp", "publish", "--all-projects", env=rabbit.env())
    assert r.code == 0, r.texte
    assert "todo.events → default.resync (2 tâche(s))" in r.sortie and "todo.events → maison.resync (0 tâche(s))" in r.sortie
    d = json.loads(evenements(rabbit)[0]["corps"])
    assert d["event"] == "resync" and sorted(t["titre"] for t in d["tasks"]) == ["Deux", "Une"]


def test_publish_dry_run_et_refus(todo, rabbit):
    r = todo("amqp", "publish", "--dry-run", "--format", "json", env=rabbit.env(TODO_AMQP_EVENTS_TTL="60"))
    (m,) = r.json()
    assert m["routing_key"] == "default.resync" and m["properties"]["expiration"] == "60000"
    assert evenements(rabbit) == []
    r = todo("amqp", "publish", env=rabbit.env(TODO_AMQP_EVENTS=None))
    assert r.code == 1 and "événements sont désactivés" in r.err


def test_watch_affiche_la_duree_de_vie(todo, rabbit):
    todo("add", "Vue", env=rabbit.env(TODO_AMQP_EVENTS_TTL="120"))
    r = todo("amqp", "watch", "-e", "events", "--durable", "abonne", "--count", "1", env=rabbit.env())
    assert "todo.events → default.add" in r.sortie and "durée de vie 120 s" in r.sortie
