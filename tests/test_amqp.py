"""RabbitMQ : connecteur optionnel (`[amqp]`), `todo amqp check`, `setup`, `status`, diagnostic et `config show`.

Le broker est imaginé par un faux pika (`faux_pika/`, placé devant le vrai par PYTHONPATH) : aucun réseau. Les tests avec un
vrai RabbitMQ sont dans `test_amqp_rabbitmq.py`.
"""
import json
from pathlib import Path

import pytest

FAUX_PIKA = Path(__file__).resolve().parent / "faux_pika"
URL = "amqp://todo:s3cret@rabbit.local/todo"


class FauxRabbit:
    def __init__(self, fichier):
        self.fichier = fichier
        self.ecrire({})

    def ecrire(self, etat):
        self.fichier.write_text(json.dumps(etat), encoding="utf-8")

    def regler(self, **valeurs):
        etat = self.etat()
        etat.update(valeurs)
        self.ecrire(etat)

    def etat(self):
        etat = json.loads(self.fichier.read_text(encoding="utf-8"))
        for cle, defaut in (("exchanges", {}), ("files", {}), ("liaisons", []), ("connexions", []), ("fermetures", 0)):
            etat.setdefault(cle, defaut)
        return etat

    def env(self, **autres):
        return {"PYTHONPATH": str(FAUX_PIKA), "FAUX_PIKA": str(self.fichier), "TODO_AMQP_ENABLED": "1", "TODO_AMQP_URL": URL, **autres}


@pytest.fixture
def rabbit(tmp_path):
    return FauxRabbit(tmp_path / "rabbit.json")


TOPOLOGIE_DEFAULT = {"todo.rejets", "todo.inconnu", "todo.taches"}


# ---------------------------------------------------------------------------------------------- setup
def test_setup_declare_la_topologie(todo, rabbit):
    todo("project", "create", "maison")
    r = todo("amqp", "setup", env=rabbit.env())
    assert r.code == 0, r.texte
    etat = rabbit.etat()
    assert set(etat["exchanges"]) == TOPOLOGIE_DEFAULT
    assert etat["exchanges"]["todo.taches"] == {"type": "topic", "durable": True, "arguments": {"alternate-exchange": "todo.inconnu"}}
    assert etat["exchanges"]["todo.rejets"]["type"] == "fanout" and etat["exchanges"]["todo.inconnu"]["type"] == "fanout"
    assert set(etat["files"]) == {"todo.rejets", "todo.inconnu", "todo.taches.default", "todo.taches.maison"}
    assert etat["files"]["todo.taches.maison"]["arguments"] == {"x-queue-type": "quorum", "x-dead-letter-exchange": "todo.rejets",
                                                               "x-delivery-limit": 5}
    assert all(f["durable"] for f in etat["files"].values())
    assert sorted(etat["liaisons"]) == sorted([["todo.rejets", "todo.rejets", ""], ["todo.inconnu", "todo.inconnu", ""],
                                               ["todo.taches.default", "todo.taches", "default"],
                                               ["todo.taches.maison", "todo.taches", "maison"]])
    assert "7 élément(s) créé(s), 0 refus, sur 11" in r.sortie
    assert etat["fermetures"] == 1                                       # connexion fermée proprement


def test_setup_est_idempotent(todo, rabbit):
    assert todo("amqp", "setup", env=rabbit.env()).code == 0
    avant = rabbit.etat()
    r = todo("amqp", "setup", "--format", "json", env=rabbit.env())
    assert r.code == 0
    resultats = {(x["kind"], x["name"]): x["result"] for x in r.json()}
    assert resultats[("exchange", "todo.taches")] == "existing" and resultats[("queue", "todo.taches.default")] == "existing"
    assert resultats[("binding", "todo.taches.default")] == "bound"
    apres = rabbit.etat()
    assert (apres["exchanges"], apres["files"], apres["liaisons"]) == (avant["exchanges"], avant["files"], avant["liaisons"])


def test_setup_dry_run_sans_pika_ni_broker(todo):
    r = todo("amqp", "setup", "--dry-run", "--format", "json", env={"PYTHONPATH": str(FAUX_PIKA), "FAUX_PIKA_ABSENT": "1"})
    assert r.code == 0, r.texte
    noms = [(x["kind"], x["name"], x["result"]) for x in r.json()]
    assert ("queue", "todo.taches.default", "planned") in noms and len(noms) == 9


def test_setup_conflit_et_droits(todo, rabbit):
    rabbit.regler(files={"todo.inconnu": {"durable": False, "arguments": {}, "messages": 0, "consommateurs": 0}},
                  interdits=["todo.rejets"])
    r = todo("amqp", "setup", env=rabbit.env())
    assert r.code == 1
    assert "file todo.inconnu : existe déjà avec d'autres réglages" in r.sortie
    assert "droits insuffisants" in r.sortie
    assert "todo.taches.default" in rabbit.etat()["files"]                 # les refus n'arrêtent pas le reste


def test_prefixe(todo, rabbit):
    r = todo("amqp", "setup", env=rabbit.env(TODO_AMQP_PREFIX="maison"))
    assert r.code == 0
    assert set(rabbit.etat()["exchanges"]) == {"maison.rejets", "maison.inconnu", "maison.taches"}
    r = todo("amqp", "setup", "--dry-run", env=rabbit.env(TODO_AMQP_PREFIX="Mal.Formé"))
    assert "prefix « Mal.Formé » invalide" in r.err and "todo.taches" in r.sortie


# ---------------------------------------------------------------------------------------------- connexion
def test_desactive_par_defaut(todo, rabbit):
    r = todo("amqp", "check", env=rabbit.env(TODO_AMQP_ENABLED=None))
    assert r.code == 1 and "le connecteur est désactivé" in r.err and "amqp.enabled true" in r.err
    assert rabbit.etat()["connexions"] == []


def test_rien_ne_change_sans_le_connecteur(todo, rabbit):
    assert todo("add", "Rien", env=rabbit.env(TODO_AMQP_ENABLED=None)).code == 0
    assert todo("add", "Rien non plus", env=rabbit.env()).code == 0           # 4.29.0 : aucune publication encore
    assert rabbit.etat()["connexions"] == []


def test_pika_absent(todo, rabbit):
    r = todo("amqp", "check", env=rabbit.env(FAUX_PIKA_ABSENT="1"))
    assert r.code == 1 and "la bibliothèque pika manque" in r.err and "todo-cli[amqp]" in r.err


def test_sans_broker_configure(todo, rabbit):
    r = todo("amqp", "status", env=rabbit.env(TODO_AMQP_URL=None))
    assert r.code == 1 and "aucun broker configuré" in r.err


def test_url_invalide(todo, rabbit):
    r = todo("amqp", "check", env=rabbit.env(TODO_AMQP_URL="http://todo:motdepasse@x/todo"))
    assert r.code == 1 and "[amqp] url invalide" in r.err
    assert "motdepasse" not in r.err and "todo:****@x" in r.err


def test_parametres_de_connexion_depuis_l_url(todo, rabbit):
    assert todo("amqp", "check", env=rabbit.env(TODO_AMQP_URL="amqps://alice:p%40ss@rabbit.local:5999/v%2Fh",
                                                TODO_AMQP_TIMEOUT="7")).code == 0
    (c,) = rabbit.etat()["connexions"]
    assert (c["hote"], c["port"], c["vhost"], c["utilisateur"], c["mot_de_passe"]) == ("rabbit.local", 5999, "v/h", "alice", "p@ss")
    assert c["tls"] and c["nom_serveur"] == "rabbit.local"
    assert c["essais"] == 1 and c["delais"]["socket_timeout"] == 7
    assert c["client"]["product"] == "todo-cli" and c["client"]["connection_name"].startswith("todo check (")


def test_parametres_de_connexion_par_champs(todo, rabbit):
    env = rabbit.env(TODO_AMQP_URL=None, TODO_AMQP_HOST="serveur", TODO_AMQP_USERNAME="bob", TODO_AMQP_PASSWORD="x",
                     TODO_AMQP_TLS="1")
    assert todo("amqp", "check", env=env).code == 0
    (c,) = rabbit.etat()["connexions"]
    assert (c["hote"], c["port"], c["vhost"], c["utilisateur"], c["tls"]) == ("serveur", 5671, "todo", "bob", True)


@pytest.mark.parametrize("mode, message", [("injoignable", "broker injoignable (rabbit.local:5672) : connexion refusée"),
                                           ("auth", "identifiants refusés par rabbit.local:5672 (utilisateur « todo »)"),
                                           ("vhost", "accès au vhost « todo » refusé")])
def test_erreurs_de_connexion(todo, rabbit, mode, message):
    rabbit.regler(mode=mode)
    r = todo("amqp", "check", env=rabbit.env())
    assert r.code == 1 and message in r.err


def test_guest_conseille_un_compte(todo, rabbit):
    rabbit.regler(mode="auth")
    r = todo("amqp", "check", env=rabbit.env(TODO_AMQP_URL="amqp://rabbit.local/todo"))
    assert "utilisateur « guest »" in r.err and "réglez amqp.username" in r.err


# ---------------------------------------------------------------------------------------------- check, status
def test_check_avant_et_apres_setup(todo, rabbit):
    r = todo("amqp", "check", env=rabbit.env())
    assert r.code == 0, r.texte
    assert "Connexion acceptée par rabbit.local:5672, vhost « todo », utilisateur « todo »" in r.sortie
    assert "RabbitMQ 3.8.0" in r.sortie and "0/6 éléments présents" in r.sortie and "todo amqp setup" in r.sortie
    assert rabbit.etat()["exchanges"] == {}                                  # check ne crée rien
    todo("amqp", "setup", env=rabbit.env())
    d = todo("amqp", "check", "--format", "json", env=rabbit.env()).json()
    assert d["ok"] and d["server"] == {"product": "RabbitMQ", "version": "3.8.0", "supported": True}
    assert d["topology"] == {"declared": 6, "total": 6, "missing": []}


def test_version_trop_ancienne(todo, rabbit):
    rabbit.regler(version="3.7.28")
    r = todo("amqp", "check", env=rabbit.env())
    assert r.code == 0 and "Version antérieure à 3.8" in r.sortie
    r = todo("amqp", "setup", env=rabbit.env())
    assert r.code == 1 and "demandent RabbitMQ 3.8" in r.err and rabbit.etat()["files"] == {}


def test_status(todo, rabbit):
    todo("amqp", "setup", env=rabbit.env())
    etat = rabbit.etat()
    etat["files"]["todo.taches.default"].update(messages=3, consommateurs=1)
    del etat["files"]["todo.inconnu"]
    rabbit.ecrire(etat)
    d = {x["queue"]: x for x in todo("amqp", "status", "--format", "json", env=rabbit.env()).json()}
    assert d["todo.taches.default"]["messages"] == 3 and d["todo.taches.default"]["consumers"] == 1
    assert d["todo.taches.default"]["type"] == "quorum"
    assert d["todo.inconnu"]["exists"] is False and d["todo.inconnu"]["messages"] is None
    r = todo("amqp", "status", env=rabbit.env())
    assert "absente" in r.sortie and "todo amqp setup" in r.sortie


# ---------------------------------------------------------------------------------------------- configuration, diagnostic
def test_config_show_masque_les_secrets(todo, rabbit):
    r = todo("config", "show", env=rabbit.env(TODO_AMQP_PASSWORD="motdepasse"))
    assert "s3cret" not in r.sortie and "motdepasse" not in r.sortie
    assert "amqp://todo:****@rabbit.local/todo" in r.sortie
    d = todo("config", "show", "--format", "json", env=rabbit.env()).json()
    (url,) = [x["valeur"] for x in d["reglages"] if x["cle"] == "amqp.url"]
    assert url == "amqp://todo:****@rabbit.local/todo"
    assert todo("config", "get", "amqp.url", env=rabbit.env()).sortie.strip() == URL      # pour un script


def test_doctor(todo, rabbit):
    r = todo("admin", "doctor", "--format", "json", env=rabbit.env(FAUX_PIKA_ABSENT="1", TODO_AMQP_URL="ftp://x"))
    codes = {c["code"] for c in r.json()["constats"]}
    assert {"amqp_pika_missing", "invalid_amqp_url"} <= codes
    r = todo("admin", "doctor", "--format", "json", env=rabbit.env(TODO_AMQP_ENABLED=None, FAUX_PIKA_ABSENT="1"))
    assert not any(c["code"].startswith("amqp") for c in r.json()["constats"])          # désactivé : rien à dire
