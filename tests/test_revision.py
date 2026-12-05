"""Révision des tâches (`rev`, `origine`, `maj`) : base de la synchronisation entre machines."""
import json
import os
import re
import stat
import sys

import pytest

from outils import RACINE, sans_revision
from todo_cli import revision

MOTIF_MAJ = re.compile(r"^\d{15}\.\d{4}$")


def version(todo, titre, *args):
    t = todo.une(titre)
    return t["rev"], t["origine"], t["maj"]


# ---------------------------------------------------------------- estampille
def test_une_tache_creee_a_la_revision_1(todo):
    todo("add", "A")
    t = todo.une("A")
    assert t["rev"] == 1 and MOTIF_MAJ.match(t["maj"])
    assert t["origine"] == (todo.db_dir / "machine_id").read_text().strip()


def test_l_identifiant_de_machine_est_cree_une_fois_en_0600(todo):
    todo("add", "A")
    fichier = todo.db_dir / "machine_id"
    assert stat.S_IMODE(fichier.stat().st_mode) == 0o600
    avant = fichier.read_text()
    todo("add", "B")
    assert fichier.read_text() == avant and todo.une("B")["origine"] == avant.strip()


def test_le_reglage_impose_l_identifiant(todo):
    r = todo("add", "A", env={"TODO_SYNC_MACHINE": "portable-1"})
    assert r.code == 0 and todo.une("A")["origine"] == "portable-1"
    assert not (todo.db_dir / "machine_id").exists()          # rien à créer : l'identifiant est réglé


def test_un_identifiant_invalide_est_ignore_avec_un_avertissement(todo):
    r = todo("add", "A", env={"TODO_SYNC_MACHINE": "Pas Valable!"})
    assert r.code == 0 and "invalide" in r.err
    assert todo.une("A")["origine"] == (todo.db_dir / "machine_id").read_text().strip()


@pytest.mark.parametrize("commande", [
    ("task", "edit", "{id}", "--title", "B"),
    ("done", "{id}"),
    ("task", "postpone", "{id}", "--to", "+2d"),
    ("task", "start", "{id}"),
    ("note", "add", "{id}", "une note"),
    ("step", "add", "{id}", "une étape"),
])
def test_chaque_ecriture_avance_la_revision(todo, commande):
    todo("add", "A")
    avant = todo.une("A")
    r = todo(*[c.replace("{id}", avant["id"]) for c in commande])
    assert r.code == 0, r.err
    apres = todo.taches()[avant["id"]]
    assert apres["rev"] == avant["rev"] + 1 and apres["maj"] > avant["maj"] and apres["origine"] == avant["origine"]


def test_une_lecture_ne_change_rien(todo):
    todo("add", "A")
    avant = todo.une("A")
    todo("list"), todo("show", avant["id"]), todo("next"), todo("report", "stats")
    assert todo.une("A") == avant


def test_une_ecriture_sans_effet_ne_change_pas_la_revision(todo):
    todo("add", "A")
    todo("done", todo.une("A")["id"])
    avant = todo.une("A")
    assert todo("done", avant["id"]).code == 0           # déjà terminée : rien à faire
    assert todo.une("A")["rev"] == avant["rev"]


def test_une_ancienne_tache_vaut_la_revision_0_puis_est_estampillee(todo):
    todo.seed({"cle": "aaaa1111", "titre": "Ancienne"})
    ancienne = todo.une("Ancienne")
    assert "rev" not in ancienne and "origine" not in ancienne and "maj" not in ancienne
    assert todo("task", "edit", "aaaa1111", "--prio", "high").code == 0
    assert todo.une("Ancienne")["rev"] == 1


def test_l_occurrence_suivante_d_une_recurrente_a_sa_propre_revision(todo):
    todo("add", "R", "--repeat", "daily", "--due", "demain")
    todo("done", todo.une("R")["id"])
    suivante = [t for t in todo.taches().values() if t["statut"] == "A FAIRE"][0]
    assert suivante["rev"] == 1


# ---------------------------------------------------------------- opérations qui déplacent ou restaurent
def test_archiver_et_recuperer_sont_de_nouvelles_versions(todo):
    todo("add", "A")
    ident = todo.une("A")["id"]
    todo("done", ident)
    avant = todo.une("A")["rev"]
    todo("archive", "add")
    archivee = todo("archive", "list", "--format", "json").json()[0]
    assert archivee["rev"] == avant + 1
    todo("archive", "restore", ident[:8])
    assert todo.une("A")["rev"] == avant + 2


def test_deplacer_vers_un_projet_est_une_nouvelle_version(todo):
    todo("project", "create", "travail")
    todo("add", "A")
    avant = todo.une("A")
    todo("task", "move", avant["id"][:8], "--to", "travail")
    apres = todo("show", avant["id"][:8], "-p", "travail", "--format", "json").json()
    assert apres["rev"] == avant["rev"] + 1 and apres["maj"] > avant["maj"]


def test_importer_une_tache_existante_la_remplace_par_une_version_plus_recente(todo):
    todo("add", "A")
    avant = todo.une("A")
    todo("task", "edit", avant["id"], "--title", "B")
    export = json.loads(todo("data", "export").out)
    export["taches"][0]["titre"] = "C"
    assert todo("data", "import", "-", "--update", entree=json.dumps(export)).code == 0
    apres = todo.taches()[avant["id"]]
    assert apres["titre"] == "C" and apres["rev"] == avant["rev"] + 2


def test_l_export_ne_contient_pas_la_revision(todo):
    todo("add", "A")
    t = json.loads(todo("data", "export").out)["taches"][0]
    assert not {"rev", "origine", "maj"} & set(t)


def test_undo_restaure_le_contenu_mais_avance_la_revision(todo):
    todo("add", "A")
    ident = todo.une("A")["id"]
    todo("task", "edit", ident, "--title", "B")
    avant_edit = todo.taches()[ident]
    assert todo("undo").code == 0
    restauree = todo.taches()[ident]
    assert restauree["titre"] == "A"
    assert restauree["rev"] > avant_edit["rev"] and restauree["maj"] > avant_edit["maj"]
    assert todo("undo").code == 0                         # le second undo rétablit : encore une version plus récente
    assert todo.taches()[ident]["titre"] == "B" and todo.taches()[ident]["rev"] > restauree["rev"]


def test_undo_ne_touche_pas_aux_taches_inchangees(todo):
    todo("add", "A"), todo("add", "B")
    b = todo.une("B")
    todo("task", "edit", todo.une("A")["id"], "--title", "A2")
    todo("undo")
    assert todo.une("B") == b


def test_restore_avance_la_revision_des_taches_modifiees(todo):
    todo("add", "A")
    ident = todo.une("A")["id"]
    todo("task", "edit", ident, "--title", "B")
    todo("task", "edit", ident, "--title", "C")
    apres_c = todo.taches()[ident]
    assert todo("admin", "restore", "3", "-y").code == 0      # sauvegarde la plus ancienne : la tâche vient d'être ajoutée
    t = todo.taches()[ident]
    assert t["titre"] == "A" and t["rev"] > apres_c["rev"]


def test_un_remove_puis_undo_donne_une_version_plus_recente(todo):
    todo("add", "A")
    ident = todo.une("A")["id"]
    avant = todo.taches()[ident]
    todo("task", "remove", ident, "-y")
    todo("undo")
    assert todo.taches()[ident]["rev"] > avant["rev"]


# ---------------------------------------------------------------- horloge hybride et ordre
def test_l_horloge_ne_recule_jamais(monkeypatch):
    monkeypatch.setattr(revision.time, "time_ns", lambda: 5_000_000_000 * 1_000_000)
    premiere = revision._horloge("")
    monkeypatch.setattr(revision.time, "time_ns", lambda: 1_000 * 1_000_000)      # l'horloge de la machine a reculé
    suivante = revision._horloge(premiere)
    encore = revision._horloge(suivante)
    assert premiere < suivante < encore and MOTIF_MAJ.match(encore)


def test_le_compteur_departage_deux_ecritures_dans_la_meme_milliseconde(monkeypatch):
    monkeypatch.setattr(revision.time, "time_ns", lambda: 7_000 * 1_000_000)
    a = revision._horloge("")
    b = revision._horloge(a)
    assert a == "000000000007000.0000" and b == "000000000007000.0001"


def test_estampiller_depasse_toutes_les_versions_connues(monkeypatch):
    monkeypatch.setenv("TODO_SYNC_MACHINE", "m1")
    revision.reinitialiser()
    distante = {"rev": 9, "origine": "m2", "maj": "999999999999999.0003"}
    t = revision.estampiller({"titre": "x", "rev": 2, "origine": "m1", "maj": "000000000000001.0000"}, distante)
    assert t["rev"] == 10 and t["origine"] == "m1" and t["maj"] > distante["maj"]
    revision.reinitialiser()


def test_cle_ordre_compare_horloge_puis_revision_puis_origine():
    a = {"rev": 1, "origine": "a", "maj": "000000000000002.0000"}
    b = {"rev": 5, "origine": "a", "maj": "000000000000001.0000"}
    assert revision.cle_ordre(a) > revision.cle_ordre(b)
    c = {"rev": 2, "origine": "a", "maj": "000000000000002.0000"}
    assert revision.cle_ordre(c) > revision.cle_ordre(a)
    d = {"rev": 2, "origine": "b", "maj": "000000000000002.0000"}
    assert revision.cle_ordre(d) > revision.cle_ordre(c)
    assert revision.cle_ordre({}) < revision.cle_ordre(b)


# ---------------------------------------------------------------- API : ETag
def test_l_etag_change_avec_la_revision(todo):
    todo("add", "A")
    t = todo.une("A")
    from todo_cli.serveur import etag_de
    assert etag_de(t) != etag_de({**t, "rev": t["rev"] + 1})


# ---------------------------------------------------------------- admin doctor
def test_doctor_signale_et_repare_une_revision_invalide(todo):
    todo.seed({"cle": "aaaa1111", "titre": "T"})
    import dbm
    with dbm.open(str(todo.db_dir / "todo_db"), "w") as db:
        brut = json.loads(db[b"aaaa1111"])
        brut.update(rev="trois", origine="MAJUSCULES", maj="hier")
        db[b"aaaa1111"] = json.dumps(brut)
    r = todo("admin", "doctor", "--format", "json")
    codes = {c["code"] for c in r.json()["constats"]}
    assert "invalid_revision" in codes
    assert todo("admin", "doctor", "--fix", "--yes").code in (0, 1)
    t = todo.une("T")
    assert t["rev"] == 1                                    # champs invalides retirés, puis tâche réécrite : estampillée
    assert "invalid_revision" not in {c["code"] for c in todo("admin", "doctor", "--format", "json").json()["constats"]}


def test_doctor_ne_signale_rien_sur_une_base_estampillee(todo):
    todo("add", "A")
    codes = {c["code"] for c in todo("admin", "doctor", "--format", "json").json()["constats"]}
    assert "invalid_revision" not in codes


# ---------------------------------------------------------------- garde-fou
def test_aucune_ecriture_de_tache_ne_contourne_le_point_d_entree():
    """Toute écriture d'une tâche DBM passe par `revision.ecrire` : sinon la révision ne serait pas à jour."""
    motif = re.compile(r"\b\w+\[[^\]]+\]\s*=\s*json\.dumps\(")
    fautes = []
    for chemin in sorted((RACINE / "todo_cli").glob("*.py")):
        if chemin.name in ("revision.py", "changements.py", "historique.py"):        # historique.py : sa propre base, pas celle des tâches
            continue
        for numero, ligne in enumerate(chemin.read_text(encoding="utf-8").splitlines(), 1):
            if motif.search(ligne) and "revision.ecrire" not in ligne:
                fautes.append(f"{chemin.name}:{numero}: {ligne.strip()}")
    # seule exception : la restauration recopie la révision d'une tâche inchangée (sauvegardes._reestampiller_apres_restauration)
    assert fautes == [f for f in fautes if f.startswith("sauvegardes.py:") and f.endswith("db[cle] = json.dumps(brut)")]
    assert len(fautes) <= 1
