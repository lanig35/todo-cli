"""CouchDB (4.73.0) : surveillance de l'envoi automatique (`[couchdb] stale_after` dans `reminder check`, `admin status`),
date du dernier envoi complet, exemples cron / systemd et guide `docs/couchdb.md`."""
import json
import re
from datetime import datetime, timedelta

import pytest

from faux_couchdb import FauxCouchDB
from outils import RACINE
from test_couchdb import MDP_ADMIN, env
from test_couchdb_push import ajouter, pousser


@pytest.fixture
def couch():
    serveur = FauxCouchDB(admins={"admin": MDP_ADMIN})
    yield serveur
    serveur.arreter()


@pytest.fixture
def pret(todo, couch):
    for nom in ("perso", "essai"):
        assert todo("project", "create", nom).code == 0
    assert todo("couchdb", "init", env=env(couch)).code == 0
    return todo


def rappel(todo, couch, projet="perso", **autres):
    r = todo("-p", projet, "reminder", "check", "--format", "json", env=env(couch, **autres))
    assert r.code == 0, r.texte
    return r.json()["couchdb"]


def vieillir(todo, projet, heures):
    """Recule la date du dernier envoi complet du projet de `heures` heures."""
    [fichier] = (todo.db_dir / "projects" / projet).glob("couchdb_*.json")
    d = json.loads(fichier.read_text(encoding="utf-8"))
    d["derniere_reussie"] = (datetime.now() - timedelta(hours=heures)).strftime("%Y-%m-%dT%H:%M:%S")
    fichier.write_text(json.dumps(d), encoding="utf-8")


# ---------------------------------------------------------------------------------------------- rappel
def test_rappel_rien_a_surveiller(pret, couch):
    assert rappel(pret, couch, TODO_COUCHDB_ENABLED=None) is None          # connecteur inactif
    assert rappel(pret, couch, TODO_COUCHDB_MACHINE="autre") is None       # pas la machine de référence
    assert rappel(pret, couch, "essai") is None                            # projet non retenu


def test_rappel_jamais_envoye_puis_frais_puis_ancien(pret, couch):
    c = rappel(pret, couch)
    assert c == {"project": "perso", "last_push": None, "hours": None, "stale": True}
    ajouter(pret, couch, "perso", "P")
    pousser(pret, couch)
    c = rappel(pret, couch)
    assert c["stale"] is False and c["last_push"] and c["hours"] < 1
    vieillir(pret, "perso", 30)
    c = rappel(pret, couch)
    assert c["stale"] is True and 29 < c["hours"] < 31
    assert rappel(pret, couch, TODO_COUCHDB_STALE_AFTER="48")["stale"] is False
    assert rappel(pret, couch, TODO_COUCHDB_STALE_AFTER="0")["stale"] is False


def test_rappel_texte_alerte_seulement_si_ancien(pret, couch):
    ajouter(pret, couch, "perso", "P")
    pousser(pret, couch)
    r = pret("-p", "perso", "reminder", "check", "--format", "text", env=env(couch))
    assert "CouchDB" not in r.sortie
    vieillir(pret, "perso", 72)
    r = pret("-p", "perso", "reminder", "check", "--format", "text", env=env(couch))
    assert r.code == 0 and "Dernier envoi vers CouchDB : il y a 3 j" in r.sortie and "todo couchdb push" in r.sortie


def test_rappel_sans_reseau(pret, couch):
    ajouter(pret, couch, "perso", "P")
    pousser(pret, couch)
    avant = len(couch.requetes)
    rappel(pret, couch)
    pret("admin", "status", "--format", "json", env=env(couch))
    assert len(couch.requetes) == avant


# ---------------------------------------------------------------------------------------------- dernier envoi complet
def test_un_envoi_en_erreur_ne_fait_pas_avancer_la_date(pret, couch):
    a = ajouter(pret, couch, "perso", "P")
    pousser(pret, couch)
    vieillir(pret, "perso", 30)
    assert pret("-p", "perso", "task", "edit", a[:8], "--title", "P2", env=env(couch)).code == 0
    couch.refuser_ecriture.add(a)
    pousser(pret, couch, code=1)
    assert rappel(pret, couch)["stale"] is True                             # toujours la date d'il y a 30 h
    couch.refuser_ecriture.clear()
    pousser(pret, couch)
    assert rappel(pret, couch)["stale"] is False


def test_point_de_la_4_72_relu(pret, couch):
    ajouter(pret, couch, "perso", "P")
    pousser(pret, couch)
    [fichier] = (pret.db_dir / "projects" / "perso").glob("couchdb_*.json")
    d = json.loads(fichier.read_text(encoding="utf-8"))
    del d["derniere_reussie"]                                                # comme en 4.72.0
    fichier.write_text(json.dumps(d), encoding="utf-8")
    c = rappel(pret, couch)
    assert c["last_push"] == d["derniere"] and c["stale"] is False
    assert pousser(pret, couch)["ok"] is True


def test_admin_status_dernier_envoi(pret, couch):
    ajouter(pret, couch, "perso", "P")
    pousser(pret, couch)
    c = pret("admin", "status", "--format", "json", env=env(couch)).json()["connecteurs"]["couchdb"]
    assert c["dernier_envoi"] and c["ancien"] is False and c["heures"] < 1
    texte = pret("admin", "status", "--format", "text", env=env(couch)).sortie
    assert "dernier envoi complet le" in texte and "ancien" not in texte
    vieillir(pret, "perso", 30)
    texte = pret("admin", "status", "--format", "text", env=env(couch)).sortie
    assert "(ancien : todo couchdb push)" in texte


# ---------------------------------------------------------------------------------------------- exemples et guide
def test_exemples():
    dossier = RACINE / "examples" / "couchdb"
    timer = (dossier / "todo-couchdb-push.timer").read_text(encoding="utf-8")
    service = (dossier / "todo-couchdb-push.service").read_text(encoding="utf-8")
    assert "Unit=todo-couchdb-push.service" in timer and "OnUnitActiveSec=15min" in timer
    assert re.search(r"^ExecStart=.*todo couchdb push$", service, re.M) and "Type=oneshot" in service
    lignes = [x for x in (dossier / "crontab.txt").read_text(encoding="utf-8").splitlines() if x and not x.startswith("#")]
    taches = [x for x in lignes if "todo couchdb push" in x]
    assert len(taches) == 2 and all("flock" in x for x in taches) and any("--full" in x for x in taches)
    assert "docs/couchdb.md" in (dossier / "README.md").read_text(encoding="utf-8")


def test_guide():
    guide = (RACINE / "docs" / "couchdb.md").read_text(encoding="utf-8")
    for titre in ("## 2. Préparer le serveur CouchDB", "## 4. Comptes et sécurité", "## 9. Migrer CouchDB 3.2 vers 3.5"):
        assert titre in guide
    for reglage in ("enabled", "url", "username", "password_file", "admin_username", "reader_username", "ca_file", "timeout",
                    "batch", "db_prefix", "machine", "include", "stale_after"):
        assert f"`{reglage}`" in guide, reglage
    assert "docs/couchdb.md" in (RACINE / "README.md").read_text(encoding="utf-8")
