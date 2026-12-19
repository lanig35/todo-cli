"""RabbitMQ, entrée de tâches : `todo amqp send`, `consume`, `rejects`, et les files suivant les projets (4.30.0).

Même faux pika que `test_amqp.py` (aucun réseau). Les mêmes parcours contre un vrai broker : `test_amqp_rabbitmq.py`.
"""
import fcntl
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from outils import SCRIPT, jour
from test_amqp import FauxRabbit


@pytest.fixture
def rabbit(todo, tmp_path):
    """Faux broker avec la topologie déjà déclarée (`todo amqp setup`)."""
    r = FauxRabbit(tmp_path / "rabbit.json")
    assert todo("amqp", "setup", env=r.env()).code == 0
    return r


def contenu(rabbit, file):
    return rabbit.etat()["files"][file].get("contenu", [])


def deposer(rabbit, file, corps, **proprietes):
    """Dépose un message directement dans une file (comme l'aurait fait un producteur)."""
    etat = rabbit.etat()
    etat["files"][file].setdefault("contenu", []).append({"corps": corps, "proprietes": proprietes, "cle": file.split(".")[-1],
                                                          "exchange": "todo.taches", "retours": 0})
    rabbit.ecrire(etat)


def consommer(todo, rabbit, *options, env=None):
    return todo("amqp", "consume", *options, env=rabbit.env(**(env or {})))


# ---------------------------------------------------------------------------------------------- send
def test_send_publie_un_message_persistant_et_confirme(todo, rabbit):
    r = todo("amqp", "send", "Acheter du pain demain #courses", env=rabbit.env())
    assert r.code == 0, r.texte
    (p,) = rabbit.etat()["publications"]
    assert (p["exchange"], p["cle"], p["corps"]) == ("todo.taches", "default", "Acheter du pain demain #courses")
    assert p["confirme"]                                                          # publisher confirms
    pr = p["proprietes"]
    assert pr["delivery_mode"] == 2 and pr["content_type"].startswith("text/plain") and pr["app_id"] == "todo-cli"
    assert pr["user_id"] == "todo" and len(pr["message_id"]) == 36 and pr["timestamp"] > 0
    assert pr["message_id"] in r.sortie
    assert [m["corps"] for m in contenu(rabbit, "todo.taches.default")] == ["Acheter du pain demain #courses"]


def test_send_projet_et_entree_standard(todo, rabbit):
    todo("project", "create", "maison", env=rabbit.env())
    assert todo("-p", "maison", "amqp", "send", entree="Une\nDeux\n", env=rabbit.env()).code == 0
    assert [m["corps"] for m in contenu(rabbit, "todo.taches.maison")] == ["Une\nDeux\n"]


def test_send_json(todo, rabbit):
    r = todo("amqp", "send", "--json", '{"titre": "Vélo"}', "--format", "json", env=rabbit.env())
    assert r.code == 0 and r.json()["routing_key"] == "default"
    assert rabbit.etat()["publications"][0]["proprietes"]["content_type"] == "application/json"
    for faux in ("{pas du json", "[1, 2]"):
        r = todo("amqp", "send", "--json", faux, env=rabbit.env())
        assert r.code == 1 and "JSON invalide" in r.err
    assert len(rabbit.etat()["publications"]) == 1                                # rien n'est parti


def test_send_vide_ou_trop_long(todo, rabbit):
    assert "rien à envoyer" in todo("amqp", "send", entree="  \n", env=rabbit.env()).err
    assert "trop long" in todo("amqp", "send", "x" * 10_001, env=rabbit.env()).err


# ---------------------------------------------------------------------------------------------- consume : création
def test_consume_cree_les_taches_dans_la_boite(todo, rabbit):
    todo("amqp", "send", "Acheter du pain demain #courses\n  au levain\nAppeler Paul", env=rabbit.env())
    r = consommer(todo, rabbit, "--count", "1")
    assert r.code == 0, r.texte
    pain, paul = todo.une("Acheter du pain"), todo.une("Appeler Paul")
    assert pain["tags"] == ["inbox", "courses"] and pain["date_echeance"] == jour(1) and pain["description"] == "au levain"
    assert "inbox" in paul["tags"]
    assert contenu(rabbit, "todo.taches.default") == []                          # acquitté
    assert "📥 default : « Acheter du pain »" in r.sortie and "1 message(s) traité(s), 2 tâche(s) créée(s), 0 refus" in r.sortie
    historique = todo("task", "history", pain["id"][:8]).sortie
    assert "add (via amqp)" in historique
    assert rabbit.etat()["qos"] == 1                                              # --count 1 : un seul message confié à la fois


def test_consume_json_memes_champs_que_l_api(todo, rabbit):
    corps = {"titre": "Réparer le vélo !low", "description": "Roue arrière", "priorite": "high", "date_echeance": jour(3),
             "tags": ["atelier"], "etapes": ["Démonter la roue", "Changer la chambre à air"]}
    todo("amqp", "send", "--json", json.dumps(corps), env=rabbit.env())
    assert consommer(todo, rabbit, "--count", "1").code == 0
    t = todo.une("Réparer le vélo !low")                                         # titre pris tel quel (pas de saisie rapide)
    assert t["priorite"] == "high" and t["date_echeance"] == jour(3) and t["description"] == "Roue arrière"
    assert t["tags"] == ["atelier", "inbox"] and [e["texte"] for e in t["etapes"]] == corps["etapes"]


def test_consume_json_sans_content_type(todo, rabbit):
    deposer(rabbit, "todo.taches.default", '{"titre": "Depuis l\'interface de gestion"}')
    assert consommer(todo, rabbit, "--count", "1").code == 0
    assert "inbox" in todo.une("Depuis l'interface de gestion")["tags"]


def test_consume_format_json(todo, rabbit):
    todo("amqp", "send", "Une tâche", env=rabbit.env())
    r = consommer(todo, rabbit, "--count", "1", "--format", "json")
    evenements = [json.loads(l) for l in r.out.splitlines()]
    assert [e["event"] for e in evenements] == ["start", "connected", "created", "stop"]
    cree = evenements[2]
    assert cree["project"] == "default" and cree["tasks"][0]["titre"] == "Une tâche" and cree["message_id"]
    assert evenements[1]["queues"] == ["todo.taches.default"]


# ---------------------------------------------------------------------------------------------- consume : refus, doublons
@pytest.mark.parametrize("corps, type_, raison", [
    ('{"titre": ""}', "application/json", "« titre » est obligatoire"),
    ('{"titre": "x", "champ": 1}', "application/json", "champs inconnus : champ"),
    ('{"titre": "x", "date_echeance": "jamais"}', "application/json", "Date non reconnue"),
    ("{cassé", "application/json", "JSON invalide"),
    ("[1, 2]", "application/json", "le JSON doit être un objet"),
    ("   ", "text/plain", "message vide"),
])
def test_consume_refus_vers_les_rejets_avec_la_raison(todo, rabbit, corps, type_, raison):
    deposer(rabbit, "todo.taches.default", corps, content_type=type_, message_id="m-1")
    r = consommer(todo, rabbit, "--count", "1")
    assert r.code == 0 and raison in r.sortie and "→ todo.rejets" in r.sortie
    assert contenu(rabbit, "todo.taches.default") == []                          # l'original est acquitté
    (rejet,) = contenu(rabbit, "todo.rejets")
    entetes = rejet["proprietes"]["headers"]
    assert raison in entetes["x-todo-reason"] and entetes["x-todo-project"] == "default"
    assert entetes["x-todo-queue"] == "todo.taches.default" and rejet["corps"] == corps
    assert rejet["proprietes"]["message_id"] == "m-1" and rejet["proprietes"]["delivery_mode"] == 2
    assert todo.taches() == {}


def test_consume_trop_long_ou_illisible(todo, rabbit):
    deposer(rabbit, "todo.taches.default", "x" * 10_001)
    r = consommer(todo, rabbit, "--count", "1")
    assert "message trop long (10001 octets" in r.sortie


def test_consume_meme_message_id_une_seule_fois(todo, rabbit):
    deposer(rabbit, "todo.taches.default", "Payer la facture", message_id="abc")
    deposer(rabbit, "todo.taches.default", "Payer la facture", message_id="abc")
    r = consommer(todo, rabbit, "--count", "2")
    assert len(todo.par_titre("Payer la facture")) == 1
    assert "message abc déjà traité (ignoré)" in r.sortie
    registre = json.loads((todo.db_dir / "amqp_recus.json").read_text(encoding="utf-8"))
    assert "abc" in registre["default"]


def test_consume_doublon_de_la_boite(todo, rabbit):
    todo("inbox", "add", "Appeler le garage")
    deposer(rabbit, "todo.taches.default", "Appeler le garage", message_id="x1")
    r = consommer(todo, rabbit, "--count", "1")
    assert "déjà dans la boîte (doublon ignoré)" in r.sortie and len(todo.par_titre("Appeler le garage")) == 1
    assert contenu(rabbit, "todo.taches.default") == [] and contenu(rabbit, "todo.rejets") == []


def test_consume_rend_ce_qui_depasse_count(todo, rabbit):
    for texte in ("Un", "Deux", "Trois"):
        deposer(rabbit, "todo.taches.default", texte)
    assert consommer(todo, rabbit, "--count", "1").code == 0
    assert [t["titre"] for t in todo.taches().values()] == ["Un"]
    assert [m["corps"] for m in contenu(rabbit, "todo.taches.default")] == ["Deux", "Trois"]


def test_consume_echec_passager_puis_limite_de_livraisons(todo, rabbit):
    """Base verrouillée : le message est rendu au broker ; la file quorum le met en rejet après x-delivery-limit (5) retours."""
    deposer(rabbit, "todo.taches.default", "Bloquée", message_id="v1")
    fd = os.open(todo.db_dir / "todo.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        r = consommer(todo, rabbit, "--count", "5", env={"TODO_LOCK_TIMEOUT": "0"})
    finally:
        os.close(fd)
    assert r.code == 0 and r.sortie.count("message rendu au broker") == 5
    assert contenu(rabbit, "todo.taches.default") == []
    (mort,) = contenu(rabbit, "todo.rejets")
    assert mort["proprietes"]["headers"]["x-death"][0]["reason"] == "delivery_limit"
    r = todo("amqp", "rejects", "--format", "json", env=rabbit.env())
    (m,) = r.json()["messages"]
    assert m["reason"].startswith("échecs répétés (x-delivery-limit atteint)") and m["project"] == "default"


# ---------------------------------------------------------------------------------------------- consume : connexion, arrêt, projets
def test_consume_sans_topologie(todo, tmp_path):
    r = FauxRabbit(tmp_path / "vide.json")
    sortie = todo("amqp", "consume", "--seconds", "1.5", env=r.env())
    assert sortie.code == 0 and "lancez `todo amqp setup`" in sortie.sortie


def test_consume_se_reconnecte_apres_une_coupure(todo, rabbit):
    for texte in ("Avant", "Après"):
        deposer(rabbit, "todo.taches.default", texte)
    rabbit.regler(couper_apres=1)
    r = consommer(todo, rabbit, "--count", "2")
    assert r.code == 0, r.texte
    assert "connexion perdue (StreamLostError) ; nouvelle tentative dans 1 s" in r.sortie
    assert sorted(t["titre"] for t in todo.taches().values()) == ["Après", "Avant"]
    assert len(rabbit.etat()["connexions"]) == 3                                   # setup, puis deux connexions de consume


def test_consume_broker_injoignable_reessaie(todo, rabbit):
    rabbit.regler(mode="injoignable")
    r = consommer(todo, rabbit, "--seconds", "2")
    assert r.code == 0 and "nouvelle tentative dans 1 s" in r.sortie


def test_consume_arret_propre_sur_sigterm(todo, rabbit):
    p = subprocess.Popen([sys.executable, "-B", str(SCRIPT), "amqp", "consume"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, env=todo._env(rabbit.env()), cwd=todo.dossier)
    time.sleep(1.5)
    p.send_signal(signal.SIGTERM)
    sortie, _ = p.communicate(timeout=20)
    assert p.returncode == 0 and "👋 Arrêt : 0 message(s) traité(s)" in sortie
    assert rabbit.etat()["qos"] == 10                                             # [amqp] prefetch


def test_consume_abonne_tous_les_projets(todo, rabbit):
    todo("project", "create", "maison", env=rabbit.env())
    todo("-p", "maison", "amqp", "send", "Tondre la pelouse", env=rabbit.env())
    todo("amqp", "send", "Écrire le rapport", env=rabbit.env())
    r = consommer(todo, rabbit, "--count", "2")
    assert "2 file(s) : todo.taches.default, todo.taches.maison" in r.sortie
    assert todo("-p", "maison", "list", "--format", "json").json()[0]["titre"] == "Tondre la pelouse"
    assert todo.une("Écrire le rapport")


def test_project_create_rename_delete_suivent_les_files(todo, rabbit):
    assert todo("project", "create", "jardin", env=rabbit.env()).code == 0
    etat = rabbit.etat()
    assert "todo.taches.jardin" in etat["files"] and ["todo.taches.jardin", "todo.taches", "jardin"] in etat["liaisons"]
    assert todo("project", "rename", "jardin", "potager", env=rabbit.env()).code == 0
    etat = rabbit.etat()
    assert "todo.taches.potager" in etat["files"] and "todo.taches.jardin" not in etat["files"]
    deposer(rabbit, "todo.taches.potager", "Semer les radis")
    r = todo("project", "delete", "potager", "-y", env=rabbit.env())
    assert r.code == 0 and "contient encore 1 message(s) : elle est gardée" in r.err
    assert "todo.taches.potager" in rabbit.etat()["files"]


def test_projets_sans_connecteur_aucune_connexion(todo, rabbit):
    avant = len(rabbit.etat()["connexions"])
    assert todo("project", "create", "jardin", env=rabbit.env(TODO_AMQP_ENABLED=None)).code == 0
    assert len(rabbit.etat()["connexions"]) == avant


def test_project_create_broker_absent_simple_avertissement(todo, rabbit):
    rabbit.regler(mode="injoignable")
    r = todo("project", "create", "jardin", env=rabbit.env())
    assert r.code == 0 and "broker injoignable" in r.err and "`todo amqp setup` mettra les files à jour" in r.err


# ---------------------------------------------------------------------------------------------- rejects
def test_rejects_liste_remet_et_supprime(todo, rabbit):
    deposer(rabbit, "todo.taches.default", '{"titre": ""}', content_type="application/json", message_id="r1")
    consommer(todo, rabbit, "--count", "1")
    etat = rabbit.etat()
    etat["files"]["todo.inconnu"]["contenu"] = [{"corps": "Perdu", "proprietes": {}, "cle": "nulle", "exchange": "todo.taches",
                                                "retours": 0}]
    rabbit.ecrire(etat)
    d = todo("amqp", "rejects", "--format", "json", env=rabbit.env()).json()
    assert [(m["queue"], m["project"]) for m in d["messages"]] == [("todo.rejets", "default"), ("todo.inconnu", "nulle")]
    assert d["messages"][0]["reason"] == "« titre » est obligatoire" and d["messages"][0]["message_id"] == "r1"
    assert d["messages"][1]["reason"] == "aucune file pour cette clé : projet inconnu du broker"
    assert len(contenu(rabbit, "todo.rejets")) == 1                               # la liste ne retire rien
    assert "--requeue" in todo("amqp", "rejects", env=rabbit.env()).sortie

    r = todo("amqp", "rejects", "--requeue", env=rabbit.env())
    assert r.code == 0 and "2 message(s) republié(s) dans leur file d'origine" in r.sortie
    (remis,) = contenu(rabbit, "todo.taches.default")
    assert remis["proprietes"]["message_id"] == "r1" and "headers" not in remis["proprietes"]   # sans x-todo-* ni x-death
    assert [m["corps"] for m in contenu(rabbit, "todo.inconnu")] == ["Perdu"]   # toujours sans projet : de retour ici

    r = todo("amqp", "rejects", "--drop", env=rabbit.env())
    assert "1 message(s) supprimé(s)" in r.sortie and contenu(rabbit, "todo.inconnu") == []


def test_rejects_vide(todo, rabbit):
    assert "Aucun message dans todo.rejets ni dans todo.inconnu" in todo("amqp", "rejects", env=rabbit.env()).sortie


def test_consume_json_avec_estimation(todo, rabbit):
    """4.66.0 : `estimation` (minutes ou « 1h30 »), comme POST /api/v1/tasks."""
    todo("amqp", "send", "--json", json.dumps({"titre": "Estimée", "estimation": "1h30"}), env=rabbit.env())
    todo("amqp", "send", "--json", json.dumps({"titre": "En minutes", "estimation": 45}), env=rabbit.env())
    assert consommer(todo, rabbit, "--count", "2").code == 0
    assert todo.une("Estimée")["estimation"] == 90 and todo.une("En minutes")["estimation"] == 45
