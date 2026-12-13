"""Étapes (checklist) des tâches : groupe `step`, `--step` à la création, limites, sauvegarde et `undo`."""
import pytest

JOURNAL = {"TODO_LOG_TARGET": "file", "TODO_LOG_LEVEL": "info"}


@pytest.fixture
def une_tache(todo):
    todo("add", "Courses")
    return todo, todo.id_de("Courses")


def etapes_de(todo, titre="Courses"):
    return todo.une(titre)["etapes"]


def textes(todo, titre="Courses"):
    return [e["texte"] for e in etapes_de(todo, titre)]


# ------------------------------------------------------------------ modèle
def test_une_tache_sans_etape_a_une_liste_vide(une_tache):
    todo, _ = une_tache
    assert etapes_de(todo) == []


def test_tache_ancienne_sans_champ_etapes(todo):
    todo.seed({"cle": "aaaaaaaa-0000-0000-0000-000000000001", "titre": "Ancienne"})
    assert todo.une("Ancienne")["etapes"] == []


def test_donnees_abimees_ignorees(todo, une_tache):
    import dbm
    import json
    _, i = une_tache
    cle = todo.une("Courses")["id"]
    with dbm.open(str(todo.db_dir / "todo_db"), "w") as db:
        t = json.loads(db[cle])
        t["etapes"] = [{"texte": "Bonne", "fait": True}, {"texte": "  "}, 42, {"texte": "Doublon", "id": "s9"},
                       {"texte": "Autre", "id": "s9", "fait": "oui"}, {"fait": True}]
        db[cle] = json.dumps(t)
    e = etapes_de(todo)
    assert [x["texte"] for x in e] == ["Bonne", "Doublon", "Autre"]
    assert len({x["id"] for x in e}) == 3 and e[0]["fait"] is True and e[2]["fait"] is False
    assert e[2]["date_fait"] is None


# ------------------------------------------------------------------ step add
def test_ajout_d_une_etape(une_tache):
    todo, i = une_tache
    r = todo("step", "add", i, "Acheter", "du", "lait")
    assert r.code == 0 and "Étape n°1 ajoutée" in r.sortie and "(0/1)" in r.sortie
    (e,) = etapes_de(todo)
    assert e == {"id": "s1", "texte": "Acheter du lait", "fait": False, "date_fait": None}


def test_les_numeros_suivent_l_ordre_et_les_id_ne_changent_pas(une_tache):
    todo, i = une_tache
    for t in ("A", "B", "C"):
        todo("step", "add", i, t)
    assert [e["id"] for e in etapes_de(todo)] == ["s1", "s2", "s3"]
    todo("step", "remove", i, "2")
    todo("step", "add", i, "D")
    assert [(e["id"], e["texte"]) for e in etapes_de(todo)] == [("s1", "A"), ("s3", "C"), ("s4", "D")]


def test_texte_nettoye_et_refus_du_vide(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "  deux \n  lignes ")
    assert textes(todo) == ["deux lignes"]
    r = todo("step", "add", i, "   ")
    assert r.code == 1 and "vide" in r.texte
    assert todo("step", "add", i).code == 1                                    # ni texte ni fichier


def test_etape_trop_longue(une_tache):
    todo, i = une_tache
    assert todo("step", "add", i, "x" * 200).code == 0
    r = todo("step", "add", i, "x" * 201)
    assert r.code == 1 and "trop longue" in r.texte and len(etapes_de(todo)) == 1


def test_limite_de_vingt_etapes(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "--from-file", "-", entree="\n".join(f"e{n}" for n in range(20)))
    assert len(etapes_de(todo)) == 20
    r = todo("step", "add", i, "de trop")
    assert r.code == 1 and "20 au plus" in r.texte and len(etapes_de(todo)) == 20


def test_un_lot_trop_gros_n_ajoute_rien(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "première")
    r = todo("step", "add", i, "--from-file", "-", entree="\n".join(f"e{n}" for n in range(20)))
    assert r.code == 1 and textes(todo) == ["première"]


def test_depuis_un_fichier_avec_puces(une_tache, tmp_path):
    todo, i = une_tache
    f = tmp_path / "liste.txt"
    f.write_text("- [x] Fait déjà\n- À faire\n* Autre puce\n\nSans puce\n-   \n- [ ] Case vide\n", encoding="utf-8")
    r = todo("step", "add", i, "--from-file", f)
    assert r.code == 0 and "5 étapes ajoutées" in r.sortie
    assert [(e["texte"], e["fait"]) for e in etapes_de(todo)] == [
        ("Fait déjà", True), ("À faire", False), ("Autre puce", False), ("Sans puce", False), ("Case vide", False)]
    assert etapes_de(todo)[0]["date_fait"]


def test_fichier_illisible_ou_vide(une_tache, tmp_path):
    todo, i = une_tache
    assert todo("step", "add", i, "--from-file", tmp_path / "absent.txt").code == 1
    (tmp_path / "vide.txt").write_text("\n\n")
    assert todo("step", "add", i, "--from-file", tmp_path / "vide.txt").code == 1
    assert todo("step", "add", i, "texte", "--from-file", tmp_path / "vide.txt").code == 1


# ------------------------------------------------------------------ done / undone
def test_cocher_et_decocher(une_tache):
    todo, i = une_tache
    for t in ("A", "B", "C"):
        todo("step", "add", i, t)
    r = todo("step", "done", i, "1", "3")
    assert r.code == 0 and "n°1, 3 cochée" in r.sortie and "(2/3)" in r.sortie
    assert [e["fait"] for e in etapes_de(todo)] == [True, False, True]
    assert all(e["date_fait"] for e in etapes_de(todo) if e["fait"])
    todo("step", "undone", i, "1")
    e = etapes_de(todo)
    assert [x["fait"] for x in e] == [False, False, True] and e[0]["date_fait"] is None


def test_cocher_ce_qui_l_est_deja_ne_change_rien(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "A")
    todo("step", "done", i, "1")
    avant = etapes_de(todo)
    r = todo("step", "done", i, "1", "1")
    assert r.code == 0 and "Rien à changer" in r.sortie and etapes_de(todo) == avant


def test_numero_inconnu_ne_change_rien(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "A")
    for numero in ("0", "2", "-1"):
        r = todo("step", "done", i, "--", numero) if numero.startswith("-") else todo("step", "done", i, numero)
        assert r.code == 1 and "introuvable" in r.texte
    assert todo("step", "done", i, "1", "7").code == 1 and etapes_de(todo)[0]["fait"] is False


def test_numero_sur_une_tache_sans_etape(une_tache):
    todo, i = une_tache
    r = todo("step", "done", i, "1")
    assert r.code == 1 and "n'a aucune étape" in r.texte


# ------------------------------------------------------------------ edit / move / remove
def test_modifier_garde_l_etat(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "Appeler Paul")
    todo("step", "done", i, "1")
    assert todo("step", "edit", i, "1", "Appeler", "Paul", "demain").code == 0
    (e,) = etapes_de(todo)
    assert e["texte"] == "Appeler Paul demain" and e["fait"] is True and e["id"] == "s1"
    assert todo("step", "edit", i, "2", "x").code == 1


def test_deplacer(une_tache):
    todo, i = une_tache
    for t in ("A", "B", "C"):
        todo("step", "add", i, t)
    assert todo("step", "move", i, "3", "--to", "1").code == 0 and textes(todo) == ["C", "A", "B"]
    assert todo("step", "move", i, "1", "--to", "3").code == 0 and textes(todo) == ["A", "B", "C"]
    assert todo("step", "move", i, "2", "--to", "4").code == 1 and todo("step", "move", i, "2", "--to", "0").code == 1
    assert todo("step", "move", i, "2").code == 2                       # --to est obligatoire
    assert textes(todo) == ["A", "B", "C"]


def test_supprimer_plusieurs(une_tache):
    todo, i = une_tache
    for t in ("A", "B", "C", "D"):
        todo("step", "add", i, t)
    r = todo("step", "remove", i, "1", "3", "3")
    assert r.code == 0 and "2 étape(s) supprimée(s)" in r.sortie and textes(todo) == ["B", "D"]
    assert todo("step", "remove", i, "5").code == 1 and textes(todo) == ["B", "D"]


# ------------------------------------------------------------------ list
def test_lister(une_tache):
    todo, i = une_tache
    r = todo("step", "list", i)
    assert r.code == 0 and "Aucune étape" in r.sortie
    todo("step", "add", i, "A")
    todo("step", "add", i, "B")
    todo("step", "done", i, "2")
    texte = todo("step", "list", i, "--format", "text").sortie
    assert "(1/2)" in texte and "☐ A" in texte and "☑ B" in texte
    assert todo("step", "list", i, "--format", "plain").sortie.splitlines() == ["1\t-\tA", "2\tx\tB"]
    assert "ÉTAPE" in todo("step", "list", i, "--format", "table").sortie


def test_json(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "A")
    todo("step", "add", i, "B")
    todo("step", "done", i, "1")
    j = todo("step", "list", i, "--format", "json").json()
    assert j["titre"] == "Courses" and j["progression"] == {"faits": 1, "total": 2}
    assert [(e["numero"], e["id"], e["fait"]) for e in j["etapes"]] == [(1, "s1", True), (2, "s2", False)]
    j = todo("step", "add", i, "C", "--format", "json").json()
    assert j["ajoutees"][0]["numero"] == 3 and j["progression"] == {"faits": 1, "total": 3}
    j = todo("step", "done", i, "2", "--format", "json").json()
    assert [e["numero"] for e in j["changees"]] == [2]
    j = todo("step", "remove", i, "3", "--format", "json").json()
    assert j["supprimees"][0]["texte"] == "C" and j["progression"] == {"faits": 2, "total": 2}


def test_tache_inconnue_ou_ambigue(todo):
    todo("add", "Une")
    for args in (("add", "zzzz", "x"), ("list", "zzzz"), ("done", "zzzz", "1"), ("remove", "zzzz", "1")):
        r = todo("step", *args)
        assert r.code == 1


# ------------------------------------------------------------------ todo add --step
def test_add_avec_etapes(todo):
    r = todo("add", "Voyage", "--step", "Billets", "--step", "Valises")
    assert r.code == 0 and "2 étape(s)" in r.sortie
    assert textes(todo, "Voyage") == ["Billets", "Valises"]
    assert [e["id"] for e in etapes_de(todo, "Voyage")] == ["s1", "s2"]


def test_add_etape_invalide_ne_cree_rien(todo):
    r = todo("add", "Voyage", "--step", "ok", "--step", " ")
    assert r.code == 1 and todo("list", "--format", "json").json() == []
    r = todo("add", "Voyage", "--step", "x" * 201)
    assert r.code == 1 and todo("list", "--format", "json").json() == []
    r = todo("add", "Voyage", *[a for n in range(21) for a in ("--step", f"e{n}")])
    assert r.code == 1 and "20 au plus" in r.texte and todo("list", "--format", "json").json() == []


def test_add_vingt_etapes_acceptees(todo):
    assert todo("add", "Gros", *[a for n in range(20) for a in ("--step", f"e{n}")]).code == 0
    assert len(etapes_de(todo, "Gros")) == 20


# ------------------------------------------------------------------ sauvegarde, journal
def test_sauvegarde_et_undo(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "A")
    todo("step", "add", i, "B")
    todo("step", "done", i, "1")
    assert todo("undo").code == 0 and [e["fait"] for e in etapes_de(todo)] == [False, False]
    assert todo("undo").code == 0 and etapes_de(todo)[0]["fait"] is True       # un second `undo` rétablit


def test_sans_changement_pas_de_sauvegarde(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "A")
    todo("step", "done", i, "1")
    todo("step", "done", i, "1")                    # rien à changer : aucune sauvegarde, `undo` annule donc « done » et pas ce no-op
    todo("undo")
    assert etapes_de(todo)[0]["fait"] is False


def test_journal(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "A", env=JOURNAL)
    todo("step", "done", i, "1", env=JOURNAL)
    todo("step", "done", i, "9", env=JOURNAL)
    lignes = todo.journal()
    assert any("step_add" in l and "steps_added=1" in l for l in lignes)
    assert any("step_done" in l and "steps_changed=1" in l for l in lignes)
    assert any("invalid_step_number" in l for l in lignes)


def test_lecture_seule_pendant_la_lecture(une_tache):
    todo, i = une_tache
    todo("step", "add", i, "A")
    assert todo("step", "list", i, "--format", "json").code == 0
