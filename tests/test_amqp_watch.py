"""RabbitMQ : `todo amqp watch` (4.32.0) — une copie des messages d'un exchange, file temporaire ou durable.

Même faux pika que `test_amqp.py`. Contre un vrai broker : `test_amqp_rabbitmq.py`.
"""
import json
import subprocess
import sys
import time

import pytest

from outils import SCRIPT
from test_amqp import FauxRabbit
from test_amqp_entree import contenu, consommer


@pytest.fixture
def rabbit(todo, tmp_path):
    r = FauxRabbit(tmp_path / "rabbit.json")
    base = r.env

    def env(**autres):
        return base(**{"TODO_AMQP_STEPS": "1", **autres})
    r.env = env
    assert todo("amqp", "setup", env=r.env()).code == 0
    return r


def regarder(todo, rabbit, *options, **env):
    return todo("amqp", "watch", *options, env=rabbit.env(**env))


def test_watch_durable_rattrape_ce_qui_est_passe(todo, rabbit):
    r = regarder(todo, rabbit, "--durable", "archive", "--seconds", "0.2")
    assert r.code == 0 and "File todo.watch.archive (durable, 0 message(s) en attente)" in r.sortie
    etat = rabbit.etat()
    assert etat["files"]["todo.watch.archive"]["arguments"] == {"x-max-length": 10_000}
    assert ["todo.watch.archive", "todo.taches", "#"] in etat["liaisons"]
    todo("amqp", "send", "Acheter du pain", env=rabbit.env())
    todo("amqp", "send", "--json", '{"titre": "Vélo"}', env=rabbit.env())
    r = regarder(todo, rabbit, "--durable", "archive", "--count", "2")
    assert r.code == 0, r.texte
    assert "2 message(s) en attente" in r.sortie and "todo.taches → default  Acheter du pain" in r.sortie
    assert '{"titre": "Vélo"}' in r.sortie and "app_id=todo-cli" in r.sortie and "2 message(s) reçu(s)" in r.sortie
    assert contenu(rabbit, "todo.watch.archive") == []                           # affichés : acquittés
    assert len(contenu(rabbit, "todo.taches.default")) == 2                     # une copie : consume ne perd rien


def test_watch_format_json(todo, rabbit):
    regarder(todo, rabbit, "--durable", "j", "--seconds", "0.2")
    todo("amqp", "send", "--json", '{"titre": "Vélo", "priorite": "high"}', env=rabbit.env())
    r = regarder(todo, rabbit, "--durable", "j", "--count", "1", "--format", "json")
    (ligne,) = r.out.splitlines()
    d = json.loads(ligne)
    assert d["exchange"] == "todo.taches" and d["routing_key"] == "default" and d["body"] == {"titre": "Vélo", "priorite": "high"}
    assert d["properties"]["content_type"] == "application/json" and d["properties"]["delivery_mode"] == 2
    assert "👀" in r.err                                                          # l'en-tête sur stderr, stdout reste du JSON


def test_watch_plain_et_full(todo, rabbit):
    regarder(todo, rabbit, "--durable", "p", "--seconds", "0.2")
    todo("amqp", "send", "Ligne une\n  la description\nLigne deux", env=rabbit.env())
    todo("amqp", "send", "Autre", env=rabbit.env())
    r = regarder(todo, rabbit, "--durable", "p", "--count", "1", "--format", "plain")
    champs = r.out.splitlines()[0].split("\t")
    assert champs[1:3] == ["todo.taches", "default"] and champs[4] == "Ligne une\\n  la description\\nLigne deux"
    r = regarder(todo, rabbit, "--durable", "p", "--count", "1", "--full")
    assert "Autre" in r.sortie


def test_watch_temporaire_recoit_pendant_l_ecoute_puis_disparait(todo, rabbit):
    p = subprocess.Popen([sys.executable, "-B", str(SCRIPT), "amqp", "watch", "--count", "1"], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, env=todo._env(rabbit.env()), cwd=todo.dossier)
    for _ in range(100):
        if any(f.startswith("todo.watch.") for f in rabbit.etat()["files"]):
            break
        time.sleep(0.05)
    (file,) = [f for f in rabbit.etat()["files"] if f.startswith("todo.watch.")]
    assert rabbit.etat()["files"][file]["exclusive"] and "-" in file.split(".")[-1]       # <machine>-<pid>
    todo("amqp", "send", "Pendant l'écoute", env=rabbit.env())
    sortie, _ = p.communicate(timeout=20)
    assert p.returncode == 0 and "todo.taches → default  Pendant l'écoute" in sortie and "(temporaire)" in sortie
    assert file not in rabbit.etat()["files"]                                    # exclusive : supprimée à la déconnexion
    assert len(contenu(rabbit, "todo.taches.default")) == 1


def test_watch_etapes_filtre_par_motif(todo, rabbit):
    todo("project", "create", "maison", env=rabbit.env())
    regarder(todo, rabbit, "-e", "etapes", "-k", "maison.#", "--durable", "m", "--seconds", "0.2")
    todo("add", "Ici #worker", "--step", "Une", env=rabbit.env())
    todo("-p", "maison", "add", "Là-bas #worker #jardin", "--step", "Tondre", env=rabbit.env())
    r = regarder(todo, rabbit, "-e", "etapes", "-k", "maison.#", "--durable", "m", "--seconds", "0.5", "--format", "json")
    messages = [json.loads(l) for l in r.out.splitlines()]
    assert [(m["routing_key"], m["body"]["etape"]["texte"]) for m in messages] == [("maison.jardin", "Tondre")]
    assert messages[0]["properties"]["reply_to"] == "todo.resultats"


def test_watch_rejets_montre_la_raison(todo, rabbit):
    regarder(todo, rabbit, "-e", "rejets", "--durable", "r", "--seconds", "0.2")
    todo("amqp", "send", "--json", '{"titre": ""}', env=rabbit.env())
    consommer(todo, rabbit, "--count", "1")
    r = regarder(todo, rabbit, "-e", "rejets", "--durable", "r", "--count", "1")
    assert "todo.rejets → default" in r.sortie and "raison=« titre » est obligatoire" in r.sortie


def test_watch_erreurs(todo, rabbit):
    r = regarder(todo, rabbit, "-e", "events", "--seconds", "1")
    assert r.code == 1 and "exchange todo.events absent : todo config set amqp.events true, puis todo amqp setup" in r.err
    r = regarder(todo, rabbit, "-e", "nimporte", "--seconds", "1")
    assert r.code == 1 and "`todo amqp setup` ?" in r.err
    r = regarder(todo, rabbit, "--durable", "Pas Bon", "--seconds", "1")
    assert r.code == 1 and "--durable « Pas Bon »" in r.err
    assert todo("amqp", "watch", "--count", "0", env=rabbit.env()).code == 1
    r = regarder(todo, rabbit, "--seconds", "1", TODO_AMQP_ENABLED=None)
    assert r.code == 1 and "désactivé" in r.err
