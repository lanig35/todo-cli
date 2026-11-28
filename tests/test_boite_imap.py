"""`todo inbox fetch` : relève d'une boîte IMAP (faux serveur local, voir serveur_imap.py)."""
import os
import stat

import pytest

import serveur_imap
from test_boite_courriel import courriel, titres


class Releve:
    def __init__(self, todo):
        self.todo = todo
        self.boite, self.serveur, self.port = serveur_imap.demarrer()

    def __call__(self, *args, entree=None, **reglages):
        env = {"TODO_INBOX_IMAP_HOST": "127.0.0.1", "TODO_INBOX_IMAP_PORT": str(self.port), "TODO_INBOX_IMAP_SECURITY": "none",
               "TODO_INBOX_IMAP_USER": "moi@example.org", "TODO_INBOX_IMAP_PASSWORD": "s3cret"}
        env.update({"TODO_INBOX_" + k.upper(): str(v) for k, v in reglages.items()})
        return self.todo("inbox", "fetch", *args, env=env, entree=entree)


@pytest.fixture
def imap(todo):
    r = Releve(todo)
    yield r
    r.serveur.shutdown()
    r.serveur.server_close()


# ------------------------------------------------------------------------------------------------ nominal
def test_releve_cree_une_tache_par_message_non_lu_et_les_marque_lus(todo, imap):
    imap.boite.ajouter(courriel("Appeler le plombier", "Avant midi", mid="<a@x>"))
    imap.boite.ajouter(courriel("Acheter du pain #courses", mid="<b@x>"))
    imap.boite.ajouter(courriel("Déjà lu", mid="<c@x>"), lu=True)
    r = imap()
    assert r.code == 0, r.err
    assert "2 tâche(s) ajoutée(s)" in r.texte and "2 message(s)" in r.texte
    assert sorted(titres(todo)) == ["Acheter du pain", "Appeler le plombier"]
    t = todo.une("Appeler le plombier")
    assert t["tags"] == ["inbox", "mail"] and t["description"].endswith("Avant midi")
    assert imap.boite.non_lus() == []
    assert imap.boite.dossiers["INBOX"][3]["flags"] == {"\\Seen"}            # le message déjà lu n'a pas été touché


def test_releve_sans_message(todo, imap):
    r = imap()
    assert r.code == 0 and "Aucun message non lu" in r.texte


def test_une_seule_sauvegarde_undo_annule_toute_la_releve(todo, imap):
    todo("inbox", "add", "Existante")
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    imap.boite.ajouter(courriel("Deux", mid="<2@x>"))
    assert imap().code == 0
    assert len(titres(todo)) == 3
    assert todo("undo").code == 0
    assert titres(todo) == ["Existante"]


def test_lecture_sans_modifier_les_indicateurs_avant_la_creation(todo, imap):
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    imap()
    c = imap.boite.commandes()
    assert "UID FETCH" in c and not any("BODY[" in x and "PEEK" not in x for x in imap.boite.journal if "FETCH" in x)


def test_json(todo, imap):
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    imap.boite.ajouter(courriel("Spam", de="x@mal.example", mid="<2@x>"))
    r = imap("--format", "json", allowed_senders="paul@example.org")
    assert r.code == 0
    j = r.json()
    assert j["messages"] == 2 and len(j["creees"]) == 1 and j["creees"][0]["titre"] == "Un"
    assert j["refuses"][0]["raison"] == "sender_not_allowed" and j["erreur"] is None


# ------------------------------------------------------------------------------------------------ règles de `inbox mail`
def test_expediteur_refuse_marque_lu_jamais_supprime(todo, imap):
    imap.boite.ajouter(courriel("Spam", de="x@mal.example", mid="<s@x>"))
    imap.boite.ajouter(courriel("Bon", mid="<b@x>"))
    r = imap(allowed_senders="paul@example.org", imap_after="delete")
    assert r.code == 0 and "refusé" in r.texte
    assert titres(todo) == ["Bon"]
    assert imap.boite.uids() == [1]                                           # le bon a été supprimé, le refusé est resté
    assert imap.boite.dossiers["INBOX"][1]["flags"] == {"\\Seen"}


def test_message_deja_recu_est_ignore(todo, imap):
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    imap()
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))                           # redélivré
    r = imap()
    assert r.code == 0 and "déjà reçu" in r.texte
    assert titres(todo) == ["Un"]
    assert imap.boite.non_lus() == []


def test_message_trop_gros_refuse(todo, imap):
    imap.boite.ajouter(courriel("Gros", "x" * 5000, mid="<g@x>"))
    r = imap(max_mail_size=1)
    assert r.code == 0 and "max_mail_size" in r.texte and titres(todo) == []
    assert not any("BODY" in x for x in imap.boite.journal)                   # jamais téléchargé


def test_pieces_jointes_si_demande(todo, imap):
    imap.boite.ajouter(courriel("Avec pièce", pieces=[("note.txt", b"contenu")], mid="<p@x>"))
    r = imap(mail_attachments="true")
    assert r.code == 0, r.err
    t = todo.une("Avec pièce")
    assert "note.txt" in todo("attachment", "list", t["id"][:8]).texte


# ------------------------------------------------------------------------------------------------ après traitement
def test_after_delete(todo, imap):
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    assert imap(imap_after="delete").code == 0
    assert imap.boite.uids() == [] and titres(todo) == ["Un"]


def test_after_delete_sans_uidplus_ne_purge_pas(todo, imap):
    imap.boite.capacites = "IMAP4rev1"
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    r = imap(imap_after="delete")
    assert r.code == 0 and "UIDPLUS" in r.err + r.out
    assert imap.boite.uids() == [1] and "\\Deleted" in imap.boite.dossiers["INBOX"][1]["flags"]


def test_after_move_cree_le_dossier(todo, imap):
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    assert imap(imap_after="move", imap_done_folder="Traités").code == 0
    assert imap.boite.uids() == []
    assert len(imap.boite.dossiers["Trait&AOk-s"]) == 1                       # nom en UTF-7 modifié


def test_after_move_sans_uidplus_ni_move_copie(todo, imap):
    imap.boite.capacites = "IMAP4rev1"
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    assert imap(imap_after="move").code == 0
    assert len(imap.boite.dossiers["Todo"]) == 1


# ------------------------------------------------------------------------------------------------ simulation, limite
def test_dry_run_ne_modifie_rien(todo, imap):
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    r = imap("--dry-run", imap_after="delete")
    assert r.code == 0 and "Simulation" in r.texte and "Un" in r.texte
    assert titres(todo) == [] and imap.boite.non_lus() == [1]
    assert "INBOX" in imap.boite.lecture_seule_vue
    assert not any(x.startswith("UID STORE") or x.startswith("UID EXPUNGE") for x in imap.boite.journal)


def test_max_laisse_le_reste_pour_plus_tard(todo, imap):
    for i in range(3):
        imap.boite.ajouter(courriel(f"Message {i}", mid=f"<{i}@x>"))
    r = imap("--max", "2")
    assert r.code == 0 and "restent pour le prochain passage" in r.texte
    assert len(titres(todo)) == 2 and imap.boite.non_lus() == [3]
    assert imap("--max", "2").code == 0 and len(titres(todo)) == 3


def test_max_invalide(todo, imap):
    assert imap("--max", "0").code == 1


# ------------------------------------------------------------------------------------------------ robustesse
def test_connexion_coupee_les_taches_deja_creees_sont_gardees_et_le_reste_suit(todo, imap):
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    imap.boite.ajouter(courriel("Deux", mid="<2@x>"))
    imap.boite.panne_apres = 1
    r = imap()
    assert r.code == 1 and "Les tâches sont créées" not in r.err and "Erreur" in r.err
    assert titres(todo) == ["Un"] and imap.boite.non_lus() == [1, 2]          # rien n'a été marqué : le serveur n'a pas pu
    imap.boite.panne_apres = None
    assert imap().code == 0
    assert sorted(titres(todo)) == ["Deux", "Un"]                             # « Un » n'est pas créée deux fois
    assert imap.boite.non_lus() == []


def test_mauvais_mot_de_passe_sans_fuite(todo, imap):
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    r = imap(imap_password="faux-mdp")
    assert r.code == 1 and "connexion refusée" in r.err
    assert "faux-mdp" not in r.out + r.err
    assert titres(todo) == []


def test_serveur_injoignable(todo, imap):
    r = imap(imap_port=1)
    assert r.code == 1 and "injoignable" in r.err


def test_reglages_manquants(todo):
    r = todo("inbox", "fetch")
    assert r.code == 1 and "imap_host" in r.err
    r = todo("inbox", "fetch", env={"TODO_INBOX_IMAP_HOST": "imap.example.org"})
    assert r.code == 1 and "imap_user" in r.err
    r = todo("inbox", "fetch", env={"TODO_INBOX_IMAP_HOST": "imap.example.org", "TODO_INBOX_IMAP_USER": "moi"})
    assert r.code == 1 and "mot de passe" in r.err


def test_en_clair_refuse_hors_localhost(todo):
    r = todo("inbox", "fetch", env={"TODO_INBOX_IMAP_HOST": "imap.example.org", "TODO_INBOX_IMAP_USER": "moi",
                                    "TODO_INBOX_IMAP_PASSWORD": "x", "TODO_INBOX_IMAP_SECURITY": "none"})
    assert r.code == 1 and "localhost" in r.err


# ------------------------------------------------------------------------------------------------ mot de passe
def test_mot_de_passe_par_commande(todo, imap):
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    r = imap(imap_password="", imap_password_command="echo s3cret")
    assert r.code == 0, r.err
    assert titres(todo) == ["Un"]


def test_commande_de_mot_de_passe_en_echec(todo, imap):
    r = imap(imap_password_command="false")
    assert r.code == 1 and "imap_password_command a échoué" in r.err


def test_mot_de_passe_par_fichier_droits_stricts(todo, imap):
    f = todo.dossier / "mdp"
    f.write_text("s3cret\n")
    os.chmod(f, 0o644)
    r = imap(imap_password="", imap_password_file=str(f))
    assert r.code == 1 and "chmod 600" in r.err
    os.chmod(f, 0o600)
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    assert imap(imap_password="", imap_password_file=str(f)).code == 0
    assert titres(todo) == ["Un"]


def test_le_mot_de_passe_n_apparait_pas_dans_config_show_ni_dans_le_journal_du_serveur(todo, imap):
    imap.boite.ajouter(courriel("Un", mid="<1@x>"))
    imap()
    assert not any("s3cret" in x for x in imap.boite.journal)
    r = todo("config", "show", env={"TODO_INBOX_IMAP_PASSWORD": "s3cret"})
    assert "s3cret" not in r.out and "masqué" in r.out
