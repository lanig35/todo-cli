"""RabbitMQ : les mêmes commandes contre un **vrai** broker, avec le vrai pika.

Ignorés sauf si TODO_TEST_AMQP_URL désigne un vhost de test (amqp://utilisateur:mot_de_passe@hote/vhost), où l'utilisateur
peut déclarer et supprimer les exchanges et files `todo.*` : chaque test les supprime en partant.

    TODO_TEST_AMQP_URL=amqp://todo:secret@serveur/todo-test pytest -m rabbitmq
"""
import json
import os
import warnings

import pytest

URL = os.environ.get("TODO_TEST_AMQP_URL", "")
pytestmark = [pytest.mark.rabbitmq, pytest.mark.skipif(not URL, reason="TODO_TEST_AMQP_URL non défini (aucun RabbitMQ de test)")]

EXCHANGES = ("todo.taches", "todo.inconnu", "todo.rejets", "todo.etapes", "todo.resultats", "todo.ia", "todo.ia.resultats")


@pytest.fixture
def broker():
    """Un canal pika sur le vhost de test ; à la fin, supprime tout ce que todo a pu déclarer."""
    pika = pytest.importorskip("pika")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        connexion = pika.BlockingConnection(pika.URLParameters(URL))
    canal = connexion.channel()
    files = ["todo.inconnu", "todo.rejets", "todo.taches.default", "todo.taches.maison", "todo.etapes.default", "todo.resultats", "todo.ia",
             "todo.ia.resultats"]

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


# ---------------------------------------------------------------------------------------------- entrée de tâches (4.30.0)
def test_send_consume_de_bout_en_bout(todo, broker):
    assert todo("amqp", "setup", env=env()).code == 0
    assert todo("amqp", "send", "Acheter du pain demain #courses", env=env()).code == 0
    assert todo("amqp", "send", "--json", '{"titre": "Vélo", "etapes": ["Roue"]}', env=env()).code == 0
    assert todo("amqp", "send", "--json", '{"titre": ""}', env=env()).code == 0
    r = todo("amqp", "consume", "--count", "3", env=env())
    assert r.code == 0, r.texte
    assert "2 tâche(s) créée(s), 1 refus" in r.sortie
    assert "inbox" in todo.une("Acheter du pain")["tags"] and todo.une("Vélo")["etapes"][0]["texte"] == "Roue"
    d = {x["queue"]: x for x in todo("amqp", "status", "--format", "json", env=env()).json()}
    assert d["todo.taches.default"]["messages"] == 0
    (m,) = todo("amqp", "rejects", "--format", "json", env=env()).json()["messages"]
    assert m["reason"] == "« titre » est obligatoire" and m["project"] == "default"
    assert "1 message(s) supprimé(s)" in todo("amqp", "rejects", "--drop", env=env()).sortie


def test_consume_rend_les_messages_non_traites(todo, broker):
    assert todo("amqp", "setup", env=env()).code == 0
    for texte in ("Un", "Deux", "Trois"):
        broker.basic_publish("todo.taches", "default", texte.encode())
    assert todo("amqp", "consume", "--count", "1", env=env()).code == 0
    assert [t["titre"] for t in todo.taches().values()] == ["Un"]
    d = {x["queue"]: x for x in todo("amqp", "status", "--format", "json", env=env()).json()}
    assert d["todo.taches.default"]["messages"] == 2


def test_exemple_envoyer_py(todo, broker):
    """examples/amqp/envoyer.py : un producteur avec pika seul, sans todo."""
    import subprocess
    import sys
    from outils import RACINE
    assert todo("amqp", "setup", env=env()).code == 0
    p = subprocess.run([sys.executable, str(RACINE / "examples" / "amqp" / "envoyer.py"), "default", "--json",
                        '{"titre": "Depuis le script", "priorite": "high"}'], capture_output=True, text=True,
                       env={**os.environ, "AMQP_URL": URL}, timeout=30)
    assert p.returncode == 0 and "Envoyé à default" in p.stdout, p.stderr
    assert todo("amqp", "consume", "--count", "1", env=env()).code == 0
    assert todo.une("Depuis le script")["priorite"] == "high"


# ---------------------------------------------------------------------------------------------- étapes et workers (4.31.0)
def test_worker_py_fait_les_etapes_une_a_une(todo, broker):
    """examples/amqp/worker.py prend les étapes une à une ; consume coche, et la suivante part (mode séquentiel)."""
    import subprocess
    import sys
    from outils import RACINE
    etapes = env(TODO_AMQP_STEPS="1")
    assert todo("amqp", "setup", env=etapes).code == 0
    assert todo("add", "Réparer le vélo #worker", "--step", "Démonter", "--step", "Remonter", env=etapes).code == 0
    worker = subprocess.Popen([sys.executable, str(RACINE / "examples" / "amqp" / "worker.py"), "default", "--duree", "0",
                               "--count", "2", "--nom", "essai"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              env={**os.environ, "AMQP_URL": URL})
    try:
        r = todo("amqp", "consume", "--count", "2", env=etapes)
        sortie, _ = worker.communicate(timeout=30)
    finally:
        worker.kill()
    assert r.code == 0, r.texte
    assert "étape « Démonter » faite (essai)" in r.sortie and "étape « Remonter » faite (essai)" in r.sortie
    assert "étape 1/2 : Démonter" in sortie and "étape 2/2 : Remonter" in sortie
    assert all(e["fait"] for e in todo.une("Réparer le vélo")["etapes"])


# ---------------------------------------------------------------------------------------------- watch (4.32.0)
def test_watch_recoit_une_copie(todo, broker):
    import subprocess
    import sys
    import time
    from outils import SCRIPT
    assert todo("amqp", "setup", env=env()).code == 0
    p = subprocess.Popen([sys.executable, "-B", str(SCRIPT), "amqp", "watch", "--count", "1", "--format", "json"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=todo._env(env()), cwd=todo.dossier)
    time.sleep(1.5)                                     # le temps de déclarer sa file et de la lier
    assert todo("amqp", "send", "Vu passer", env=env()).code == 0
    sortie, erreur = p.communicate(timeout=20)
    assert p.returncode == 0, erreur
    assert json.loads(sortie)["body"] == "Vu passer"
    d = {x["queue"]: x for x in todo("amqp", "status", "--format", "json", env=env()).json()}
    assert d["todo.taches.default"]["messages"] == 1     # consume aura toujours le sien


# ---------------------------------------------------------------------------------------------- événements (4.33.0)
def test_evenements_et_duree_de_vie(todo, broker):
    import time
    ev = env(TODO_AMQP_EVENTS="1")
    assert todo("amqp", "setup", env=ev).code == 0
    broker.queue_declare("todo.abonne", durable=False, auto_delete=False)
    broker.queue_bind("todo.abonne", "todo.events", routing_key="default.*")
    try:
        assert todo("add", "Éphémère", env={**ev, "TODO_AMQP_EVENTS_TTL": "1"}).code == 0
        assert todo("add", "Durable", env={**ev, "TODO_AMQP_EVENTS_TTL": "0"}).code == 0
        time.sleep(1.5)                                  # le premier événement expire dans la file de l'abonné
        recus = []
        while True:
            methode, proprietes, corps = broker.basic_get("todo.abonne", auto_ack=True)
            if methode is None:
                break
            recus.append((methode.routing_key, json.loads(corps)["tasks"][0]["titre"]))
        assert recus == [("default.add", "Durable")]
    finally:
        broker.queue_delete("todo.abonne")
        broker.exchange_delete("todo.events")


# ---------------------------------------------------------------------------------------------- IA par des workers (4.34.0)
def test_enrichissement_par_un_worker(todo, broker):
    from test_boite_courriel import courriel
    from test_exemple_ia import FausseAPI
    api = FausseAPI()
    api.prevoir((200, {"titre": "Payer la facture", "priorite": "high"}))
    ia = env(TODO_AI_ENABLED="1", TODO_AI_VIA="amqp")
    try:
        assert todo("amqp", "setup", env=ia).code == 0
        assert todo("inbox", "mail", entree=courriel(objet="Facture", corps="82 € à régler", mid="<f@x>"), env=ia).code == 0
        assert "confié(s) aux workers IA" in todo("inbox", "enrich", env=ia).sortie
        w = todo("amqp", "ai-worker", "--count", "1", env={**ia, "TODO_AI_URL": api.url, "ANTHROPIC_API_KEY": "cle",
                                                           "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
        assert w.code == 0, w.texte
        r = todo("amqp", "consume", "--count", "1", env=ia)
        assert "enrichie" in r.sortie, r.texte
        assert todo.une("Payer la facture")["priorite"] == "high"
    finally:
        api.serveur.shutdown()
