"""`task revert`, corbeille des pièces jointes (délai), routes de l'API et événement `revert`."""
import json
import os
import sys
import time

import pytest

from outils import RACINE


def versions(todo, titre):
    return todo("task", "history", todo.id_de(titre), "--format", "json").json()["versions"]


def tache(todo, titre):
    return todo.une(titre)


# ---------------------------------------------------------------------------- revert
def test_revert_par_defaut_remet_la_version_precedente(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Premier")
    todo("task", "edit", i, "--desc", "Second")
    r = todo("task", "revert", i)
    assert r.code == 0 and "version 2" in r.texte
    assert tache(todo, "A")["description"] == "Premier"
    v = versions(todo, "A")
    assert [x["n"] for x in v] == [1, 2, 3, 4] and v[-1]["commande"] == "revert"      # le retour est une version


def test_revert_annule_l_ajout_d_une_note(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("note", "add", i, "Une note")
    assert len(tache(todo, "A")["notes"]) == 1
    assert todo("task", "revert", i).code == 0
    assert tache(todo, "A")["notes"] == []


def test_revert_vers_une_version_et_retour_en_avant(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Un")
    todo("task", "edit", i, "--desc", "Deux")
    todo("task", "edit", i, "--desc", "Trois")
    assert todo("task", "revert", i, "--to", "1").code == 0
    assert tache(todo, "A")["description"] == ""
    assert todo("task", "revert", i, "--to", "4").code == 0                           # le retour en avant est possible
    assert tache(todo, "A")["description"] == "Trois"


def test_revert_deux_fois_de_suite_annule_le_retour(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Un")
    todo("task", "revert", i)
    assert tache(todo, "A")["description"] == ""
    todo("task", "revert", i)                                                         # précédente version différente : « Un »
    assert tache(todo, "A")["description"] == "Un"


def test_revert_sans_version_anterieure_ou_inconnue(todo):
    todo("add", "A")
    i = todo.id_de("A")
    r = todo("task", "revert", i)
    assert r.code == 1 and "Aucune version antérieure" in r.err
    r = todo("task", "revert", i, "--to", "9", "--format", "json")
    assert r.code == 1 and "unknown_version" in r.json()["errors"]
    assert todo("task", "revert", "zzzzzzzz").code == 1
    assert todo("task", "revert").code == 2                                           # identifiant obligatoire (argparse)


def test_revert_deja_dans_cet_etat(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Un")
    r = todo("task", "revert", i, "--to", "2", "--format", "json")
    assert r.code == 0 and r.json()["count"] == 0
    assert [x["n"] for x in versions(todo, "A")] == [1, 2]


def test_revert_dry_run(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Un")
    r = todo("task", "revert", i, "--dry-run")
    assert r.code == 0 and "Simulation" in r.texte and "description" in r.texte
    assert tache(todo, "A")["description"] == "Un" and len(versions(todo, "A")) == 2
    j = todo("task", "revert", i, "--dry-run", "--format", "json").json()
    assert j["simulation"] is True and j["changements"]["description"] == {"avant": "Un", "apres": ""}


def test_revert_format_json_comme_les_autres_ecritures(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Un")
    r = todo("task", "revert", i, "--format", "json").json()
    assert r["ok"] is True and r["action"] == "revert" and r["count"] == 1 and r["tasks"][0]["description"] == ""


def test_revert_retire_une_dependance_disparue(todo):
    todo("add", "Base")
    todo("add", "B")
    b, base = todo.id_de("B"), todo.id_de("Base")
    todo("task", "edit", b, "--after", base)
    todo("task", "edit", b, "--after", "")                                           # B n'attend plus rien
    todo("task", "remove", base)
    r = todo("task", "revert", b, "--to", "2")
    assert r.code == 0 and "n'attend plus" in r.err
    assert tache(todo, "B")["apres"] == []


def test_revert_et_undo_se_combinent(todo):
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Un")
    todo("task", "revert", i)
    assert todo("undo").code == 0
    assert tache(todo, "A")["description"] == "Un"                                    # undo annule le revert, historique compris
    assert [x["n"] for x in versions(todo, "A")] == [1, 2]


def test_revert_refuse_sans_historique(todo):
    todo.seed({"cle": "aaaaaaaa-0000-0000-0000-000000000001", "titre": "Ancienne"})
    r = todo("task", "revert", todo.id_de("Ancienne"), "--format", "json")
    assert r.code == 1 and "no_history" in r.json()["errors"]


# ---------------------------------------------------------------------------- pièces jointes
def test_revert_retire_et_remet_une_piece_jointe(todo, tmp_path):
    fichier = tmp_path / "rapport.txt"
    fichier.write_text("contenu")
    todo("add", "A")
    i = todo.id_de("A")
    todo("attachment", "add", i, str(fichier))
    chemin = todo.db_dir / "attachments" / tache(todo, "A")["id"] / "rapport.txt"
    assert chemin.read_text() == "contenu"
    assert todo("task", "revert", i).code == 0                                        # avant l'ajout : la pièce disparaît de la tâche
    assert not chemin.exists() and tache(todo, "A")["pieces_jointes"] == []
    assert list((todo.db_dir / "attachments" / ".trash").rglob("rapport.txt"))        # ... mais le fichier est gardé
    assert todo("task", "revert", i).code == 0                                        # retour en avant : le fichier revient
    assert chemin.read_text() == "contenu" and len(tache(todo, "A")["pieces_jointes"]) == 1


def test_revert_apres_detachement_remet_le_fichier(todo, tmp_path):
    fichier = tmp_path / "plan.txt"
    fichier.write_text("plan")
    todo("add", "A")
    i = todo.id_de("A")
    todo("attachment", "add", i, str(fichier))
    todo("attachment", "remove", i, "1")
    assert todo("task", "revert", i).code == 0
    chemin = todo.db_dir / "attachments" / tache(todo, "A")["id"] / "plan.txt"
    assert chemin.read_text() == "plan"
    assert todo("attachment", "check", "--format", "json").code == 0


def test_revert_signale_un_fichier_perdu(todo, tmp_path):
    fichier = tmp_path / "plan.txt"
    fichier.write_text("plan")
    todo("add", "A")
    i = todo.id_de("A")
    todo("attachment", "add", i, str(fichier))
    todo("attachment", "remove", i, "1")
    todo("attachment", "gc", "-y")                                                    # corbeille vidée : plus de fichier
    r = todo("task", "revert", i)
    assert r.code == 0 and "introuvable" in r.err and "plan.txt" in r.err
    assert len(tache(todo, "A")["pieces_jointes"]) == 1                               # la mention revient, le fichier manque


def test_la_corbeille_expire_apres_le_delai(todo, tmp_path):
    fichier = tmp_path / "vieux.txt"
    fichier.write_text("x")
    todo("add", "A")
    i = todo.id_de("A")
    todo("attachment", "add", i, str(fichier))
    todo("attachment", "remove", i, "1", env={"TODO_HISTORY_ATTACHMENTS_DAYS": "30"})
    corbeille = todo.db_dir / "attachments" / ".trash"
    dossier = next(corbeille.glob("*/*"))
    ancien = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() - 40 * 86400))
    dossier.rename(dossier.parent / ancien)
    todo("attachment", "add", i, str(fichier))                                       # un nouveau dépôt déclenche l'expiration
    todo("attachment", "remove", i, "1", env={"TODO_HISTORY_ATTACHMENTS_DAYS": "30"})
    assert not (corbeille / tache(todo, "A")["id"] / ancien).exists()
    assert len(list(corbeille.rglob("vieux.txt"))) == 1                               # seul le dépôt récent reste


def test_delai_zero_ne_purge_jamais(todo, tmp_path):
    fichier = tmp_path / "vieux.txt"
    fichier.write_text("x")
    todo("add", "A")
    i = todo.id_de("A")
    todo("attachment", "add", i, str(fichier))
    todo("attachment", "remove", i, "1", env={"TODO_HISTORY_ATTACHMENTS_DAYS": "0"})
    dossier = next((todo.db_dir / "attachments" / ".trash").glob("*/*"))
    dossier.rename(dossier.parent / "20200101-100000")
    todo("attachment", "add", i, str(fichier))
    todo("attachment", "remove", i, "1", env={"TODO_HISTORY_ATTACHMENTS_DAYS": "0"})
    assert len(list((todo.db_dir / "attachments" / ".trash").rglob("vieux.txt"))) == 2


# ---------------------------------------------------------------------------- hooks
def test_revert_declenche_on_revert_et_on_change(todo, tmp_path):
    journal = tmp_path / "hooks.log"
    script = tmp_path / "hook.sh"
    script.write_text(f'#!/bin/sh\necho "$TODO_EVENT $TODO_TITLE" >> {journal}\n')
    script.chmod(0o755)
    todo("add", "A")
    i = todo.id_de("A")
    todo("task", "edit", i, "--desc", "Un")
    todo("task", "revert", i, env={"TODO_HOOKS_ON_REVERT": str(script)})
    assert journal.read_text().split() == ["revert", "A"]


# ---------------------------------------------------------------------------- API
pytest.importorskip("flask")
sys.path.insert(0, str(RACINE))
from test_api import P, api, ajouter  # noqa: E402,F401


def test_api_historique_et_revert(api):
    t = ajouter(api, "A")
    i = t["id"]
    api.patch(f"/tasks/{i}", {"description": "Un"})
    api.patch(f"/tasks/{i}", {"description": "Deux"})
    s, corps, _ = api.get(f"/tasks/{i}/history")
    assert s == 200 and [v["n"] for v in corps["versions"]] == [1, 2, 3] and corps["versions"][2]["champs"] == ["description"]
    s, corps, _ = api.get(f"/tasks/{i}/history?version=2")
    assert s == 200 and corps["tache"]["description"] == "Un"
    s, corps, _ = api.get(f"/tasks/{i}/history?diff=true")
    assert s == 200 and corps["differences"][-1]["changements"]["description"] == {"avant": "Un", "apres": "Deux"}
    s, corps, _ = api.post(f"/tasks/{i}/revert", {"to": 1})
    assert s == 200 and corps["tasks"][0]["description"] == ""
    s, corps, _ = api.post(f"/tasks/{i}/revert")                                    # par défaut : la précédente version différente
    assert s == 200 and corps["tasks"][0]["description"] == "Deux"


def test_api_revert_erreurs(api):
    i = ajouter(api, "A")["id"]
    s, corps, _ = api.post(f"/tasks/{i}/revert")
    assert s == 409 and corps["error"]["code"] == "no_previous_version"
    api.patch(f"/tasks/{i}", {"description": "Un"})
    s, corps, _ = api.post(f"/tasks/{i}/revert", {"to": 9})
    assert s == 404 and corps["error"]["code"] == "unknown_version"
    for mauvais in ({"to": "1"}, {"to": 0}, {"to": True}, {"autre": 1}):
        assert api.post(f"/tasks/{i}/revert", mauvais)[0] == 400
    assert api.get(f"/tasks/{i}/history?version=abc")[0] == 400
    assert api.get("/tasks/zzzzzzzz/history")[0] == 404


def test_api_revert_respecte_if_match(api):
    t = ajouter(api, "A")
    i = t["id"]
    api.patch(f"/tasks/{i}", {"description": "Un"})
    assert api.post(f"/tasks/{i}/revert", entetes={"If-Match": '"0000000000000000"'})[0] == 412
    assert api.get(f"/tasks/{i}")[1]["description"] == "Un"


def test_api_revert_exige_le_jeton(api):
    i = ajouter(api, "A")["id"]
    assert api.c.post(P + f"/tasks/{i}/revert").status_code == 401
    assert api.c.get(P + f"/tasks/{i}/history").status_code == 401
