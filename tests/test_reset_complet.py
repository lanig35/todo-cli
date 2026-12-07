"""todo admin reset --full : remise à zéro complète, tout déplacé dans <stockage>/.reset/<date>/."""
import json
import os

from outils import jour


def peupler(todo):
    todo("add", "Alpha", "--due", jour(2))
    todo("add", "Beta")
    todo("done", todo.id_de("Beta"))
    todo("archive", "--all") if False else None
    todo("project", "create", "p2", "--description", "test")
    todo("-p", "p2", "add", "Gamma")
    todo("note", "add", todo.id_de("Alpha"), "une note")


def reset(todo, *options, entree="RESET\n"):
    return todo("admin", "reset", "--full", *options, entree=entree)


def dossiers_reset(todo):
    racine = todo.db_dir / ".reset"
    return sorted(racine.iterdir()) if racine.is_dir() else []


def test_remet_tout_a_zero_et_range_dans_reset(todo):
    peupler(todo)
    r = reset(todo)
    assert r.code == 0 and "remise à zéro" in r.sortie.lower()
    assert todo.taches() == {}
    assert "p2" not in todo("project", "list").sortie                       # projet supprimé
    (sauve,) = dossiers_reset(todo)
    assert (sauve / "default").is_dir() and (sauve / "p2").is_dir()        # récupérable
    assert any(n.startswith("todo_db") for n in os.listdir(sauve / "p2"))
    assert any(n.startswith("todo_history") for n in os.listdir(sauve / "default"))


def test_la_base_reste_utilisable_et_saine(todo):
    peupler(todo)
    reset(todo)
    assert todo("add", "Neuf").code == 0
    assert [t["titre"] for t in todo.taches().values()] == ["Neuf"]
    assert todo("task", "history", todo.id_de("Neuf")).code == 0            # historique reparti de la version 1
    assert todo("admin", "doctor").code == 0
    assert todo("project", "create", "p2").code == 0                        # le nom est de nouveau libre


def test_confirmation_obligatoire(todo):
    peupler(todo)
    for saisie in ("", "y\n", "reset\n", "non\n"):
        r = reset(todo, entree=saisie)
        assert "annulée" in r.sortie and todo.taches() != {}
    assert dossiers_reset(todo) == []


def test_yes_saute_la_confirmation(todo):
    peupler(todo)
    assert reset(todo, "-y", entree="").code == 0 and todo.taches() == {}


def test_garder_les_projets(todo):
    peupler(todo)
    assert reset(todo, "--keep-projects").code == 0
    assert "p2" in todo("project", "list").sortie
    assert todo("-p", "p2", "list", "--format", "json").json() == []
    assert "test" in todo("project", "list").sortie                         # description conservée


def test_efface_aussi_archive_et_pieces_jointes(todo):
    peupler(todo)
    todo("archive")
    piece = todo.dossier / "fichier.txt"
    piece.write_text("contenu")
    todo("attachment", "add", todo.id_de("Alpha"), str(piece))
    assert (todo.db_dir / "attachments").is_dir()
    reset(todo)
    assert not (todo.db_dir / "attachments").exists()
    (sauve,) = dossiers_reset(todo)
    assert (sauve / "default" / "attachments").is_dir()


def test_conserve_la_configuration_et_machine_id(todo):
    peupler(todo)
    todo("config", "set", "list.limit", "7")
    machine = (todo.db_dir / "machine_id").read_text() if (todo.db_dir / "machine_id").exists() else None
    reset(todo)
    assert todo("config", "get", "list.limit").sortie.strip().endswith("7")
    if machine is not None:
        assert (todo.db_dir / "machine_id").read_text() == machine


def test_le_journal_des_changements_signale_une_resynchronisation(todo):
    peupler(todo)
    reset(todo)
    lignes = [json.loads(ligne) for ligne in (todo.db_dir / "changes.jsonl").read_text().splitlines() if ligne.strip()]
    assert any(e.get("type") == "resync" for e in lignes)


def test_deux_remises_a_zero_de_suite(todo):
    peupler(todo)
    reset(todo)
    r = reset(todo)
    assert r.code == 0 and "déjà vide" in r.sortie
    assert len(dossiers_reset(todo)) == 1


def test_combinaisons_refusees(todo):
    assert todo("admin", "reset", "--keep-projects").code == 1
    assert todo("admin", "reset", "-y").code == 1
    assert todo("admin", "reset", "--full", "--include-archive", entree="RESET\n").code == 1


def test_reset_ordinaire_inchange(todo):
    peupler(todo)
    todo("admin", "reset", entree="y\n")
    assert todo.taches() == {} and "p2" in todo("project", "list").sortie
    assert dossiers_reset(todo) == []
