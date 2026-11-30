"""Tombes des suppressions (`tombstones.json`) : la trace qui permettra à la synchronisation de propager une suppression."""
import json
import re
import time

from todo_cli import revision

FORMAT = "%Y-%m-%dT%H:%M:%S"


def tombes(todo, projet=None):
    dossier = todo.db_dir if projet is None else todo.db_dir / "projects" / projet
    fichier = dossier / "tombstones.json"
    return json.loads(fichier.read_text()) if fichier.exists() else {}


def ecrire_tombes(todo, contenu):
    (todo.db_dir / "tombstones.json").write_text(json.dumps(contenu))


# ---------------------------------------------------------------- création
def test_aucune_tombe_sans_suppression(todo):
    todo("add", "A")
    todo("done", todo.une("A")["id"])
    assert tombes(todo) == {}


def test_remove_laisse_une_tombe_posterieure_a_la_tache(todo):
    todo("add", "A")
    t = todo.une("A")
    assert todo("task", "remove", t["id"], "-y").code == 0
    tombe = tombes(todo)[t["id"]]
    assert tombe["rev"] == t["rev"] + 1 and tombe["maj"] > t["maj"] and tombe["origine"] == t["origine"]
    assert re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$", tombe["supprimee"])


def test_la_tombe_ne_contient_ni_titre_ni_contenu(todo):
    todo("add", "secret très privé", "--tag", "intime")
    todo("task", "remove", todo.une("secret très privé")["id"], "-y")
    texte = (todo.db_dir / "tombstones.json").read_text()
    assert "secret" not in texte and "intime" not in texte


def test_le_fichier_des_tombes_n_est_pas_sauvegarde(todo):
    todo("add", "A")
    ident = todo.une("A")["id"]
    todo("task", "remove", ident, "-y")
    sauvegardes = list((todo.db_dir / "backups").rglob("tombstones*"))
    assert sauvegardes == []


def test_supprimer_plusieurs_taches(todo):
    for titre in "ABC":
        todo("add", titre)
    ids = [todo.une(t)["id"] for t in "ABC"]
    todo("task", "remove", *[i[:8] for i in ids], "-y")
    assert set(tombes(todo)) == set(ids)


def test_une_entree_corrompue_supprimee_laisse_une_tombe(todo):
    todo.seed_brut(b"abcd1234-0000-0000-0000-000000000000", b"{pas du json")
    assert todo("task", "remove", "abcd1234", "-y").code == 0
    assert "abcd1234-0000-0000-0000-000000000000" in tombes(todo)


def test_annuler_une_tache_recurrente_laisse_une_tombe_pour_l_occurrence_creee(todo):
    todo("add", "R", "--repeat", "daily", "--due", "demain")
    ident = todo.une("R")["id"]
    todo("done", ident[:8])
    suivante = [t for t in todo.taches().values() if t["statut"] == "A FAIRE"][0]["id"]
    assert todo("task", "undone", ident[:8]).code == 0
    assert suivante in tombes(todo) and suivante not in todo.taches()


def test_purger_l_archive_laisse_des_tombes(todo):
    todo.seed({"cle": "vieille1", "titre": "Vieille", "statut": "TERMINE", "terminee": "2026-01-10 10:00"})
    todo("archive", "add")
    todo("archive", "purge", entree="y\n")
    assert "vieille1" in tombes(todo)


def test_deplacer_laisse_une_tombe_dans_le_projet_source(todo):
    todo("project", "create", "travail")
    todo("add", "A")
    ident = todo.une("A")["id"]
    todo("task", "move", ident[:8], "--to", "travail")
    assert ident in tombes(todo) and tombes(todo, "travail") == {}


def test_reset_laisse_une_tombe_par_tache(todo):
    todo("add", "A")
    todo("add", "B")
    ids = set(todo.taches())
    todo("admin", "reset", entree="y\n")
    assert set(tombes(todo)) == ids


def test_import_replace_supprime_les_taches_absentes_du_fichier(todo):
    todo("add", "A")
    todo("add", "B")
    ident_b = todo.une("B")["id"]
    export = todo("data", "export", "-").json()
    export["taches"] = [t for t in export["taches"] if t["titre"] == "A"]
    export["compteurs"]["taches"] = 1
    r = todo("data", "import", "-", "--replace", "-y", entree=json.dumps(export))
    assert r.code == 0
    assert set(tombes(todo)) == {ident_b}


# ---------------------------------------------------------------- undo / restore
def test_undo_d_un_remove_rend_la_tache_plus_recente_que_sa_tombe(todo):
    todo("add", "A")
    ident = todo.une("A")["id"]
    todo("task", "remove", ident, "-y")
    tombe = tombes(todo)[ident]
    assert todo("undo").code == 0
    t = todo.taches()[ident]
    assert revision.cle_ordre(t) > revision.cle_ordre(tombe)
    assert ident not in tombes(todo)             # la tombe n'a plus de raison d'être


def test_undo_d_un_ajout_laisse_une_tombe(todo):
    todo("add", "A")
    todo("add", "B")
    ident = todo.une("B")["id"]
    assert todo("undo").code == 0
    assert ident not in todo.taches() and ident in tombes(todo)


def test_restore_d_une_ancienne_sauvegarde_supprime_les_taches_apparues_depuis(todo):
    todo("add", "A")
    todo("add", "B")
    ident_b = todo.une("B")["id"]
    assert todo("admin", "restore", "2", "-y").code == 0
    assert ident_b not in todo.taches() and ident_b in tombes(todo)


def test_undo_ne_defait_pas_les_tombes(todo):
    todo("add", "A")
    todo("add", "B")
    ident_b = todo.une("B")["id"]
    todo("task", "remove", ident_b, "-y")
    todo("add", "C")
    todo("undo")                                  # annule l'ajout de C seulement
    assert ident_b in tombes(todo)


def test_la_tombe_l_emporte_sur_une_version_plus_ancienne_seulement():
    from todo_cli import tombes as t
    vieille = {"rev": 3, "origine": "a", "maj": "000000000000001.0000"}
    tombe = {"rev": 4, "origine": "a", "maj": "000000000000002.0000"}
    assert t.l_emporte_sur(tombe, vieille)
    assert not t.l_emporte_sur(vieille, tombe)
    assert not t.l_emporte_sur(tombe, tombe)


def test_une_tache_reecrite_apres_sa_suppression_redevient_vivante(todo):
    todo("project", "create", "travail")
    todo("add", "A")
    ident = todo.une("A")["id"]
    todo("task", "move", ident[:8], "--to", "travail")
    tombe = tombes(todo)[ident]
    todo("task", "move", ident[:8], "--to", "default", "-p", "travail")
    retour = todo.taches()[ident]
    assert revision.cle_ordre(retour) > revision.cle_ordre(tombe)


# ---------------------------------------------------------------- rétention
def vieille_tombe(jours, rev=2):
    date = time.strftime(FORMAT, time.localtime(time.time() - jours * 86400))
    return {"rev": rev, "origine": "x", "maj": "000000000000001.0000", "supprimee": date}


def test_les_tombes_expirees_sont_purgees_a_la_suppression_suivante(todo):
    ecrire_tombes(todo, {"vieille": vieille_tombe(100), "recente": vieille_tombe(10)})
    todo("add", "A")
    todo("task", "remove", todo.une("A")["id"], "-y")
    restantes = set(tombes(todo))
    assert "vieille" not in restantes and "recente" in restantes and len(restantes) == 2


def test_la_retention_se_regle_en_mois(todo):
    ecrire_tombes(todo, {"vieille": vieille_tombe(100)})
    todo("add", "A")
    todo("task", "remove", todo.une("A")["id"], "-y", env={"TODO_SYNC_TOMBSTONE_RETENTION": "6"})
    assert "vieille" in tombes(todo)


def test_retention_zero_ne_purge_jamais(todo):
    ecrire_tombes(todo, {"tres-vieille": vieille_tombe(5000)})
    todo("add", "A")
    todo("task", "remove", todo.une("A")["id"], "-y", env={"TODO_SYNC_TOMBSTONE_RETENTION": "0"})
    assert "tres-vieille" in tombes(todo)


def test_retention_par_defaut_3_mois(todo):
    r = todo("config", "get", "sync.tombstone_retention")
    assert r.out.strip() == "3"


# ---------------------------------------------------------------- fichier abîmé
def test_un_fichier_illisible_est_mis_de_cote_pas_ecrase(todo):
    (todo.db_dir / "tombstones.json").write_text("{pas du json")
    todo("add", "A")
    assert todo("task", "remove", todo.une("A")["id"], "-y").code == 0
    assert (todo.db_dir / "tombstones.json.corrompu").read_text() == "{pas du json"
    assert len(tombes(todo)) == 1


def test_les_entrees_invalides_sont_retirees_a_l_ecriture(todo):
    ecrire_tombes(todo, {"mauvaise": {"rev": "x"}, "bonne": vieille_tombe(1)})
    todo("add", "A")
    todo("task", "remove", todo.une("A")["id"], "-y")
    assert "mauvaise" not in tombes(todo) and "bonne" in tombes(todo)


def test_doctor_signale_un_fichier_de_tombes_illisible(todo):
    (todo.db_dir / "tombstones.json").write_text("[1, 2")
    r = todo("admin", "doctor", "--format", "json")
    assert "tombstones_unreadable" in r.out


def test_doctor_se_tait_sur_des_tombes_saines(todo):
    todo("add", "A")
    todo("task", "remove", todo.une("A")["id"], "-y")
    assert "tombstones_unreadable" not in todo("admin", "doctor", "--format", "json").out


def test_doctor_reconnait_le_reglage(todo):
    r = todo("admin", "doctor", env={"TODO_SYNC_TOMBSTONE_RETENTION": "6"})
    assert "unknown_env_var" not in r.out
