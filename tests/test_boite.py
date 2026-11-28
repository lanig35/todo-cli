"""Capture rapide : groupe `inbox` (add, file, list, clear), réglages [inbox], `next`, revue et rappel."""
import os
import stat

import pytest

from outils import jour


def titres_boite(todo, *options):
    return [t["titre"] for t in todo("inbox", "list", "--format", "json", *options).json()]


def ancienne(cle, titre, age, **champs):
    """Tâche de la boîte créée il y a `age` jours (pour `todo.seed`)."""
    return dict(cle=cle, titre=titre, tags=["inbox"], creation=jour(-age) + " 09:00", **champs)


# ------------------------------------------------------------------------------------------------ inbox add
def test_add_un_texte_applique_la_saisie_rapide_et_pose_le_tag(todo):
    r = todo("inbox", "add", "Appeler Paul demain !high #pro")
    assert r.code == 0 and "1 tâche(s) ajoutée(s)" in r.texte
    t = todo.une("Appeler Paul")
    assert t["tags"] == ["inbox", "pro"] and t["priorite"] == "high" and t["date_echeance"] == jour(1)


def test_add_literal_garde_le_texte(todo):
    todo("inbox", "add", "--literal", "Appeler Paul demain #pro")
    t = todo.une("Appeler Paul demain #pro")
    assert t["tags"] == ["inbox"] and t["date_echeance"] is None


def test_add_description(todo):
    todo("inbox", "add", "Idée", "--desc", "à creuser")
    assert todo.une("Idée")["description"] == "à creuser"


def test_add_entree_standard_une_tache_par_ligne(todo):
    r = todo("inbox", "add", entree="acheter des piles\n\n  \nappeler Paul !high\n")
    assert r.code == 0 and "2 tâche(s) ajoutée(s)" in r.texte
    assert sorted(titres_boite(todo)) == ["acheter des piles", "appeler Paul"]


def test_add_tiret_lit_aussi_l_entree_standard(todo):
    assert todo("inbox", "add", "-", entree="une\ndeux\n").code == 0
    assert len(titres_boite(todo)) == 2


def test_ligne_indentee_complete_la_tache_precedente(todo):
    todo("inbox", "add", entree="Préparer le voyage à Lyon\n    train 8h12\n\thôtel à confirmer\nRenouveler passeport\n")
    assert todo.une("Préparer le voyage à Lyon")["description"] == "train 8h12\nhôtel à confirmer"
    assert todo.une("Renouveler passeport")["description"] == ""


def test_titre_trop_long_est_coupe_et_garde_en_description(todo):
    long = "mot " * 80
    todo("inbox", "add", "--literal", long)
    t = todo("inbox", "list", "--format", "json").json()[0]
    assert len(t["titre"]) <= 201 and t["titre"].endswith("…") and t["description"] == long.strip()


def test_add_sans_rien_a_lire(todo):
    r = todo("inbox", "add", entree="")
    assert r.code == 0 and "Rien à ajouter" in r.texte
    assert titres_boite(todo) == []


def test_add_desc_refuse_avec_l_entree_standard(todo):
    r = todo("inbox", "add", "--desc", "x", entree="a\n")
    assert r.code == 1 and "--desc" in r.texte


def test_un_lot_est_une_seule_sauvegarde_et_undo_l_annule_d_un_coup(todo):
    todo("add", "Existante")
    avant = len(list((todo.db_dir / "backups").glob("*"))) if (todo.db_dir / "backups").exists() else 0
    todo("inbox", "add", entree="a\nb\nc\n")
    apres = len(list((todo.db_dir / "backups").glob("*")))
    assert apres == avant + 1
    assert todo("undo").code == 0
    assert titres_boite(todo) == [] and todo.une("Existante")


def test_json_decrit_les_taches_creees(todo):
    r = todo("inbox", "add", "--format", "json", entree="a\nb\n")
    d = r.json()
    assert d["ok"] and d["action"] == "add" and d["count"] == 2 and sorted(t["titre"] for t in d["tasks"]) == ["a", "b"]
    assert all("inbox" in t["tags"] for t in d["tasks"])


def test_dry_run_ne_modifie_rien(todo):
    r = todo("inbox", "add", "--dry-run", entree="a\nb\n")
    assert r.code == 0 and "Simulation : 2" in r.texte
    assert titres_boite(todo) == []
    d = todo("inbox", "add", "--dry-run", "--format", "json", entree="a #x\n").json()
    assert d["dry_run"] and d["count"] == 1 and d["taches"][0]["tags"] == ["inbox", "x"]
    assert titres_boite(todo) == []


# ------------------------------------------------------------------------------------------------ doublons et limites
def test_doublons_ignores_dans_le_lot_et_dans_la_boite(todo):
    r = todo("inbox", "add", entree="lait\nlait\npain\n")
    assert "2 tâche(s) ajoutée(s)" in r.texte and "1 doublon(s) ignoré(s)" in r.texte
    r = todo("inbox", "add", "lait")
    assert r.code == 0 and "Rien à ajouter" in r.texte
    assert sorted(titres_boite(todo)) == ["lait", "pain"]


def test_une_tache_triee_n_est_plus_un_doublon(todo):
    todo("inbox", "add", "lait")
    todo("inbox", "clear", todo.id_de("lait"))
    todo("inbox", "add", "lait")
    assert len(todo.par_titre("lait")) == 2


def test_keep_duplicates(todo):
    todo("inbox", "add", "--keep-duplicates", entree="lait\nlait\n")
    assert titres_boite(todo) == ["lait", "lait"]


def test_max_depasse_ne_cree_rien(todo):
    r = todo("inbox", "add", "--max", "2", entree="a\nb\nc\n")
    assert r.code == 1 and "maximum" in r.texte and "Rien n'a été créé" in r.texte
    assert titres_boite(todo) == []


def test_max_per_run_par_variable_et_max_invalide(todo):
    assert todo("inbox", "add", entree="a\nb\n", env={"TODO_INBOX_MAX_PER_RUN": "1"}).code == 1
    assert todo("inbox", "add", "--max", "0", "x").code == 1
    assert titres_boite(todo) == []


# ------------------------------------------------------------------------------------------------ inbox file
@pytest.fixture
def fichier(todo):
    chemin = todo.dossier / "inbox.txt"
    chemin.write_text("a faire !high\n  détail\nautre #x\n")
    chemin.chmod(0o640)
    return chemin


def test_file_importe_puis_vide_le_fichier(todo, fichier):
    r = todo("inbox", "file", fichier)
    assert r.code == 0 and "2 tâche(s) ajoutée(s)" in r.texte
    t = todo.une("a faire")
    assert t["tags"] == ["inbox", "file"] and t["priorite"] == "high" and t["description"] == "détail"
    assert fichier.exists() and fichier.read_text() == "" and stat.S_IMODE(fichier.stat().st_mode) == 0o640
    assert not (todo.dossier / "inbox.txt.processing").exists()


def test_file_keep_garde_le_contenu(todo, fichier):
    todo("inbox", "file", fichier, "--keep")
    assert fichier.read_text().startswith("a faire")
    assert todo("inbox", "file", fichier, "--keep").code == 0           # relance : tout est déjà dans la boîte
    assert len(titres_boite(todo)) == 2


def test_file_dry_run_laisse_le_fichier(todo, fichier):
    contenu = fichier.read_text()
    assert todo("inbox", "file", fichier, "--dry-run").code == 0
    assert fichier.read_text() == contenu and titres_boite(todo) == []


def test_file_introuvable(todo):
    r = todo("inbox", "file", todo.dossier / "absent.txt")
    assert r.code == 1 and "introuvable" in r.texte


def test_file_echec_remet_le_fichier_en_place(todo, fichier):
    contenu = fichier.read_text()
    r = todo("inbox", "file", fichier, "--max", "1")
    assert r.code == 1
    assert fichier.read_text() == contenu and not (todo.dossier / "inbox.txt.processing").exists()
    assert titres_boite(todo) == []


def test_file_refuse_un_reste_d_import_interrompu(todo, fichier):
    reste = todo.dossier / "inbox.txt.processing"
    reste.write_text("oublié\n")
    r = todo("inbox", "file", fichier)
    assert r.code == 1 and "interrompu" in r.texte
    assert reste.read_text() == "oublié\n" and fichier.read_text().startswith("a faire")


def test_file_literal(todo, fichier):
    todo("inbox", "file", fichier, "--literal")
    assert todo.une("a faire !high")["priorite"] == "medium"


# ------------------------------------------------------------------------------------------------ inbox list / clear
def test_list_la_plus_ancienne_d_abord_et_a_faire_seulement(todo):
    todo.seed(ancienne("bte00001", "Récente", 1), ancienne("bte00002", "Vieille", 10),
              ancienne("bte00003", "Terminée", 5, statut="TERMINE", terminee=jour(-1) + " 10:00"),
              dict(cle="bte00004", titre="Hors boîte", creation=jour(-20) + " 09:00"))
    assert titres_boite(todo) == ["Vieille", "Récente"]
    ages = [t["age_jours"] for t in todo("inbox", "list", "--format", "json").json()]
    assert ages == [10, 1]
    assert [l.split("\t")[5] for l in todo("inbox", "list", "--format", "plain").out.splitlines()] == ["Vieille", "Récente"]


def test_list_texte_et_boite_vide(todo):
    assert "Boîte vide" in todo("inbox", "list", "--format", "text").texte
    todo.seed(ancienne("bte00001", "Vieille", 10))
    r = todo("inbox", "list", "--format", "text")
    assert "À TRIER (1)" in r.sortie and "Vieille" in r.sortie and "il y a 10 j" in r.sortie


def test_clear_retire_seulement_le_tag(todo):
    todo("inbox", "add", entree="a #pro\nb\n")
    r = todo("inbox", "clear", todo.id_de("a"), todo.id_de("b"))
    assert r.code == 0
    assert todo.une("a")["tags"] == ["pro"] and todo.une("b")["tags"] == []
    assert titres_boite(todo) == []


def test_clear_identifiant_inconnu(todo):
    assert todo("inbox", "clear", "zzzzzzzz").code == 1


# ------------------------------------------------------------------------------------------------ réglages
def test_tag_personnalise(todo):
    todo("inbox", "add", "idée", env={"TODO_INBOX_TAG": "Entrant"})
    assert todo.une("idée")["tags"] == ["entrant"]
    assert titres_boite(todo, ) == []                                        # le tag par défaut ne le voit pas
    assert [t["titre"] for t in todo("inbox", "list", "--format", "json", env={"TODO_INBOX_TAG": "entrant"}).json()] == ["idée"]
    todo("inbox", "clear", todo.id_de("idée"), env={"TODO_INBOX_TAG": "entrant"})
    assert todo.une("idée")["tags"] == []


def test_projet_de_destination(todo):
    todo("project", "create", "boite")
    env = {"TODO_INBOX_PROJECT": "boite"}
    assert todo("inbox", "add", "dans la boîte", env=env).code == 0
    assert [t["titre"] for t in todo("list", "-p", "boite", "--format", "json").json()] == ["dans la boîte"]
    assert todo("list", "--format", "json").json() == []
    assert [t["titre"] for t in todo("inbox", "list", "--format", "json", env=env).json()] == ["dans la boîte"]
    todo("inbox", "add", "ici", "-p", "default", env=env)                    # -p remplace le réglage
    assert [t["titre"] for t in todo("list", "--format", "json").json()] == ["ici"]


def test_projet_de_destination_inexistant(todo):
    r = todo("inbox", "add", "x", env={"TODO_INBOX_PROJECT": "absent"})
    assert r.code == 1 and "absent" in r.texte and "[inbox] project" in r.texte


def test_reglages_visibles(todo):
    assert todo("config", "get", "inbox.tag").sortie.strip() == "inbox"
    assert todo("config", "get", "inbox.max_per_run").sortie.strip() == "100"
    assert todo("config", "get", "inbox.hide_from_next").sortie.strip().lower() in ("true", "1", "oui")


# ------------------------------------------------------------------------------------------------ hooks
def test_hook_on_add_pour_chaque_tache_du_lot(todo):
    journal = todo.dossier / "hook.log"
    env = {"TODO_HOOKS_ON_ADD": f"sh -c 'echo \"$TODO_EVENT|$TODO_TITLE\" >> {journal}'"}
    assert todo("inbox", "add", entree="a\nb\n", env=env).code == 0
    assert sorted(journal.read_text().split()) == ["add|a", "add|b"]


def test_hook_before_add_refuse_une_tache_sans_bloquer_les_autres(todo):
    script = todo.dossier / "refus.sh"
    script.write_text('#!/bin/sh\n[ "$TODO_TITLE" = "interdit" ] && exit 1\nexit 0\n')
    script.chmod(0o755)
    r = todo("inbox", "add", entree="ok1\ninterdit\nok2\n", env={"TODO_HOOKS_BEFORE_ADD": str(script)})
    assert r.code == 1 and "refusée(s) par un hook" in r.texte
    assert sorted(titres_boite(todo)) == ["ok1", "ok2"]


# ------------------------------------------------------------------------------------------------ next
def test_next_ne_propose_pas_les_taches_non_triees(todo):
    todo("add", "Vrai travail")
    todo("inbox", "add", "Capture !high")
    r = todo("next", "--format", "json")
    assert [t["titre"] for t in r.json()] == ["Vrai travail"]
    texte = todo("next", "--format", "text").sortie
    assert "Vrai travail" in texte and "1 tâche(s) à trier" in texte and "todo inbox list" in texte


def test_next_avec_le_tag_de_la_boite_ou_sans_masquage(todo):
    todo("add", "Vrai travail")
    todo("inbox", "add", "Capture !high")
    assert [t["titre"] for t in todo("next", "--tag", "inbox", "--format", "json").json()] == ["Capture"]
    assert todo("next", "--format", "json", env={"TODO_INBOX_HIDE_FROM_NEXT": "0"}).json()[0]["titre"] == "Capture"


def test_next_boite_seule(todo):
    todo("inbox", "add", "Capture")
    r = todo("next", "--format", "text")
    assert "Rien à faire" in r.sortie and "1 tâche(s) à trier" in r.sortie


def test_triee_la_tache_redevient_proposee(todo):
    todo("inbox", "add", "Capture")
    todo("inbox", "clear", todo.id_de("Capture"))
    assert [t["titre"] for t in todo("next", "--format", "json").json()] == ["Capture"]


# ------------------------------------------------------------------------------------------------ revue
def test_revue_section_a_trier(todo):
    todo.seed(ancienne("bte00001", "Capturée il y a longtemps", 45), ancienne("bte00002", "Capturée hier", 1),
              dict(cle="bte00003", titre="Traîne normalement", creation=jour(-45) + " 09:00"))
    d = todo("report", "review", "--format", "json").json()
    assert [t["titre"] for t in d["a_trier"]["taches"]] == ["Capturée il y a longtemps", "Capturée hier"]
    assert d["a_trier"]["tag"] == "inbox" and d["bilan"]["a_trier"] == 2
    assert [t["titre"] for t in d["qui_trainent"]["taches"]] == ["Traîne normalement"]     # pas listée deux fois
    texte = todo("report", "review", "--format", "text").sortie
    assert "À TRIER" in texte and "Capturée il y a longtemps" in texte
    plain = todo("report", "review", "--format", "plain").out
    assert "a_trier\t" in plain


# ------------------------------------------------------------------------------------------------ rappel
def test_rappel_signale_les_taches_non_triees_depuis_trop_longtemps(todo):
    todo.seed(ancienne("bte00001", "Vieille", 5), ancienne("bte00002", "Fraîche", 0))
    r = todo("reminder", "check", "--format", "text")
    assert "1 tâche(s) à trier" in r.sortie and "todo inbox list" in r.sortie
    d = todo("reminder", "check", "--format", "json").json()
    assert d["inbox"]["total"] == 1 and d["inbox"]["depuis_jours"] == 3 and d["inbox"]["taches"][0]["titre"] == "Vieille"


def test_rappel_muet_quand_la_boite_est_recente(todo):
    todo("inbox", "add", "Fraîche")
    assert todo("reminder", "check", "--format", "text").sortie.strip() == ""
    assert todo("reminder", "check", "--format", "json").json()["inbox"]["total"] == 0


def test_rappel_delai_reglable_et_resume_d_invite(todo):
    todo.seed(ancienne("bte00001", "Un peu vieille", 2))
    assert todo("reminder", "check", "--format", "text").sortie.strip() == ""
    env = {"TODO_INBOX_WARN_AFTER": "1d"}
    assert "1 tâche(s) à trier" in todo("reminder", "check", "--format", "text", env=env).sortie
    todo("reminder", "check", "--write-status", env=env)
    assert "📥 1" in (todo.db_dir / "remind_status").read_text()
