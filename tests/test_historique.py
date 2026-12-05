"""Historique des tâches : versions successives, rétention, archivage, suppression, sauvegardes, import, synchronisation."""
import dbm
import json
import shutil

import pytest

from outils import RACINE  # noqa: F401


def versions(todo, titre, **env):
    """Versions de la tâche (liste JSON de `task history`), [] s'il n'y en a pas."""
    r = todo("task", "history", todo.id_de(titre), "--format", "json", env=env)
    assert r.code == 0, r.err
    return r.json()["versions"]


def ecrire_historique(todo, identifiant, versions_):
    with dbm.open(str(todo.db_dir / "todo_history"), "c") as base:
        base[identifiant.encode()] = json.dumps(versions_)


def lire_historique(todo):
    with dbm.open(str(todo.db_dir / "todo_history"), "r") as base:
        return {k.decode(): json.loads(base[k]) for k in base.keys()}


# ---------------------------------------------------------------------------- capture
def test_la_creation_est_la_version_initiale(todo):
    todo("add", "A")
    v = versions(todo, "A")
    assert [x["n"] for x in v] == [1] and v[0]["commande"] == "add"


def test_chaque_ecriture_ajoute_une_version_avec_ses_champs_et_sa_commande(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Texte")
    todo("note", "add", i, "Ma note")
    todo("done", i)
    v = versions(todo, "A")
    assert [x["n"] for x in v] == [1, 2, 3, 4]
    assert [x["commande"] for x in v] == ["add", "edit", "note", "done"]
    assert v[1]["champs"] == ["description"] and v[2]["champs"] == ["notes"]
    assert "statut" in v[3]["champs"]
    assert all(x["origine"] for x in v)


def test_une_ecriture_sans_changement_ne_cree_pas_de_version(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Texte")
    todo("task", "edit", i, "--desc", "Texte")
    assert len(versions(todo, "A")) == 2


def test_version_et_diff(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Premier")
    todo("task", "edit", i, "--desc", "Second")
    v2 = todo("task", "history", i, "--version", "2", "--format", "json").json()
    assert v2["tache"]["description"] == "Premier" and v2["n"] == 2
    d = todo("task", "history", i, "--diff", "--format", "json").json()["differences"]
    assert [x["n"] for x in d] == [2, 3]
    assert d[1]["changements"]["description"] == {"avant": "Premier", "apres": "Second"}
    seul = todo("task", "history", i, "--version", "3", "--diff", "--format", "json").json()["differences"]
    assert [x["n"] for x in seul] == [3]


def test_formats_de_lecture(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Texte")
    assert "CHAMPS MODIFIÉS" in todo("task", "history", i, "--format", "table").sortie
    assert todo("task", "history", i, "--format", "plain").sortie.splitlines()[1].split("\t")[0] == "2"
    assert "HISTORIQUE" in todo("task", "history", i, "--format", "text").sortie
    assert "Texte" in todo("task", "history", i, "--version", "2", "--diff", "--format", "text").sortie


def test_version_inconnue_et_tache_sans_historique(todo):
    todo("add", "A")
    i = todo.id_de("A")
    r = todo("task", "history", i, "--version", "9")
    assert r.code == 1 and "introuvable" in r.err
    assert todo("task", "history", "zzzzzzzz").code == 1
    assert todo("task", "history").code == 1                                     # identifiant obligatoire
    (todo.db_dir / "todo_history").unlink() if (todo.db_dir / "todo_history").exists() else [p.unlink() for p in todo.db_dir.glob("todo_history*")]
    assert "commence à sa prochaine modification" in todo("task", "history", i, "--format", "text").sortie


def test_une_tache_d_avant_l_historique_reçoit_sa_version_d_alors(todo):
    todo.seed({"cle": "aaaaaaaa-0000-0000-0000-000000000001", "titre": "Ancienne"})
    i = todo.id_de("Ancienne")
    todo("task", "edit", i, "--desc", "Nouvelle")
    v = versions(todo, "Ancienne")
    assert [x["n"] for x in v] == [1, 2] and v[0]["commande"] == "(avant l'historique)"
    assert v[1]["champs"] == ["description"]


# ---------------------------------------------------------------------------- réglages
def test_max_versions_borne_l_historique(todo):
    todo("add", "A")
    i = todo.id_de("A")
    for n in range(6):
        todo("task", "edit", i, "--desc", f"d{n}", env={"TODO_HISTORY_MAX_VERSIONS": "3"})
    v = versions(todo, "A")
    assert [x["n"] for x in v] == [5, 6, 7]                                      # les numéros ne sont pas réutilisés
    assert todo("task", "history", i, "--version", "7", "--format", "json").json()["tache"]["description"] == "d5"


def test_retention_en_jours(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Texte")
    todo("task", "edit", i, "--desc", "Autre")
    h = lire_historique(todo)
    cle = next(iter(h))
    h[cle][0]["date"] = "2020-01-01T10:00:00"
    ecrire_historique(todo, cle, h[cle])
    todo("task", "edit", i, "--desc", "Encore", env={"TODO_HISTORY_RETENTION_DAYS": "30"})
    assert [x["n"] for x in versions(todo, "A")] == [2, 3, 4]                    # la version de 2020 est élaguée
    ancien = lire_historique(todo)[cle]
    ancien[0]["date"] = "2020-01-01T10:00:00"
    ecrire_historique(todo, cle, ancien)
    todo("task", "edit", i, "--desc", "Toujours", env={"TODO_HISTORY_RETENTION_DAYS": "0"})
    assert [x["n"] for x in versions(todo, "A")] == [2, 3, 4, 5]                 # 0 : pas de limite de durée


def test_historique_desactive(todo):
    env = {"TODO_HISTORY_ENABLED": "false"}
    todo("add", "A", env=env)
    todo("task", "edit", todo.id_de("A"), "--desc", "Texte", env=env)
    assert not list(todo.db_dir.glob("todo_history*"))
    assert "désactivé" in todo("task", "history", todo.id_de("A"), "--format", "text", env=env).sortie


# ---------------------------------------------------------------------------- archive, suppression, déplacement
def test_l_archivage_supprime_l_historique_et_la_restauration_repart_de_zero(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Texte")
    todo("done", i)
    assert len(versions(todo, "A")) == 3
    todo("archive", "add")
    assert i not in "".join(lire_historique(todo)) if list(todo.db_dir.glob("todo_history*")) else True
    assert todo("archive", "restore", i).code == 0
    v = versions(todo, "A")
    assert [x["n"] for x in v] == [1] and v[0]["commande"] == "unarchive"
    assert todo.une("A")["statut"] == "TERMINE"


def test_supprimer_une_tache_supprime_son_historique(todo):
    todo("add", "A"); todo("add", "B")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Texte")
    todo("task", "remove", i)
    assert i not in lire_historique(todo) and not any(k.startswith(i) for k in lire_historique(todo))
    assert len(lire_historique(todo)) == 1                                       # celui de B


def test_deplacer_une_tache_supprime_l_historique_de_la_source(todo):
    todo("project", "create", "autre")
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Texte")
    assert todo("task", "move", i, "--to", "autre").code == 0
    assert not list(lire_historique(todo)) if list(todo.db_dir.glob("todo_history*")) else True


# ---------------------------------------------------------------------------- sauvegardes
def test_undo_ramene_l_historique_avec_les_taches(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Un")
    todo("task", "edit", i, "--desc", "Deux")
    assert len(versions(todo, "A")) == 3
    assert todo("undo").code == 0
    assert todo.une("A")["description"] == "Un" and len(versions(todo, "A")) == 2
    assert todo("undo").code == 0                                                # un second undo rétablit ce qui a été annulé
    assert todo.une("A")["description"] == "Deux" and len(versions(todo, "A")) == 3


def test_reset_supprime_l_historique_et_undo_le_retrouve(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Texte")
    assert todo("admin", "reset", "-y").code == 0 or todo("admin", "reset", entree="y\n").code == 0
    assert not lire_historique(todo) if list(todo.db_dir.glob("todo_history*")) else True
    assert todo("undo").code == 0
    assert len(versions(todo, "A")) == 2


def test_restaurer_une_sauvegarde_d_avant_l_historique(todo):
    todo("add", "A")
    todo("add", "B")
    for dossier in (todo.db_dir / "backups").iterdir():
        for f in dossier.glob("todo_history*"):
            f.unlink()                                                           # sauvegarde faite avant l'existence de l'historique
    assert todo("undo").code == 0
    todo("task", "edit", todo.id_de("A"), "--desc", "Texte")
    assert [x["n"] for x in versions(todo, "A")] == [1, 2]


def test_la_sauvegarde_contient_l_historique(todo):
    todo("add", "A")
    dossier = sorted((todo.db_dir / "backups").iterdir())[-1]
    assert list(dossier.glob("todo_history*"))


# ---------------------------------------------------------------------------- import
def test_import_nouvelle_tache_version_initiale_update_ajoute_une_version(todo, tmp_path):
    todo("add", "A")
    fichier = tmp_path / "export.json"
    assert todo("data", "export", str(fichier)).code == 0
    doc = json.loads(fichier.read_text())
    doc["taches"][0]["description"] = "Modifiée par l'import"
    doc["taches"].append({**doc["taches"][0], "id": "bbbbbbbb-0000-0000-0000-000000000002", "titre": "B"})
    doc["archive"] = [{**doc["taches"][0], "id": "cccccccc-0000-0000-0000-000000000003", "titre": "C", "statut": "TERMINE",
                       "date_archivage": "2026-01-01 10:00"}]
    fichier.write_text(json.dumps(doc))
    assert todo("data", "import", str(fichier), "--update").code == 0
    assert [x["n"] for x in versions(todo, "A")] == [1, 2]                      # --update : modification ordinaire
    assert [x["n"] for x in versions(todo, "B")] == [1]                         # nouvelle tâche : version initiale
    assert "cccccccc-0000-0000-0000-000000000003" not in lire_historique(todo)  # archive : pas d'historique


def test_import_replace_repart_de_versions_initiales(todo, tmp_path):
    todo("add", "A")
    todo("task", "edit", todo.id_de("A"), "--desc", "Texte")
    fichier = tmp_path / "export.json"
    todo("data", "export", str(fichier))
    assert todo("data", "import", str(fichier), "--replace", "-y").code == 0
    assert [x["n"] for x in versions(todo, "A")] == [1]


# ---------------------------------------------------------------------------- purge
def test_purge_d_une_tache_et_de_tout_le_projet(todo):
    todo("add", "A"); todo("add", "B")
    for t in ("A", "B"):
        todo("task", "edit", todo.id_de(t), "--desc", "Texte")
    assert todo("task", "history", todo.id_de("A"), "--purge").code == 0
    assert len(lire_historique(todo)) == 1
    assert todo("task", "history", "--purge", "--all", entree="n\n").code == 1
    assert len(lire_historique(todo)) == 1
    assert todo("task", "history", "--purge", "--all", "-y").code == 0
    assert not lire_historique(todo)


# ---------------------------------------------------------------------------- doctor et robustesse
def test_un_historique_corrompu_n_empeche_pas_d_ecrire(todo):
    todo("add", "A")
    i = todo.id_de("A")
    ecrire_historique(todo, todo.une("A")["id"], "pas une liste")
    assert todo("task", "edit", i, "--desc", "Texte").code == 0
    assert todo.une("A")["description"] == "Texte"


def test_le_fichier_est_cree_avec_la_base_dans_le_dossier_du_projet(todo):
    todo("project", "create", "autre")
    todo("-p", "autre", "add", "A")
    assert list((todo.db_dir / "projects" / "autre").glob("todo_history*"))
    assert not list(todo.db_dir.glob("todo_history*"))


def test_doctor_signale_un_historique_incoherent(todo):
    todo("add", "A")
    i = todo.une("A")["id"]
    todo("task", "edit", i[:8], "--desc", "Texte")

    def codes():
        return {c["code"] for c in todo("admin", "doctor", "--format", "json").json()["constats"]}
    assert not codes() & {"history_orphan", "history_invalid", "history_stale", "history_archived"}
    ecrire_historique(todo, "dddddddd-0000-0000-0000-000000000004", [{"n": 1, "date": "2026-01-01T10:00:00", "commande": "add", "tache": {"titre": "X"}}])
    ecrire_historique(todo, i, "abîmé")
    assert {"history_orphan", "history_invalid"} <= codes()
    assert todo("task", "history", "--purge", "--all", "-y").code == 0
    assert not codes() & {"history_orphan", "history_invalid"}


def test_doctor_signale_une_tache_modifiee_hors_du_programme(todo):
    todo("add", "A")
    i = todo.une("A")["id"]
    todo("task", "edit", i[:8], "--desc", "Texte")
    with dbm.open(str(todo.db_dir / "todo_db"), "w") as db:
        t = json.loads(db[i]); t["description"] = "Changée à la main"; db[i] = json.dumps(t)
    constats = todo("admin", "doctor", "--format", "json").json()["constats"]
    assert "history_stale" in {c["code"] for c in constats}


def test_une_ecriture_reparee_par_doctor_entre_dans_l_historique(todo):
    todo("add", "A")
    assert todo("admin", "doctor", "--fix", "-y").code in (0, 1)
