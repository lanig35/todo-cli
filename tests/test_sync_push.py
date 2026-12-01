"""`todo sync --push` : la référence arbitre ce qu'une autre machine lui envoie (la plus récente gagne, notes fusionnées)."""
import json

import pytest

from outils import sans_revision
from test_sync_pull import JETON, paire, tombes  # noqa: F401
from todo_cli import config, synchro


def pousse(paire, *args, **kw):
    r = paire.loc("sync", "--push", paire.url, "--format", "json", *args, env={"TODO_CLIENT_TOKEN": JETON, **kw.pop("env", {})})
    assert r.code == 0, r.err
    return r.json()


def note(todo, ident, texte):
    assert todo("note", "add", ident[:8], texte).code == 0


def notes_de(todo, titre):
    return sorted(n["texte"] for n in todo("show", todo.une(titre)["id"][:8], "--format", "json").json()["notes"])


def synchro_initiale(paire, *titres):
    for t in titres:
        paire.ref("add", t)
    paire.bilan()


# ---------------------------------------------------------------- envoi simple
def test_premier_envoi_cree_les_taches_a_la_reference_avec_leurs_revisions(paire):
    paire.loc("add", "A", "--tag", "pro")
    paire.loc("add", "B")
    b = pousse(paire)
    assert b["envoyees"] == 2 and b["ajoutees"] == 2 and b["ecrasees"] == []
    assert paire.ref.taches() == paire.loc.taches()                   # mêmes ids, mêmes contenus, mêmes rev/origine/maj
    assert paire.ref.une("A")["origine"] == "portable"


def test_un_second_envoi_n_envoie_plus_rien(paire):
    paire.loc("add", "A")
    pousse(paire)
    b = pousse(paire)
    assert b["envoyees"] == 0 and b["ajoutees"] == 0 and b["mises_a_jour"] == 0


def test_une_modification_locale_est_envoyee_seule(paire):
    synchro_initiale(paire, "A", "B")
    ident = paire.loc.une("A")["id"]
    paire.loc("task", "edit", ident[:8], "--title", "A2")
    b = pousse(paire)
    assert b["envoyees"] == 1 and b["mises_a_jour"] == 1 and b["ecrasees"] == []
    assert paire.ref.une("A2")["rev"] == 2 and paire.ref.taches() == paire.loc.taches()


def test_l_envoi_ne_modifie_pas_la_base_locale(paire):
    paire.loc("add", "A")
    avant = paire.loc.taches()
    pousse(paire)
    assert paire.loc.taches() == avant


def test_les_etapes_notes_et_recurrence_voyagent(paire):
    paire.loc("add", "A", "--repeat", "weekly", "--due", "demain")
    ident = paire.loc.une("A")["id"][:8]
    paire.loc("step", "add", ident, "première étape")
    paire.loc("note", "add", ident, "une note")
    pousse(paire)
    assert sans_revision(paire.ref.une("A")) == sans_revision(paire.loc.une("A"))


def test_le_lien_d_une_piece_jointe_ne_voyage_pas(paire, tmp_path):
    fichier = tmp_path / "doc.txt"
    fichier.write_text("x")
    paire.loc("add", "A")
    paire.loc("attachment", "add", paire.loc.une("A")["id"][:8], str(fichier), "--link")
    pousse(paire)
    pieces = paire.ref("show", paire.ref.une("A")["id"][:8], "--format", "json").json()["pieces_jointes"]
    assert [p["nom"] for p in pieces] == ["doc.txt"] and all("lien" not in p for p in pieces)


# ---------------------------------------------------------------- conflits
def test_la_version_locale_plus_recente_ecrase_celle_de_la_reference_et_le_rapport_le_dit(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    paire.ref("task", "edit", ident[:8], "--title", "distante")
    paire.loc("task", "edit", ident[:8], "--title", "locale")
    r = paire.loc("sync", "--push", paire.url, env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 0 and "Version de la référence écrasée" in r.out and "'distante'" in r.out
    assert paire.ref.une("locale")["origine"] == "portable"


def test_la_version_plus_ancienne_est_refusee_et_signalee(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    paire.loc("task", "edit", ident[:8], "--title", "locale")
    paire.ref("task", "edit", ident[:8], "--title", "distante")
    b = pousse(paire)
    assert b["conservees"] == 1 and [(e["perdante"], e["titre"]) for e in b["ecrasees"]] == [("entrante", "locale")]
    assert paire.ref.une("distante")                                   # la référence n'a pas bougé
    r = paire.loc("sync", "--push", paire.url, env={"TODO_CLIENT_TOKEN": JETON})
    assert "refusée" in r.out


def test_apres_un_refus_le_pull_ramene_la_version_de_la_reference(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    paire.loc("task", "edit", ident[:8], "--title", "locale")
    paire.ref("task", "edit", ident[:8], "--title", "distante")
    pousse(paire)
    b = paire.bilan()
    assert b["mises_a_jour"] == 1 and paire.loc.une("distante") and [e["perdante"] for e in b["ecrasees"]] == ["locale"]
    assert paire.loc.taches() == paire.ref.taches()


def test_deux_machines_qui_modifient_la_meme_tache_convergent(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    paire.loc("task", "edit", ident[:8], "--title", "locale")
    paire.ref("task", "edit", ident[:8], "--title", "distante")
    paire.loc("sync", "--pull", "--push", paire.url, env={"TODO_CLIENT_TOKEN": JETON})
    assert paire.loc.taches() == paire.ref.taches()
    assert len(paire.loc.taches()) == 1


# ---------------------------------------------------------------- notes
def test_les_notes_de_deux_versions_divergentes_sont_fusionnees(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    note(paire.ref, ident, "note de la référence")
    note(paire.loc, ident, "note locale")
    b = pousse(paire)
    assert b["fusionnees"] == 1
    assert notes_de(paire.ref, "A") == ["note de la référence", "note locale"]


def test_apres_fusion_le_pull_donne_les_deux_notes_et_tout_converge(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    note(paire.ref, ident, "R")
    note(paire.loc, ident, "L")
    pousse(paire)
    paire.bilan()
    assert notes_de(paire.loc, "A") == ["L", "R"] and paire.loc.taches() == paire.ref.taches()


def test_le_pull_fusionne_aussi_les_notes_quand_les_deux_ont_diverge(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    note(paire.loc, ident, "L")
    note(paire.ref, ident, "R")
    b = paire.bilan()
    assert b["fusionnees"] == 1 and notes_de(paire.loc, "A") == ["L", "R"]
    pousse(paire)
    assert paire.loc.taches() == paire.ref.taches() and notes_de(paire.ref, "A") == ["L", "R"]


def test_une_note_commune_n_est_pas_dupliquee(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    note(paire.ref, ident, "commune")
    paire.bilan()
    note(paire.loc, ident, "locale")
    note(paire.ref, ident, "distante")
    pousse(paire)
    assert notes_de(paire.ref, "A") == ["commune", "distante", "locale"]


def test_sans_divergence_une_note_supprimee_reste_supprimee(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    note(paire.ref, ident, "à retirer")
    paire.bilan()
    paire.loc("note", "delete", ident[:8], "1")
    b = pousse(paire)
    assert b["fusionnees"] == 0 and notes_de(paire.ref, "A") == []


def test_fusionner_notes_union_triee_sans_doublon():
    a = [{"date": "2026-01-02 10:00", "texte": "b", "action": "note"}]
    b = [{"date": "2026-01-01 09:00", "texte": "a", "action": "note"}, {"date": "2026-01-02 10:00", "texte": "b", "action": "note"}]
    notes, ajoutees = synchro.fusionner_notes(a, b)
    assert ajoutees == 1 and [n["texte"] for n in notes] == ["a", "b"]
    assert synchro.fusionner_notes(a, a) == (a, 0)


# ---------------------------------------------------------------- suppressions
def test_une_suppression_locale_est_envoyee(paire):
    synchro_initiale(paire, "A", "B")
    ident = paire.loc.une("A")["id"]
    paire.loc("task", "remove", ident[:8], "-y")
    b = pousse(paire)
    assert b["supprimees"] == 1 and ident not in paire.ref.taches() and ident in tombes(paire.ref) and paire.ref.une("B")


def test_une_suppression_ne_se_renvoie_pas_deux_fois(paire):
    synchro_initiale(paire, "A")
    paire.loc("task", "remove", paire.loc.une("A")["id"][:8], "-y")
    pousse(paire)
    b = pousse(paire)
    assert b["supprimees"] == 0 and b["ecrasees"] == []


def test_une_suppression_plus_ancienne_qu_une_modification_de_la_reference_est_refusee(paire):
    synchro_initiale(paire, "A")
    ident = paire.loc.une("A")["id"]
    paire.loc("task", "remove", ident[:8], "-y")
    paire.ref("task", "edit", ident[:8], "--title", "revenue")
    b = pousse(paire)
    assert b["supprimees"] == 0 and paire.ref.une("revenue")
    paire.bilan()                                                      # la modification, plus récente, ressuscite la tâche ici
    assert paire.loc.une("revenue") and ident not in tombes(paire.loc)


def test_supprimer_une_version_de_la_reference_non_echangee_est_signale(paire):
    synchro_initiale(paire, "A")
    ident = paire.loc.une("A")["id"]
    paire.ref("task", "edit", ident[:8], "--title", "modifiée là-bas")
    paire.loc("task", "remove", ident[:8], "-y")
    b = pousse(paire)
    assert b["supprimees"] == 1 and [(e["cause"], e["perdante"]) for e in b["ecrasees"]] == [("supprimee", "locale")]


def test_une_version_locale_plus_recente_sort_la_tache_de_l_archive_de_la_reference(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    paire.ref("task", "done", ident[:8])
    paire.ref("archive", "add")
    paire.loc("task", "edit", ident[:8], "--title", "locale")
    b = pousse(paire)
    assert b["mises_a_jour"] == 1 and paire.ref.une("locale")["id"] == ident
    assert paire.ref("archive", "list", "--format", "json").json() == []


# ---------------------------------------------------------------- simulation et projets
def test_dry_run_ne_change_rien_ni_ici_ni_a_la_reference(paire):
    paire.loc("add", "A")
    b = pousse(paire, "--dry-run")
    assert b["simulation"] and b["ajoutees"] == 1 and paire.ref.taches() == {} and paire.etat() == []
    assert pousse(paire)["ajoutees"] == 1                              # et l'envoi réel part bien de zéro


def test_un_projet_absent_de_la_reference_n_est_pas_cree_sans_option(paire):
    paire.loc("project", "create", "perso")
    paire.loc("add", "A", "-p", "perso")
    r = paire.loc("sync", "--push", paire.url, "-p", "perso", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 1 and "--create-project" in r.err
    assert "perso" not in paire.ref("project", "list").out and paire.etat() == []


def test_create_project_cree_le_projet_et_envoie(paire):
    paire.loc("project", "create", "perso")
    paire.loc("add", "A", "-p", "perso")
    r = paire.loc("sync", "--push", paire.url, "--create-project", "-p", "perso", "--format", "json", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 0 and r.json()["ajoutees"] == 1
    assert [t["titre"] for t in paire.ref("list", "-p", "perso", "--format", "json").json()] == ["A"]


def test_dry_run_avec_create_project_simule_la_creation_sans_rien_creer(paire):
    paire.loc("project", "create", "perso")
    paire.loc("add", "A", "-p", "perso")
    paire.loc("add", "B", "-p", "perso")
    r = paire.loc("sync", "--push", paire.url, "--create-project", "--dry-run", "-p", "perso", "--format", "json", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 0, r.err
    d = r.json()
    assert d["simulation"] and d["projet_a_creer"] and d["ajoutees"] == 2 and d["invalides"] == []
    assert "perso" not in paire.ref("project", "list").out and paire.etat() == []
    texte = paire.loc("sync", "--push", paire.url, "--create-project", "--dry-run", "-p", "perso", env={"TODO_CLIENT_TOKEN": JETON})
    assert texte.code == 0 and "il serait créé" in texte.out


def test_dry_run_sans_create_project_sur_un_projet_absent_propose_l_option(paire):
    paire.loc("project", "create", "perso")
    paire.loc("add", "A", "-p", "perso")
    r = paire.loc("sync", "--push", paire.url, "--dry-run", "-p", "perso", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 1 and "--create-project" in r.err


def test_create_project_sur_un_projet_existant_est_sans_effet(paire):
    paire.ref("project", "create", "perso")
    paire.loc("project", "create", "perso")
    paire.loc("add", "A", "-p", "perso")
    r = paire.loc("sync", "--push", paire.url, "--create-project", "-p", "perso", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 0


def test_create_project_sans_push_est_refuse(paire):
    r = paire.loc("sync", "--pull", paire.url, "--create-project", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 2 and "--push" in r.err


def test_remote_project_pour_l_envoi(paire):
    paire.ref("project", "create", "travail")
    paire.loc("add", "A")
    b = pousse(paire, "--remote-project", "travail")
    assert b["projet"] == "travail" and [t["titre"] for t in paire.ref("list", "-p", "travail", "--format", "json").json()] == ["A"]


# ---------------------------------------------------------------- pull + push, états
def test_pull_et_push_ensemble_donnent_un_bilan_par_sens(paire):
    paire.ref("add", "R")
    paire.loc("add", "L")
    r = paire.loc("sync", "--pull", "--push", paire.url, "--format", "json", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 0
    b = r.json()
    assert b["pull"]["ajoutees"] == 1 and b["push"]["ajoutees"] == 1
    assert paire.loc.taches() == paire.ref.taches() and len(paire.loc.taches()) == 2


def test_pull_et_push_ensemble_en_texte(paire):
    paire.ref("add", "R")
    paire.loc("add", "L")
    r = paire.loc("sync", "--pull", "--push", paire.url, env={"TODO_CLIENT_TOKEN": JETON})
    assert "Synchronisation depuis" in r.out and "Envoi vers" in r.out


def test_un_etat_de_la_4_3_sans_base_declenche_une_lecture_complete(paire):
    paire.ref("add", "A")
    paire.bilan()
    fichier = paire.etat()[0]
    etat = json.loads(fichier.read_text())
    etat.pop("base")
    fichier.write_text(json.dumps(etat))
    b = paire.bilan()
    assert b["lecture_complete"] and b["identiques"] == 1
    assert "base" in json.loads(fichier.read_text())


def test_un_push_avant_tout_pull_puis_un_pull(paire):
    paire.loc("add", "A")
    pousse(paire)
    paire.ref("add", "B")
    b = paire.bilan()
    assert b["lecture_complete"] and b["ajoutees"] == 1 and b["identiques"] == 1


def test_sans_sens_la_commande_refuse(paire):
    r = paire.loc("sync")
    assert r.code == 2 and "--push" in r.err


def test_jeton_refuse_pour_l_envoi(paire):
    paire.loc("add", "A")
    r = paire.loc("sync", "--push", paire.url, env={"TODO_CLIENT_TOKEN": "faux"})
    assert r.code == 1 and "unauthorized" in r.err


# ---------------------------------------------------------------- route et lots
def test_la_route_exige_un_corps_valide(paire):
    c = paire.client()
    from todo_cli.client import ErreurClient
    with pytest.raises(ErreurClient) as e:
        c.pousser("default", {"pas": "de taches"})
    assert e.value.statut == 400
    with pytest.raises(ErreurClient) as e:
        paire.client().pousser("default", {"tasks": [{"task": {"id": "x", "titre": "T"}, "base": [1, "x"]}]})
    assert e.value.statut == 400


def test_une_tache_invalide_est_signalee_sans_arreter_les_autres(paire):
    r = paire.client().pousser("default", {"tasks": [{"task": {"id": "mauvaise", "titre": "   "}, "base": None},
                                                    {"task": {"id": "bonne", "titre": "T"}, "base": None}]})
    assert [i["id"] for i in r["invalides"]] == ["mauvaise"] and r["ajoutees"] == 1
    assert [t["titre"] for t in paire.ref.taches().values()] == ["T"]


def test_la_route_demande_le_jeton(paire):
    import requests
    assert requests.post(paire.url + "/api/v1/sync/push", json={"tasks": []}).status_code == 401


def test_envoi_par_lots(paire, monkeypatch):
    for i in range(5):
        paire.loc("add", f"T{i}")
    paire.loc("add", "à supprimer")
    paire.loc("task", "remove", paire.loc.une("à supprimer")["id"][:8], "-y")
    for k, v in paire.loc.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("TODO_CLIENT_TOKEN", JETON)
    monkeypatch.setattr(config, "_dossier", str(paire.loc.db_dir))
    monkeypatch.setattr(config, "_projet", "default")
    monkeypatch.setattr(synchro, "LOT_ENVOI", 2)
    from todo_cli import revision
    revision.reinitialiser()
    ok, bilan = synchro.pousser(paire.url)
    assert ok and bilan["envoyees"] == 5 and bilan["ajoutees"] == 5 and bilan["tombes"] == 1
    assert len(paire.ref.taches()) == 5
