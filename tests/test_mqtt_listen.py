"""`todo mqtt listen` : la boîte de capture par MQTT (session persistante, testament, accusé de capture, reconnexion)."""
import json
import signal
import subprocess
import sys
import time

import pytest

from outils import SCRIPT, jour
from serveur_mqtt import Broker, proprietes

ID = "todo-listen-test"


@pytest.fixture
def broker():
    b = Broker()
    yield b
    b.fermer()


def ecouter(todo, broker, *args, **reglages):
    """Lance `todo mqtt listen --format json …` en arrière-plan."""
    env = broker.env(listener_id=ID, **reglages)
    return subprocess.Popen([sys.executable, "-B", str(SCRIPT), "mqtt", "listen", "--format", "json", *map(str, args)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=todo._env(env), cwd=todo.dossier)


def fin(p, delai=30):
    out, err = p.communicate(timeout=delai)
    return p.returncode, [json.loads(l) for l in out.splitlines() if l.startswith("{")], err


def evenements(lignes, nom):
    return [l for l in lignes if l["event"] == nom]


def test_capture(todo, broker):
    p = ecouter(todo, broker, "--count", 1)
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "Acheter du pain demain #courses !high", qos=1)
    code, lignes, err = fin(p)
    assert code == 0, err
    tache = todo.une("Acheter du pain")
    assert set(tache["tags"]) == {"inbox", "courses"} and tache["date_echeance"] == jour(1) and tache["priorite"] == "high"
    (capture,) = evenements(lignes, "capture")
    assert capture["project"] == "default" and capture["tasks"] == [{"id": tache["id"], "titre": "Acheter du pain"}]
    assert capture["dup"] is False and evenements(lignes, "stop")[0]["captured"] == 1
    assert broker.pubacks_recus == 1                                   # PUBACK après la capture


def test_connexion_persistante_et_testament(todo, broker):
    assert fin(ecouter(todo, broker, "--seconds", 0.5))[0] == 0
    c = broker.connexions[0]
    assert c["client_id"] == ID and c["session_propre"] is False and c["niveau"] == 5
    assert c["proprietes"] == {"session_expiry_interval": 604800}
    assert c["testament"] == {"topic": "todo/listener/status", "charge": "offline", "qos": 1, "retain": True, "delai": 5,
                              "proprietes": {"will_delay_interval": 5, "payload_format_indicator": 1}}
    ((_, demandes),) = broker.abonnements
    assert demandes == [("todo/+/inbox", 0x09)]                       # QoS 1 + retain as published (bit 3)
    statuts = [c for t, c, _, _ in broker.publications if t == "todo/listener/status"]
    assert statuts == ["online", "offline"] and broker.retenus["todo/listener/status"] == "offline"
    assert broker.testaments == []                                     # arrêt propre : pas de testament


def test_historique_via_mqtt(todo, broker):
    p = ecouter(todo, broker, "--count", 1)
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "Origine", qos=1)
    fin(p)
    r = todo("task", "history", todo.id_de("Origine"), "--format", "json")
    assert "mqtt" in r.out


def test_plusieurs_lignes_et_description(todo, broker):
    p = ecouter(todo, broker, "--count", 2)
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "Pain\n\nLait #frais\n  demi-écrémé\n", qos=1)
    code, lignes, _ = fin(p)
    assert code == 0 and len(evenements(lignes, "capture")[0]["tasks"]) == 2
    assert todo.une("Lait")["description"] == "demi-écrémé"


def test_autre_projet(todo, broker):
    todo("project", "create", "courses")
    p = ecouter(todo, broker, "--count", 1)
    broker.attendre_abonnement()
    broker.publier("todo/courses/inbox", "Beurre", qos=1)
    fin(p)
    r = todo("-p", "courses", "inbox", "list", "--format", "json")
    assert "Beurre" in r.out


@pytest.mark.parametrize("topic,charge,raison", [
    ("todo/inconnu/inbox", "X", "projet inconnu"),
    ("todo/default/inbox", "   ", "message vide"),
    ("todo/default/inbox", "x" * 10_001, "message trop long"),
])
def test_refus(todo, broker, topic, charge, raison):
    p = ecouter(todo, broker, "--seconds", 2)
    broker.attendre_abonnement()
    broker.publier(topic, charge, qos=1)
    code, lignes, _ = fin(p)
    (refus,) = evenements(lignes, "rejected")
    assert code == 0 and raison in refus["error"] and evenements(lignes, "capture") == []
    assert broker.pubacks_recus == 1                                   # refusé, mais acquitté : pas de renvoi en boucle


def test_message_retenu_refuse_et_efface(todo, broker):
    p = ecouter(todo, broker, "--seconds", 2)
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "Publié avec -r", retain=True, qos=1)
    code, lignes, _ = fin(p)
    (refus,) = evenements(lignes, "rejected")
    assert "message retenu refusé" in refus["error"] and "todo/default/inbox" not in broker.retenus
    assert "Publié" not in todo("list").out


def test_message_retenu_avant_le_demarrage(todo, broker):
    broker.retenus["todo/default/inbox"] = "Ancien retenu"
    code, lignes, _ = fin(ecouter(todo, broker, "--seconds", 1.5))
    assert "message retenu refusé" in evenements(lignes, "rejected")[0]["error"]
    assert "todo/default/inbox" not in broker.retenus and "Ancien" not in todo("list").out


def test_doublon(todo, broker):
    todo("inbox", "add", "Déjà là")
    p = ecouter(todo, broker, "--seconds", 2)
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "Déjà là", qos=1)
    _, lignes, _ = fin(p)
    assert evenements(lignes, "duplicate") and evenements(lignes, "capture") == []


def test_accuse_de_capture(todo, broker):
    p = ecouter(todo, broker, "--count", 1)
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "Rappeler le garage", qos=1,
                   brut_proprietes=proprietes(response_topic="reponses/tel/1", correlation_data=b"req-42"))
    fin(p)
    (detail, publication), = [(d, pub) for d, pub in zip(broker.details, broker.publications) if d["topic"] == "reponses/tel/1"]
    corps = json.loads(publication[1])
    assert corps["ok"] is True and corps["count"] == 1 and corps["tasks"][0]["titre"] == "Rappeler le garage"
    assert detail["proprietes"]["correlation_data"] == b"req-42" and detail["proprietes"]["content_type"] == "application/json"


def test_accuse_de_refus(todo, broker):
    p = ecouter(todo, broker, "--seconds", 2)
    broker.attendre_abonnement()
    broker.publier("todo/zut/inbox", "X", qos=1, brut_proprietes=proprietes(response_topic="reponses/tel/2"))
    fin(p)
    (corps,) = [json.loads(c) for t, c, _, _ in broker.publications if t == "reponses/tel/2"]
    assert corps["ok"] is False and "projet inconnu" in corps["error"]


def test_session_persistante(todo, broker):
    assert fin(ecouter(todo, broker, "--seconds", 0.5))[0] == 0
    broker.publier("todo/default/inbox", "Pendant l'absence", qos=1)          # l'écouteur est arrêté : gardé par le broker
    code, lignes, _ = fin(ecouter(todo, broker, "--count", 1))
    assert code == 0 and evenements(lignes, "connected")[0]["session_present"] is True
    assert evenements(lignes, "capture")[0]["tasks"][0]["titre"] == "Pendant l'absence"


def test_renvoi_dup_d_un_message_non_acquitte(todo, broker):
    fin(ecouter(todo, broker, "--seconds", 0.5))
    broker.session(ID).en_vol[9] = ("todo/default/inbox", "Jamais acquitté", False, b"\x00")
    _, lignes, _ = fin(ecouter(todo, broker, "--count", 1))
    assert evenements(lignes, "capture")[0]["dup"] is True and todo.une("Jamais acquitté")


def test_testament_apres_un_plantage(todo, broker):
    p = ecouter(todo, broker, will_delay=0)
    broker.attendre_abonnement()
    p.send_signal(signal.SIGKILL)
    p.communicate(timeout=10)
    limite = time.time() + 5
    while not broker.testaments and time.time() < limite:
        time.sleep(0.05)
    assert broker.testaments == [("todo/listener/status", "offline")]
    assert broker.retenus["todo/listener/status"] == "offline"


def test_sigterm_arret_propre(todo, broker):
    p = ecouter(todo, broker)
    broker.attendre_abonnement()
    p.send_signal(signal.SIGTERM)
    code, lignes, _ = fin(p)
    assert code == 0 and evenements(lignes, "stop") and broker.deconnexions == 1 and broker.testaments == []
    assert broker.retenus["todo/listener/status"] == "offline"


def test_reconnexion(todo, broker):
    p = ecouter(todo, broker, "--seconds", 6)
    broker.attendre_abonnement()
    broker.couper()
    limite = time.time() + 5
    while len(broker.connexions) < 2 and time.time() < limite:
        time.sleep(0.05)
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "Après la coupure", qos=1)
    code, lignes, _ = fin(p)
    assert code == 0
    assert evenements(lignes, "disconnected")[0]["retry_in"] == 1 and len(evenements(lignes, "connected")) == 2
    assert evenements(lignes, "capture")[0]["tasks"][0]["titre"] == "Après la coupure"


def test_broker_injoignable_reessaie(todo):
    b = Broker()
    b.fermer()
    code, lignes, _ = fin(ecouter(todo, b, "--seconds", 3.5))
    assert code == 0 and [l["retry_in"] for l in evenements(lignes, "disconnected")][:2] == [1, 2]


def test_mqtt_3_1_1(todo, broker):
    p = ecouter(todo, broker, "--count", 1, protocol="3.1.1")
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "En 3.1.1", qos=1)
    code, lignes, _ = fin(p)
    assert code == 0 and broker.connexions[0]["niveau"] == 4 and broker.connexions[0]["testament"]["charge"] == "offline"
    assert todo.une("En 3.1.1")


def test_sans_titres(todo, broker):
    p = ecouter(todo, broker, "--count", 1, payload="ids")
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "Secret", qos=1)
    _, lignes, _ = fin(p)
    assert "titre" not in evenements(lignes, "capture")[0]["tasks"][0]


def test_identifiant_par_defaut(todo, broker):
    p = subprocess.Popen([sys.executable, "-B", str(SCRIPT), "mqtt", "listen", "--seconds", "0.5"], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, env=todo._env(broker.env()), cwd=todo.dossier)
    p.communicate(timeout=20)
    assert broker.connexions[0]["client_id"].startswith("todo-listen-") and len(broker.connexions[0]["client_id"]) <= 23


def test_texte(todo, broker):
    p = subprocess.Popen([sys.executable, "-B", str(SCRIPT), "mqtt", "listen", "--count", "1", "--format", "text"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=todo._env(broker.env(listener_id=ID)),
                         cwd=todo.dossier)
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "Lisible", qos=1)
    out, _ = p.communicate(timeout=30)
    assert "Écoute de todo/+/inbox" in out and "nouvelle session" in out and "📥 default : « Lisible »" in out
    assert "1 tâche(s) capturée(s)" in out


def test_sans_broker_configure(todo):
    r = todo("mqtt", "listen", "--seconds", 1)
    assert r.code == 1 and "aucun broker configuré" in r.err


@pytest.mark.parametrize("option", [("--count", "0"), ("--seconds", "0")])
def test_valeurs_positives(todo, broker, option):
    r = todo("mqtt", "listen", *option, env=broker.env())
    assert r.code == 1 and broker.connexions == []


def test_reglages(todo):
    assert todo("config", "set", "mqtt.session_expiry", "-1").code == 1
    assert todo("config", "set", "mqtt.will_delay", "0").code == 0
    assert todo("config", "set", "mqtt.listener_id", "pi-todo").code == 0


# ---------------------------------------------------------------------------------------------- comptes dédiés
def test_watch_chasse_par_une_commande_du_meme_compte(todo):
    """Broker réglé avec use_username_as_clientid : même compte = même identifiant ; la commande suivante chasse watch."""
    b = Broker(nom_comme_identifiant=True)
    try:
        env = b.env(username="todo", password="x")
        p = subprocess.Popen([sys.executable, "-B", str(SCRIPT), "mqtt", "watch"], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, env=todo._env(env), cwd=todo.dossier)
        b.attendre_abonnement()
        todo("mqtt", "check", env=env)
        _, err = p.communicate(timeout=20)
        assert p.returncode == 1 and "(0x8e)" in err and "mqtt.watch_username" in err
    finally:
        b.fermer()


def test_watch_avec_son_propre_compte(todo):
    b = Broker(nom_comme_identifiant=True)
    try:
        env = b.env(username="todo", password="x")
        p = subprocess.Popen([sys.executable, "-B", str(SCRIPT), "mqtt", "watch", "--seconds", "3", "--format", "json"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env=todo._env({**env, "TODO_MQTT_WATCH_USERNAME": "observateur", "TODO_MQTT_WATCH_PASSWORD": "y"}),
                             cwd=todo.dossier)
        b.attendre_abonnement()
        todo("add", "Pendant watch", env=env)
        out, err = p.communicate(timeout=20)
        assert p.returncode == 0, err
        assert any('"todo/default/events/add"' in l for l in out.splitlines())
        assert {c["utilisateur"] for c in b.connexions} == {"todo", "observateur"}
    finally:
        b.fermer()


def test_ecouteur_avec_son_propre_compte(todo):
    b = Broker(nom_comme_identifiant=True)
    try:
        p = ecouter(todo, b, "--count", 1, username="todo", password="x", listener_username="ecouteur", listener_password="z")
        b.attendre_abonnement()
        b.publier("todo/default/inbox", "Capture", qos=1)
        code, lignes, err = fin(p)
        assert code == 0, err
        ecouteur = [c for c in b.connexions if c["utilisateur"] == "ecouteur"]
        assert ecouteur and ecouteur[0]["mot_de_passe"] == "z"
        assert any(c["utilisateur"] == "todo" for c in b.connexions)   # la capture (inbox add) publie avec le compte principal
        assert len(evenements(lignes, "connected")) == 1               # jamais chassé
    finally:
        b.fermer()


def test_mots_de_passe_des_comptes_dedies_masques(todo):
    r = todo("config", "show", "--format", "json", env={"TODO_MQTT_WATCH_PASSWORD": "s1", "TODO_MQTT_LISTENER_PASSWORD": "s2"})
    assert "s1" not in r.out and "s2" not in r.out
