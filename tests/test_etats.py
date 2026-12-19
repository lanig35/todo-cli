"""États fins des tâches (4.60.0) : pause, resume, cancel, champ `etat`, transitions, délai hors suspension, archivage, rapports."""
import json
from datetime import datetime

import pytest

from outils import jour
from todo_cli import etats


@pytest.fixture
def trois(todo):
    todo("add", "Rapport", "--tags", "pro")
    todo("add", "Courses")
    todo("add", "Arroser", "--repeat", "weekly", "--due", "today")
    return todo, todo.id_de("Rapport"), todo.id_de("Courses"), todo.id_de("Arroser")


def etat(todo, titre):
    return todo.une(titre)["etat"]


# ------------------------------------------------------------------ cycle nominal
def test_cycle_start_pause_resume_done(trois):
    todo, a, _, _ = trois
    assert etat(todo, "Rapport") == "todo"
    assert todo("task", "start", a).code == 0 and etat(todo, "Rapport") == "doing"
    r = todo("task", "pause", a, "-m", "attente client")
    assert r.code == 0 and "suspendue" in r.sortie
    t = todo.une("Rapport")
    assert t["etat"] == "paused" and t["statut"] == "A FAIRE" and t["demarree"]
    assert t["notes"][-1]["action"] == "pause" and t["notes"][-1]["texte"] == "attente client"
    assert todo("task", "resume", a).code == 0 and etat(todo, "Rapport") == "doing"
    assert todo("done", a).code == 0
    t = todo.une("Rapport")
    assert t["etat"] == "done" and t["statut"] == "TERMINE"
    assert [(x["de"], x["vers"]) for x in t["transitions"]] == [("todo", "doing"), ("doing", "paused"), ("paused", "doing"), ("doing", "done")]


def test_cancel_ferme_la_tache_avec_un_motif(trois):
    todo, _, b, _ = trois
    r = todo("task", "cancel", b, "--reason", "plus utile")
    assert r.code == 0 and "annulée" in r.sortie
    t = todo.une("Courses")
    assert t["etat"] == "cancelled" and t["statut"] == "TERMINE" and t["date_terminee"]
    assert t["notes"][-1]["action"] == "cancel" and t["notes"][-1]["texte"] == "plus utile"


def test_undone_rouvre_une_annulee(trois):
    todo, _, b, _ = trois
    todo("task", "cancel", b)
    assert todo("task", "undone", b).code == 0
    t = todo.une("Courses")
    assert t["etat"] == "todo" and t["statut"] == "A FAIRE" and t["date_terminee"] is None


# ------------------------------------------------------------------ transitions refusées ou sans effet
def test_pause_refusee_hors_de_en_cours(trois):
    todo, a, _, _ = trois
    r = todo("task", "pause", a)
    assert r.code == 1 and "n'est pas en cours" in r.texte


def test_resume_refuse_une_tache_pas_suspendue(trois):
    todo, a, _, _ = trois
    r = todo("task", "resume", a)
    assert r.code == 1 and "n'est pas suspendue" in r.texte


def test_pause_deux_fois_sans_erreur(trois):
    todo, a, _, _ = trois
    todo("task", "start", a)
    todo("task", "pause", a)
    r = todo("task", "pause", a)
    assert r.code == 0 and "déjà suspendue" in r.sortie


def test_start_d_une_suspendue_la_reprend_et_garde_le_demarrage(trois):
    todo, a, _, _ = trois
    todo("task", "start", a, "--at", "hier 9:00")
    todo("task", "pause", a)
    r = todo("task", "start", a)
    t = todo.une("Rapport")
    assert r.code == 0 and "reprise" in r.sortie and t["etat"] == "doing" and t["demarree"] == jour(-1) + " 09:00"


def test_done_refuse_une_annulee(trois):
    todo, a, _, _ = trois
    todo("task", "cancel", a)
    r = todo("done", a)
    assert r.code == 1 and "annulée" in r.texte and etat(todo, "Rapport") == "cancelled"


def test_cancel_refuse_une_terminee(trois):
    todo, a, _, _ = trois
    todo("done", a)
    r = todo("task", "cancel", a)
    assert r.code == 1 and "terminée" in r.texte and etat(todo, "Rapport") == "done"


def test_unstart_d_une_suspendue_la_remet_a_faire(trois):
    todo, a, _, _ = trois
    todo("task", "start", a)
    todo("task", "pause", a)
    assert todo("task", "unstart", a).code == 0
    t = todo.une("Rapport")
    assert t["etat"] == "todo" and t["demarree"] is None


# ------------------------------------------------------------------ dépendances et récurrence
def test_une_annulee_debloque_ses_dependantes(trois):
    todo, a, b, _ = trois
    todo("task", "edit", b, "--after", a)
    assert todo.une("Courses")["bloquee_par"]
    todo("task", "cancel", a)
    assert todo.une("Courses")["bloquee_par"] == []


def test_annuler_une_recurrente_arrete_la_serie(trois):
    todo, _, _, c = trois
    r = todo("task", "cancel", c)
    assert r.code == 0 and "la série s'arrête" in r.sortie
    assert len(todo.par_titre("Arroser")) == 1 and etat(todo, "Arroser") == "cancelled"


def test_terminer_une_recurrente_garde_la_serie(trois):
    todo, _, _, c = trois
    todo("done", c)
    assert sorted(t["etat"] for t in todo.par_titre("Arroser")) == ["done", "todo"]


# ------------------------------------------------------------------ filtres et colonnes
def test_filtre_state_et_colonne(trois):
    todo, a, b, _ = trois
    todo("task", "start", a)
    todo("task", "pause", a)
    todo("task", "cancel", b)
    lignes = [l.split("\t")[1:] for l in todo("list", "--state", "paused,cancelled", "--columns", "title,state,status",
                                              "--format", "plain").sortie.splitlines()]
    assert sorted(lignes) == [["Courses", "cancelled", "done"], ["Rapport", "paused", "todo"]]
    assert todo("list", "--state", "bidule").code == 2


def test_started_ne_retient_plus_les_suspendues(trois):
    todo, a, b, _ = trois
    todo("task", "start", a, b)
    todo("task", "pause", a)
    ids = [t["id"][:8] for t in todo("list", "--started", "--format", "json").json()]
    assert ids == [b]


def test_pause_par_filtre_ne_vise_que_les_en_cours(trois):
    todo, a, b, _ = trois
    todo("task", "start", a)
    r = todo("task", "pause", "--all", "-y")
    assert r.code == 0 and etat(todo, "Rapport") == "paused" and etat(todo, "Courses") == "todo"


# ------------------------------------------------------------------ compatibilité (tâches d'avant 4.60.0, machines pas à jour)
def test_etat_deduit_des_taches_anciennes(todo):
    todo.seed(dict(cle="aaaa0001-0", titre="Vieille faite", statut="TERMINE", terminee="2026-01-02 10:00"),
              dict(cle="aaaa0002-0", titre="Vieille démarrée", demarree="2026-01-02 09:00"),
              dict(cle="aaaa0003-0", titre="Vieille à faire"))
    assert etat(todo, "Vieille faite") == "done"
    assert etat(todo, "Vieille démarrée") == "doing"
    assert etat(todo, "Vieille à faire") == "todo"


@pytest.mark.parametrize("brut, attendu", [
    ({"statut": "TERMINE", "etat": "paused"}, "done"),                      # terminée par une version ancienne
    ({"statut": "A FAIRE", "etat": "cancelled"}, "todo"),                   # rouverte par une version ancienne
    ({"statut": "A FAIRE", "etat": "paused", "demarree": None}, "todo"),    # unstart d'une version ancienne
    ({"statut": "A FAIRE", "etat": "todo", "demarree": "2026-01-02 09:00"}, "doing"),   # start d'une version ancienne
    ({"statut": "A FAIRE", "etat": "paused", "demarree": "2026-01-02 09:00"}, "paused"),
    ({"statut": "TERMINE", "etat": "cancelled"}, "cancelled"),
    ({"statut": "A FAIRE", "etat": "bidule"}, "todo"),
])
def test_deduire_le_statut_fait_foi(brut, attendu):
    assert etats.deduire(brut) == attendu


def test_doctor_repare_un_etat_incoherent(todo):
    with __import__("dbm").open(str(todo.db_dir / "todo_db"), "c") as db:
        db["bbbb0001-0"] = json.dumps({"titre": "Incohérente", "statut": "TERMINE", "etat": "paused", "date_terminee": "2026-01-02 10:00"})
    r = todo("admin", "doctor", "--format", "json")
    assert "inconsistent_state" in r.sortie
    todo("admin", "doctor", "--fix", "-y")
    with __import__("dbm").open(str(todo.db_dir / "todo_db"), "r") as db:
        assert json.loads(db["bbbb0001-0"])["etat"] == "done"


def test_export_import_gardent_etat_et_transitions(trois, tmp_path):
    todo, a, b, _ = trois
    todo("task", "start", a)
    todo("task", "pause", a)
    todo("task", "cancel", b)
    fichier = tmp_path / "export.json"
    assert todo("data", "export", str(fichier)).code == 0
    contenu = json.loads(fichier.read_text(encoding="utf-8"))
    par_titre = {t["titre"]: t for t in contenu["taches"]}
    assert par_titre["Rapport"]["etat"] == "paused" and len(par_titre["Rapport"]["transitions"]) == 2
    assert par_titre["Courses"]["etat"] == "cancelled"
    todo("admin", "reset", "-y")
    assert todo("data", "import", str(fichier)).code == 0
    assert etat(todo, "Rapport") == "paused" and etat(todo, "Courses") == "cancelled"


# ------------------------------------------------------------------ délai hors suspension
def test_delai_hors_suspension():
    t = {"statut": "TERMINE", "etat": "done", "demarree": "2026-12-01 09:00", "date_terminee": "2026-12-12 09:00",
         "transitions": [{"instant": "2026-12-01 09:00", "de": "todo", "vers": "doing"},
                         {"instant": "2026-12-03 09:00", "de": "doing", "vers": "paused"},
                         {"instant": "2026-12-10 09:00", "de": "paused", "vers": "doing"},
                         {"instant": "2026-12-12 09:00", "de": "doing", "vers": "done"}]}
    assert etats.delai(t) == (4 * 1440, 7 * 1440)


def test_delai_d_une_suspendue_compte_jusqu_a_maintenant():
    t = {"statut": "A FAIRE", "etat": "paused", "demarree": "2026-12-01 09:00",
         "transitions": [{"instant": "2026-12-01 09:00", "de": "todo", "vers": "doing"},
                         {"instant": "2026-12-02 09:00", "de": "doing", "vers": "paused"}]}
    assert etats.delai(t, datetime(2026, 12, 5, 9, 0)) == (1440, 3 * 1440)


def test_delai_sans_transitions_est_le_delai_brut():
    t = {"statut": "TERMINE", "demarree": "2026-12-01 09:00", "date_terminee": "2026-12-01 11:30"}
    assert etats.delai(t) == (150, 0)


def test_report_cycle_ne_compte_ni_la_suspension_ni_les_annulees(todo):
    transitions = [{"instant": "2026-12-01 09:00", "de": "todo", "vers": "doing"},
                   {"instant": "2026-12-01 10:00", "de": "doing", "vers": "paused"},
                   {"instant": "2026-12-01 12:00", "de": "paused", "vers": "doing"},
                   {"instant": "2026-12-01 13:00", "de": "doing", "vers": "done"}]
    with __import__("dbm").open(str(todo.db_dir / "todo_db"), "c") as db:
        db["cccc0001-0"] = json.dumps({"titre": "Faite", "statut": "TERMINE", "etat": "done", "demarree": "2026-12-01 09:00",
                                       "date_terminee": "2026-12-01 13:00", "transitions": transitions})
        db["cccc0002-0"] = json.dumps({"titre": "Annulée", "statut": "TERMINE", "etat": "cancelled", "demarree": "2026-12-01 09:00",
                                       "date_terminee": "2026-12-01 18:00"})
    r = todo("report", "cycle", "--since", "2026-11-30", "--until", "2026-12-02", "--format", "json").json()
    assert r["mesurees"] == 1 and r["taches"][0]["delai_minutes"] == 120 and r["taches"][0]["suspendu_minutes"] == 120


# ------------------------------------------------------------------ archivage, rapports, statistiques, agenda
def test_archive_prend_les_annulees(trois):
    todo, a, b, _ = trois
    todo("task", "cancel", a)
    todo("done", b)
    r = todo("archive", "add")
    assert r.code == 0 and "2 tâche(s) archivée(s)" in r.sortie
    lignes = [l.split("\t")[1:] for l in todo("archive", "list", "--state", "cancelled", "--format", "plain",
                                              "--columns", "title").sortie.splitlines()]
    assert lignes == [["Rapport"]]


def test_report_done_separe_terminees_et_annulees(trois):
    todo, a, b, _ = trois
    todo("task", "cancel", a)
    todo("done", b)
    faites = todo("report", "done", "--format", "json").json()
    annulees = todo("report", "done", "--cancelled", "--format", "json").json()
    assert [t["titre"] for j in faites["jours"] for t in j["taches"]] == ["Courses"]
    assert [t["titre"] for j in annulees["jours"] for t in j["taches"]] == ["Rapport"]


def test_report_paused(trois):
    todo, a, b, _ = trois
    todo("task", "start", a, b)
    todo("task", "pause", a, "-m", "attente pièce")
    r = todo("report", "paused", "--format", "json").json()
    assert r["total"] == 1 and r["taches"][0]["titre"] == "Rapport" and r["taches"][0]["motif"] == "attente pièce"
    actives = todo("report", "active", "--format", "json").json()
    assert [t["titre"] for t in actives["taches"]] == ["Courses"]


def test_stats_par_etat(trois):
    todo, a, b, c = trois
    todo("task", "start", a, b)
    todo("task", "pause", a)
    todo("task", "cancel", c)
    s = todo("report", "stats", "--format", "json").json()
    assert (s["en_cours"], s["suspendues"], s["annulees"], s["terminees"], s["pourcentage_annule"]) == (1, 1, 1, 0, 100)


def test_revue_sections_suspendues_et_annulees(trois):
    todo, a, b, _ = trois
    todo("task", "start", a)
    todo("task", "pause", a)
    todo("task", "cancel", b)
    r = todo("report", "review", "--format", "json").json()
    assert r["bilan"]["suspendues"] == 1 and r["bilan"]["annulees"] == 1 and r["bilan"]["en_cours"] == 0
    assert r["bilan"]["terminees"] == 0


def test_agenda_marque_en_cours_et_suspendues(todo):
    todo("add", "Appeler", "--due", "today")
    todo("add", "Écrire", "--due", "today")
    todo("task", "start", todo.id_de("Appeler"), todo.id_de("Écrire"))
    todo("task", "pause", todo.id_de("Écrire"))
    texte = todo("agenda", "--format", "text").texte
    assert "▶" in texte and "⏸" in texte
    assert "Appeler" in texte and "Écrire" in texte


def test_show_affiche_l_etat(trois):
    todo, a, b, _ = trois
    todo("task", "start", a)
    todo("task", "pause", a)
    todo("task", "cancel", b)
    assert "Suspendue" in todo("show", a, "--format", "text").texte
    assert "Annulée" in todo("show", b, "--format", "text").texte
    lignes = dict(l.split("\t", 1) for l in todo("show", a, "--format", "plain").sortie.splitlines())
    assert lignes["etat"] == "paused" and lignes["statut"] == "todo"
