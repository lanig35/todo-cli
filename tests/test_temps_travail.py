"""Suivi du temps de travail (4.61.0) : estimation, reste à faire et son historique, journal du temps passé, rapports, agenda."""
import json
from datetime import date

import pytest

from outils import jour
from todo_cli import rapports_temps, synchro, temps


@pytest.fixture
def deux(todo):
    todo("add", "Rapport", "--estimate", "3h", "--due", "today", "--tags", "pro")
    todo("add", "Site", "--due", "+10d", "--tags", "pro,web")
    return todo, todo.id_de("Rapport"), todo.id_de("Site")


# ------------------------------------------------------------------ durées
@pytest.mark.parametrize("texte, minutes", [("45m", 45), ("2h", 120), ("1h30", 90), ("1h30m", 90), ("90m", 90), ("45 min", 45), ("1h05", 65)])
def test_parser_duree(texte, minutes):
    assert temps.parser_duree(texte) == minutes


@pytest.mark.parametrize("texte", ["90", "2d", "1h75", "", "abc", "1001h"])
def test_parser_duree_refuse(texte):
    with pytest.raises(ValueError):
        temps.parser_duree(texte)


def test_zero_seulement_pour_le_reste():
    assert temps.parser_duree("0m", zero=True) == 0
    with pytest.raises(ValueError):
        temps.parser_duree("0m")


@pytest.mark.parametrize("minutes, texte", [(90, "1h30"), (120, "2h"), (45, "45m"), (0, "0m"), (None, "")])
def test_lisible(minutes, texte):
    assert temps.lisible(minutes) == texte


# ------------------------------------------------------------------ estimation
def test_estimation_a_la_creation_et_en_modification(deux):
    todo, a, b = deux
    assert todo.une("Rapport")["estimation"] == 180 and todo.une("Site")["estimation"] is None
    assert todo("task", "edit", b, "--estimate", "1h30").code == 0
    assert todo.une("Site")["estimation"] == 90
    todo("task", "edit", b, "--estimate", "none")
    assert todo.une("Site")["estimation"] is None
    r = todo("add", "Mauvaise", "--estimate", "2d")
    assert r.code == 1 and "durée non reconnue" in r.texte


# ------------------------------------------------------------------ journal du temps passé
def test_log_ajoute_liste_et_supprime(deux):
    todo, a, _ = deux
    assert todo("task", "log", a, "1h30", "-m", "plan").code == 0
    assert todo("task", "log", a, "45m", "--date", "hier").code == 0
    t = todo.une("Rapport")
    assert [(e["date"], e["minutes"], e.get("note")) for e in t["temps"]] == [(jour(-1), 45, None), (jour(0), 90, "plan")]
    assert t["passe_minutes"] == 135
    lignes = [l.split("\t") for l in todo("task", "log", a, "--format", "plain").sortie.splitlines()]
    assert lignes == [["1", jour(-1), "45", ""], ["2", jour(0), "90", "plan"]]
    assert todo("task", "log", a, "--delete", "1").code == 0
    assert todo.une("Rapport")["passe_minutes"] == 90
    r = todo("task", "log", a, "--delete", "5")
    assert r.code == 1 and "introuvable" in r.texte


def test_log_refuse_une_date_future_et_une_duree_invalide(deux):
    todo, a, _ = deux
    assert todo("task", "log", a, "1h", "--date", "demain").code == 1
    r = todo("task", "log", a, "90")
    assert r.code == 1 and "durée non reconnue" in r.texte


def test_log_n_a_pas_de_lien_avec_start_ni_done(deux):
    todo, a, _ = deux
    todo("task", "start", a)
    todo("done", a)
    t = todo.une("Rapport")
    assert t["temps"] == [] and t["passe_minutes"] == 0
    assert todo("task", "log", a, "1h").code == 0          # une tâche terminée peut encore recevoir du temps noté après coup


def test_log_json(deux):
    todo, a, _ = deux
    r = todo("task", "log", a, "1h", "--remaining", "2h", "--format", "json").json()      # l'objet d'écriture habituel (4.62.0)
    assert r["ok"] and r["action"] == "log" and r["count"] == 1
    t = r["tasks"][0]
    assert t["temps"][0]["minutes"] == 60 and t["passe_minutes"] == 60 and t["reste"] == 120
    journal = todo("task", "log", a, "--format", "json").json()                            # sans durée : le journal
    assert journal["passe_minutes"] == 60 and len(journal["temps"]) == 1


# ------------------------------------------------------------------ reste à faire
def test_reste_saisi_et_historique(deux):
    todo, a, _ = deux
    assert todo.une("Rapport")["reste"] is None                  # jamais calculé
    todo("task", "log", a, "1h")
    assert todo.une("Rapport")["reste"] is None
    todo("task", "remaining", a, "2h")
    todo("task", "remaining", a, "0m")
    t = todo.une("Rapport")
    assert t["reste"] == 0 and [h["minutes"] for h in t["reste_historique"]] == [120, 0]


def test_show_et_colonnes(deux):
    todo, a, _ = deux
    todo("task", "log", a, "3h30")
    todo("task", "remaining", a, "30m")
    texte = todo("show", a, "--format", "text").texte
    assert "estimé 3h · passé 3h30 · reste 30m · dépassement 30m" in texte
    champs = dict(l.split("\t", 1) for l in todo("show", a, "--format", "plain").sortie.splitlines())
    assert (champs["estimation"], champs["passe"], champs["reste"]) == ("180", "210", "30")
    lignes = [l.split("\t")[1:] for l in todo("list", "--columns", "title,estimate,spent,remaining", "--format", "plain").sortie.splitlines()]
    assert ["Rapport", "180", "210", "30"] in lignes and ["Site", "", "", ""] in lignes
    assert "⏱ 3h30/3h" in todo("list", "--format", "text").texte


# ------------------------------------------------------------------ compatibilité : export, import, synchronisation
def test_export_import(deux, tmp_path):
    todo, a, _ = deux
    todo("task", "log", a, "1h", "-m", "x")
    todo("task", "remaining", a, "2h")
    fichier = tmp_path / "e.json"
    todo("data", "export", str(fichier))
    par_titre = {t["titre"]: t for t in json.loads(fichier.read_text(encoding="utf-8"))["taches"]}
    assert par_titre["Rapport"]["estimation"] == 180 and len(par_titre["Rapport"]["temps"]) == 1
    todo("admin", "reset", "-y")
    assert todo("data", "import", str(fichier)).code == 0
    t = todo.une("Rapport")
    assert (t["estimation"], t["reste"], t["passe_minutes"], len(t["reste_historique"])) == (180, 120, 60, 1)


def test_fusion_en_synchronisation_garde_le_temps_des_deux():
    commun = {"date": "2026-12-01", "minutes": 30, "cree": "2026-12-01 10:00:00"}
    a = {"notes": [], "temps": [commun, {"date": "2026-12-02", "minutes": 60, "cree": "2026-12-02 10:00:00"}],
         "reste_historique": [{"instant": "2026-12-02 10:00", "minutes": 60}], "reste": 60}
    b = {"notes": [], "temps": [commun, {"date": "2026-12-03", "minutes": 15, "cree": "2026-12-03 09:00:00"}],
         "reste_historique": [{"instant": "2026-12-03 09:00", "minutes": 45}], "reste": 45}
    champs, ajoutes = synchro.fusionner_journaux(a, b)
    assert ajoutes == 2
    assert [e["minutes"] for e in champs["temps"]] == [30, 60, 15] and champs["reste"] == 45


# ------------------------------------------------------------------ rapports
def test_report_time_par_jour_et_par_tag(deux):
    todo, a, b = deux
    todo("task", "log", a, "2h", "--date", "hier")
    todo("task", "log", a, "1h")
    todo("task", "log", b, "30m")
    r = todo("report", "time", "--format", "json").json()
    assert r["total_minutes"] == 210 and [(g["nom"], g["minutes"]) for g in r["groupes"]] == [(jour(-1), 120), (jour(0), 90)]
    r = todo("report", "time", "--by", "tag", "--format", "json").json()
    assert {g["nom"]: g["minutes"] for g in r["groupes"]} == {"pro": 210, "web": 30}


def test_report_estimates(deux):
    todo, a, b = deux
    todo("task", "log", a, "3h30")
    todo("done", a)
    todo("done", b)                                   # sans estimation : non mesurée
    r = todo("report", "estimates", "--format", "json").json()
    assert r["mesurees"] == 1 and r["non_mesurees"] == 1
    g = r["groupes"][0]
    assert (g["estime_minutes"], g["passe_minutes"], g["rapport"], g["sous_estimees"]) == (180, 210, 1.17, 1)


def test_report_load_et_depassements(deux):
    todo, a, b = deux
    todo("task", "remaining", a, "1h")
    todo("task", "remaining", b, "4h")
    todo("task", "log", a, "4h")
    r = todo("report", "load", "--format", "json").json()
    assert r["reste_minutes"] == 300 and r["sans_reste"] == 0
    assert [t["titre"] for t in r["depassements"]] == ["Rapport"] and r["depassements"][0]["depassement_minutes"] == 60


def test_construire_burndown():
    t1 = {"tags": ["pro"], "statut": "TERMINE", "date_terminee": "2026-12-04 18:00",
          "reste_historique": [{"instant": "2026-12-01 09:00", "minutes": 300}, {"instant": "2026-12-03 09:00", "minutes": 60}]}
    t2 = {"tags": [], "statut": "A FAIRE", "reste_historique": [{"instant": "2026-12-02 09:00", "minutes": 120}]}
    b = rapports_temps.construire_burndown([t1, t2], date(2026, 12, 1), date(2026, 12, 5))
    assert [p["reste_minutes"] for p in b["points"]] == [300, 420, 180, 120, 120]
    b = rapports_temps.construire_burndown([t1, t2], date(2026, 12, 1), date(2026, 12, 5), tags=["pro"])
    assert [p["reste_minutes"] for p in b["points"]] == [300, 300, 60, 0, 0]


def test_report_burndown_cli(deux):
    todo, a, b = deux
    todo("task", "remaining", a, "2h")
    todo("task", "remaining", b, "1h")
    r = todo("report", "burndown", "--since", "2d", "--format", "json").json()
    assert r["points"][-1]["reste_minutes"] == 180 and r["points"][0]["reste_minutes"] == 0
    r = todo("report", "burndown", "--since", "2d", "--tag", "web", "--format", "json").json()
    assert r["points"][-1]["reste_minutes"] == 60


def test_agenda_reste_du_jour(deux):
    todo, a, _ = deux
    todo("task", "remaining", a, "1h30")
    r = todo("agenda", "--days", "1", "--format", "json").json()
    assert r["jours"][0]["reste_minutes"] == 90
    assert "1h30 à faire" in todo("agenda", "--days", "1", "--format", "text").texte


def test_stats_et_revue(deux):
    todo, a, b = deux
    todo("task", "log", a, "4h")
    todo("task", "remaining", b, "2h")
    s = todo("report", "stats", "--format", "json").json()
    assert (s["temps_passe_7_jours"], s["reste_total"], s["depassements"]) == (240, 120, 1)
    r = todo("report", "review", "--format", "json").json()
    assert r["bilan"]["depassements"] == 1 and r["bilan"]["temps_passe_minutes"] == 240
