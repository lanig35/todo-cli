"""Checklists dans les rapports, la revue hebdomadaire et les statistiques : `progression`, `report steps`, « prêtes à terminer »."""
import json

import pytest

from outils import jour


def etape(texte, fait=False, date_fait=None, id_=None):
    return {"texte": texte, "fait": fait, "date_fait": date_fait, **({"id": id_} if id_ else {})}


def tache(**champs):
    champs.setdefault("creation", jour(-2) + " 09:00")
    return champs


@pytest.fixture
def garni(todo):
    todo.seed(
        tache(cle="etp00001", titre="Voyage", etapes=[etape("Billets", True, jour(-1) + " 10:00"), etape("Valises"), etape("Passeport")]),
        tache(cle="etp00002", titre="Presque fini", priorite="high", etapes=[etape("a", True, jour(-1) + " 10:00"), etape("b", True, jour(0) + " 08:00")]),
        tache(cle="etp00003", titre="Neuf", etapes=[etape("z")]),
        tache(cle="etp00004", titre="Sans étape"),
        tache(cle="etp00005", titre="Vieux coche", etapes=[etape("ancien", True, jour(-30) + " 10:00"), etape("reste")]),
        tache(cle="etp00006", titre="Finie avec étapes", statut="TERMINE", terminee=jour(-1) + " 11:00", etapes=[etape("ok", True, jour(-1) + " 10:30")]),
    )
    return todo


def rapport(todo, *args):
    r = todo("report", *args, "--format", "json")
    assert r.code == 0, r.texte
    return r.json()


# ---------------------------------------------------------------- report steps
def test_steps_json_classement_et_prochaine_etape(garni):
    j = rapport(garni, "steps")
    assert [t["titre"] for t in j["taches"]] == ["Presque fini", "Vieux coche", "Voyage", "Neuf"]      # de la plus avancée à la moins avancée
    assert {k: j[k] for k in ("total", "a_terminer", "en_cours", "a_commencer", "etapes_cochees", "etapes_a_cocher")} == \
           {"total": 4, "a_terminer": 1, "en_cours": 2, "a_commencer": 1, "etapes_cochees": 4, "etapes_a_cocher": 4}
    voyage = j["taches"][2]
    assert voyage["progression"] == {"faits": 1, "total": 3}
    assert voyage["prochaine_etape"] == {"numero": 2, "id": voyage["etapes"][1]["id"], "texte": "Valises"}
    assert j["taches"][0]["prochaine_etape"] is None
    assert "Sans étape" not in [t["titre"] for t in j["taches"]] and "Finie avec étapes" not in [t["titre"] for t in j["taches"]]
    assert "_rubriques" not in j


def test_steps_numero_de_la_prochaine_etape_apres_reordonnancement(todo):
    todo.seed(tache(cle="etp00010", titre="T", etapes=[etape("a", False), etape("b", True, jour(0) + " 08:00"), etape("c", False)]))
    assert rapport(todo, "steps")["taches"][0]["prochaine_etape"]["numero"] == 1
    todo("step", "done", todo.id_de("T"), "1")
    assert rapport(todo, "steps")["taches"][0]["prochaine_etape"]["numero"] == 3


def test_steps_plain_et_table(garni):
    lignes = [l.split("\t") for l in garni("report", "steps", "--format", "plain").sortie.strip().splitlines()]
    assert [l[4] for l in lignes] == ["Presque fini", "Vieux coche", "Voyage", "Neuf"]
    assert lignes[2][1:3] == ["1", "3"] and lignes[2][5] == "Valises" and lignes[1][5] == "reste" and lignes[0][5] == ""
    assert lignes[0][0] == "etp00002"
    table = garni("report", "steps", "--format", "table").texte
    assert "PROCHAINE ÉTAPE" in table and "Valises" in table


def test_steps_text(garni):
    t = garni("report", "steps", "--format", "text", "--no-pager", "--color=never").texte
    assert "Prêtes à terminer" in t and "En cours" in t and "À commencer" in t
    assert "[2/2]" in t and "↳ prochaine : 2. Valises" in t
    assert "4 tâche(s) avec étapes" in t and "4 cochée(s) · 4 à cocher" in t


def test_steps_vide(todo):
    todo.seed(tache(cle="etp00020", titre="Sans"))
    assert todo("report", "steps", "--format", "plain").sortie == ""
    assert "Aucune tâche à faire n'a d'étapes" in todo("report", "steps", "--format", "text", "--no-pager", "--color=never").texte
    j = rapport(todo, "steps")
    assert j["total"] == 0 and j["taches"] == []


def test_steps_lecture_seule_et_en_vue(garni):
    avant = garni.sauvegardes()
    assert garni("report", "steps").code == 0
    assert garni.sauvegardes() == avant
    assert garni("view", "save", "checklists", "report", "steps").code == 0
    assert "report steps" in garni("view", "show", "checklists", "--format", "plain").sortie
    assert "Presque fini" in garni("view", "run", "checklists", "--format", "plain").sortie


# ---------------------------------------------------------------- progression dans le JSON des rapports
def test_progression_dans_les_rapports_json(todo):
    ancien = tache(cle="etp00030", titre="Retard", echeance=jour(-3), etapes=[etape("a", True, jour(-1) + " 10:00"), etape("b")])
    todo.seed(
        ancien,
        tache(cle="etp00031", titre="Traine", creation=jour(-45) + " 09:00", etapes=[etape("a")]),
        tache(cle="etp00032", titre="Bloquee", apres=["etp00031"], etapes=[etape("a", True, jour(0) + " 08:00")]),
        tache(cle="etp00033", titre="En cours", demarree=jour(-1) + " 09:00", etapes=[etape("a"), etape("b")]),
        tache(cle="etp00034", titre="Finie", statut="TERMINE", terminee=jour(-1) + " 10:00", demarree=jour(-1) + " 09:00",
              etapes=[etape("a", True, jour(-1) + " 09:30")]),
    )
    attendu = {("overdue", "Retard"): {"faits": 1, "total": 2}, ("stale", "Traine"): {"faits": 0, "total": 1},
               ("blocked", "Bloquee"): {"faits": 1, "total": 1}, ("active", "En cours"): {"faits": 0, "total": 2}}
    for (nom, titre), p in attendu.items():
        taches = [t for t in rapport(todo, nom)["taches"] if t["titre"] == titre]
        assert taches and taches[0]["progression"] == p, nom
    termine = [t for j in rapport(todo, "done")["jours"] for t in j["taches"]][0]
    assert termine["progression"] == {"faits": 1, "total": 1}
    assert rapport(todo, "cycle")["taches"][0]["progression"] == {"faits": 1, "total": 1}


def test_progression_sans_etape_est_zero(todo):
    todo.seed(tache(cle="etp00040", titre="Retard", echeance=jour(-1)))
    assert rapport(todo, "overdue")["taches"][0]["progression"] == {"faits": 0, "total": 0}


def test_texte_des_rapports_montre_la_progression(todo):
    todo.seed(tache(cle="etp00050", titre="Retard", echeance=jour(-2), etapes=[etape("a", True, jour(-1) + " 10:00"), etape("b")]))
    assert "[1/2]" in todo("report", "overdue", "--format", "text", "--no-pager", "--color=never").texte


# ---------------------------------------------------------------- revue
def test_revue_json_a_terminer_et_bilan(garni):
    j = rapport(garni, "review")
    assert [t["titre"] for t in j["a_terminer"]["taches"]] == ["Presque fini"] and j["a_terminer"]["total"] == 1
    b = j["bilan"]
    assert b["a_terminer"] == 1
    assert b["etapes_cochees"] == 4          # Billets, a, b, et « ok » (tâche terminée hier) ; « ancien » date d'il y a 30 jours
    assert b["etapes_a_cocher"] == 4         # Valises, Passeport, z, reste
    assert j["a_terminer"]["taches"][0]["progression"] == {"faits": 2, "total": 2}


def test_revue_progression_sur_toutes_les_sections(todo):
    todo.seed(tache(cle="etp00060", titre="Retard", echeance=jour(-3), etapes=[etape("a", True, jour(-1) + " 10:00"), etape("b")]),
              tache(cle="etp00061", titre="Demain", echeance=jour(1), etapes=[etape("a")]),
              tache(cle="etp00062", titre="Finie", statut="TERMINE", terminee=jour(-1) + " 10:00", etapes=[etape("a", True, jour(-1) + " 09:00")]))
    j = rapport(todo, "review")
    assert j["en_retard"]["taches"][0]["progression"] == {"faits": 1, "total": 2}
    assert j["a_venir"]["jours"][0]["taches"][0]["progression"] == {"faits": 0, "total": 1}
    assert j["terminees"]["taches"][0]["progression"] == {"faits": 1, "total": 1}


def test_revue_etapes_cochees_dans_la_periode(garni):
    assert rapport(garni, "review", "--days", "3")["bilan"]["etapes_cochees"] == 4
    assert rapport(garni, "review", "--days", "40")["bilan"]["etapes_cochees"] == 5               # « ancien » (il y a 30 jours) entre dans la période
    assert rapport(garni, "review", "--days", "1")["bilan"]["etapes_cochees"] == 1                # seulement « b » (aujourd'hui)


def test_revue_etapes_cochees_dans_l_archive(todo):
    todo.seed(tache(cle="etp00070", titre="Archivable", statut="TERMINE", terminee=jour(-1) + " 10:00", etapes=[etape("a", True, jour(-1) + " 09:00")]))
    assert todo("archive", "add", todo.id_de("Archivable")).code == 0
    assert rapport(todo, "review")["bilan"]["etapes_cochees"] == 1


def test_revue_plain_section_a_terminer(garni):
    lignes = [l.split("\t") for l in garni("report", "review", "--format", "plain").sortie.strip().splitlines()]
    a_terminer = [l for l in lignes if l[0] == "a_terminer"]
    assert a_terminer == [["a_terminer", "etp00002", "high", "", "Presque fini"]]
    assert all(len(l) == 5 for l in lignes)


def test_revue_text(garni):
    t = garni("report", "review", "--format", "text", "--no-pager", "--color=never").texte
    assert "PRÊTES À TERMINER" in t and "Presque fini [2/2]" in t and "4 étape(s) cochée(s)" in t


def test_revue_text_sans_checklist_reste_inchangee(todo):
    todo.seed(tache(cle="etp00080", titre="Simple", echeance=jour(1)))
    t = todo("report", "review", "--format", "text", "--no-pager", "--color=never").texte
    assert "PRÊTES À TERMINER" not in t and "étape" not in t
    assert rapport(todo, "review")["a_terminer"] == {"total": 0, "taches": []}


def test_revue_auto_done_rend_la_section_vide(todo):
    todo("config", "set", "steps.auto_done", "true")
    todo("add", "T", "--step", "a")
    todo("step", "done", todo.id_de("T"), "1")
    j = rapport(todo, "review")
    assert j["a_terminer"]["total"] == 0 and j["terminees"]["total"] == 1 and j["bilan"]["etapes_cochees"] == 1


# ---------------------------------------------------------------- statistiques
def test_stats_etapes(garni):
    j = garni("report", "stats", "--format", "json").json()
    assert j["etapes_cochees"] == 5 and j["etapes_a_cocher"] == 4             # tâche terminée comprise pour les cochées, pas pour les à cocher
    assert "Étapes cochées" in garni("report", "stats", "--format", "table").texte
    assert "Étapes        : 5 cochée(s) · 4 à cocher" in garni("report", "stats", "--format", "text", "--color=never").texte


def test_stats_sans_checklist_inchangees(todo):
    todo.seed(tache(cle="etp00090", titre="Simple"))
    j = todo("report", "stats", "--format", "json").json()
    assert "etapes_cochees" not in j and "etapes_a_cocher" not in j
    assert "Étapes" not in todo("report", "stats", "--format", "text", "--color=never").texte
