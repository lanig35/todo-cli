"""`todo inbox triage` : tri interactif de la boîte (réponses données sur l'entrée standard)."""
import pytest

from outils import jour
from test_hooks import avec, hook  # noqa: F401  (fixture `hook`)


def boite(todo, *args):
    return todo("inbox", "list", *args, "--format", "json").json()


@pytest.fixture
def trois(todo):
    """Trois captures d'âges différents : « Vieille » (la plus ancienne), « Milieu », « Récente »."""
    todo.seed({"cle": "aaaaaaaa-0000-0000-0000-000000000001", "titre": "Vieille", "tags": ["inbox"], "creation": "2026-01-01 10:00",
               "description": "détail un\ndétail deux"},
              {"cle": "bbbbbbbb-0000-0000-0000-000000000002", "titre": "Milieu", "tags": ["inbox", "mail"], "creation": "2026-02-01 10:00"},
              {"cle": "cccccccc-0000-0000-0000-000000000003", "titre": "Récente", "tags": ["inbox"], "creation": "2026-03-01 10:00"})
    return todo


def trier(todo, *reponses, args=(), env=None):
    return todo("inbox", "triage", *args, entree="".join(r + "\n" for r in reponses), env=env)


def tache(todo, titre):
    return todo.une(titre)


# ------------------------------------------------------------------------------------------------ cas simples
def test_boite_vide(todo):
    r = trier(todo)
    assert r.code == 0 and "la boîte est vide" in r.texte


def test_entree_retire_le_tag_sans_autre_changement(trois):
    r = trier(trois, "", "", "")
    assert r.code == 0 and "3 triée(s)" in r.texte and "La boîte est vide" in r.texte
    assert boite(trois) == []
    t = tache(trois, "Milieu")
    assert t["tags"] == ["mail"] and t["priorite"] == "medium" and t["date_echeance"] is None


def test_ordre_la_plus_ancienne_d_abord_et_affichage(trois):
    r = trier(trois, "q")
    assert r.texte.index("Vieille") < r.texte.index("[1/3]") + 40
    assert "[1/3] Vieille" in r.texte and "détail un" in r.texte and "détail deux" in r.texte
    assert "#mail" not in r.texte.split("[2/3]")[0]                              # tags de la tâche suivante pas encore montrés
    assert len(boite(trois)) == 3                                                # quitter ne touche à rien


def test_changements_prepares_puis_appliques_en_une_fois(trois):
    r = trier(trois, "d demain", "p h", "g pro, maison", "e Titre corrigé", "n une note", "", "q")
    assert r.code == 0 and "1 triée(s)" in r.texte
    assert trois.par_titre("Vieille") == []
    t = tache(trois, "Titre corrigé")
    assert t["date_echeance"] == jour(1) and t["priorite"] == "high" and t["tags"] == ["pro", "maison"]
    assert [n["texte"] for n in t["notes"]] == ["une note"]
    assert len(boite(trois)) == 2


def test_une_seule_modification_undo_annule_tout(trois):
    trois("add", "Autre")                                                        # un instantané antérieur : sans lui, `undo` n'a rien à restaurer
    trier(trois, "d demain", "p h", "", "q")
    assert trois("undo").code == 0
    t = tache(trois, "Vieille")
    assert t["tags"] == ["inbox"] and t["priorite"] == "medium" and t["date_echeance"] is None


def test_arguments_demandes_quand_absents(trois):
    r = trier(trois, "d", "demain", "p", "low", "", "q")
    assert r.code == 0
    t = tache(trois, "Vieille")
    assert t["date_echeance"] == jour(1) and t["priorite"] == "low"


def test_annuler_les_changements_prepares(trois):
    trier(trois, "d demain", "p h", "r", "", "q")
    t = tache(trois, "Vieille")
    assert t["date_echeance"] is None and t["priorite"] == "medium" and t["tags"] == []


def test_passer_laisse_dans_la_boite(trois):
    r = trier(trois, "s", "", "s")
    assert r.code == 0 and "2 passée(s)" in r.texte and "1 triée(s)" in r.texte and "2 tâche(s) restent" in r.texte
    assert sorted(t["titre"] for t in boite(trois)) == ["Récente", "Vieille"]


def test_quitter_et_fin_de_saisie(trois):
    assert trier(trois, "", "q").code == 0
    assert sorted(t["titre"] for t in boite(trois)) == ["Milieu", "Récente"]
    r = trier(trois, "")                                                         # plus de réponses : fin de saisie, sans erreur
    assert r.code == 0 and len(boite(trois)) == 1


def test_max(trois):
    r = trier(trois, "", "", args=("--max", "1"))
    assert "1 tâche(s) à trier" in r.texte and len(boite(trois)) == 2
    assert trier(trois, args=("--max", "0")).code == 1


def test_aide_et_commande_inconnue(trois):
    r = trier(trois, "?", "zzz", "q")
    assert "c'est trié" in r.texte and "Commande inconnue" in r.texte


# ------------------------------------------------------------------------------------------------ terminer, supprimer, déplacer
def test_fait_termine_la_tache(trois):
    r = trier(trois, "f", "q")
    assert r.code == 0 and "1 terminée(s)" in r.texte
    assert tache(trois, "Vieille")["statut"] == "TERMINE"
    assert len(boite(trois)) == 2


def test_supprimer_demande_confirmation(trois):
    trois("add", "Autre")
    trier(trois, "x", "n", "q")
    assert len(boite(trois)) == 3
    r = trier(trois, "x", "o", "q")
    assert "1 supprimée(s)" in r.texte and trois.par_titre("Vieille") == []
    assert trois("undo").code == 0 and len(trois.par_titre("Vieille")) == 1      # corbeille : `undo` la rend


def test_deplacer_vers_un_autre_projet(trois):
    trois("project", "create", "perso")
    r = trier(trois, "m perso", "q")
    assert r.code == 0 and "1 déplacée(s)" in r.texte
    assert trois.par_titre("Vieille") == []
    dans_perso = trois("-p", "perso", "list", "--format", "json").json()
    assert [t["titre"] for t in dans_perso] == ["Vieille"] and dans_perso[0]["tags"] == []     # le tag de la boîte n'a pas suivi


def test_deplacer_avec_changements_prepares(trois):
    trois("project", "create", "perso")
    trier(trois, "d demain", "m perso", "q")
    t = trois("-p", "perso", "list", "--format", "json").json()[0]
    assert t["titre"] == "Vieille" and t["date_echeance"] == jour(1) and t["tags"] == []


def test_projet_inconnu_ou_identique(trois):
    r = trier(trois, "m fantome", "m default", "q")
    assert "Projet inconnu" in r.texte and "déjà ce projet" in r.texte
    assert len(boite(trois)) == 3


# ------------------------------------------------------------------------------------------------ erreurs
def test_priorite_invalide(trois):
    r = trier(trois, "p urgent", "q")
    assert "low, medium ou high" in r.texte


def test_echeance_invalide_garde_la_tache_et_le_code_de_sortie(trois):
    r = trier(trois, "d blabla", "", "s", "q")
    assert r.code == 1 and "❌" in r.texte
    assert len(boite(trois)) == 3


# ------------------------------------------------------------------------------------------------ intégration
def test_hooks_par_action(hook, trois):
    env = avec(hook, on_edit=hook.script, on_done=hook.script, on_remove=hook.script)
    # `hook` et `trois` partagent la même instance de test
    trier(hook, "d demain", "", "f", "x", "o", env=env)
    assert [l.split("|")[0] for l in hook.lignes()] == ["on_edit", "on_done", "on_remove"]


def test_projet_option_et_reglage(todo):
    todo("project", "create", "capture")
    todo("-p", "capture", "inbox", "add", "Chez capture")
    assert trier(todo).texte.count("la boîte est vide") == 1
    r = trier(todo, "", args=("-p", "capture"))
    assert "« capture »" in r.texte and "1 triée(s)" in r.texte
    todo("-p", "capture", "inbox", "add", "Encore")
    r = trier(todo, "", env={"TODO_INBOX_PROJECT": "capture"})
    assert "1 triée(s)" in r.texte


def test_journal_et_aucun_verrou_pendant_la_saisie(trois):
    # la commande n'écrit rien tant qu'on n'a pas répondu : une autre commande peut passer entre deux réponses
    r = trier(trois, "q")
    assert r.code == 0 and len(boite(trois)) == 3 and trois("list").code == 0
