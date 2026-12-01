"""Synchronisation de l'archive : l'emplacement (liste ou archive) suit la version la plus récente ; liaison du projet distant."""
import json

import pytest

from outils import sans_revision
from test_sync_pull import JETON, paire, tombes  # noqa: F401
from test_sync_push import pousse, synchro_initiale
from todo_cli import synchro


def archivees(todo):
    return {t["id"]: t for t in todo("archive", "list", "--format", "json").json()}


def termine_et_archive(todo, titre):
    ident = todo.une(titre)["id"]
    assert todo("task", "done", ident[:8]).code == 0
    assert todo("archive", "add").code == 0
    return ident


# ---------------------------------------------------------------- lecture de l'archive de la référence
def test_la_lecture_complete_ramene_aussi_l_archive_de_la_reference(paire):
    paire.ref("add", "A")
    paire.ref("add", "B")
    termine_et_archive(paire.ref, "A")
    b = paire.bilan()
    assert b["ajoutees"] == 2 and b["archivees"] == 1
    assert [t["titre"] for t in archivees(paire.loc).values()] == ["A"] and list(paire.loc.taches().values())[0]["titre"] == "B"
    assert sans_revision(archivees(paire.loc)) == sans_revision(archivees(paire.ref))      # même contenu, date d'archivage comprise


def test_une_tache_archivee_sur_la_reference_apres_la_synchro_suit_par_le_flux(paire):
    synchro_initiale(paire, "A", "B")
    ident = termine_et_archive(paire.ref, "A")
    b = paire.bilan()
    assert not b["lecture_complete"] and b["mises_a_jour"] == 1 and b["archivees"] == 1
    assert ident in archivees(paire.loc) and ident not in paire.loc.taches()


def test_recuperer_de_l_archive_sur_la_reference_la_remet_dans_la_liste_ici(paire):
    synchro_initiale(paire, "A")
    ident = termine_et_archive(paire.ref, "A")
    paire.bilan()
    assert paire.ref("archive", "restore", ident[:8]).code == 0
    b = paire.bilan()
    assert b["mises_a_jour"] == 1 and b["archivees"] == 0
    assert ident in paire.loc.taches() and archivees(paire.loc) == {}


# ---------------------------------------------------------------- envoi de l'archive
def test_une_tache_terminee_et_archivee_avant_le_premier_envoi_arrive_terminee_et_archivee(paire):
    synchro_initiale(paire, "A")
    ident = termine_et_archive(paire.loc, "A")
    b = pousse(paire)
    assert b["envoyees"] == 1 and b["mises_a_jour"] == 1 and b["archivees"] == 1
    assert ident not in paire.ref.taches() and archivees(paire.ref)[ident]["statut"] == "TERMINE"


def test_un_projet_neuf_recoit_l_archive_au_push(paire):
    paire.loc("add", "A")
    paire.loc("add", "B")
    termine_et_archive(paire.loc, "A")
    b = pousse(paire)
    assert b["ajoutees"] == 2 and b["archivees"] == 1
    assert [t["titre"] for t in archivees(paire.ref).values()] == ["A"] and paire.ref.une("B")


def test_l_envoi_suivant_n_envoie_plus_l_archive(paire):
    paire.loc("add", "A")
    termine_et_archive(paire.loc, "A")
    pousse(paire)
    b = pousse(paire)
    assert b["envoyees"] == 0 and b["archivees"] == 0


def test_la_reference_garde_la_date_d_archivage_de_l_envoi(paire):
    paire.loc("add", "A")
    ident = termine_et_archive(paire.loc, "A")
    pousse(paire)
    assert archivees(paire.ref)[ident]["date_archivage"] == archivees(paire.loc)[ident]["date_archivage"]


# ---------------------------------------------------------------- arbitrage : l'emplacement suit la version la plus récente
def test_archivee_ici_et_modifiee_plus_tard_sur_la_reference_la_modification_gagne(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    termine_et_archive(paire.loc, "A")
    paire.ref("task", "edit", ident[:8], "--title", "A2")
    b = paire.bilan()
    assert [(e["perdante"], e["cause"]) for e in b["ecrasees"]] == [("locale", "remplacee")]
    assert paire.loc.une("A2")["statut"] == "A FAIRE" and archivees(paire.loc) == {}


def test_archivee_ici_apres_la_modification_de_la_reference_l_archivage_gagne(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    paire.ref("task", "edit", ident[:8], "--title", "A2")
    termine_et_archive(paire.loc, "A")
    b = paire.bilan()
    assert b["conservees"] == 1 and ident in archivees(paire.loc)
    b = pousse(paire)
    assert b["mises_a_jour"] == 1 and ident in archivees(paire.ref) and ident not in paire.ref.taches()


def test_notes_des_deux_cotes_fusionnees_dans_la_version_archivee(paire):
    synchro_initiale(paire, "A")
    ident = paire.ref.une("A")["id"]
    paire.ref("note", "add", ident[:8], "côté référence")
    paire.loc("note", "add", ident[:8], "côté portable")
    termine_et_archive(paire.loc, "A")
    b = paire.bilan()
    assert b["fusionnees"] == 1
    archive = archivees(paire.loc)[ident]
    assert sorted(n["texte"] for n in archive["notes"]) == ["côté portable", "côté référence"]
    assert ident not in paire.loc.taches()


def test_la_purge_de_l_archive_se_propage_par_tombe(paire):
    synchro_initiale(paire, "A")
    ident = termine_et_archive(paire.ref, "A")
    paire.bilan()
    assert paire.ref("archive", "purge", ident[:8], "-y").code == 0
    b = paire.bilan()
    assert b["supprimees"] == 1 and archivees(paire.loc) == {}


def test_supprimer_ici_une_tache_deja_archivee_la_est_propage_au_push(paire):
    synchro_initiale(paire, "A")
    ident = termine_et_archive(paire.ref, "A")
    paire.bilan()
    assert paire.loc("archive", "purge", ident[:8], "-y").code == 0
    b = pousse(paire)
    assert b["supprimees"] == 1 and archivees(paire.ref) == {}


def test_annuler_l_archivage_ici_est_une_modification_ordinaire(paire):
    synchro_initiale(paire, "A")
    ident = termine_et_archive(paire.loc, "A")
    pousse(paire)
    assert paire.loc("undo").code == 0                      # l'archivage défait : la tâche revient dans la liste, rev. plus récente
    b = pousse(paire)
    assert b["envoyees"] == 1 and ident in paire.ref.taches() and archivees(paire.ref) == {}


# ---------------------------------------------------------------- simulation et versions
def test_dry_run_n_archive_rien(paire):
    synchro_initiale(paire, "A")
    ident = termine_et_archive(paire.ref, "A")
    b = paire.bilan("--dry-run")
    assert b["archivees"] == 1 and ident in paire.loc.taches() and archivees(paire.loc) == {}


@pytest.mark.parametrize("version, refusee", [("4.4.0", True), ("4.0.9", True), ("4.5.0", False), ("4.10.0", False), ("5.0.0", False), ("inconnue", False)])
def test_version_de_la_reference(version, refusee):
    class Faux:
        def sante(self):
            return {"ok": True, "version": version}
    message = synchro._version_reference(Faux())
    assert bool(message) is refusee
    if refusee:
        assert f"la référence est en {version}" in message and "ou plus des deux côtés" in message


# ---------------------------------------------------------------- route et flux de la référence
def test_la_route_archive_pagine_comme_les_taches(paire):
    for t in "ABC":
        paire.ref("add", t)
    for t in "ABC":
        paire.ref("task", "done", paire.ref.id_de(t))
    paire.ref("archive", "add")
    page, total = paire.client().archive_page(limit=2, start=1)
    reste, total2 = paire.client().archive_page(limit=2, start=3)
    assert total == total2 == 3 and len(page) == 2 and len(reste) == 1


def test_le_flux_marque_les_taches_passees_a_l_archive(paire):
    paire.ref("add", "A")
    ident = termine_et_archive(paire.ref, "A")
    r = paire.client().changements(0, include_docs="true")
    e = [x for x in r["results"] if x.get("id") == ident and x.get("deleted")][-1]
    assert e["archived"] is True and e["task"]["titre"] == "A" and "date_archivage" in e["task"]


def test_archive_list_avec_total(todo):
    for t in "AB":
        todo("add", t)
    todo("task", "done", todo.id_de("A"))
    todo("task", "done", todo.id_de("B"))
    todo("archive", "add")
    d = todo("archive", "list", "--format", "json", "--with-total", "--limit", "1").json()
    assert d["total"] == 2 and d["start"] == 1 and len(d["tasks"]) == 1


# ---------------------------------------------------------------- projets : la liaison survit à un renommage local
def test_renommer_le_projet_local_ne_casse_pas_le_lien_avec_la_reference(paire):
    paire.ref("project", "create", "travail")
    paire.loc("project", "create", "travail")
    paire.loc("project", "use", "travail")
    paire.ref("add", "A", "--project", "travail")
    assert paire.loc("sync", "--pull", paire.url, env={"TODO_CLIENT_TOKEN": JETON}).code == 0
    assert paire.loc("project", "rename", "travail", "boulot").code == 0
    paire.ref("add", "B", "--project", "travail")
    r = paire.loc("sync", "--pull", paire.url, "--format", "json", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 0, r.err
    d = r.json()
    assert d["projet"] == "travail" and d["ajoutees"] == 1 and not d["lecture_complete"]
    assert sorted(t["titre"] for t in paire.loc.taches().values()) == ["A", "B"]


def test_projet_absent_de_la_reference_donne_une_erreur_claire_et_ne_change_rien(paire):
    paire.loc("project", "create", "travail")
    paire.loc("project", "use", "travail")
    paire.loc("add", "A")
    r = paire.loc("sync", "--pull", paire.url, env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code != 0 and "--remote-project" in r.err
    assert [t["titre"] for t in paire.loc.taches().values()] == ["A"]


def test_remote_project_explicite_prime_sur_le_lien_retenu(paire):
    paire.ref("project", "create", "autre")
    paire.ref("add", "A", "--project", "autre")
    r = paire.loc("sync", "--pull", paire.url, "--remote-project", "autre", "--format", "json", env={"TODO_CLIENT_TOKEN": JETON})
    assert r.code == 0 and r.json()["projet"] == "autre"
