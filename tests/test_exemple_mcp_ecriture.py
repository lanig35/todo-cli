"""examples/mcp/todo_mcp.py en écriture (TODO_MCP_WRITE=1) : aperçu d'abord, etag obligatoire, origine « via mcp », annulation."""
import json

import pytest

from test_api_lecture_seule import LECTURE, hote, lancer  # noqa: F401  (fixtures : serveur réel avec un jeton de lecture)
from test_exemple_mcp import appel, dialoguer
from test_tui import une


def ecrire(hote, *messages, jeton=None):
    return dialoguer(hote, *messages, **({"jeton": jeton} if jeton else {}), env={"TODO_MCP_WRITE": "1"})


def donnees(reponse):
    assert not reponse["result"].get("isError"), reponse["result"]["content"][0]["text"]
    return json.loads(reponse["result"]["content"][0]["text"].split("\n", 1)[1])


def erreur(reponse):
    assert reponse["result"].get("isError"), reponse
    return reponse["result"]["content"][0]["text"]


def show(hote, ident):
    return hote.todo("task", "show", ident, "--format", "json").json()


def test_outils_d_ecriture_seulement_si_actives(hote):
    lecture = dialoguer(hote, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert all(t["annotations"]["readOnlyHint"] for t in lecture[0]["result"]["tools"])
    (r,) = dialoguer(hote, appel(2, "add_task", title="x", dry_run=False))
    assert r["error"]["code"] == -32602 and hote.todo("list", "--format", "json").json() == []   # sans TODO_MCP_WRITE : inconnu
    r = ecrire(hote, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert r[0]["result"]["serverInfo"]["version"] == "ecriture" and "dry_run=true" in r[0]["result"]["instructions"]
    outils = {t["name"]: t for t in r[1]["result"]["tools"]}
    assert {"add_task", "edit_task", "add_note", "add_steps", "complete_task", "move_task", "revert_task"} <= set(outils)
    assert not any(m in n for n in outils for m in ("delete", "remove", "config", "import", "restore", "reset"))
    assert outils["complete_task"]["annotations"] == {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False}
    assert outils["add_note"]["annotations"]["destructiveHint"] is False


def test_apercu_par_defaut_puis_ecriture_avec_etag(hote):
    t = une(hote.todo, "Appeler Paul")
    (r,) = ecrire(hote, appel(1, "edit_task", id=t["id"][:8], priority="high", due="2030-01-15", add_tags=["pro"]))
    apercu = donnees(r)
    assert apercu["apercu"] is True and apercu["modifications"]["priorite"] == "high" and apercu["etag"].startswith('"')
    assert show(hote, t["id"])["priorite"] == "medium"                                      # rien d'écrit
    (r,) = ecrire(hote, appel(2, "edit_task", id=t["id"][:8], priority="high", dry_run=False))
    assert "etag manquant" in erreur(r) and show(hote, t["id"])["priorite"] == "medium"
    (r,) = ecrire(hote, appel(3, "edit_task", id=t["id"][:8], priority="high", due="2030-01-15", add_tags=["pro"], dry_run=False,
                              etag=apercu["etag"]))
    fait = donnees(r)
    assert fait["ecrit"] and fait["tache"]["priorite"] == "high" and fait["annuler"] == f"revert_task(id={t['id'][:8]}, version=1)"
    t2 = show(hote, t["id"])
    assert t2["priorite"] == "high" and t2["date_echeance"] == "2030-01-15" and t2["tags"] == ["pro"]
    versions = hote.todo("task", "history", t["id"], "--format", "json").json()["versions"]
    assert versions[-1]["via"] == "mcp" and "via" not in versions[0]


def test_tache_modifiee_depuis_l_apercu(hote):
    t = une(hote.todo, "Appeler Paul")
    (r,) = ecrire(hote, appel(1, "add_note", id=t["id"], text="Rappeler lundi"))
    etag = donnees(r)["etag"]
    hote.todo("task", "edit", t["id"], "--prio", "low")                                     # quelqu'un d'autre écrit entre-temps
    (r,) = ecrire(hote, appel(2, "add_note", id=t["id"], text="Rappeler lundi", dry_run=False, etag=etag))
    assert "a changé depuis l'aperçu" in erreur(r) and show(hote, t["id"])["notes"] == []


def test_ajout_de_tache_note_etapes_et_terminer(hote):
    (r,) = ecrire(hote, appel(1, "add_task", title="Préparer la réunion", priority="high", tags=["pro"], steps=["Ordre du jour"]))
    assert donnees(r)["apercu"] and hote.todo("list", "--format", "json").json() == []
    (r,) = ecrire(hote, appel(2, "add_task", title="Préparer la réunion", priority="high", tags=["pro"], steps=["Ordre du jour"],
                              dry_run=False))
    t = donnees(r)["tache"]
    assert t["titre"] == "Préparer la réunion" and t["etapes"] == ["Ordre du jour"]
    for nom, args in (("add_note", {"text": "Salle B"}), ("add_steps", {"steps": ["Réserver", "Inviter"]}), ("complete_task", {})):
        (r,) = ecrire(hote, appel(3, nom, id=t["id"], **args))
        apercu = donnees(r)
        (r,) = ecrire(hote, appel(4, nom, id=t["id"], dry_run=False, etag=apercu["etag"], **args))
        assert donnees(r)["ecrit"]
    fin = show(hote, t["id"])
    assert fin["statut"] == "TERMINE" and [e["texte"] for e in fin["etapes"]] == ["Ordre du jour", "Réserver", "Inviter"]
    assert fin["notes"][0]["texte"] == "Salle B"
    versions = hote.todo("task", "history", t["id"], "--format", "json").json()["versions"]
    assert all(v.get("via") == "mcp" for v in versions)


def test_annuler_une_ecriture_de_l_ia(hote):
    t = une(hote.todo, "Appeler Paul")
    (r,) = ecrire(hote, appel(1, "edit_task", id=t["id"], title="Titre de l'IA"))
    (r,) = ecrire(hote, appel(2, "edit_task", id=t["id"], title="Titre de l'IA", dry_run=False, etag=donnees(r)["etag"]))
    (r,) = ecrire(hote, appel(3, "revert_task", id=t["id"]))
    apercu = donnees(r)
    assert apercu["revenir_a_la_version"] == 1 and apercu["contenu"]["titre"] == "Appeler Paul"
    (r,) = ecrire(hote, appel(4, "revert_task", id=t["id"], dry_run=False, etag=apercu["etag"]))
    assert donnees(r)["ecrit"] and show(hote, t["id"])["titre"] == "Appeler Paul"


def test_deplacer(hote):
    assert hote.todo("project", "create", "travail").code == 0
    t = une(hote.todo, "Appeler Paul")
    (r,) = ecrire(hote, appel(1, "move_task", id=t["id"], to_project="travail"))
    (r,) = ecrire(hote, appel(2, "move_task", id=t["id"], to_project="travail", dry_run=False, etag=donnees(r)["etag"]))
    assert donnees(r)["ecrit"]
    assert [x["titre"] for x in hote.todo("list", "-p", "travail", "--format", "json").json()] == ["Appeler Paul"]


def test_avec_le_jeton_de_lecture_l_ecriture_est_refusee_par_le_serveur(hote):
    t = une(hote.todo, "Appeler Paul")
    (r,) = ecrire(hote, appel(1, "add_note", id=t["id"], text="x"), jeton=LECTURE)
    etag = donnees(r)["etag"]                                                               # l'aperçu (lecture) fonctionne
    (r,) = ecrire(hote, appel(2, "add_note", id=t["id"], text="x", dry_run=False, etag=etag), jeton=LECTURE)
    assert "403 read_only_token" in erreur(r) and show(hote, t["id"])["notes"] == []


@pytest.mark.parametrize("nom,args,message", [
    ("edit_task", {}, "rien à modifier"),
    ("add_note", {"text": "x" * 2001}, "de 1 à 2000"),
    ("add_steps", {"steps": []}, "vide"),
    ("add_steps", {"steps": "pas une liste"}, None),
])
def test_arguments_invalides(hote, nom, args, message):
    t = une(hote.todo, "Appeler Paul")
    (r,) = ecrire(hote, appel(1, nom, id=t["id"], **args))
    if message:
        assert message in erreur(r)
    else:
        donnees(r)                                                                          # une chaîne seule vaut une étape


# ---------------------------------------------------------------- états et temps de travail (4.66.0)
def test_etat_temps_et_estimation(hote):
    t = une(hote.todo, "Rapport", "--estimate", "2h")
    for nom, args in (("change_state", {"action": "start"}), ("change_state", {"action": "pause", "note": "attente"}),
                      ("log_time", {"duration": "45m", "note": "plan", "remaining": "1h"}), ("set_remaining", {"remaining": "30m"}),
                      ("edit_task", {"estimate": "3h"})):
        (r,) = ecrire(hote, appel(1, nom, id=t["id"], **args))
        apercu = donnees(r)
        assert apercu["apercu"]
        (r,) = ecrire(hote, appel(2, nom, id=t["id"], dry_run=False, etag=apercu["etag"], **args))
        assert donnees(r)["ecrit"], nom
    fin = show(hote, t["id"])
    assert (fin["etat"], fin["passe_minutes"], fin["reste"], fin["estimation"]) == ("paused", 45, 30, 180)
    assert donnees(r)["tache"]["etat"] == "paused"
    (r,) = dialoguer(hote, appel(3, "list_tasks", status="paused"))
    assert [x["titre"] for x in donnees(r)["tasks"]] == ["Rapport"]
    (r,) = ecrire(hote, appel(4, "change_state", id=t["id"], action="delete"))
    assert "« action »" in erreur(r)
    (r,) = ecrire(hote, appel(5, "add_task", title="Nouvelle", estimate="1h30", dry_run=False))
    assert donnees(r)["tache"]["estimation"] == 90
