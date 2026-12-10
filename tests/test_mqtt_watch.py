"""`todo mqtt watch` : abonnement (SUBSCRIBE, SUBACK), messages retenus puis nouveaux, keepalive (PINGREQ), trace --hex."""
import json
import signal
import subprocess
import sys

import pytest

from outils import SCRIPT
from serveur_mqtt import Broker, correspond


@pytest.fixture
def broker():
    b = Broker()
    yield b
    b.fermer()


def observer(todo, *args, env=None):
    """Lance `todo mqtt watch …` en arrière-plan (sortie lue à la fin par `fin`)."""
    return subprocess.Popen([sys.executable, "-B", str(SCRIPT), "mqtt", "watch", *map(str, args)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=todo._env(env), cwd=todo.dossier)


def fin(p, delai=20):
    out, err = p.communicate(timeout=delai)
    return p.returncode, out, err


def test_filtre_du_faux_broker():
    assert correspond("todo/#", "todo/a/b") and correspond("todo/+/etat", "todo/perso/etat") and correspond("#", "x")
    assert not correspond("todo/+/etat", "todo/perso/stats/etat") and not correspond("todo/x", "todo/x/y")


def test_retenus_puis_nouveaux(todo, broker):
    todo("add", "Appeler Paul", env=broker.env())                   # 10 messages retenus (sans échéance : pas de prochaine/echeance)
    n = len(broker.retenus)
    assert n == 10
    p = observer(todo, "--count", n + 2, "--format", "json", env=broker.env())
    broker.attendre_abonnement()
    broker.publier("ailleurs/x", "ignoré")                           # hors du filtre : pas reçu
    broker.publier("todo/default/stats/a_faire", "5")
    broker.publier("todo/essai", "bonjour")
    code, out, err = fin(p)
    assert code == 0, err
    messages = [json.loads(l) for l in out.splitlines()]
    assert len(messages) == n + 2
    assert all(m["retain"] for m in messages[:n]) and not any(m["retain"] for m in messages[n:])
    assert {m["topic"] for m in messages[:n]} == set(broker.retenus)
    assert [(m["topic"], m["payload"]) for m in messages[n:]] == [("todo/default/stats/a_faire", "5"), ("todo/essai", "bonjour")]
    assert all(m["qos"] == 0 and m["time"] for m in messages)
    assert "12 message(s) reçu(s), dont 10 retenu(s)" in err                  # le bilan va sur stderr hors du format text
    ((_, demandes),) = broker.abonnements
    assert demandes == [("todo/#", 1)] and broker.erreurs == [] and broker.deconnexions == 2   # add, puis watch


def test_plusieurs_filtres_et_prefixe(todo, broker):
    p = observer(todo, "-t", "maison/+/stats/en_retard", "-t", "maison/+/etat", "--seconds", 1,
                 env=broker.env(topic_prefix="maison"))
    assert fin(p)[0] == 0
    ((_, demandes),) = broker.abonnements
    assert demandes == [("maison/+/stats/en_retard", 1), ("maison/+/etat", 1)]        # options : QoS 1


def test_filtre_par_defaut_suit_le_prefixe(todo, broker):
    assert fin(observer(todo, "--seconds", 0.5, env=broker.env(topic_prefix="maison")))[0] == 0
    assert broker.abonnements[0][1] == [("maison/#", 1)]


def test_rien_recu_avant_la_fin(todo, broker):
    code, out, err = fin(observer(todo, "--seconds", 1, "--format", "plain", env=broker.env()))
    assert code == 0 and out == "" and "0 message(s) reçu(s)" in err


def test_texte_retenu_nouveau_et_vide(todo, broker):
    broker.retenus["todo/default/stats/a_faire"] = "3"
    p = observer(todo, "--count", 2, "--format", "text", env=broker.env())
    broker.attendre_abonnement()
    broker.publier("todo/default/prochaine/id", "", retain=True)
    code, out, _ = fin(p)
    assert code == 0
    lignes = [l for l in out.splitlines() if "todo/default" in l and "───" not in l]
    assert "retenu" in lignes[0] and "todo/default/stats/a_faire  3" in lignes[0]
    assert "nouveau" in lignes[1] and "(vide : message retenu effacé)" in lignes[1]
    assert "Les messages retenus arrivent d'abord" in out


def test_plain_echappe_tabulations_et_retours(todo, broker):
    p = observer(todo, "--count", 1, "--format", "plain", env=broker.env())
    broker.attendre_abonnement()
    broker.publier("todo/x", "a\tb\nc")
    code, out, _ = fin(p)
    heure, retenu, qos, topic, charge = out.rstrip("\n").split("\t")
    assert (retenu, qos, topic, charge) == ("0", "0", "todo/x", "a\\tb\\nc")


def test_keepalive_pingreq(todo, broker):
    code, _, err = fin(observer(todo, "--seconds", 3, env=broker.env(keepalive=2)))
    assert code == 0, err
    assert broker.pings >= 2                                          # un PINGREQ par seconde (moitié du keepalive)


def test_trace_hexadecimale(todo, broker):
    code, _, err = fin(observer(todo, "--seconds", 0.5, "--hex", env=broker.env()))
    assert code == 0
    assert "→ CONNECT    10 " in err and "← CONNACK    20 03 00 00 00" in err        # MQTT 5 : propriétés vides (00)
    assert "→ SUBSCRIBE  82 0c 00 01 00 00 06 74 6f 64 6f 2f 23 01" in err         # id 1, propriétés 00, todo/#, options QoS 1
    assert "← SUBACK     90 04 00 01 00 01" in err and "→ DISCONNECT e0 00" in err


def test_ctrl_c_deconnexion_propre(todo, broker):
    p = observer(todo, env=broker.env())
    broker.attendre_abonnement()
    p.send_signal(signal.SIGINT)
    code, out, err = fin(p)
    assert code == 0, err
    assert "0 message(s) reçu(s)" in out and broker.deconnexions == 1          # format text : le bilan est sur stdout


def test_connexion_perdue(todo, broker):
    p = observer(todo, env=broker.env())
    broker.attendre_abonnement()
    broker.couper()
    code, _, err = fin(p)
    assert code == 1 and "connexion perdue" in err


def test_abonnement_refuse(todo):
    b = Broker(code_suback=0x80)
    try:
        code, _, err = fin(observer(todo, "--seconds", 1, env=b.env()))
        assert code == 1 and "abonnement refusé" in err and "todo/#" in err
    finally:
        b.fermer()


@pytest.mark.parametrize("filtre", ["todo/a#", "todo/#/stats", "todo/st+", ""])
def test_filtre_invalide(todo, broker, filtre):
    r = todo("mqtt", "watch", "-t", filtre, "--seconds", 1, env=broker.env())
    assert r.code == 1 and "filtre" in r.err and broker.connexions == []


def test_sans_broker_configure(todo):
    r = todo("mqtt", "watch", "--seconds", 1)
    assert r.code == 1 and "aucun broker configuré" in r.err


def test_broker_injoignable(todo):
    b = Broker()
    b.fermer()
    r = todo("mqtt", "watch", "--seconds", 1, env=b.env())
    assert r.code == 1 and "connexion impossible" in r.err


@pytest.mark.parametrize("option", [("--count", "0"), ("--seconds", "0")])
def test_valeurs_positives(todo, broker, option):
    r = todo("mqtt", "watch", *option, env=broker.env())
    assert r.code == 1 and "valeur positive" in r.err and broker.connexions == []


def test_keepalive_minimum(todo):
    assert todo("config", "set", "mqtt.keepalive", "1").code == 1
    assert todo("config", "set", "mqtt.keepalive", "30").code == 0
