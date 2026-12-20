"""CouchDB (4.71.0) : connecteur optionnel (`[couchdb]`), `todo couchdb status`, `init`, `drop`, projets retenus, machine de
référence, `admin status`, `admin doctor`, `config show`.

Le serveur est un faux CouchDB HTTP sur 127.0.0.1 (`faux_couchdb.py`), dans le processus du test : `todo` s'y connecte avec
`requests`, comme à un vrai. Les tests contre un vrai CouchDB sont dans `test_couchdb_serveur.py` (`-m couchdb`).
"""
import json
import subprocess
import sys

import pytest

from faux_couchdb import FauxCouchDB
from outils import RACINE
from test_web import JETON, Navigateur

MDP_TODO = "mdp-de-todo"
MDP_ADMIN = "admin-secret"
MDP_LECTEUR = "mdp-lecteur"
SECURITE = {"admins": {"names": ["todo"], "roles": []}, "members": {"names": ["todo"], "roles": ["todo_lecteur"]}}


@pytest.fixture
def couch():
    serveur = FauxCouchDB(admins={"admin": MDP_ADMIN})
    yield serveur
    serveur.arreter()


def env(couch, **autres):
    valeurs = {"TODO_COUCHDB_ENABLED": "1", "TODO_COUCHDB_URL": couch.url, "TODO_COUCHDB_PASSWORD": MDP_TODO,
               "TODO_COUCHDB_ADMIN_PASSWORD": MDP_ADMIN, "TODO_COUCHDB_READER_PASSWORD": MDP_LECTEUR,
               "TODO_SYNC_MACHINE": "pi4", "TODO_COUCHDB_MACHINE": "pi4", "TODO_COUCHDB_INCLUDE": "perso, travail-*",
               "TODO_COUCHDB_EXCLUDE": "travail-b", "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
    valeurs.update(autres)
    return valeurs


@pytest.fixture
def projets(todo):
    for nom in ("perso", "travail-a", "travail-b", "essai"):
        assert todo("project", "create", nom).code == 0
    return todo


# ---------------------------------------------------------------------------------------------- activation, démarrage
def test_desactive_par_defaut(todo, couch):
    for commande in (("status",), ("init",), ("drop", "essai", "--yes")):
        r = todo("couchdb", *commande, env=env(couch, TODO_COUCHDB_ENABLED=None))
        assert r.code == 1 and "le connecteur est désactivé" in r.err and "couchdb.enabled true" in r.err
    assert couch.requetes == []


def test_jamais_importe_au_demarrage():
    """Ne pas reperdre ce que la 4.50.0 a gagné : le CLI n'importe ni requests ni le module du connecteur."""
    code = "import sys; import todo_cli.cli; print([m for m in ('requests', 'todo_cli.couchdb_todo') if m in sys.modules])"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(RACINE), timeout=60,
                       env={"TODO_COUCHDB_ENABLED": "1"})
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"


def test_rien_ne_change_sans_le_connecteur(todo, couch):
    assert todo("add", "Rien", env=env(couch)).code == 0                 # 4.71.0 : aucune écriture ne part vers CouchDB
    assert todo("list", env=env(couch, TODO_COUCHDB_URL="http://injoignable.invalid")).code == 0
    assert couch.requetes == []


# ---------------------------------------------------------------------------------------------- projets retenus
def test_init_simulation_sans_serveur(projets, couch):
    r = projets("couchdb", "init", "--dry-run", "--format", "json", env=env(couch, TODO_COUCHDB_URL="http://injoignable.invalid"))
    assert r.code == 0, r.texte
    d = r.json()
    assert d["dry_run"] is True
    assert [b["database"] for b in d["databases"]] == ["todo-perso", "todo-travail-a"]      # travail-b exclu, essai non retenu
    assert d["users"] == [{"name": "todo", "role": "todo"}, {"name": "todo-lecteur", "role": "todo_lecteur"}]
    assert d["security"] == SECURITE
    assert set(d["design"]["views"]) == {"par_statut", "par_etat", "par_echeance", "par_tag", "par_emplacement"}
    assert 'utilisateur.name === "todo"' in d["design"]["validate_doc_update"]
    assert couch.requetes == []


def test_include_vide_par_defaut(projets, couch):
    d = projets("couchdb", "init", "--dry-run", "--format", "json", env=env(couch, TODO_COUCHDB_INCLUDE=None)).json()
    assert d["databases"] == []
    texte = projets("couchdb", "init", "--dry-run", env=env(couch, TODO_COUCHDB_INCLUDE=None)).sortie
    assert "aucune : [couchdb] include est vide" in texte


def test_include_etoile_et_exclusion(projets, couch):
    d = projets("couchdb", "init", "--dry-run", "--format", "json",
                env=env(couch, TODO_COUCHDB_INCLUDE="*", TODO_COUCHDB_EXCLUDE="essai,default")).json()
    assert [b["project"] for b in d["databases"]] == ["perso", "travail-a", "travail-b"]


def test_prefixe_des_bases(projets, couch):
    d = projets("couchdb", "init", "--dry-run", "--format", "json", env=env(couch, TODO_COUCHDB_DB_PREFIX="maison_")).json()
    assert [b["database"] for b in d["databases"]] == ["maison_perso", "maison_travail-a"]
    d = projets("couchdb", "init", "--dry-run", "--format", "json", env=env(couch, TODO_COUCHDB_DB_PREFIX="1-mauvais")).json()
    assert [b["database"] for b in d["databases"]] == ["todo-perso", "todo-travail-a"]          # invalide : todo- (doctor le dit)


# ---------------------------------------------------------------------------------------------- machine de référence
@pytest.mark.parametrize("attendue, morceau", [("", "[couchdb] machine est vide"), ("autre", "n'est pas la machine de référence")])
def test_init_refuse_hors_de_la_machine_de_reference(projets, couch, attendue, morceau):
    r = projets("couchdb", "init", env=env(couch, TODO_COUCHDB_MACHINE=attendue))
    assert r.code == 1 and morceau in r.err and "« pi4 »" in r.err
    assert couch.requetes == []


def test_drop_refuse_hors_de_la_machine_de_reference(projets, couch):
    r = projets("couchdb", "drop", "essai", "--yes", env=env(couch, TODO_COUCHDB_MACHINE="autre"))
    assert r.code == 1 and "n'est pas la machine de référence" in r.err
    assert couch.requetes == []


# ---------------------------------------------------------------------------------------------- init
def test_init_sans_mot_de_passe_admin(projets, couch):
    r = projets("couchdb", "init", env=env(couch, TODO_COUCHDB_ADMIN_PASSWORD=None))
    assert r.code == 1 and "TODO_COUCHDB_ADMIN_PASSWORD" in r.err and "jamais enregistré" in r.err
    assert couch.requetes == []


def test_init_sans_mot_de_passe_de_todo(projets, couch):
    r = projets("couchdb", "init", env=env(couch, TODO_COUCHDB_PASSWORD=None))
    assert r.code == 1 and "TODO_COUCHDB_PASSWORD" in r.err
    assert couch.requetes == []


def test_init_cree_comptes_bases_securite_et_vues(projets, couch):
    r = projets("couchdb", "init", "--format", "json", env=env(couch))
    assert r.code == 0, r.texte
    d = r.json()
    assert [(u["name"], u["role"], u["result"]) for u in d["users"]] == [("todo", "todo", "créé"),
                                                                        ("todo-lecteur", "todo_lecteur", "créé")]
    assert [(b["database"], b["database_result"], b["security_result"], b["design_result"]) for b in d["databases"]] == [
        ("todo-perso", "créée", "écrite", "créées"), ("todo-travail-a", "créée", "écrite", "créées")]
    assert d["version"] == "3.2.2" and d["supported"] is True
    # Dans le faux CouchDB
    assert couch.utilisateur("todo")["roles"] == ["todo"] and couch.utilisateur("todo")["password"] == MDP_TODO
    assert couch.utilisateur("todo-lecteur")["roles"] == ["todo_lecteur"]
    assert couch.utilisateur("todo-lecteur")["password"] == MDP_LECTEUR
    assert set(couch.bases) == {"_users", "todo-perso", "todo-travail-a"}
    for base in ("todo-perso", "todo-travail-a"):
        assert couch.bases[base]["securite"] == SECURITE
        assert "validate_doc_update" in couch.bases[base]["docs"]["_design/todo"]
    # Tout passe par l'administrateur ; le mot de passe n'est écrit nulle part chez todo
    assert {qui for _, _, qui in couch.requetes} == {"admin"}
    for fichier in projets.dossier.rglob("*"):
        if fichier.is_file():
            assert MDP_ADMIN.encode() not in fichier.read_bytes(), fichier


def test_init_texte(projets, couch):
    r = projets("couchdb", "init", "--format", "text", env=env(couch))
    assert r.code == 0, r.texte
    assert "CouchDB 3.2.2" in r.sortie and "todo-perso" in r.sortie and "Prêt" in r.sortie
    assert "n'a pas été enregistré" in r.sortie


def test_init_est_idempotent_et_garde_les_ajouts_manuels(projets, couch):
    assert projets("couchdb", "init", env=env(couch)).code == 0
    couch.bases["todo-perso"]["securite"]["members"]["names"].append("grafana")     # ajouté à la main
    d = projets("couchdb", "init", "--format", "json", env=env(couch)).json()
    assert [u["result"] for u in d["users"]] == ["inchangé", "inchangé"]
    assert [(b["database_result"], b["security_result"], b["design_result"]) for b in d["databases"]] == [
        ("existante", "conforme", "à jour"), ("existante", "conforme", "à jour")]
    assert "grafana" in couch.bases["todo-perso"]["securite"]["members"]["names"]


def test_init_complete_une_securite_incomplete(projets, couch):
    couch.creer_base("todo-perso", {"admins": {"names": [], "roles": []}, "members": {"names": ["grafana"], "roles": []}})
    d = projets("couchdb", "init", "--format", "json", env=env(couch)).json()
    assert d["databases"][0]["database_result"] == "existante" and d["databases"][0]["security_result"] == "écrite"
    sec = couch.bases["todo-perso"]["securite"]
    assert sec["admins"]["names"] == ["todo"] and sec["members"] == {"names": ["grafana", "todo"], "roles": ["todo_lecteur"]}


def test_init_change_un_mot_de_passe_de_todo_qui_a_change(projets, couch):
    couch.creer_utilisateur("todo", "ancien", ["todo"])
    d = projets("couchdb", "init", "--format", "json", env=env(couch)).json()
    assert d["users"][0]["result"] == "mis à jour"
    assert couch.utilisateur("todo")["password"] == MDP_TODO


def test_init_ajoute_le_role_manquant_sans_toucher_au_mot_de_passe_du_lecteur(projets, couch):
    couch.creer_utilisateur("todo-lecteur", "le-sien", ["autre"])
    d = projets("couchdb", "init", "--format", "json", env=env(couch, TODO_COUCHDB_READER_PASSWORD=None)).json()
    assert d["users"][1]["result"] == "mis à jour"
    assert couch.utilisateur("todo-lecteur")["roles"] == ["autre", "todo_lecteur"]
    assert couch.utilisateur("todo-lecteur")["password"] == "le-sien"


def test_init_lecteur_absent_sans_mot_de_passe(projets, couch):
    r = projets("couchdb", "init", env=env(couch, TODO_COUCHDB_READER_PASSWORD=None))
    assert r.code == 1 and "« todo-lecteur » n'existe pas" in r.err


def test_init_autre_nom_de_lecteur(projets, couch):
    d = projets("couchdb", "init", "--reader", "fauxton", "--format", "json", env=env(couch)).json()
    assert d["users"][1]["name"] == "fauxton" and couch.utilisateur("fauxton")["roles"] == ["todo_lecteur"]


def test_init_sans_base_users(projets, couch):
    del couch.bases["_users"]
    r = projets("couchdb", "init", env=env(couch))
    assert r.code == 1 and "la base _users n'existe pas" in r.err


def test_init_mauvais_mot_de_passe_admin(projets, couch):
    r = projets("couchdb", "init", env=env(couch, TODO_COUCHDB_ADMIN_PASSWORD="faux"))
    assert r.code == 1 and "identifiants refusés" in r.err and "« admin »" in r.err


def test_init_signale_les_bases_orphelines(projets, couch):
    couch.creer_base("todo-ancien-projet")
    d = projets("couchdb", "init", "--format", "json", env=env(couch)).json()
    assert d["orphans"] == ["todo-ancien-projet"]
    assert "todo-ancien-projet" in couch.bases                          # gardée


def test_init_signale_une_version_trop_ancienne(projets, couch):
    couch.version = "3.1.2"
    r = projets("couchdb", "init", "--format", "text", env=env(couch))
    assert r.code == 0 and "CouchDB 3.1.2 : todo attend CouchDB 3.2 ou plus récent" in r.sortie


# ---------------------------------------------------------------------------------------------- sécurité obtenue
def test_securite_des_bases_apres_init(projets, couch):
    """Ce que la sécurité écrite par `init` permet à chacun (selon les règles de CouchDB imitées par le faux serveur)."""
    assert projets("couchdb", "init", env=env(couch)).code == 0
    couch.creer_utilisateur("intrus", "x", [])

    def appel(methode, chemin, compte, mdp, corps=None):
        import base64
        entete = "Basic " + base64.b64encode(f"{compte}:{mdp}".encode()).decode()
        return couch.traiter(methode, chemin, entete, corps)[0]
    assert appel("GET", "/todo-perso", "todo-lecteur", MDP_LECTEUR) == 200            # le lecteur lit
    assert appel("PUT", "/todo-perso/t1", "todo-lecteur", MDP_LECTEUR, {"type": "task"}) == 403   # mais n'écrit pas
    assert appel("PUT", "/todo-perso/t1", "todo", MDP_TODO, {"type": "task"}) == 201  # todo écrit
    assert appel("GET", "/todo-perso", "intrus", "x") == 403                          # les autres ne lisent rien
    assert appel("PUT", "/todo-nouveau", "todo", MDP_TODO) == 401                     # todo ne crée pas de base
    assert appel("PUT", "/todo-perso/_security", "todo", MDP_TODO, SECURITE) == 200   # mais administre les siennes


# ---------------------------------------------------------------------------------------------- status
def test_status_apres_init(projets, couch):
    assert projets("couchdb", "init", env=env(couch)).code == 0
    avant = len(couch.requetes)
    d = projets("couchdb", "status", "--format", "json", env=env(couch)).json()
    assert d["username"] == "todo" and d["roles"] == ["todo"] and d["version"] == "3.2.2"
    assert d["machine"] == "pi4" and d["is_reference"] is True
    par_projet = {p["project"]: p for p in d["projects"]}
    assert par_projet["perso"]["decision"] == "included" and par_projet["perso"]["exists"] is True
    assert par_projet["perso"]["security"] == "ok" and par_projet["perso"]["design"] == "ok"
    assert par_projet["travail-b"]["decision"] == "excluded" and par_projet["essai"]["decision"] == "not_included"
    assert par_projet["essai"]["exists"] is None
    assert {qui for _, _, qui in couch.requetes[avant:]} == {"todo"}                   # status : jamais l'administrateur


def test_status_texte_bases_absentes(projets, couch):
    couch.creer_utilisateur("todo", MDP_TODO, ["todo"])
    r = projets("couchdb", "status", "--format", "text", env=env(couch))
    assert r.code == 0, r.texte
    assert "CouchDB 3.2.2 répond" in r.sortie and "utilisateur « todo »" in r.sortie
    assert "absente" in r.sortie and "todo couchdb init" in r.sortie
    assert "Machine de référence : oui" in r.sortie


def test_status_ailleurs_que_sur_la_reference(projets, couch):
    couch.creer_utilisateur("todo", MDP_TODO, ["todo"])
    r = projets("couchdb", "status", "--format", "text", env=env(couch, TODO_COUCHDB_MACHINE="pi4b"))
    assert r.code == 0 and "Machine de référence : non" in r.sortie and "« pi4b »" in r.sortie


def test_status_securite_a_revoir(projets, couch):
    assert projets("couchdb", "init", env=env(couch)).code == 0
    couch.bases["todo-perso"]["securite"]["members"]["roles"] = []
    couch.bases["todo-perso"]["docs"]["_design/todo"]["views"].pop("par_tag")
    d = projets("couchdb", "status", "--format", "json", env=env(couch)).json()
    perso = next(p for p in d["projects"] if p["project"] == "perso")
    assert perso["security"] == "differs" and perso["design"] == "outdated"


def test_status_aucun_projet_retenu(projets, couch):
    couch.creer_utilisateur("todo", MDP_TODO, ["todo"])
    r = projets("couchdb", "status", "--format", "text", env=env(couch, TODO_COUCHDB_INCLUDE=None))
    assert r.code == 0 and "Aucun projet retenu" in r.sortie


def test_status_identifiants_refuses(projets, couch):
    couch.creer_utilisateur("todo", "autre", ["todo"])
    r = projets("couchdb", "status", env=env(couch))
    assert r.code == 1 and "identifiants refusés" in r.err and MDP_TODO not in r.texte


def test_status_sans_mot_de_passe(projets, couch):
    r = projets("couchdb", "status", env=env(couch, TODO_COUCHDB_PASSWORD=None))
    assert r.code == 1 and "TODO_COUCHDB_PASSWORD" in r.err
    assert couch.requetes == []


def test_status_mot_de_passe_dans_un_fichier(projets, couch, tmp_path):
    couch.creer_utilisateur("todo", MDP_TODO, ["todo"])
    fichier = tmp_path / "couchdb.mdp"
    fichier.write_text(MDP_TODO + "\n", encoding="utf-8")
    r = projets("couchdb", "status", env=env(couch, TODO_COUCHDB_PASSWORD=None, TODO_COUCHDB_PASSWORD_FILE=str(fichier)))
    assert r.code == 0, r.texte


def test_status_serveur_injoignable(projets, couch):
    couch.arreter()
    r = projets("couchdb", "status", env=env(couch))
    assert r.code == 1 and "serveur injoignable" in r.err and "connexion refusée" in r.err


def test_status_json_en_cas_d_erreur(projets, couch):
    r = projets("couchdb", "status", "--format", "json", env=env(couch, TODO_COUCHDB_PASSWORD=None))
    assert r.code == 1 and r.json()["code"] == "couchdb_no_password"


@pytest.mark.parametrize("url", ["serveur:5984", "https://todo:mdp@serveur:6984"])
def test_url_invalide(projets, couch, url):
    r = projets("couchdb", "status", env=env(couch, TODO_COUCHDB_URL=url))
    assert r.code == 1 and "[couchdb] url invalide" in r.err and "mdp" not in r.err


# ---------------------------------------------------------------------------------------------- drop
def test_drop_refuse_un_projet_retenu(projets, couch):
    r = projets("couchdb", "drop", "perso", "--yes", env=env(couch))
    assert r.code == 1 and "encore retenu" in r.err
    assert couch.requetes == []


def test_drop_demande_une_confirmation(projets, couch):
    couch.creer_base("todo-essai")
    r = projets("couchdb", "drop", "essai", env=env(couch))
    assert r.code == 1 and "--yes" in r.err and "todo-essai" in couch.bases


def test_drop_supprime_la_base(projets, couch):
    couch.creer_base("todo-ancien")
    r = projets("couchdb", "drop", "ancien", "--yes", "--format", "json", env=env(couch))
    assert r.code == 0, r.texte
    assert r.json() == {"ok": True, "project": "ancien", "database": "todo-ancien", "deleted": True}
    assert "todo-ancien" not in couch.bases and couch.requetes[-1] == ("DELETE", "/todo-ancien", "admin")


def test_drop_base_absente(projets, couch):
    r = projets("couchdb", "drop", "ancien", "--yes", env=env(couch))
    assert r.code == 1 and "n'existe pas" in r.err


def test_drop_nom_invalide(projets, couch):
    r = projets("couchdb", "drop", "../_users", "--yes", env=env(couch))
    assert r.code == 1 and "nom de projet invalide" in r.err
    assert couch.requetes == []


# ---------------------------------------------------------------------------------------------- sans connexion
def test_admin_status_sans_connexion(projets, couch):
    r = projets("admin", "status", "--format", "json", env=env(couch))
    assert r.code == 0, r.texte
    c = r.json()["connecteurs"]["couchdb"]
    assert c == {"actif": True, "serveur": couch.url, "machine_reference": True, "projets": ["perso", "travail-a"],
                 "dernier_envoi": None, "heures": None, "ancien": True}                 # jamais envoyé : ancien
    texte = projets("admin", "status", "--format", "text", env=env(couch, TODO_COUCHDB_MACHINE="autre")).sortie
    assert "CouchDB" in texte and "2 projet(s) retenu(s)" in texte and "pas la machine de référence" in texte
    inactif = projets("admin", "status", "--format", "json", env=env(couch, TODO_COUCHDB_ENABLED=None)).json()
    assert inactif["connecteurs"]["couchdb"]["actif"] is False
    assert couch.requetes == []


def test_doctor_signale_la_configuration(projets, couch):
    r = projets("admin", "doctor", "--format", "json",
                env=env(couch, TODO_COUCHDB_PASSWORD=None, TODO_COUCHDB_MACHINE="", TODO_COUCHDB_DB_PREFIX="Todo",
                        TODO_COUCHDB_INCLUDE=None, TODO_COUCHDB_URL="ftp://serveur"))
    codes = {c["code"] for c in r.json()["constats"]}
    assert {"invalid_couchdb_url", "invalid_couchdb_prefix", "couchdb_no_password", "not_reference_machine",
            "couchdb_no_project"} <= codes
    assert couch.requetes == []


def test_doctor_rien_quand_tout_va_bien_ou_desactive(projets, couch):
    for e in (env(couch), env(couch, TODO_COUCHDB_ENABLED=None, TODO_COUCHDB_URL="ftp://x")):
        constats = projets("admin", "doctor", "--format", "json", env=e).json()["constats"]
        assert not [c for c in constats if "couchdb" in c["code"] or c["message"].startswith("[couchdb]")]


def test_config_show_masque_le_mot_de_passe(todo, couch):
    todo.config("[couchdb]\npassword = tres-secret\nurl = https://serveur:6984\n")
    r = todo("config", "show", "--format", "json")
    assert r.code == 0 and "tres-secret" not in r.out
    reglages = {x["cle"]: x for x in r.json()["sections"]["couchdb"]["reglages"]} if "sections" in r.json() else None
    assert reglages is None or reglages["password"]["valeur"] == "******** (masqué)"


def test_page_systeme_montre_couchdb(todo, couch, monkeypatch):
    """La page Système montre le connecteur (adresse, projets retenus, machine de référence) sans se connecter au serveur."""
    import html
    import os

    from todo_cli import serveur
    assert todo("project", "create", "perso").code == 0
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for cle, valeur in {**todo.env, **env(couch)}.items():
        monkeypatch.setenv(cle, valeur)
    monkeypatch.setattr("time.sleep", lambda _: None)
    web = Navigateur(serveur.creer_application(token=JETON), todo).connecter()
    page = html.unescape(web.get("/system").text)
    assert "CouchDB" in page and f"{couch.url} · 1 projet(s) retenu(s)" in page and "todo couchdb status" in page
    assert "pas la machine de référence" not in page
    assert couch.requetes == []


# ---------------------------------------------------------------------------------------------- HTTPS (4.73.1)
@pytest.fixture
def couch_tls():
    serveur = FauxCouchDB(admins={"admin": MDP_ADMIN}, tls=True)
    serveur.creer_utilisateur("todo", MDP_TODO, ["todo"])
    yield serveur
    serveur.arreter()


CA_TEST = str(RACINE / "tests" / "certs" / "ca.pem")


def test_https_certificat_refuse_sans_ca_file(projets, couch_tls):
    r = projets("couchdb", "status", env=env(couch_tls))
    assert r.code == 1 and "certificat du serveur refusé (réglage couchdb.ca_file ?)" in r.err


@pytest.mark.parametrize("bundle", [None, "certifi"])
def test_https_avec_ca_file(projets, couch_tls, bundle):
    """`[couchdb] ca_file` l'emporte même si REQUESTS_CA_BUNDLE / CURL_CA_BUNDLE désignent un autre magasin (corrigé en 4.73.1 :
    requests les faisait passer avant le `verify` de la session)."""
    autres = {"TODO_COUCHDB_CA_FILE": CA_TEST}
    if bundle:
        certifi = pytest.importorskip("certifi")
        autres.update(REQUESTS_CA_BUNDLE=certifi.where(), CURL_CA_BUNDLE=certifi.where())
    else:
        autres.update(REQUESTS_CA_BUNDLE=None, CURL_CA_BUNDLE=None)
    r = projets("couchdb", "status", "--format", "json", env=env(couch_tls, **autres))
    assert r.code == 0, r.texte
    assert r.json()["server"].startswith("https://") and r.json()["username"] == "todo"
    assert projets("couchdb", "init", env=env(couch_tls, **autres)).code == 0
    assert projets("couchdb", "push", env=env(couch_tls, **autres)).code == 0


def test_https_adresse_hors_du_certificat(projets, couch_tls):
    """Le certificat de test couvre 127.0.0.1, pas localhost : message qui parle de l'adresse, pas de ca_file."""
    url = couch_tls.url.replace("127.0.0.1", "localhost")
    r = projets("couchdb", "status", env=env(couch_tls, TODO_COUCHDB_URL=url, TODO_COUCHDB_CA_FILE=CA_TEST,
                                             NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost"))
    assert r.code == 1 and "ne couvre pas ce nom" in r.err

