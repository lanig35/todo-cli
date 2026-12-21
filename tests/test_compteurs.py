"""Compteurs et signes de vie des écouteurs (4.76.0) : module `compteurs`, métriques todo_connector_* de GET /api/v1/metrics,
et un écouteur réel (`mqtt listen`, broker de test) qui écrit son fichier."""
import json
import os

import pytest

from todo_cli import compteurs, config
from test_metriques import analyser, client, lire as lire_metriques, valeur  # noqa: F401  (fixture client)
from test_mqtt_listen import broker, ecouter, fin  # noqa: F401  (fixture broker)


class Horloge:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def dossier(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "_dossier", str(tmp_path))
    return tmp_path


def fichier(dossier, connecteur):
    with open(os.path.join(dossier, "compteurs", f"{connecteur}.json"), encoding="utf-8") as f:
        return json.load(f)


def nouveau(connecteur="redis_listen", journal=None):
    h = Horloge()
    return compteurs.Suivi(connecteur, journal, horloge=h, monotone=h), h


# ---------------------------------------------------------------- Suivi
def test_premier_evenement_ecrit_tout_de_suite(dossier):
    lignes = []
    s, h = nouveau(journal=lambda ev, texte, **champs: lignes.append((ev, champs)))
    s("start", "👂 …", broker="x")
    assert lignes == [("start", {"broker": "x"})]                      # la ligne de journal passe toujours
    d = fichier(dossier, "redis_listen")
    assert d["evenements"] == {"start": 1} and d["actif"] is True and d["connecte"] is False
    assert d["demarrage"] == h.t and d["battement"] == h.t and d["arret"] is None and d["pid"] == os.getpid()


def test_ecritures_espacees_et_battement(dossier):
    s, h = nouveau()
    s("start", "")
    h.t += 3
    s("created", "")
    s("created", "")
    assert fichier(dossier, "redis_listen")["evenements"] == {"start": 1}   # moins de 10 s : en attente
    h.t += 7
    s.battre()
    d = fichier(dossier, "redis_listen")
    assert d["evenements"] == {"start": 1, "created": 2} and d["battement"] == h.t
    h.t += 29
    s.battre()
    assert fichier(dossier, "redis_listen")["battement"] == h.t - 29        # rien à écrire, moins de 30 s
    h.t += 1
    s.battre()
    assert fichier(dossier, "redis_listen")["battement"] == h.t             # signe de vie à 30 s


def test_connexion_et_arret_propre(dossier):
    s, h = nouveau()
    s("start", "")
    s("connected", "")
    h.t += 10
    s.battre()
    assert fichier(dossier, "redis_listen")["connecte"] is True
    h.t += 1
    s("disconnected", "")
    h.t += 10
    s.battre()
    assert fichier(dossier, "redis_listen")["connecte"] is False
    s("connected", "")
    h.t += 2
    s("stop", "")                                                         # « stop » écrit tout de suite, même avant 10 s
    d = fichier(dossier, "redis_listen")
    assert d["actif"] is False and d["connecte"] is False and d["arret"] == h.t
    assert d["evenements"] == {"start": 1, "connected": 2, "disconnected": 1, "stop": 1}
    h.t += 60
    s.battre()
    s.arreter()
    assert fichier(dossier, "redis_listen")["battement"] == h.t - 60        # plus rien après l'arrêt


def test_totaux_gardes_d_un_lancement_a_l_autre(dossier):
    s, h = nouveau()
    s("created", "")
    s("stop", "")
    t, h2 = nouveau()
    h2.t += 500
    t("start", "")
    d = fichier(dossier, "redis_listen")
    assert d["evenements"] == {"created": 1, "stop": 1, "start": 1}
    assert d["actif"] is True and d["arret"] is None and d["battement"] == h2.t and d["demarrage"] == h2.t - 500


def test_erreur_d_ecriture_garde_les_evenements(dossier, monkeypatch):
    s, h = nouveau()
    os.makedirs(os.path.join(dossier, "compteurs"))
    vrai = os.replace

    def refuser(*a):
        raise OSError("disque plein")
    monkeypatch.setattr(os, "replace", refuser)
    s("created", "")                                                      # aucune exception pour l'écouteur
    assert compteurs.lire("redis_listen") is None
    monkeypatch.setattr(os, "replace", vrai)
    h.t += 10
    s.battre()
    assert fichier(dossier, "redis_listen")["evenements"] == {"created": 1}


def test_lire_fichier_abime(dossier):
    os.makedirs(os.path.join(dossier, "compteurs"))
    with open(os.path.join(dossier, "compteurs", "mqtt_listen.json"), "w") as f:
        f.write('{"evenements": {"capture": 3, "x": -1, "y": "a"}, "battement": "hier", "actif": 1}')
    d = compteurs.lire("mqtt_listen")
    assert d["evenements"] == {"capture": 3} and d["battement"] is None and d["actif"] is False
    with open(os.path.join(dossier, "compteurs", "mqtt_listen.json"), "w") as f:
        f.write("pas du json")
    assert compteurs.lire("mqtt_listen")["evenements"] == {}
    assert compteurs.lire("amqp_consume") is None


def test_dormir_bat_par_tranches(dossier, monkeypatch):
    attentes, battements = [], []
    monkeypatch.setattr(compteurs.time, "sleep", attentes.append)

    class Faux:
        def battre(self):
            battements.append(1)
    compteurs.dormir(Faux(), 12)
    assert attentes == [5.0, 5.0, 2.0] and len(battements) == 3
    compteurs.dormir(lambda *a, **k: None, 1)                               # un simple `noter` : pas de battement
    compteurs.battre(None)


# ---------------------------------------------------------------- séries et GET /metrics
def test_series(dossier, monkeypatch):
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("TODO_DB_DIR", str(dossier))
    monkeypatch.setenv("TODO_AMQP_ENABLED", "true")
    s, h = nouveau("amqp_consume")
    s("start", "")
    s("stop", "")
    serie = compteurs.series()
    assert dict(serie["todo_connector_enabled"]) == {("amqp_consume",): 1, ("redis_listen",): 0, ("mqtt_listen",): 0}
    assert serie["todo_connector_up"] == [(("amqp_consume",), 0)]
    assert serie["todo_connector_stop_time_seconds"] == [(("amqp_consume",), h.t)]
    assert serie["todo_connector_events_total"] == [(("amqp_consume", "start"), 1), (("amqp_consume", "stop"), 1)]


def test_metrics_connecteurs(client, todo, monkeypatch):
    monkeypatch.setattr(config, "_dossier", None)                         # le serveur de test vit dans ce processus
    c = client(TODO_AMQP_ENABLED="true")                                  # pas Redis : il activerait la limitation des connexions
    familles = lire_metriques(c)
    assert valeur(familles, "todo_connector_enabled", connector="amqp_consume") == 1
    assert valeur(familles, "todo_connector_enabled", connector="redis_listen") == 0
    assert "todo_connector_up" not in familles                            # aucun écouteur lancé : pas de fichier
    os.makedirs(os.path.join(todo.db_dir, "compteurs"))
    with open(os.path.join(todo.db_dir, "compteurs", "redis_listen.json"), "w") as f:
        json.dump({"evenements": {"created": 4, "rejected": 1}, "demarrage": 100.0, "battement": 130.5, "actif": True,
                   "connecte": True}, f)
    familles = lire_metriques(c)
    assert familles["todo_connector_events_total"]["type"] == "counter"
    assert valeur(familles, "todo_connector_events_total", connector="redis_listen", event="created") == 4
    assert valeur(familles, "todo_connector_up", connector="redis_listen") == 1
    assert valeur(familles, "todo_connector_connected", connector="redis_listen") == 1
    assert valeur(familles, "todo_connector_heartbeat_time_seconds", connector="redis_listen") == 130.5
    assert "todo_connector_stop_time_seconds" not in familles


def test_metrics_fichier_illisible_ne_casse_pas_la_page(client, todo, monkeypatch):
    def panne():
        raise RuntimeError("panne")
    monkeypatch.setattr(compteurs, "series", panne)                       # avant la création : elle garde la fonction
    familles = lire_metriques(client())
    assert "todo_http_requests_total" in familles


# ---------------------------------------------------------------- écouteur réel
def test_mqtt_listen_ecrit_son_fichier(todo, broker):
    p = ecouter(todo, broker, "--count", 1)
    broker.attendre_abonnement()
    broker.publier("todo/default/inbox", "Acheter du pain", qos=1)
    code, lignes, err = fin(p)
    assert code == 0, err
    d = fichier(todo.db_dir, "mqtt_listen")
    assert d["evenements"] == {"start": 1, "connected": 1, "capture": 1, "stop": 1}
    assert d["actif"] is False and d["connecte"] is False and d["arret"] >= d["demarrage"]
