"""MQTT 5 : propriétés, événements et alertes en QoS 1, tâche en cours, file d'attente, capacités du broker."""
import json
import subprocess
import sys
import time

import pytest

from outils import SCRIPT, jour
from serveur_mqtt import Broker, proprietes


@pytest.fixture
def broker():
    b = Broker()
    yield b
    b.fermer()


def evenements(broker):
    return [(d, p) for d, p in zip(broker.details, broker.publications) if "/events/" in d["topic"]]


def ferme():
    b = Broker()
    b.fermer()
    return b


# ---------------------------------------------------------------------------------------------- protocole
def test_connect_mqtt5_et_proprietes_de_l_etat(todo, broker):
    todo("add", "A", env=broker.env())
    (c,) = broker.connexions
    assert c["niveau"] == 5 and c["proprietes"] == {} and broker.erreurs == []
    details = {d["topic"]: d for d in broker.details}
    assert details["todo/default/stats/a_faire"]["proprietes"] == {"payload_format_indicator": 1}
    assert details["todo/default/etat"]["proprietes"] == {"payload_format_indicator": 1, "content_type": "application/json"}


def test_protocole_3_1_1(todo, broker):
    todo("add", "A", env=broker.env(protocol="3.1.1"))
    (c,) = broker.connexions
    assert c["niveau"] == 4 and broker.erreurs == []
    assert all(not d["v5"] for d in broker.details)
    assert any(d["qos"] == 1 for d in broker.details)                  # l'événement reste en QoS 1, sans propriétés


def test_broker_sans_mqtt5(todo):
    b = Broker(v311_seulement=True)
    try:
        r = todo("mqtt", "check", env=b.env())
        assert r.code == 1 and "ne prend pas en charge MQTT 5" in r.err and "mqtt.protocol 3.1.1" in r.err
        assert todo("mqtt", "check", env=b.env(protocol="3.1.1")).code == 0      # en 3.1.1, la connexion passe
    finally:
        b.fermer()


# ---------------------------------------------------------------------------------------------- événements
def test_evenement_qos1_non_retenu_avec_duree_de_vie(todo, broker):
    todo("add", "Appeler Paul", env=broker.env())
    ((d, (topic, charge, retain, qos)),) = evenements(broker)
    assert topic == "todo/default/events/add" and qos == 1 and not retain and not d["dup"]
    assert d["proprietes"]["message_expiry_interval"] == 43200
    assert d["proprietes"]["content_type"] == "application/json" and d["proprietes"]["payload_format_indicator"] == 1
    assert dict(d["proprietes"]["user_property"])["source"] == "todo-cli"
    corps = json.loads(charge)
    assert corps["event"] == "add" and corps["project"] == "default" and corps["count"] == 1
    assert corps["ids"] == [todo.une("Appeler Paul")["id"]] and corps["titles"] == ["Appeler Paul"]
    assert "todo/default/events/add" not in broker.retenus


def test_evenement_par_commande(todo, broker):
    todo("add", "A")
    for args in (("done", todo.id_de("A")), ("undo",)):
        todo(*args, env=broker.env())
    assert [d["topic"].rsplit("/", 1)[1] for d, _ in evenements(broker)][0] == "done"
    assert len(evenements(broker)) == 2


def test_evenement_sans_titre_en_mode_ids(todo, broker):
    todo("add", "Secret", env=broker.env(payload="ids"))
    ((_, (_, charge, _, _)),) = evenements(broker)
    assert "Secret" not in charge and "titles" not in json.loads(charge)


def test_evenements_desactives(todo, broker):
    todo("add", "A", env=broker.env(events="0"))
    assert evenements(broker) == [] and broker.retenus["todo/default/stats/a_faire"] == "1"


def test_sans_duree_de_vie(todo, broker):
    todo("add", "A", env=broker.env(expiry="0"))
    ((d, _),) = evenements(broker)
    assert "message_expiry_interval" not in d["proprietes"]


def test_maximum_qos_0_du_broker(todo):
    b = Broker(proprietes_connack=proprietes(maximum_qos=0))
    try:
        todo("add", "A", env=b.env())
        ((d, _),) = evenements(b)
        assert d["qos"] == 0                                           # QoS ramenée à ce que le broker accepte
    finally:
        b.fermer()


# ---------------------------------------------------------------------------------------------- tâche en cours
def test_tache_en_cours_retenue(todo, broker):
    todo("add", "Rapport")
    ident = todo.id_de("Rapport")
    todo("task", "start", ident, env=broker.env())
    active = json.loads(broker.retenus["todo/default/active"])
    assert active["titre"] == "Rapport" and active["id"] == todo.une("Rapport")["id"] and active["depuis"]
    assert json.loads(broker.retenus["todo/default/etat"])["active"]["titre"] == "Rapport"
    todo("task", "unstart", ident, env=broker.env())
    assert "todo/default/active" not in broker.retenus                 # charge vide : message retenu effacé


def test_tache_en_cours_la_plus_recente(todo, broker):
    todo.seed({"cle": "a", "titre": "Ancienne", "demarree": "2026-01-01 08:00"},
              {"cle": "b", "titre": "Récente", "demarree": "2026-01-02 09:00"})
    todo("mqtt", "publish", env=broker.env())
    assert json.loads(broker.retenus["todo/default/active"])["titre"] == "Récente"


# ---------------------------------------------------------------------------------------------- QoS 1 et file d'attente
def test_puback_absent_evenement_en_file(todo):
    b = Broker(sans_puback=True)
    try:
        r = todo("add", "A", env=b.env(timeout="1"))
        assert r.code == 0 and "PUBACK" in r.err and "1 événement(s) en file d'attente" in r.err
        assert b.retenus["todo/default/stats/a_faire"] == "1"          # l'état est parti (QoS 0)
    finally:
        b.fermer()
    file = todo("mqtt", "queue", "--format", "json").json()
    assert file["count"] == 1 and file["entries"][0]["topic"] == "todo/default/events/add"
    assert 43190 <= file["entries"][0]["expires_in"] <= 43200


def test_file_renvoyee_avec_dup_et_vie_restante(todo, broker):
    todo("add", "Pendant la panne", env=ferme().env())
    assert todo("mqtt", "queue", "--format", "json").json()["count"] == 1
    time.sleep(1.1)
    r = todo("mqtt", "flush", "--format", "json", env=broker.env())
    assert r.code == 0 and r.json() == {"before": 1, "acked": 1, "expired": 0, "refused": 0, "queued": 0}
    ((d, (_, charge, _, _)),) = evenements(broker)
    assert d["dup"] is True and json.loads(charge)["titles"] == ["Pendant la panne"]
    assert 43190 <= d["proprietes"]["message_expiry_interval"] < 43200      # durée de vie restante, pas initiale
    assert todo("mqtt", "queue", "--format", "json").json()["count"] == 0


def test_file_renvoyee_a_la_modification_suivante(todo, broker):
    todo("add", "A", env=ferme().env())
    todo("add", "B", env=broker.env())
    titres = [json.loads(c)["titles"] for _, (_, c, _, _) in evenements(broker)]
    assert titres == [["A"], ["B"]]                                    # dans l'ordre : la file d'abord


def test_message_expire_abandonne(todo, broker):
    todo("add", "Vite périmé", env={**ferme().env(), "TODO_MQTT_EXPIRY": "1"})
    time.sleep(1.5)
    r = todo("mqtt", "flush", "--format", "json", env=broker.env())
    assert r.json()["expired"] == 1 and r.json()["acked"] == 0 and evenements(broker) == []


def test_refus_du_broker_abandonne(todo):
    b = Broker(code_puback=0x87)
    try:
        r = todo("add", "A", env=b.env())
        assert r.code == 0 and "non autorisé" in r.err and "abandonné" in r.err
    finally:
        b.fermer()
    assert todo("mqtt", "queue", "--format", "json").json()["count"] == 0


def test_aucun_abonne_est_un_succes(todo):
    b = Broker(code_puback=0x10)
    try:
        r = todo("add", "A", env=b.env())
        assert r.code == 0 and r.err == ""
    finally:
        b.fermer()


def test_file_limitee(todo):
    b = ferme()
    for titre in ("A", "B", "C"):
        todo("add", titre, env=b.env(queue_max="2"))
    entrees = todo("mqtt", "queue", "--format", "json").json()["entries"]
    assert len(entrees) == 2 and [json.loads(e["payload"])["titles"] for e in entrees] == [["B"], ["C"]]


def test_file_abandonnee(todo):
    todo("add", "A", env=ferme().env())
    r = todo("mqtt", "queue", "--drop", "--format", "json")
    assert r.json() == {"dropped": 1} and todo("mqtt", "queue", "--format", "json").json()["count"] == 0


def test_file_texte(todo):
    todo("add", "A", env=ferme().env())
    r = todo("mqtt", "queue", "--format", "text")
    assert "todo/default/events/add" in r.out and "expire dans 11 h 59 min" in r.out and "todo mqtt flush" in r.out


def test_flush_sans_broker(todo):
    assert todo("mqtt", "flush").code == 1


# ---------------------------------------------------------------------------------------------- alertes
def test_alertes(todo, broker):
    todo.seed({"cle": "r", "titre": "En retard", "echeance": jour(-2)},
              {"cle": "j", "titre": "Du jour", "echeance": jour(0)},
              {"cle": "m", "titre": "Masquée en retard", "echeance": jour(-1), "debut": jour(3)},
              {"cle": "f", "titre": "Plus tard", "echeance": jour(5)})
    r = todo("mqtt", "remind", "--format", "json", env=broker.env())
    assert r.code == 0 and r.json()["acked"] == 2
    alertes = {t: (json.loads(c), q, rt) for t, c, rt, q in broker.publications}
    corps, qos, retenu = alertes["todo/default/alerts/en_retard"]
    assert qos == 1 and not retenu
    assert corps["message"] == "1 tâche en retard : En retard" and corps["count"] == 1
    assert corps["tasks"][0]["echeance"] == jour(-2)
    assert alertes["todo/default/alerts/aujourdhui"][0]["message"] == "1 tâche à faire aujourd'hui : Du jour"
    assert all(d["proprietes"]["message_expiry_interval"] == 43200 for d in broker.details)


def test_alertes_rien_a_signaler(todo, broker):
    todo("add", "Sans échéance")
    r = todo("mqtt", "remind", "--format", "text", env=broker.env())
    assert r.code == 0 and "Rien à publier" in r.out and broker.connexions == []


def test_alertes_simulation_tous_projets(todo):
    todo("project", "create", "travail")
    todo.seed({"cle": "r", "titre": "Retard", "echeance": jour(-1)})
    r = todo("mqtt", "remind", "--dry-run", "--all-projects", "--format", "json")
    assert r.code == 0
    (m,) = r.json()["messages"]
    assert m["topic"] == "todo/default/alerts/en_retard" and m["qos"] == 1 and m["retain"] is False
    assert m["properties"]["message_expiry_interval"] == 43200


def test_alertes_message_tronque_et_sans_titres(todo, broker):
    todo.seed(*[{"cle": str(i), "titre": f"T{i}", "echeance": jour(-1)} for i in range(7)])
    todo("mqtt", "remind", env=broker.env())
    assert json.loads(broker.publications[0][1])["message"].endswith(" …")
    todo("mqtt", "remind", env=broker.env(payload="ids"))
    corps = json.loads(broker.publications[-1][1])
    assert corps["message"] == "7 tâches en retard" and "titre" not in corps["tasks"][0]


# ---------------------------------------------------------------------------------------------- check : capacités du broker
def test_check_capacites(todo):
    b = Broker(proprietes_connack=proprietes(receive_maximum=20, topic_alias_maximum=10, maximum_qos=1))
    try:
        r = todo("mqtt", "check", "--format", "json", env=b.env())
        assert r.json()["server"] == {"receive_maximum": 20, "topic_alias_maximum": 10, "maximum_qos": 1}
        r = todo("mqtt", "check", "--format", "text", env=b.env())
        assert "MQTT 5" in r.out and "Capacités annoncées dans CONNACK" in r.out
        lignes = {l.strip().split("  ")[0]: l for l in r.out.splitlines() if l.startswith("    ")}
        assert "20" in lignes["messages QoS 1/2 en vol au plus"] and "(défaut)" not in lignes["messages QoS 1/2 en vol au plus"]
        assert "(défaut)" in lignes["messages retenus"]
    finally:
        b.fermer()


def test_check_refus_avec_code_de_raison(todo):
    b = Broker(code_connack=0x8A)
    try:
        r = todo("mqtt", "check", env=b.env())
        assert r.code == 1 and "client banni (0x8a)" in r.err
    finally:
        b.fermer()


# ---------------------------------------------------------------------------------------------- watch en MQTT 5
def observer(todo, *args, env=None):
    return subprocess.Popen([sys.executable, "-B", str(SCRIPT), "mqtt", "watch", *map(str, args)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=todo._env(env), cwd=todo.dossier)


def test_watch_proprietes_recues(todo, broker):
    p = observer(todo, "--count", 1, "--format", "json", env=broker.env())
    broker.attendre_abonnement()
    broker.publier("todo/x/alerts/en_retard", '{"message": "2 tâches en retard"}', qos=1,
                   brut_proprietes=proprietes(message_expiry_interval=600, content_type="application/json",
                                              user_property=[("source", "test")]))
    out, err = p.communicate(timeout=20)
    assert p.returncode == 0, err
    m = json.loads(out)
    assert m["qos"] == 1 and m["properties"] == {"message_expiry_interval": 600, "content_type": "application/json",
                                                 "user_property": [["source", "test"]]}
    assert broker.pubacks_recus == 1                                   # watch acquitte le message QoS 1


def test_watch_texte_avec_proprietes(todo, broker):
    p = observer(todo, "--count", 1, "--format", "text", env=broker.env())
    broker.attendre_abonnement()
    broker.publier("todo/x/events/add", "{}", qos=1, brut_proprietes=proprietes(message_expiry_interval=90))
    out, _ = p.communicate(timeout=20)
    assert "[QoS 1 · expire dans 1 min 30 s]" in out


@pytest.mark.parametrize("version,options", [("5", 0x21), ("3.1.1", 0x01)])
def test_watch_nouveaux_seulement(todo, broker, version, options):
    broker.retenus["todo/default/stats/a_faire"] = "3"
    p = observer(todo, "--new-only", "--count", 1, "--format", "json", env=broker.env(protocol=version))
    broker.attendre_abonnement()
    broker.publier("todo/default/stats/a_faire", "4")
    out, err = p.communicate(timeout=20)
    assert p.returncode == 0, err
    assert json.loads(out)["payload"] == "4"                           # le message retenu (3) n'est pas affiché
    assert broker.abonnements[0][1] == [("todo/#", options)]           # MQTT 5 : retain handling 2 (bits 4-5) + QoS 1


def test_watch_expulse_par_le_broker(todo, broker):
    p = observer(todo, env=broker.env())
    broker.attendre_abonnement()
    broker.expulser(0x8E, "même identifiant")
    out, err = p.communicate(timeout=20)
    assert p.returncode == 1 and "session reprise par une autre connexion (0x8e)" in err and "même identifiant" in err


def test_watch_keepalive_impose_par_le_broker(todo):
    b = Broker(proprietes_connack=proprietes(server_keep_alive=2))
    try:
        p = observer(todo, "--seconds", 3, env=b.env())
        out, err = p.communicate(timeout=20)
        assert p.returncode == 0, err
        assert b.pings >= 2 and b.connexions[0]["keepalive"] == 60     # annoncé 60, imposé 2 par le broker
    finally:
        b.fermer()


def test_reglages_mqtt5(todo):
    assert todo("config", "set", "mqtt.protocol", "4").code == 1
    assert todo("config", "set", "mqtt.protocol", "3.1.1").code == 0
    assert todo("config", "set", "mqtt.expiry", "-1").code == 1
    assert todo("config", "set", "mqtt.queue_max", "0").code == 1
