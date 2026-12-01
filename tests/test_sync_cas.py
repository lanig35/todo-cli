"""Synchronisation, cas particuliers : récurrences, `undo` propagé, garde-fou de `reset` / `import --replace` sur un projet synchronisé."""
import uuid

import pytest

from test_sync_pull import JETON, paire, tombes  # noqa: F401
from test_sync_push import pousse, synchro_initiale
from todo_cli import taches


def sync_complet(paire):
    r = paire.loc("sync", "--pull", "--push", paire.url, "--format", "json", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 0, r.err
    return r.json()


def ouvertes(todo, titre):
    return [t for t in todo.par_titre(titre) if t["statut"] == "A FAIRE"]


# ---------------------------------------------------------------- récurrences
def test_l_identifiant_de_l_occurrence_suivante_est_deterministe():
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    assert taches.id_occurrence_suivante(a) == taches.id_occurrence_suivante(a) != taches.id_occurrence_suivante(b)
    assert str(uuid.UUID(taches.id_occurrence_suivante(a))) == taches.id_occurrence_suivante(a)


def test_terminer_puis_annuler_puis_terminer_recree_la_meme_occurrence(todo):
    todo("add", "R", "--due", "2099-01-01", "--repeat", "1w")
    ident = todo.id_de("R")
    todo("task", "done", ident)
    premiere = [t for t in todo.taches().values() if t["statut"] == "A FAIRE"][0]["id"]
    assert premiere == taches.id_occurrence_suivante(todo.une("R", "TERMINE")["id"])
    assert todo("task", "undone", ident).code == 0
    todo("task", "done", ident)
    assert [t["id"] for t in todo.taches().values() if t["statut"] == "A FAIRE"] == [premiere]


def test_deux_machines_qui_terminent_la_meme_tache_recurrente_ne_creent_qu_une_occurrence(paire):
    paire.ref("add", "R", "--due", "2099-01-01", "--repeat", "1w")
    paire.bilan()
    ident = paire.ref.une("R")["id"]
    paire.ref("task", "done", ident[:8])
    paire.loc("task", "done", ident[:8])
    sync_complet(paire)
    sync_complet(paire)
    for machine in (paire.ref, paire.loc):
        assert len(ouvertes(machine, "R")) == 1, machine.taches()
    assert {t["id"] for t in ouvertes(paire.ref, "R")} == {t["id"] for t in ouvertes(paire.loc, "R")}
    assert paire.ref.taches() == paire.loc.taches()


def test_terminer_ici_une_tache_dont_l_occurrence_a_deja_ete_recue_ne_la_double_pas(paire):
    paire.ref("add", "R", "--due", "2099-01-01", "--repeat", "1w")
    paire.bilan()
    ident = paire.ref.une("R")["id"]
    paire.ref("task", "done", ident[:8])
    suivante = ouvertes(paire.ref, "R")[0]["id"]
    # la machine locale reçoit d'abord l'occurrence, puis termine à son tour (sa copie de la tâche est encore ouverte)
    paire.loc("add", "autre")
    sync_complet(paire)
    assert any(t["id"] == suivante for t in paire.loc.taches().values())
    paire.loc("task", "undone", ident[:8])        # reprend la tâche d'origine « à faire » (supprime l'occurrence reçue)
    paire.loc("task", "done", ident[:8])
    assert [t["id"] for t in ouvertes(paire.loc, "R")] == [suivante]


# ---------------------------------------------------------------- undo propagé comme une modification ordinaire
def test_un_undo_local_apres_un_envoi_est_envoye_comme_une_modification(paire):
    synchro_initiale(paire, "A")
    ident = paire.loc.une("A")["id"]
    paire.loc("task", "edit", ident[:8], "--title", "A2")
    pousse(paire)
    assert paire.ref.une("A2")
    assert paire.loc("undo").code == 0
    b = pousse(paire)
    assert b["envoyees"] == 1 and b["mises_a_jour"] == 1 and b["ecrasees"] == []
    assert paire.ref.une("A")["id"] == ident and paire.ref.par_titre("A2") == []
    assert paire.ref.taches() == paire.loc.taches()


def test_annuler_une_suppression_deja_envoyee_ressuscite_la_tache_a_la_reference(paire):
    synchro_initiale(paire, "A")
    ident = paire.loc.une("A")["id"]
    paire.loc("task", "remove", ident[:8], "-y")
    b = pousse(paire)
    assert b["supprimees"] == 1 and paire.ref.taches() == {}
    assert paire.loc("undo").code == 0
    b = pousse(paire)
    assert b["envoyees"] == 1 and paire.ref.une("A")["id"] == ident
    assert ident not in tombes(paire.loc)


def test_un_undo_apres_un_pull_ne_se_fait_pas_ecraser_en_silence(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    paire.ref("task", "edit", ident[:8], "--title", "A2")
    paire.bilan()
    assert paire.loc("undo").code == 0                   # revient à « A » ici, version plus récente que celle de la référence
    b = pousse(paire)
    assert b["mises_a_jour"] == 1 and paire.ref.une("A")["id"] == ident


# ---------------------------------------------------------------- garde-fou
def projet_synchronise(paire, *titres):
    for t in titres:
        paire.loc("add", t)
    pousse(paire)


def test_reset_sur_un_projet_synchronise_demande_le_nom_du_projet(paire):
    projet_synchronise(paire, "A", "B")
    r = paire.loc("admin", "reset", entree="y\ndefault\n")
    assert r.code == 0 and "Ce projet est synchronisé" in r.out and "2 suppression(s)" in r.out and paire.url in r.out
    assert paire.loc.taches() == {}


def test_reset_sur_un_projet_synchronise_annule_si_le_nom_est_faux(paire):
    projet_synchronise(paire, "A")
    r = paire.loc("admin", "reset", entree="y\nnon\n")
    assert "Opération annulée" in r.out and len(paire.loc.taches()) == 1


def test_reset_sur_un_projet_non_synchronise_ne_demande_que_y(todo):
    todo("add", "A")
    r = todo("admin", "reset", entree="y\n")
    assert r.code == 0 and "synchronisé" not in r.out and todo.taches() == {}


def test_les_suppressions_d_un_reset_confirme_se_propagent_au_push(paire):
    projet_synchronise(paire, "A")
    paire.loc("admin", "reset", entree="y\ndefault\n")
    b = pousse(paire)
    assert b["supprimees"] == 1 and paire.ref.taches() == {}


@pytest.fixture
def fichier(paire, tmp_path):
    paire.loc("add", "neuf")
    cible = tmp_path / "export.json"
    assert paire.loc("data", "export", str(cible)).code == 0
    paire.loc("task", "remove", paire.loc.id_de("neuf"), "-y")
    return cible


def test_import_replace_avec_y_est_refuse_sur_un_projet_synchronise(paire, fichier):
    projet_synchronise(paire, "A")
    r = paire.loc("data", "import", str(fichier), "--replace", "-y")
    assert r.code == 1 and "--propagate" in r.err
    assert [t["titre"] for t in paire.loc.taches().values()] == ["A"]


def test_import_replace_avec_y_et_propagate_passe(paire, fichier):
    projet_synchronise(paire, "A")
    r = paire.loc("data", "import", str(fichier), "--replace", "-y", "--propagate")
    assert r.code == 0 and "Ce projet est synchronisé" in r.out
    assert [t["titre"] for t in paire.loc.taches().values()] == ["neuf"]
    b = pousse(paire)
    assert b["supprimees"] == 1 and [t["titre"] for t in paire.ref.taches().values()] == ["neuf"]


def test_import_replace_interactif_demande_le_nom_du_projet(paire, fichier):
    projet_synchronise(paire, "A")
    r = paire.loc("data", "import", str(fichier), "--replace", entree="y\nnon\n")
    assert "Opération annulée" in r.out and [t["titre"] for t in paire.loc.taches().values()] == ["A"]
    r = paire.loc("data", "import", str(fichier), "--replace", entree="y\ndefault\n")
    assert r.code == 0 and [t["titre"] for t in paire.loc.taches().values()] == ["neuf"]


def test_import_replace_sur_un_projet_non_synchronise_est_inchange(todo, tmp_path):
    todo("add", "neuf")
    cible = tmp_path / "e.json"
    todo("data", "export", str(cible))
    todo("add", "A")
    r = todo("data", "import", str(cible), "--replace", "-y")
    assert r.code == 0 and "synchronisé" not in r.out


def test_import_replace_simulation_ne_demande_rien_sur_un_projet_synchronise(paire, fichier):
    projet_synchronise(paire, "A")
    r = paire.loc("data", "import", str(fichier), "--replace", "--dry-run")
    assert r.code == 0 and "Ce projet est synchronisé" not in r.out


# ---------------------------------------------------------------- flux : l'occurrence suivante est annoncée
def test_terminer_une_tache_recurrente_annonce_l_occurrence_suivante_dans_le_flux(paire):
    paire.ref("add", "R", "--due", "2099-01-01", "--repeat", "1w")
    ident = paire.ref.une("R")["id"]
    depuis = paire.client().changements("now")["last_seq"]
    paire.ref("task", "done", ident[:8])
    suivante = ouvertes(paire.ref, "R")[0]["id"]
    r = paire.client().changements(depuis, include_docs="true")
    par_id = {e["id"]: e for e in r["results"]}
    assert par_id[ident]["type"] == "done" and par_id[suivante]["type"] == "add" and par_id[suivante]["task"]["titre"] == "R"


def test_le_pull_incremental_recupere_l_occurrence_creee_par_la_reference(paire):
    paire.ref("add", "R", "--due", "2099-01-01", "--repeat", "1w")
    paire.bilan()
    ident = paire.ref.une("R")["id"]
    paire.ref("task", "done", ident[:8])
    b = paire.bilan()
    assert not b["lecture_complete"] and b["ajoutees"] == 1 and b["mises_a_jour"] == 1
    assert paire.loc.taches() == paire.ref.taches()
