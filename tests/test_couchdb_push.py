"""CouchDB (4.72.0) : `todo couchdb push` — envoi incrémental par le journal des changements, relectures, suppressions,
archive, point de reprise, erreurs, `--full`, `--dry-run`.

Même faux CouchDB que `test_couchdb.py` (HTTP local, vrai `requests`).
"""
import json

import pytest

from faux_couchdb import FauxCouchDB
from test_couchdb import MDP_ADMIN, MDP_TODO, env


@pytest.fixture
def couch():
    serveur = FauxCouchDB(admins={"admin": MDP_ADMIN})
    yield serveur
    serveur.arreter()


@pytest.fixture
def pret(todo, couch):
    """Projets perso (retenu), travail-a (retenu), essai (non retenu) ; comptes et bases créés par `init`."""
    for nom in ("perso", "travail-a", "essai"):
        assert todo("project", "create", nom).code == 0
    assert todo("couchdb", "init", env=env(couch)).code == 0
    return todo


def ajouter(todo, couch, projet, titre, *options):
    r = todo("-p", projet, "add", titre, *options, "--format", "json", env=env(couch))
    assert r.code == 0, r.texte
    return r.json()["tasks"][0]["id"]


def pousser(todo, couch, *args, code=0, **autres):
    r = todo("couchdb", "push", *args, "--format", "json", env=env(couch, **autres))
    assert r.code == code, r.texte
    return r.json()


def taches(couch, base):
    return {i: d for i, d in couch.bases[base]["docs"].items() if not i.startswith("_design/") and not d.get("_deleted")}


def par_projet(d):
    return {p["project"]: p for p in d["projects"]}


# ---------------------------------------------------------------------------------------------- préalables
def test_push_desactive(pret, couch):
    r = pret("couchdb", "push", env=env(couch, TODO_COUCHDB_ENABLED=None))
    assert r.code == 1 and "désactivé" in r.err


def test_push_hors_de_la_machine_de_reference(pret, couch):
    avant = len(couch.requetes)
    r = pret("couchdb", "push", env=env(couch, TODO_COUCHDB_MACHINE="autre"))
    assert r.code == 1 and "n'est pas la machine de référence" in r.err
    assert len(couch.requetes) == avant


def test_push_aucun_projet_retenu(pret, couch):
    r = pret("couchdb", "push", "--format", "text", env=env(couch, TODO_COUCHDB_INCLUDE=None))
    assert r.code == 0 and "Aucun projet retenu" in r.sortie


@pytest.mark.parametrize("projet, morceau", [("essai", "n'est pas retenu"), ("inconnu", "projet inconnu"),
                                             ("../x", "nom de projet invalide")])
def test_push_projet_nomme_refuse(pret, couch, projet, morceau):
    r = pret("couchdb", "push", projet, env=env(couch))
    assert r.code == 1 and morceau in r.err


# ---------------------------------------------------------------------------------------------- premier envoi, incrémental
def test_premier_envoi_puis_rien(pret, couch):
    a = ajouter(pret, couch, "perso", "Acheter du pain", "--tag", "courses")
    b = ajouter(pret, couch, "travail-a", "Relire le devis")
    ajouter(pret, couch, "essai", "Jamais envoyée")
    d = pousser(pret, couch)
    assert d["ok"] is True
    p = par_projet(d)
    assert set(p) == {"perso", "travail-a"}
    assert (p["perso"]["mode"], p["perso"]["reason"], p["perso"]["sent"]) == ("full_read", "first", 1)
    doc = taches(couch, "todo-perso")[a]
    assert doc["type"] == "task" and doc["project"] == "perso" and doc["location"] == "list"
    assert doc["task"]["titre"] == "Acheter du pain" and doc["task"]["tags"] == ["courses"]
    assert doc["todo"]["rev"] == doc["task"]["rev"] and doc["exported_by"] == "pi4"
    assert b in taches(couch, "todo-travail-a")
    assert "todo-essai" not in couch.bases
    # Deuxième envoi : le journal ne contient rien de nouveau
    avant = len(couch.requetes)
    d = pousser(pret, couch)
    assert all((x["mode"], x["sent"], x["deleted"]) == ("incremental", 0, 0) for x in d["projects"])
    assert [m for m, c, _ in couch.requetes[avant:] if "_bulk_docs" in c] == []


def test_seules_les_taches_changees_partent(pret, couch):
    a = ajouter(pret, couch, "perso", "Une")
    ajouter(pret, couch, "perso", "Deux")
    pousser(pret, couch)
    rev_couch = taches(couch, "todo-perso")[a]["_rev"]
    assert pret("-p", "perso", "task", "edit", a[:8], "--title", "Une, modifiée", env=env(couch)).code == 0
    d = par_projet(pousser(pret, couch))["perso"]
    assert (d["mode"], d["sent"], d["unchanged"]) == ("incremental", 1, 0)
    doc = taches(couch, "todo-perso")[a]
    assert doc["task"]["titre"] == "Une, modifiée" and doc["_rev"] != rev_couch and doc["_rev"].startswith("2-")


def test_terminer_supprimer_deplacer(pret, couch):
    a = ajouter(pret, couch, "perso", "À terminer")
    b = ajouter(pret, couch, "perso", "À supprimer")
    c = ajouter(pret, couch, "perso", "À déplacer")
    pousser(pret, couch)
    assert pret("-p", "perso", "done", a[:8], env=env(couch)).code == 0
    assert pret("-p", "perso", "task", "remove", b[:8], env=env(couch)).code == 0
    assert pret("-p", "perso", "task", "move", c[:8], "--to", "essai", env=env(couch)).code == 0     # vers un projet non retenu
    d = par_projet(pousser(pret, couch))["perso"]
    assert (d["sent"], d["deleted"]) == (1, 2)
    docs = taches(couch, "todo-perso")
    assert set(docs) == {a} and docs[a]["task"]["statut"] == "TERMINE"
    assert couch.bases["todo-perso"]["docs"][b]["_deleted"] is True


def test_archive(pret, couch):
    a = ajouter(pret, couch, "perso", "Terminée puis archivée")
    assert pret("-p", "perso", "done", a[:8], env=env(couch)).code == 0
    pousser(pret, couch)
    assert pret("-p", "perso", "archive", "add", env=env(couch)).code == 0
    d = par_projet(pousser(pret, couch))["perso"]
    assert d["sent"] == 1
    assert taches(couch, "todo-perso")[a]["location"] == "archive"
    assert pret("-p", "perso", "archive", "restore", a[:8], env=env(couch)).code == 0
    pousser(pret, couch)
    assert taches(couch, "todo-perso")[a]["location"] == "list"


def test_tache_supprimee_puis_recreee_dans_couchdb(pret, couch):
    """Un document supprimé dans CouchDB se recrée sans révision (la tâche revient par `undo`)."""
    a = ajouter(pret, couch, "perso", "Revient")
    pousser(pret, couch)
    assert pret("-p", "perso", "task", "remove", a[:8], env=env(couch)).code == 0
    pousser(pret, couch)
    assert couch.bases["todo-perso"]["docs"][a]["_deleted"] is True
    assert pret("-p", "perso", "undo", env=env(couch)).code == 0
    d = par_projet(pousser(pret, couch))["perso"]
    assert d["sent"] == 1                                            # undo : avant/après comparés, la tâche est au journal
    assert taches(couch, "todo-perso")[a]["task"]["titre"] == "Revient"


def test_un_projet_nomme(pret, couch):
    ajouter(pret, couch, "perso", "P")
    ajouter(pret, couch, "travail-a", "T")
    d = pousser(pret, couch, "travail-a")
    assert [p["project"] for p in d["projects"]] == ["travail-a"]
    assert taches(couch, "todo-perso") == {}


def test_lots_de_un(pret, couch):
    for i in range(5):
        ajouter(pret, couch, "perso", f"Tâche {i}")
    avant = len(couch.requetes)
    d = par_projet(pousser(pret, couch, TODO_COUCHDB_BATCH="2"))["perso"]
    assert d["sent"] == 5 and len(taches(couch, "todo-perso")) == 5
    assert len([c for _, c, _ in couch.requetes[avant:] if c.endswith("_bulk_docs")]) == 3


def test_tout_passe_par_le_compte_todo(pret, couch):
    ajouter(pret, couch, "perso", "P")
    avant = len(couch.requetes)
    pousser(pret, couch)
    assert {qui for _, _, qui in couch.requetes[avant:]} == {"todo"}


# ---------------------------------------------------------------------------------------------- relectures
def test_journal_desactive(pret, couch):
    a = pret("-p", "perso", "add", "Sans journal", "--format", "json",
             env=env(couch, TODO_CHANGES_ENABLED="false")).json()["tasks"][0]["id"]
    d = par_projet(pousser(pret, couch, TODO_CHANGES_ENABLED="false"))["perso"]
    assert d["sent"] == 1
    d = par_projet(pousser(pret, couch, TODO_CHANGES_ENABLED="false"))["perso"]
    assert (d["reason"], d["sent"], d["unchanged"]) == ("no_journal", 0, 1)
    assert a in taches(couch, "todo-perso")


def test_point_de_reprise_abime(pret, couch):
    ajouter(pret, couch, "perso", "P")
    pousser(pret, couch)
    for f in (pret.db_dir / "projects" / "perso").glob("couchdb_*.json"):
        f.write_text("{abîmé", encoding="utf-8")
    d = par_projet(pousser(pret, couch))["perso"]
    assert d["reason"] == "first" and d["sent"] == 1                 # relu, renvoyé (même contenu : CouchDB garde l'historique)


def test_full_reconcilie_avec_couchdb(pret, couch):
    a = ajouter(pret, couch, "perso", "Effacée à la main dans CouchDB")
    b = ajouter(pret, couch, "perso", "Intacte")
    pousser(pret, couch)
    del couch.bases["todo-perso"]["docs"][a]                       # quelqu'un vide la base à la main…
    couch.bases["todo-perso"]["docs"]["etranger"] = {"_id": "etranger", "_rev": "1-x", "type": "task", "location": "list",
                                                     "todo": {"rev": 1, "origine": "x", "maj": "1"}}
    d = par_projet(pousser(pret, couch))["perso"]
    assert d["sent"] == 0                                            # le journal ne le voit pas
    d = par_projet(pousser(pret, couch, "--full"))["perso"]
    assert (d["reason"], d["sent"], d["deleted"], d["unchanged"]) == ("full", 1, 1, 1)
    assert set(taches(couch, "todo-perso")) == {a, b}


def test_dry_run(pret, couch):
    a = ajouter(pret, couch, "perso", "P")
    avant = len(couch.requetes)
    d = par_projet(pousser(pret, couch, "--dry-run"))["perso"]
    assert d["would_send"] == [a] and d["sent"] == 1
    assert len(couch.requetes) == avant                              # sans --full : aucune requête
    assert taches(couch, "todo-perso") == {}
    assert list((pret.db_dir / "projects" / "perso").glob("couchdb_*.json")) == []
    texte = pret("couchdb", "push", "--dry-run", "--format", "text", env=env(couch)).sortie
    assert "Simulation" in texte and "premier envoi" in texte


# ---------------------------------------------------------------------------------------------- erreurs
def test_base_absente_les_autres_partent(pret, couch):
    ajouter(pret, couch, "perso", "P")
    ajouter(pret, couch, "travail-a", "T")
    del couch.bases["todo-perso"]
    d = pousser(pret, couch, code=1)
    p = par_projet(d)
    assert d["ok"] is False and p["perso"]["missing"] is True and "lancez todo couchdb init" in p["perso"]["errors"]["*"]
    assert p["travail-a"]["ok"] is True and len(taches(couch, "todo-travail-a")) == 1
    r = pret("couchdb", "push", "--format", "text", env=env(couch))
    assert r.code == 1 and "todo-perso n'existe pas" in r.err


def test_base_disparue_sans_rien_a_envoyer(pret, couch):
    ajouter(pret, couch, "perso", "P")
    pousser(pret, couch)
    del couch.bases["todo-travail-a"]                               # rien de neuf dans travail-a, mais sa base a disparu
    p = par_projet(pousser(pret, couch, code=1))
    assert p["travail-a"]["missing"] is True and p["perso"]["ok"] is True


def test_refus_d_un_document_puis_reprise(pret, couch):
    a = ajouter(pret, couch, "perso", "Refusée")
    pousser(pret, couch)
    assert pret("-p", "perso", "task", "edit", a[:8], "--title", "Refusée v2", env=env(couch)).code == 0
    couch.refuser_ecriture.add(a)
    d = par_projet(pousser(pret, couch, code=1))["perso"]
    assert d["ok"] is False and "forbidden" in d["errors"][a] and d["pending"] > 0
    couch.refuser_ecriture.clear()
    d = par_projet(pousser(pret, couch))["perso"]
    assert d["sent"] == 1 and d["pending"] == 0                      # reprise au même point
    assert taches(couch, "todo-perso")[a]["task"]["titre"] == "Refusée v2"


def test_premier_envoi_interrompu_relit_tout_ensuite(pret, couch):
    a = ajouter(pret, couch, "perso", "A")
    b = ajouter(pret, couch, "perso", "B")
    couch.refuser_ecriture.add(b)
    pousser(pret, couch, code=1)
    couch.refuser_ecriture.clear()
    d = par_projet(pousser(pret, couch))["perso"]
    assert (d["reason"], d["sent"], d["unchanged"]) == ("incomplete", 1, 1)
    assert set(taches(couch, "todo-perso")) == {a, b}


def test_conflit_retente(pret, couch):
    """Un document modifié dans CouchDB entre la lecture des révisions et l'envoi est renvoyé avec la bonne révision."""
    a = ajouter(pret, couch, "perso", "Disputée")
    pousser(pret, couch)
    couch.bases["todo-perso"]["docs"][a]["_rev"] = "7-ailleurs"     # quelqu'un l'a modifiée : le point garde l'ancienne
    assert pret("-p", "perso", "task", "edit", a[:8], "--title", "Disputée v2", env=env(couch)).code == 0
    d = par_projet(pousser(pret, couch))["perso"]
    assert d["sent"] == 1 and taches(couch, "todo-perso")[a]["_rev"].startswith("8-")


def test_identifiants_refuses(pret, couch):
    ajouter(pret, couch, "perso", "P")
    r = pret("couchdb", "push", env=env(couch, TODO_COUCHDB_PASSWORD="faux"))
    assert r.code == 1 and "identifiants refusés" in r.err


def test_serveur_injoignable(pret, couch):
    ajouter(pret, couch, "perso", "P")
    couch.arreter()
    r = pret("couchdb", "push", env=env(couch))
    assert r.code == 1 and "serveur injoignable" in r.err


# ---------------------------------------------------------------------------------------------- status
def test_status_montre_le_retard(pret, couch):
    d = par_projet({"projects": pret("couchdb", "status", "--format", "json", env=env(couch)).json()["projects"]})
    assert d["perso"]["last_push"] is None and d["perso"]["pending"] is None
    ajouter(pret, couch, "perso", "P")
    pousser(pret, couch, "perso")
    ajouter(pret, couch, "perso", "Q")
    d = par_projet({"projects": pret("couchdb", "status", "--format", "json", env=env(couch)).json()["projects"]})
    assert d["perso"]["pending"] == 1 and d["perso"]["last_push"]
    assert d["essai"]["pending"] is None
    texte = pret("couchdb", "status", "--format", "text", env=env(couch, COLUMNS="200")).sortie
    assert "Dernier envoi" in texte and "jamais" in texte            # travail-a jamais envoyé
    assert "présente (1 tâche(s))" in texte                         # le document de conception n'est pas compté


def test_point_de_reprise_ne_contient_pas_de_contenu(pret, couch):
    ajouter(pret, couch, "perso", "Titre secret")
    pousser(pret, couch)
    [fichier] = (pret.db_dir / "projects" / "perso").glob("couchdb_*.json")
    contenu = fichier.read_text(encoding="utf-8")
    assert "Titre secret" not in contenu and MDP_TODO not in contenu
    assert json.loads(contenu)["database"] == "todo-perso"
