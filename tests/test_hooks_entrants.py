"""Webhook entrant générique (POST /api/v1/hooks/<source>) : signature, création, application des changements, cas limites."""
import json
import os
import sys

import pytest

from outils import RACINE

pytest.importorskip("flask")
sys.path.insert(0, str(RACINE))
from todo_cli import hooks_entrants, serveur  # noqa: E402

SECRET = "secret-de-test"
ISSUE = {"id": "github:lanig35/todo-cli#145", "title": "#145 Le menu déborde", "state": "open",
         "url": "https://github.com/lanig35/todo-cli/issues/145", "tags": ["Bug", "good first issue"],
         "updated": "2026-12-15T10:00:00Z"}


@pytest.fixture
def todo_gh(todo):
    assert todo("project", "create", "gh").code == 0
    return todo


@pytest.fixture
def client(todo_gh, monkeypatch):
    def fabriquer(**env):
        for k in [k for k in os.environ if k.startswith("TODO_")]:
            monkeypatch.delenv(k)
        reglages = {"TODO_INBOUND_SOURCES": "github=gh", "TODO_INBOUND_SECRET_GITHUB": SECRET, **env}
        for k, v in {**todo_gh.env, **reglages}.items():
            if v is not None:
                monkeypatch.setenv(k, v)
        return serveur.creer_application(token="jeton", web=False).test_client()
    return fabriquer


def envoyer(c, element, secret=SECRET, source="github", signature=None):
    corps = json.dumps(element).encode()
    entetes = {"Content-Type": "application/json"}
    if signature is not False:
        entetes["X-Todo-Signature"] = signature or hooks_entrants.signature(secret, corps)
    return c.post(f"/api/v1/hooks/{source}", data=corps, headers=entetes)


def plus_tard(heure, **champs):
    return {**ISSUE, "updated": f"2026-12-15T{heure}:00:00Z", **champs}


def taches(todo):
    return {t["id"]: t for t in todo("list", "-p", "gh", "--format", "json").json()}


# ---------------------------------------------------------------- création, idempotence
def test_cree_la_tache_dans_la_liste_du_projet(client, todo_gh):
    r = envoyer(client(), ISSUE)
    assert r.status_code == 201
    bilan = r.get_json()
    assert bilan["action"] == "created" and bilan["project"] == "gh" and bilan["changes"] == ["created"]
    t = taches(todo_gh)[bilan["task"]]
    assert t["titre"] == "#145 Le menu déborde" and t["statut"] == "A FAIRE"
    assert sorted(t["tags"]) == ["bug", "github", "good first issue"]       # la source en tag ; pas de tag de la boîte
    assert ISSUE["url"] in t["description"]
    assert (todo_gh.db_dir / "projects" / "gh" / hooks_entrants.FICHIER).exists()


def test_renvoyer_le_meme_etat_ne_cree_pas_de_doublon(client, todo_gh):
    c = client()
    id_ = envoyer(c, ISSUE).get_json()["task"]
    r = envoyer(c, ISSUE)
    assert r.status_code == 200 and r.get_json()["action"] == "unchanged" and r.get_json()["task"] == id_
    assert len(taches(todo_gh)) == 1


def test_l_historique_note_la_source(client, todo_gh):
    id_ = envoyer(client(), ISSUE).get_json()["task"]
    assert "via github" in todo_gh("task", "history", "-p", "gh", id_).texte


def test_sans_signature_ou_mauvaise_signature_refuse(client, todo_gh):
    c = client()
    assert envoyer(c, ISSUE, signature=False).status_code == 401
    assert envoyer(c, ISSUE, secret="autre").get_json()["error"]["code"] == "invalid_signature"
    assert envoyer(c, ISSUE, signature="sha256=" + "0" * 64).status_code == 401
    assert taches(todo_gh) == {}


def test_n_utilise_pas_le_jeton_de_l_api(client):
    c = client()
    corps = json.dumps(ISSUE).encode()
    r = c.post("/api/v1/hooks/github", data=corps, headers={"Authorization": "Bearer jeton", "Content-Type": "application/json"})
    assert r.status_code == 401 and r.get_json()["error"]["code"] == "invalid_signature"


def test_source_inconnue_ou_desactivee(client):
    assert envoyer(client(), ISSUE, source="gitea").get_json()["error"]["code"] == "unknown_source"
    assert envoyer(client(), ISSUE, source="GitHub").status_code == 404
    assert envoyer(client(TODO_INBOUND_SOURCES=None), ISSUE).status_code == 404


def test_sans_secret_la_source_est_refusee(client, todo_gh):
    r = envoyer(client(TODO_INBOUND_SECRET_GITHUB=None), ISSUE)
    assert r.status_code == 503 and r.get_json()["error"]["code"] == "no_secret"
    assert taches(todo_gh) == {}


def test_secret_commun_et_secret_propre_prioritaire(client):
    assert envoyer(client(TODO_INBOUND_SECRET_GITHUB=None, TODO_INBOUND_SECRET="commun"), ISSUE, secret="commun").status_code == 201
    c = client(TODO_INBOUND_SECRET="commun")                     # le secret propre à la source l'emporte
    assert envoyer(c, plus_tard("11"), secret="commun").status_code == 401
    assert envoyer(c, plus_tard("11"), secret=SECRET).status_code == 200


def test_projet_de_la_source_inexistant(client):
    r = envoyer(client(TODO_INBOUND_SOURCES="github=absent"), plus_tard("10", state="closed"))
    assert r.status_code == 404 and r.get_json()["error"]["code"] == "unknown_project"


# ---------------------------------------------------------------- changements
def test_titre_et_tags_seulement_ce_qui_a_change(client, todo_gh):
    c = client()
    id_ = envoyer(c, ISSUE).get_json()["task"]
    assert todo_gh("task", "edit", "-p", "gh", id_, "--add-tag=perso", "-y").code == 0      # tag ajouté à la main
    r = envoyer(c, plus_tard("11", title="#145 Le menu déborde sur téléphone", tags=["bug", "web"]))
    assert r.get_json()["changes"] == ["title", "tags_added", "tags_removed"]
    t = taches(todo_gh)[id_]
    assert t["titre"] == "#145 Le menu déborde sur téléphone"
    assert sorted(t["tags"]) == ["bug", "github", "perso", "web"]      # « good first issue » retiré, « perso » gardé


def test_un_etat_plus_ancien_ne_change_rien(client, todo_gh):
    c = client()
    id_ = envoyer(c, plus_tard("12")).get_json()["task"]
    r = envoyer(c, plus_tard("11", title="Ancien titre", state="closed"))
    assert r.get_json()["action"] == "unchanged"
    assert taches(todo_gh)[id_]["titre"] == ISSUE["title"] and taches(todo_gh)[id_]["statut"] == "A FAIRE"


def test_fermer_termine_et_rouvrir_rouvre(client, todo_gh):
    c = client()
    id_ = envoyer(c, ISSUE).get_json()["task"]
    assert envoyer(c, plus_tard("11", state="closed")).get_json()["changes"] == ["done"]
    assert taches(todo_gh)[id_]["statut"] == "TERMINE"
    assert envoyer(c, plus_tard("12", state="open")).get_json()["changes"] == ["reopened"]
    assert taches(todo_gh)[id_]["statut"] == "A FAIRE"


def test_fermer_termine_meme_avec_des_etapes_ouvertes(client, todo_gh):
    c = client()
    id_ = envoyer(c, ISSUE).get_json()["task"]
    assert todo_gh("step", "add", "-p", "gh", id_, "Écrire le test").code == 0
    todo_gh.config("[steps]\non_done = refuse\n")
    assert envoyer(c, plus_tard("11", state="closed")).get_json()["changes"] == ["done"]


def test_une_tache_terminee_a_la_main_n_est_pas_rouverte(client, todo_gh):
    c = client()
    id_ = envoyer(c, ISSUE).get_json()["task"]
    assert todo_gh("done", "-p", "gh", id_).code == 0
    r = envoyer(c, plus_tard("11", title="#145 Nouveau titre"))          # l'issue change, mais reste ouverte
    assert r.get_json()["changes"] == ["title"]
    assert taches(todo_gh)[id_]["statut"] == "TERMINE"


def test_rouvrir_une_tache_archivee(client, todo_gh):
    c = client()
    id_ = envoyer(c, ISSUE).get_json()["task"]
    envoyer(c, plus_tard("11", state="closed"))
    assert todo_gh("archive", "add", "-p", "gh", id_).code == 0
    assert id_ not in taches(todo_gh)
    assert envoyer(c, plus_tard("12", state="open")).get_json()["changes"] == ["restored", "reopened"]
    assert taches(todo_gh)[id_]["statut"] == "A FAIRE"


def test_element_inconnu_deja_ferme_ignore_puis_cree_s_il_rouvre(client, todo_gh):
    c = client()
    r = envoyer(c, plus_tard("10", state="closed"))
    assert r.status_code == 200 and r.get_json()["action"] == "ignored" and r.get_json()["reason"] == "closed"
    assert taches(todo_gh) == {}
    r = envoyer(c, plus_tard("11", state="open"))
    assert r.status_code == 201 and r.get_json()["action"] == "created"


def test_une_tache_supprimee_a_la_main_n_est_jamais_recreee(client, todo_gh):
    c = client()
    id_ = envoyer(c, ISSUE).get_json()["task"]
    assert todo_gh("task", "remove", "-p", "gh", id_, "-y").code == 0
    for heure, etat in (("11", "open"), ("12", "closed"), ("13", "open")):
        r = envoyer(c, plus_tard(heure, state=etat, title=f"titre {heure}"))
        assert r.get_json()["action"] == "ignored" and r.get_json()["reason"] == "deleted"
    assert taches(todo_gh) == {}


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize("element, statut, code", [
    ({**ISSUE, "priority": "high"}, 400, "invalid_body"),
    ({k: v for k, v in ISSUE.items() if k != "updated"}, 422, "invalid_date"),
    ({**ISSUE, "updated": "hier"}, 422, "invalid_date"),
    ({**ISSUE, "state": "merged"}, 422, "invalid_state"),
    ({**ISSUE, "url": "javascript:alert(1)"}, 422, "invalid_url"),
    ({**ISSUE, "title": "  "}, 422, "empty_title"),
    ({**ISSUE, "tags": "bug"}, 400, "invalid_body"),
    ({**ISSUE, "title": "x" * 501}, 422, "too_long"),
])
def test_corps_refuse(client, todo_gh, element, statut, code):
    r = envoyer(client(), element)
    assert (r.status_code, r.get_json()["error"]["code"]) == (statut, code)
    assert taches(todo_gh) == {}


def test_lire_element_normalise():
    e = hooks_entrants.lire_element({"id": " a\nb ", "title": "T", "tags": ["Good, First", " Bug ", "bug", ""],
                                     "updated": "2026-12-15T11:00:00+01:00"})
    assert e["id"] == "a b" and e["etat"] == "open"
    assert e["tags"] == ["bug", "good first"]
    assert e["maj"].isoformat() == "2026-12-15T10:00:00+00:00"


def test_sources_ignore_les_entrees_invalides(monkeypatch, todo):
    for k, v in todo.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("TODO_INBOUND_SOURCES", "github=gh, Maison=perso, =x, rss=, ha=Projet Invalide, n8n = auto")
    assert hooks_entrants.sources() == {"github": "gh", "maison": "perso", "n8n": "auto"}


def test_signature_au_format_du_webhook_sortant():
    import hashlib
    import hmac
    assert hooks_entrants.signature("s", b"{}") == "sha256=" + hmac.new(b"s", b"{}", hashlib.sha256).hexdigest()
    assert hooks_entrants.verifier_signature("s", b"{}", hooks_entrants.signature("s", b"{}") + " ")
    assert not hooks_entrants.verifier_signature("s", b"{}", "")


def test_config_show_masque_le_secret(todo):
    todo.config("[inbound]\nsources = github=gh\nsecret = tres-secret\n")
    sortie = todo("config", "show").texte
    assert "tres-secret" not in sortie and "github=gh" in sortie


def test_config_set_pris_en_compte_sans_redemarrer(todo_gh, monkeypatch):
    """Régression : `todo config set inbound.sources …` pendant que le serveur tourne (le fichier de configuration
    était lu une seule fois, au premier réglage demandé)."""
    for k in [k for k in os.environ if k.startswith("TODO_")]:
        monkeypatch.delenv(k)
    for k, v in todo_gh.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("TODO_INBOUND_SECRET_GITHUB", SECRET)
    c = serveur.creer_application(token="jeton", web=False).test_client()
    assert envoyer(c, ISSUE).get_json()["error"]["code"] == "unknown_source"        # fichier lu, sans la source
    assert todo_gh("config", "set", "inbound.sources", "github=gh").code == 0
    assert envoyer(c, ISSUE).status_code == 201
    assert todo_gh("config", "set", "inbound.sources", "autre=gh").code == 0
    assert envoyer(c, plus_tard("11")).get_json()["error"]["code"] == "unknown_source"


# ---------------------------------------------------------------- started (4.58.0) : colonne « In progress » d'un tableau
def demarree(todo, id_):
    return todo("show", "-p", "gh", id_, "--format", "json").json().get("demarree")


def test_started_a_la_creation(client, todo_gh):
    r = envoyer(client(), {**ISSUE, "started": True})
    assert r.get_json()["changes"] == ["created", "started"]
    assert demarree(todo_gh, r.get_json()["task"])


def test_started_seulement_quand_il_change(client, todo_gh):
    c = client()
    id_ = envoyer(c, {**ISSUE, "started": False}).get_json()["task"]
    assert not demarree(todo_gh, id_)
    assert envoyer(c, plus_tard("11", started=True)).get_json()["changes"] == ["started"]       # Backlog → In progress
    assert demarree(todo_gh, id_)
    assert todo_gh("task", "unstart", "-p", "gh", id_, "-y").code == 0                       # arrêtée à la main
    assert envoyer(c, plus_tard("12", started=True, title="#145 Autre")).get_json()["changes"] == ["title"]
    assert not demarree(todo_gh, id_)                                                          # pas redémarrée
    assert todo_gh("task", "start", "-p", "gh", id_, "-y").code == 0
    assert envoyer(c, plus_tard("13", started=False, title="#145 Autre")).get_json()["changes"] == ["stopped"]  # Backlog, Done
    assert not demarree(todo_gh, id_)
    assert taches(todo_gh)[id_]["statut"] == "A FAIRE"


def test_started_absent_ne_change_rien(client, todo_gh):
    c = client()
    id_ = envoyer(c, {**ISSUE, "started": True}).get_json()["task"]
    assert envoyer(c, plus_tard("11", title="#145 Sans avis")).get_json()["changes"] == ["title"]
    assert demarree(todo_gh, id_)
    r = envoyer(c, plus_tard("12", started=False, title="#145 Sans avis"))
    assert r.get_json()["changes"] == ["stopped"]                 # le dernier connu reste True


def test_premier_started_faux_ne_fait_rien_si_jamais_recu(client, todo_gh):
    c = client()
    id_ = envoyer(c, ISSUE).get_json()["task"]                    # envoyé sans started (version 4.55 du script)
    assert todo_gh("task", "start", "-p", "gh", id_, "-y").code == 0
    assert envoyer(c, plus_tard("11", started=False)).get_json()["changes"] == []
    assert demarree(todo_gh, id_)


def test_fermer_et_arreter_ensemble(client, todo_gh):
    c = client()
    id_ = envoyer(c, {**ISSUE, "started": True}).get_json()["task"]
    assert envoyer(c, plus_tard("11", state="closed", started=False)).get_json()["changes"] == ["stopped", "done"]
    t = taches(todo_gh)[id_]
    assert t["statut"] == "TERMINE" and not t.get("demarree")


def test_rouvrir_en_cours(client, todo_gh):
    c = client()
    id_ = envoyer(c, {**ISSUE, "started": True}).get_json()["task"]
    envoyer(c, plus_tard("11", state="closed"))                   # fermée sans avis sur started
    assert envoyer(c, plus_tard("12", state="open", started=True)).get_json()["changes"] == ["reopened", "started"]
    assert demarree(todo_gh, id_) and taches(todo_gh)[id_]["statut"] == "A FAIRE"


def test_pas_de_demarrage_d_une_tache_terminee_a_la_main(client, todo_gh):
    c = client()
    id_ = envoyer(c, ISSUE).get_json()["task"]
    assert todo_gh("done", "-p", "gh", id_).code == 0
    r = envoyer(c, plus_tard("11", started=True))
    assert r.status_code == 200 and r.get_json()["changes"] == []
    assert taches(todo_gh)[id_]["statut"] == "TERMINE"


def test_started_doit_etre_un_booleen(client):
    r = envoyer(client(), {**ISSUE, "started": "yes"})
    assert (r.status_code, r.get_json()["error"]["code"]) == (400, "invalid_body")


# ---------------------------------------------------------------- cancelled : fermé sans être fait (4.66.0)
def test_cancelled_annule_et_rouvrir_rouvre(client, todo_gh):
    c = client()
    id_ = envoyer(c, ISSUE).get_json()["task"]
    assert envoyer(c, plus_tard("11", state="cancelled")).get_json()["changes"] == ["cancelled"]
    t = taches(todo_gh)[id_]
    assert t["statut"] == "TERMINE" and t["etat"] == "cancelled"
    assert envoyer(c, plus_tard("12", state="open")).get_json()["changes"] == ["reopened"]
    assert taches(todo_gh)[id_]["etat"] == "todo"


def test_cancelled_inconnu_pas_cree(client, todo_gh):
    r = envoyer(client(), {**ISSUE, "state": "cancelled"}).get_json()
    assert r["action"] == "ignored" and r["reason"] == "closed" and taches(todo_gh) == {}


def test_cancelled_en_cours_annule_sans_terminer(client, todo_gh):
    c = client()
    id_ = envoyer(c, {**ISSUE, "started": True}).get_json()["task"]
    assert envoyer(c, plus_tard("11", state="cancelled", started=False)).get_json()["changes"] == ["stopped", "cancelled"]
    t = taches(todo_gh)[id_]
    assert t["etat"] == "cancelled" and not t["demarree"]
