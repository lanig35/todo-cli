"""Redis : entrée de tâches par les Streams (4.53.0) — `todo redis listen`, `send`, `rejects`.

Le serveur est le faux redis-py de `test_redis.py` (streams, groupes, messages en attente, XAUTOCLAIM) ; les tâches sont créées
pour de bon, par la CLI, dans la base du test.
"""
import json
import time

import pytest

from test_redis import FauxRedis


@pytest.fixture
def serveur(tmp_path):
    return FauxRedis(tmp_path / "redis.json")


def ajouter(serveur, cle, champs, ident=None, pel=None, groupe=True):
    """Ajoute un message à un stream du faux serveur (avec le groupe `todo`), éventuellement déjà « en attente »."""
    etat = serveur.etat()
    flux = etat["streams"].setdefault(cle, {"entrees": [], "groupes": {}})
    if groupe:
        flux["groupes"].setdefault("todo", {"last": "0-0", "pel": {}})
    ident = ident or f"{len(flux['entrees']) + 1}-0"
    flux["entrees"].append([ident, champs])
    if pel:
        flux["groupes"]["todo"]["pel"][ident] = pel
        flux["groupes"]["todo"]["last"] = ident
    serveur.regler(streams=etat["streams"])
    return ident


def ecouter(todo, serveur, *options, **env):
    r = todo("redis", "listen", "--seconds", "1", "--format", "json", *options, env=serveur.env(**env))
    evenements = [json.loads(ligne) for ligne in r.out.splitlines() if ligne.strip()]
    return r, evenements


def boite(todo, projet="default"):
    return {t["titre"]: t for t in todo("inbox", "list", "-p", projet, "--format", "json").json()}


# ---------------------------------------------------------------------------------------------- listen
def test_listen_cree_les_taches(todo, serveur):
    todo("project", "create", "maison")
    ajouter(serveur, "todo:inbox:maison", {"task": json.dumps({"titre": "Rappeler le garage", "date_echeance": "2026-12-16",
                                                               "tags": ["auto"]}), "id": "domotique-1"})
    ajouter(serveur, "todo:inbox:default", {"text": "Acheter du pain #courses\nArroser les plantes"})
    r, evts = ecouter(todo, serveur)
    assert r.code == 0, r.texte
    crees = [e for e in evts if e["event"] == "created"]
    assert sorted(e["project"] for e in crees) == ["default", "maison"]
    t = boite(todo, "maison")["Rappeler le garage"]
    assert t["date_echeance"] == "2026-12-16" and set(t["tags"]) == {"auto", "inbox"}
    assert {"Acheter du pain", "Arroser les plantes"} <= set(boite(todo))
    etat = serveur.etat()
    assert etat["streams"]["todo:inbox:maison"]["entrees"] == []                          # XACK puis XDEL
    assert etat["streams"]["todo:inbox:maison"]["groupes"]["todo"]["pel"] == {}
    assert evts[-1]["event"] == "stop" and evts[-1]["created"] == 3


def test_listen_note_via_redis_dans_l_historique(todo, serveur):
    ajouter(serveur, "todo:inbox:default", {"task": json.dumps({"titre": "Par Redis"})})
    ecouter(todo, serveur)
    ident = boite(todo)["Par Redis"]["id"]
    versions = todo("task", "history", ident, "--format", "json").json()
    assert any(v.get("via") == "redis" for v in (versions["versions"] if isinstance(versions, dict) else versions))


def test_listen_cree_les_groupes_et_se_signale(todo, serveur):
    todo("project", "create", "maison")
    r, evts = ecouter(todo, serveur)
    assert r.code == 0
    etat = serveur.etat()
    assert set(etat["streams"]) == {"todo:inbox:default", "todo:inbox:maison"}
    assert all("todo" in f["groupes"] for f in etat["streams"].values())
    assert ["set", "todo:listener:status"] == etat["commandes"][[c[0] for c in etat["commandes"]].index("set")][:2]
    (pose,) = [c for c in etat["commandes"] if c[:2] == ["set", "todo:listener:status"]][:1]
    assert pose[-2:] == ["EX", "90"]
    assert "todo:listener:status" not in etat["chaines"]                                 # arrêt propre : présence retirée
    assert evts[1]["event"] == "connected" and evts[1]["streams"] == ["todo:inbox:default", "todo:inbox:maison"]


def test_listen_compte_de_l_ecouteur(todo, serveur):
    ecouter(todo, serveur, TODO_REDIS_LISTENER_USERNAME="todo-listen", TODO_REDIS_LISTENER_PASSWORD="pw-ecoute")
    (c,) = serveur.etat()["connexions"]
    assert (c["username"], c["password"]) == ("todo-listen", "pw-ecoute")
    assert c["socket_timeout"] > 5                     # la lecture bloquante (5 s) ne doit pas passer pour une panne


def test_listen_doublon_d_un_producteur(todo, serveur):
    ajouter(serveur, "todo:inbox:default", {"task": json.dumps({"titre": "Une fois"}), "id": "capteur-7"})
    ajouter(serveur, "todo:inbox:default", {"task": json.dumps({"titre": "Une fois"}), "id": "capteur-7"})
    r, evts = ecouter(todo, serveur)
    assert [e["event"] for e in evts if e["event"] in ("created", "duplicate")] == ["created", "duplicate"]
    assert len([t for t in boite(todo) if t == "Une fois"]) == 1
    assert serveur.etat()["streams"]["todo:inbox:default"]["entrees"] == []


def test_listen_reprend_ses_messages_en_attente(todo, serveur):
    """Arrêté en pleine création, l'écouteur reprend au démarrage le message qu'il n'avait pas acquitté (XREADGROUP … 0)."""
    import socket
    ajouter(serveur, "todo:inbox:default", {"task": json.dumps({"titre": "Repris"})},
            pel={"consumer": f"todo-{socket.gethostname()}", "count": 1, "time": int(time.time() * 1000)})
    r, evts = ecouter(todo, serveur)
    (cree,) = [e for e in evts if e["event"] == "created"]
    assert "Repris" in boite(todo)
    assert serveur.etat()["streams"]["todo:inbox:default"]["entrees"] == []


def test_listen_reprend_les_messages_d_un_consommateur_inactif(todo, serveur):
    ajouter(serveur, "todo:inbox:default", {"task": json.dumps({"titre": "Orphelin"})},
            pel={"consumer": "todo-autre-machine", "count": 1, "time": int(time.time() * 1000) - 120_000})
    ajouter(serveur, "todo:inbox:default", {"task": json.dumps({"titre": "Encore à l'autre"})},
            pel={"consumer": "todo-autre-machine", "count": 1, "time": int(time.time() * 1000)})
    ecouter(todo, serveur)
    assert "Orphelin" in boite(todo) and "Encore à l'autre" not in boite(todo)           # inactif depuis moins d'une minute
    assert any(c[0] == "xautoclaim" and c[4] == "60000" for c in serveur.etat()["commandes"])


def test_listen_rejette_apres_trop_de_livraisons(todo, serveur):
    import socket
    ajouter(serveur, "todo:inbox:default", {"task": json.dumps({"titre": "Maudit"})},
            pel={"consumer": f"todo-{socket.gethostname()}", "count": 5, "time": 0})
    r, evts = ecouter(todo, serveur)
    (rejet,) = [e for e in evts if e["event"] == "rejected"]
    assert "6 livraisons" in rejet["error"] and "max_deliveries = 5" in rejet["error"]
    assert "Maudit" not in boite(todo)
    (entree,) = serveur.etat()["streams"]["todo:rejets"]["entrees"]
    assert entree[1]["project"] == "default" and entree[1]["stream"] == "todo:inbox:default"
    assert json.loads(entree[1]["payload"]) == {"task": json.dumps({"titre": "Maudit"})}


def test_listen_max_deliveries_reglable(todo, serveur):
    import socket
    ajouter(serveur, "todo:inbox:default", {"task": json.dumps({"titre": "Patient"})},
            pel={"consumer": f"todo-{socket.gethostname()}", "count": 5, "time": 0})
    ecouter(todo, serveur, TODO_REDIS_MAX_DELIVERIES="10")
    assert "Patient" in boite(todo)


@pytest.mark.parametrize("champs, raison", [
    ({"task": "{pas du json"}, "JSON invalide"),
    ({"task": json.dumps(["liste"])}, "le JSON doit être un objet"),
    ({"task": json.dumps({"titre": "x", "inconnu": 1})}, "champs inconnus : inconnu"),
    ({"autre": "x"}, "champ task (objet JSON) ou text (saisie rapide) attendu ; reçu : autre"),
    ({"text": "x" * 10_001}, "message trop long"),
])
def test_listen_refus(todo, serveur, champs, raison):
    ajouter(serveur, "todo:inbox:default", champs)
    r, evts = ecouter(todo, serveur)
    assert r.code == 0
    (rejet,) = [e for e in evts if e["event"] == "rejected"]
    assert raison in rejet["error"]
    etat = serveur.etat()
    assert etat["streams"]["todo:inbox:default"]["entrees"] == []
    assert raison in etat["streams"]["todo:rejets"]["entrees"][0][1]["reason"]


def test_listen_count(todo, serveur):
    for n in range(3):
        ajouter(serveur, "todo:inbox:default", {"text": f"Tâche {n}"})
    r = todo("redis", "listen", "--count", "2", "--format", "json", env=serveur.env())
    assert r.code == 0
    assert json.loads(r.out.splitlines()[-1])["messages"] == 2
    assert len(serveur.etat()["streams"]["todo:inbox:default"]["entrees"]) == 1


def test_listen_se_reconnecte(todo, serveur):
    ajouter(serveur, "todo:inbox:default", {"text": "Après la coupure"})
    serveur.regler(couper_apres=4)                     # coupure à la 4e commande (après PING, HELLO, XGROUP CREATE)
    r = todo("redis", "listen", "--seconds", "3", "--format", "json", env=serveur.env())
    evts = [json.loads(ligne) for ligne in r.out.splitlines()]
    assert "disconnected" in [e["event"] for e in evts] and "Après la coupure" in boite(todo)


def test_listen_droits_insuffisants_donne_1(todo, serveur):
    serveur.regler(refuses=["xgroup create"])
    r, _ = ecouter(todo, serveur)
    assert r.code == 1 and "refusé par Redis pour le compte de l'écouteur" in r.err


def test_listen_en_panne_ne_s_arrete_pas(todo, serveur):
    serveur.regler(mode="injoignable")
    r, evts = ecouter(todo, serveur)
    assert r.code == 0
    assert "disconnected" in [e["event"] for e in evts] and evts[-1]["event"] == "stop"


def test_listen_valeurs_invalides(todo, serveur):
    assert todo("redis", "listen", "--count", "0", env=serveur.env()).code == 1
    assert todo("redis", "listen", "--seconds", "-1", env=serveur.env()).code == 1


# ---------------------------------------------------------------------------------------------- send
def test_send_texte_puis_listen(todo, serveur):
    todo("project", "create", "maison")
    todo("redis", "setup", env=serveur.env())
    r = todo("-p", "maison", "redis", "send", "Appeler Paul demain", "--format", "json", env=serveur.env())
    assert r.code == 0, r.texte
    d = r.json()
    assert d["stream"] == "todo:inbox:maison" and d["field"] == "text" and d["group"] is True
    (entree,) = serveur.etat()["streams"]["todo:inbox:maison"]["entrees"]
    assert entree[1] == {"text": "Appeler Paul demain", "id": d["message_id"], "source": "todo-cli"}
    ecouter(todo, serveur)
    assert "Appeler Paul" in boite(todo, "maison")


def test_send_json(todo, serveur):
    r = todo("redis", "send", "--json", '{"titre": "Structuré", "priorite": "high"}', "--format", "json", env=serveur.env())
    assert r.code == 0 and r.json()["field"] == "task"
    ecouter(todo, serveur)
    assert boite(todo)["Structuré"]["priorite"] == "high"


def test_send_sans_groupe_previent(todo, serveur):
    r = todo("redis", "send", "Pour personne", "--format", "text", env=serveur.env())
    assert r.code == 0 and "Pas de groupe « todo »" in r.sortie


@pytest.mark.parametrize("args, attendu", [(("--json", "{pas du json"), "JSON invalide"), (("--json", "[1]"), "un objet est attendu"),
                                           (("",), "rien à envoyer")])
def test_send_refus(todo, serveur, args, attendu):
    r = todo("redis", "send", *args, env=serveur.env())
    assert r.code == 1 and attendu in r.err
    assert serveur.etat()["streams"] == {}


def test_send_en_panne(todo, serveur):
    serveur.regler(mode="injoignable")
    r = todo("redis", "send", "Rien", env=serveur.env())
    assert r.code == 1 and "serveur injoignable" in r.err


# ---------------------------------------------------------------------------------------------- rejects
def test_rejects_liste_retry_purge(todo, serveur):
    ajouter(serveur, "todo:inbox:default", {"task": "{pas du json", "id": "prod-1"})
    ajouter(serveur, "todo:inbox:default", {"autre": "x", "id": "prod-2"})
    ecouter(todo, serveur)
    lignes = todo("redis", "rejects", "--format", "json", env=serveur.env()).json()
    assert [l["message_id"] for l in lignes] == ["prod-1", "prod-2"] and lignes[0]["project"] == "default"
    assert "Contenu" in todo("redis", "rejects", "--format", "text", env=serveur.env()).sortie
    # --retry --id : seulement prod-1, remis dans son stream
    d = todo("redis", "rejects", "--retry", "--id", "prod-1", "--format", "json", env=serveur.env()).json()
    assert [(l["message_id"], l["action"]) for l in d] == [("prod-1", "retried")]
    etat = serveur.etat()
    assert [e[1] for e in etat["streams"]["todo:inbox:default"]["entrees"]] == [{"task": "{pas du json", "id": "prod-1"}]
    assert len(etat["streams"]["todo:rejets"]["entrees"]) == 1
    # --purge
    d = todo("redis", "rejects", "--purge", "--format", "json", env=serveur.env()).json()
    assert [l["action"] for l in d] == ["purged"]
    assert serveur.etat()["streams"]["todo:rejets"]["entrees"] == []
    assert "Aucun rejet" in todo("redis", "rejects", "--format", "text", env=serveur.env()).sortie


def test_rejects_desactive(todo, serveur):
    r = todo("redis", "rejects", env=serveur.env(TODO_REDIS_ENABLED=None))
    assert r.code == 1 and "désactivé" in r.err


# ---------------------------------------------------------------------------------------------- status, setup, config
def test_status_montre_l_ecouteur_et_les_messages_en_attente(todo, serveur):
    ajouter(serveur, "todo:inbox:default", {"text": "x"}, pel={"consumer": "todo-pi", "count": 2, "time": 0})
    serveur.regler(chaines={"todo:listener:status": json.dumps({"machine": "todo-pi", "pid": 42})})
    d = todo("redis", "status", "--format", "json", env=serveur.env()).json()
    assert d["streams"][0]["pending"] == 1 and d["streams"][0]["consumers"] == 1
    assert d["listener"] == {"machine": "todo-pi", "pid": 42}


def test_setup_regle_de_l_ecouteur_suit_listener_username(todo, serveur):
    d = todo("redis", "setup", "--dry-run", "--format", "json", env=serveur.env(TODO_REDIS_LISTENER_USERNAME="ecoute")).json()
    regles = {a["user"]: a["rule"] for a in d["acl"]}
    assert regles["ecoute"].startswith("user ecoute on ") and "+del" in regles["ecoute"]


def test_config_show_masque_listener_password(todo, serveur):
    r = todo("config", "show", env=serveur.env(TODO_REDIS_LISTENER_PASSWORD="ecoute-secret"))
    assert "ecoute-secret" not in r.sortie


# ---------------------------------------------------------------------------------------------- exemples
def test_exemple_envoyer_py(todo, serveur):
    import subprocess
    import sys
    from outils import RACINE
    from test_redis import FAUX_REDIS
    script = RACINE / "examples" / "redis" / "envoyer.py"
    env = {"PYTHONPATH": str(FAUX_REDIS), "FAUX_REDIS": str(serveur.fichier), "REDIS_URL": "redis://domotique:pw@pi.local:6379/0"}
    r = subprocess.run([sys.executable, str(script), "default", "--json", '{"titre": "Du capteur"}'], capture_output=True,
                       text=True, env=env, timeout=30)
    assert r.returncode == 0, r.stderr
    assert "envoyé dans todo:inbox:default" in r.stdout
    (c,) = serveur.etat()["connexions"]
    assert (c["host"], c["username"], c["password"]) == ("pi.local", "domotique", "pw")
    todo("redis", "setup", env=serveur.env())
    ecouter(todo, serveur)
    assert "Du capteur" in boite(todo)


def test_exemple_users_acl_sans_commentaire():
    """Redis refuse de démarrer sur une ligne qui ne commence pas par « user » (cause du problème corrigé en 4.52.1)."""
    from outils import RACINE
    lignes = (RACINE / "examples" / "redis" / "users.acl.exemple").read_text(encoding="utf-8").splitlines()
    assert lignes and all(ligne.startswith("user ") for ligne in lignes)
    assert lignes[0].startswith("user admin on") and lignes[-1] == "user default off"


def test_listen_estimation(todo, serveur):
    """4.66.0 : `estimation` dans la tâche reçue, comme POST /api/v1/tasks."""
    ajouter(serveur, "todo:inbox:default", {"task": json.dumps({"titre": "Estimée", "estimation": "2h"})})
    ecouter(todo, serveur)
    assert boite(todo)["Estimée"]["estimation"] == 120
