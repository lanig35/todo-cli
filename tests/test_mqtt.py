"""MQTT : état des projets publié en messages retenus, mini-client écrit à la main, groupe `todo mqtt`."""
import json

import pytest

from outils import jour
from serveur_mqtt import Broker

STATS = ("a_faire", "en_retard", "aujourdhui", "en_cours", "a_trier", "masquees", "terminees_aujourdhui")


@pytest.fixture
def broker():
    b = Broker()
    yield b
    b.fermer()


def stats(broker, projet="default", prefixe="todo"):
    """Compteurs retenus d'un projet, tels qu'un abonné les recevrait (entiers)."""
    return {cle: int(broker.retenus[f"{prefixe}/{projet}/stats/{cle}"]) for cle in STATS}


# ---------------------------------------------------------------------------------------------- publication après une modification
def test_sans_broker_rien_n_est_publie_et_rien_n_est_signale(todo):
    r = todo("add", "Rien")
    assert r.code == 0 and "MQTT" not in r.err


def test_ajout_publie_l_etat_retenu(todo, broker):
    r = todo("add", "Appeler Paul demain !high", env=broker.env())
    assert r.code == 0 and r.err == ""
    (c,) = broker.connexions
    assert c["protocole"] == "MQTT" and c["niveau"] == 5 and c["session_propre"]          # MQTT 5 par défaut, session propre
    assert c["client_id"].startswith("todo-") and len(c["client_id"]) <= 23
    assert c["utilisateur"] is None and c["mot_de_passe"] is None
    assert broker.deconnexions == 1 and broker.erreurs == []                               # DISCONNECT propre
    etat = [p for p in broker.publications if "/events/" not in p[0]]
    assert all(retain and qos == 0 for _, _, retain, qos in etat)                         # l'état : retenu, en QoS 0
    ((_, _, retain, qos),) = [p for p in broker.publications if "/events/" in p[0]]
    assert not retain and qos == 1                                                         # l'événement : non retenu, QoS 1
    assert stats(broker) == {"a_faire": 1, "en_retard": 0, "aujourdhui": 0, "en_cours": 0, "a_trier": 0, "masquees": 0,
                             "terminees_aujourdhui": 0}
    tache = todo.une("Appeler Paul")
    assert broker.retenus["todo/default/prochaine/id"] == tache["id"]
    assert broker.retenus["todo/default/prochaine/titre"] == "Appeler Paul"
    assert broker.retenus["todo/default/prochaine/echeance"] == jour(1)
    etat = json.loads(broker.retenus["todo/default/etat"])
    assert etat["a_faire"] == 1 and etat["projet"] == "default" and etat["prochaine"]["titre"] == "Appeler Paul" and etat["maj"]


def test_compteurs(todo, broker):
    todo.seed({"cle": "r", "titre": "En retard", "echeance": jour(-2)},
              {"cle": "j", "titre": "Du jour", "echeance": jour(0), "demarree": "2026-01-02 09:00"},
              {"cle": "b", "titre": "À trier", "tags": ["inbox"]},
              {"cle": "m", "titre": "Masquée", "debut": jour(30)},
              {"cle": "t", "titre": "Finie", "statut": "TERMINE", "terminee": f"{jour(0)} 08:00"},
              {"cle": "v", "titre": "Finie hier", "statut": "TERMINE", "terminee": f"{jour(-1)} 08:00"})
    assert todo("mqtt", "publish", env=broker.env()).code == 0
    assert stats(broker) == {"a_faire": 3, "en_retard": 1, "aujourdhui": 1, "en_cours": 1, "a_trier": 1, "masquees": 1,
                             "terminees_aujourdhui": 1}
    assert broker.retenus["todo/default/prochaine/titre"] == "En retard"                    # comme `todo next`


def test_chaque_modification_republie(todo, broker):
    todo("add", "A", env=broker.env())
    todo("done", todo.id_de("A"), env=broker.env())
    assert len(broker.connexions) == 2
    assert stats(broker)["a_faire"] == 0 and stats(broker)["terminees_aujourdhui"] == 1
    assert "todo/default/prochaine/id" not in broker.retenus                                # vide : message retenu effacé


def test_une_lecture_ne_publie_rien(todo, broker):
    todo("add", "A")
    for args in (("list",), ("next",), ("show", todo.id_de("A")), ("report", "stats")):
        assert todo(*args, env=broker.env()).code == 0
    assert broker.connexions == []


def test_titre_long_longueur_variable_sur_deux_octets(todo, broker):
    titre = "x" * 250                                       # charge > 127 octets : longueur restante encodée sur 2 octets
    assert todo("add", titre, "--literal", env=broker.env()).code == 0
    assert broker.retenus["todo/default/prochaine/titre"] == titre and broker.erreurs == []


def test_accents_en_utf8(todo, broker):
    todo("add", "Réviser l'été — ça marche ✓", env=broker.env())
    assert broker.retenus["todo/default/prochaine/titre"] == "Réviser l'été — ça marche ✓"


def test_identifiants_envoyes(todo, broker):
    todo("add", "A", env=broker.env(username="todo", password="s3cret"))
    (c,) = broker.connexions
    assert c["utilisateur"] == "todo" and c["mot_de_passe"] == "s3cret"


def test_payload_ids_ne_publie_pas_les_titres(todo, broker):
    todo("add", "Secret médical", env=broker.env())
    assert broker.retenus["todo/default/prochaine/titre"] == "Secret médical"
    todo("add", "Autre", env=broker.env(payload="ids"))
    assert "todo/default/prochaine/titre" not in broker.retenus                             # titre retenu effacé
    assert not any("Secret" in charge or "Autre" in charge for _, charge, _, _ in broker.publications[-11:])
    assert "titre" not in json.loads(broker.retenus["todo/default/etat"])["prochaine"]


def test_prefixe_configurable(todo, broker):
    todo("add", "A", env=broker.env(topic_prefix="/maison/taches/"))
    assert stats(broker, prefixe="maison/taches")["a_faire"] == 1


def test_prefixe_avec_joker_refuse(todo, broker):
    r = todo("add", "A", env=broker.env(topic_prefix="maison/#"))
    assert r.code == 0 and "topic_prefix" in r.err and stats(broker)["a_faire"] == 1


def test_interrupteur_general(todo, broker):
    assert todo("add", "A", env=broker.env(enabled="0")).code == 0
    assert broker.connexions == []


# ---------------------------------------------------------------------------------------------- échecs : jamais bloquants
def test_broker_injoignable_simple_avertissement(todo):
    b = Broker()
    b.fermer()
    r = todo("add", "A", env=b.env())
    assert r.code == 0 and "MQTT" in r.err and "connexion impossible" in r.err and "mqtt publish" in r.err
    assert todo.une("A")


@pytest.mark.parametrize("code,message", [(4, "nom d'utilisateur ou mot de passe incorrect"),
                                          (5, "non autorisé")])
def test_connexion_refusee(todo, code, message):
    b = Broker(code_connack=code)
    try:
        r = todo("add", "A", env=b.env(username="todo", password="faux"))
        assert r.code == 0 and message in r.err and b.publications == []
    finally:
        b.fermer()


def test_avertissement_au_journal(todo):
    b = Broker()
    b.fermer()
    todo("add", "A", env={**b.env(), "TODO_LOG_TARGET": "file"})
    assert any(l.startswith("WARNING") and "mqtt" in l for l in todo.journal())


# ---------------------------------------------------------------------------------------------- projets
def test_deplacement_publie_les_deux_projets(todo, broker):
    todo("project", "create", "travail")
    todo("add", "A")
    todo("task", "move", todo.id_de("A"), "--to", "travail", env=broker.env())
    assert stats(broker)["a_faire"] == 0 and stats(broker, "travail")["a_faire"] == 1


def test_renommage_efface_l_ancien_projet(todo, broker):
    todo("project", "create", "perso")
    todo("add", "A", "-p", "perso", env=broker.env())
    assert stats(broker, "perso")["a_faire"] == 1
    assert todo("project", "rename", "perso", "maison", env=broker.env()).code == 0
    assert not any(t.startswith("todo/perso/") for t in broker.retenus)
    assert stats(broker, "maison")["a_faire"] == 1


def test_suppression_efface_le_projet(todo, broker):
    todo("project", "create", "essai")
    todo("mqtt", "publish", "-p", "essai", env=broker.env())
    assert "todo/essai/etat" in broker.retenus
    assert todo("project", "delete", "essai", "-y", env=broker.env()).code == 0
    assert not any(t.startswith("todo/essai/") for t in broker.retenus)


def test_suppression_refusee_n_efface_rien(todo, broker):
    todo("project", "create", "essai")
    todo("add", "A", "-p", "essai", env=broker.env())
    assert todo("project", "delete", "essai", "-y", env=broker.env()).code == 1             # projet non vide
    assert "todo/essai/etat" in broker.retenus


# ---------------------------------------------------------------------------------------------- todo mqtt publish | clear | check
def test_publish_dry_run_sans_broker(todo):
    todo("add", "A")
    r = todo("mqtt", "publish", "--dry-run", "--format", "json")
    assert r.code == 0
    d = r.json()
    assert d["sent"] is False and d["broker"] is None
    sujets = {m["topic"]: m["payload"] for m in d["messages"]}
    assert sujets["todo/default/stats/a_faire"] == "1" and sujets["todo/default/prochaine/titre"] == "A"
    assert all(m["retain"] for m in d["messages"])
    r = todo("mqtt", "publish", "--dry-run", "--format", "text")
    assert "Simulation" in r.sortie and "todo/default/stats/a_faire" in r.sortie


def test_publish_sans_broker_configure(todo):
    r = todo("mqtt", "publish")
    assert r.code == 1 and "aucun broker configuré" in r.err


def test_publish_tous_les_projets(todo, broker):
    todo("project", "create", "travail")
    todo("add", "A", "-p", "travail")
    r = todo("mqtt", "publish", "--all-projects", "--format", "json", env=broker.env())
    assert r.code == 0 and r.json()["sent"] is True
    assert stats(broker)["a_faire"] == 0 and stats(broker, "travail")["a_faire"] == 1
    assert len(broker.connexions) == 1                                                       # une seule connexion


def test_publish_broker_injoignable_code_1(todo):
    b = Broker()
    b.fermer()
    r = todo("mqtt", "publish", env=b.env())
    assert r.code == 1 and "connexion impossible" in r.err


def test_clear_efface_les_messages_retenus(todo, broker):
    todo("add", "A", env=broker.env())
    assert broker.retenus
    r = todo("mqtt", "clear", "--format", "json", env=broker.env())
    assert r.code == 0 and all(m["payload"] == "" for m in r.json()["messages"])
    assert broker.retenus == {}


def test_clear_d_un_projet_disparu(todo, broker):
    broker.retenus["todo/ancien/stats/a_faire"] = "3"
    assert todo("mqtt", "clear", "--name", "ancien", env=broker.env()).code == 0
    assert broker.retenus == {}


def test_clear_nom_invalide(todo, broker):
    r = todo("mqtt", "clear", "--name", "Pas/Bon", env=broker.env())
    assert r.code == 1 and "nom de projet invalide" in r.err and broker.connexions == []


def test_check(todo, broker):
    r = todo("mqtt", "check", "--format", "json", env=broker.env(username="todo", password="x"))
    assert r.code == 0 and r.json() == {"ok": True, "broker": f"127.0.0.1:{broker.port}", "protocol": "5", "tls": False,
                                        "username": "todo", "server": {}, "error": None}
    assert broker.publications == [] and broker.deconnexions == 1


def test_check_refus(todo):
    b = Broker(code_connack=4)
    try:
        r = todo("mqtt", "check", "--format", "json", env=b.env())
        assert r.code == 1 and r.json()["ok"] is False and "mot de passe incorrect" in r.json()["error"]
    finally:
        b.fermer()


def test_config_masque_le_mot_de_passe(todo):
    r = todo("config", "show", "--format", "json", env={"TODO_MQTT_PASSWORD": "s3cret"})
    (entree,) = [e for e in r.json()["reglages"] if e["cle"] == "mqtt.password"]
    assert "s3cret" not in r.out and entree["variable"] == "TODO_MQTT_PASSWORD"


def test_reglages_valides(todo):
    r = todo("config", "set", "mqtt.payload", "tout")
    assert r.code == 1
    assert todo("config", "set", "mqtt.payload", "ids").code == 0
    assert todo("config", "set", "mqtt.port", "70000").code == 1
