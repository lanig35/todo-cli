"""RabbitMQ : l'enrichissement IA réparti entre des workers (`[ai] via = amqp`, `inbox enrich --via`, `todo amqp ai-worker`,
`todo inbox enrich --apply`, propositions appliquées par `consume`) (4.34.0).

Faux pika (`test_amqp.py`) et fausse API Anthropic (`test_exemple_ia.py`) : aucun réseau.
"""
import json

import pytest

from outils import jour
from test_amqp import FauxRabbit
from test_amqp_entree import contenu, consommer
from test_boite_courriel import courriel
from test_exemple_ia import FausseAPI

PROPOSITION = {"titre": "Payer la facture d'électricité", "resume": "Facture de 82 € à régler.",
               "etapes": ["Vérifier le montant", "Payer en ligne"], "tags": ["factures"], "echeance": jour(10), "priorite": "high"}


@pytest.fixture
def api():
    a = FausseAPI()
    a.prevoir((200, PROPOSITION))
    yield a
    a.serveur.shutdown()


@pytest.fixture
def rabbit(todo, tmp_path):
    """Faux broker, IA par RabbitMQ, topologie déclarée. Ni clé ni `requests` côté todo : seulement côté worker."""
    r = FauxRabbit(tmp_path / "rabbit.json")
    base = r.env

    def env(**autres):
        return base(**{"TODO_AI_ENABLED": "1", "TODO_AI_VIA": "amqp", "ANTHROPIC_API_KEY": None, **autres})
    r.env = env
    assert todo("amqp", "setup", env=r.env()).code == 0
    return r


def recevoir(todo, rabbit, objet="Facture", corps="Bonjour, votre facture de 82 € est à régler."):
    r = todo("inbox", "mail", entree=courriel(objet=objet, corps=corps, mid=f"<{objet}@x>"), env=rabbit.env())
    assert r.code == 0, r.texte
    return todo.une(objet)


def worker(todo, rabbit, api, *options, **env):
    return todo("amqp", "ai-worker", *options, env=rabbit.env(TODO_AI_URL=api.url, ANTHROPIC_API_KEY="cle-du-worker",
                                                            NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost", **env))


def test_setup_declare_les_files_ia(todo, rabbit):
    etat = rabbit.etat()
    assert etat["exchanges"]["todo.ia"]["type"] == "fanout" and etat["exchanges"]["todo.ia.resultats"]["type"] == "fanout"
    assert etat["files"]["todo.ia"]["arguments"]["x-queue-type"] == "quorum"
    assert ["todo.ia", "todo.ia", ""] in etat["liaisons"] and ["todo.ia.resultats", "todo.ia.resultats", ""] in etat["liaisons"]


def test_enrich_confie_les_demandes_sans_cle_ni_api(todo, rabbit):
    t = recevoir(todo, rabbit)
    r = todo("inbox", "enrich", env=rabbit.env())
    assert r.code == 0, r.texte
    assert "1 courriel(s) confié(s) aux workers IA par RabbitMQ" in r.sortie
    (m,) = contenu(rabbit, "todo.ia")
    demande = json.loads(m["corps"])
    assert demande["tache"] == {"id": t["id"], "titre": "Facture", "rev": 1} and demande["modele"] == "claude-haiku-5-5"
    assert "NON FIABLE" in demande["systeme"] and "<courriel>" in demande["message"] and "82 €" in demande["message"]
    pr = m["proprietes"]
    assert pr["correlation_id"] == f"default/{t['id']}/1" and pr["reply_to"] == "todo.ia.resultats"
    assert pr["expiration"] == "3600000" and pr["delivery_mode"] == 2
    assert todo.une("Facture")["tags"] == ["inbox", "mail"]                      # rien d'appliqué tant qu'aucun résultat
    r = todo("inbox", "enrich", env=rabbit.env())                               # pas deux demandes pour la même tâche
    assert "déjà confiée à un worker" in r.sortie and len(contenu(rabbit, "todo.ia")) == 1


def test_via_en_option_et_ttl(todo, rabbit):
    recevoir(todo, rabbit)
    r = todo("inbox", "enrich", "--via", "amqp", env=rabbit.env(TODO_AI_VIA="direct", TODO_AI_AMQP_TTL="120"))
    assert r.code == 0 and contenu(rabbit, "todo.ia")[0]["proprietes"]["expiration"] == "120000"


def test_ia_desactivee_rien_ne_part(todo, rabbit):
    recevoir(todo, rabbit)
    r = todo("inbox", "enrich", env=rabbit.env(TODO_AI_ENABLED=None))
    assert r.code == 1 and "désactivé" in r.err and contenu(rabbit, "todo.ia") == []


def test_worker_puis_consume_appliquent_la_proposition(todo, rabbit, api):
    t = recevoir(todo, rabbit)
    todo("inbox", "enrich", env=rabbit.env())
    r = worker(todo, rabbit, api, "--count", "1", "--name", "gpu-1")
    assert r.code == 0, r.texte
    assert "« Facture » : proposition prête" in r.sortie and "1 demande(s) traitée(s)" in r.sortie
    (req,) = api.requetes
    assert req["entetes"]["x-api-key"] == "cle-du-worker" and "NON FIABLE" in req["corps"]["system"]
    (resultat,) = contenu(rabbit, "todo.ia.resultats")
    assert resultat["proprietes"]["correlation_id"] == f"default/{t['id']}/1" and resultat["proprietes"]["app_id"] == "gpu-1"
    corps = json.loads(resultat["corps"])
    assert corps["statut"] == "fait" and corps["proposition"] == PROPOSITION
    assert corps["appel"]["ok"] is True and corps["appel"]["modele"] == "claude-haiku-5-5"        # jetons de l'appel (4.74.0)
    assert corps["appel"]["usage"] == {"entree": 1000, "sortie": 200, "cache_ecriture": 0, "cache_lecture": 0}
    assert contenu(rabbit, "todo.ia") == []                                      # acquittée après la réponse

    r = consommer(todo, rabbit, "--count", "1")
    assert r.code == 0, r.texte
    assert "🤖 default : « Payer la facture d'électricité » enrichie (gpu-1" in r.sortie and "1 tâche(s) enrichie(s)" in r.sortie
    t = todo.une("Payer la facture d'électricité")
    assert t["priorite"] == "high" and t["date_echeance"] == jour(10) and "ia" in t["tags"] and "factures" in t["tags"]
    assert [e["texte"] for e in t["etapes"]] == ["Vérifier le montant", "Payer en ligne"]
    assert "Facture de 82 €" in t["notes"][0]["texte"]
    assert not (todo.db_dir / "amqp_ia.json").exists() or t["id"] not in json.loads((todo.db_dir / "amqp_ia.json").read_text())
    versions = todo("task", "history", t["id"][:8], "--format", "json").json()["versions"]
    assert len(versions) == 2 and versions[-1]["commande"] == "edit"             # une seule modification, annulable


def test_echec_de_l_api_marque_ia_echec(todo, rabbit, api):
    recevoir(todo, rabbit)
    todo("inbox", "enrich", env=rabbit.env())
    api.prevoir((400, "requête invalide"))
    worker(todo, rabbit, api, "--count", "1", "--name", "gpu-1")
    assert json.loads(contenu(rabbit, "todo.ia.resultats")[0]["corps"])["statut"] == "echec"
    r = consommer(todo, rabbit, "--count", "1")
    assert "« Facture » non enrichie" in r.sortie and "#ia-echec" in r.sortie
    t = todo.une("Facture")
    assert "ia-echec" in t["tags"] and "gpu-1" in t["notes"][0]["texte"]


def test_proposition_invalide_validee_par_todo(todo, rabbit, api):
    recevoir(todo, rabbit)
    todo("inbox", "enrich", env=rabbit.env())
    api.prevoir((200, {"tags": ["ia"], "echeance": "1999-01-01", "priorite": "urgente"}))   # rien de valable
    worker(todo, rabbit, api, "--count", "1")
    r = consommer(todo, rabbit, "--count", "1")
    assert "proposition vide ou invalide" in r.sortie and "ia-echec" in todo.une("Facture")["tags"]


def test_tache_modifiee_entre_temps_ignoree(todo, rabbit, api):
    t = recevoir(todo, rabbit)
    todo("inbox", "enrich", env=rabbit.env())
    todo("task", "edit", t["id"][:8], "--prio", "low", env=rabbit.env())       # nouvelle révision
    worker(todo, rabbit, api, "--count", "1")
    r = consommer(todo, rabbit, "--count", "1")
    assert "modifiée entre-temps" in r.sortie and todo.une("Facture")["priorite"] == "low"


def test_resultat_mal_forme_vers_les_rejets(todo, rabbit):
    etat = rabbit.etat()
    etat["files"]["todo.ia.resultats"]["contenu"] = [{"corps": '{"statut": "peut-être"}', "cle": "", "exchange": "todo.ia.resultats",
                                                     "retours": 0, "proprietes": {"correlation_id": "default/x/1"}}]
    rabbit.ecrire(etat)
    r = consommer(todo, rabbit, "--count", "1")
    assert "proposition IA refusée" in r.sortie
    (rejet,) = contenu(rabbit, "todo.rejets")
    assert rejet["proprietes"]["headers"]["x-todo-queue"] == "todo.ia.resultats"


def test_worker_sans_cle(todo, rabbit):
    r = todo("amqp", "ai-worker", "--count", "1", env=rabbit.env(ANTHROPIC_API_KEY=None, TODO_AI_API_KEY_FILE="/nulle/part"))
    assert r.code == 1 and "clé d'API absente" in r.err


def test_apply_direct(todo, rabbit):
    t = recevoir(todo, rabbit)
    r = todo("inbox", "enrich", "--apply", "-", entree=json.dumps([{"id": t["id"], "rev": 1, "proposition": PROPOSITION}]),
             env=rabbit.env(TODO_AI_VIA="direct"))
    assert r.code == 0 and "1 tâche(s) enrichie(s)" in r.sortie
    assert "illisible" in todo("inbox", "enrich", "--apply", "-", entree="pas du json", env=rabbit.env()).err


# ---------------------------------------------------------------------------------------------- les deux voies
def test_connecteur_desactive_appel_direct_comme_avant(todo, rabbit, api):
    """[ai] via = amqp reste réglé, mais sans le connecteur RabbitMQ, inbox enrich appelle l'IA d'ici (comme en 4.33.0)."""
    recevoir(todo, rabbit)
    env = rabbit.env(TODO_AMQP_ENABLED=None, TODO_AI_URL=api.url, ANTHROPIC_API_KEY="cle-locale",
                     NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    r = todo("inbox", "enrich", env=env)
    assert r.code == 0, r.texte
    assert "1 tâche(s) enrichie(s)" in r.sortie and "confié" not in r.sortie
    (req,) = api.requetes
    assert req["entetes"]["x-api-key"] == "cle-locale"
    assert todo.une("Payer la facture d'électricité")["priorite"] == "high"
    assert contenu(rabbit, "todo.ia") == [] and len(rabbit.etat()["connexions"]) == 1      # seulement celle de setup


def test_via_direct_force_l_appel_local(todo, rabbit, api):
    recevoir(todo, rabbit)
    env = rabbit.env(TODO_AI_URL=api.url, ANTHROPIC_API_KEY="cle-locale", NO_PROXY="127.0.0.1,localhost",
                     no_proxy="127.0.0.1,localhost")
    r = todo("inbox", "enrich", "--via", "direct", env=env)                     # connecteur activé, mais appel direct
    assert r.code == 0 and "1 tâche(s) enrichie(s)" in r.sortie and contenu(rabbit, "todo.ia") == []


def test_via_amqp_explicite_sans_connecteur(todo, rabbit):
    recevoir(todo, rabbit)
    r = todo("inbox", "enrich", "--via", "amqp", env=rabbit.env(TODO_AMQP_ENABLED=None))
    assert r.code == 1 and "--via amqp : le connecteur RabbitMQ est désactivé" in r.err and "--via direct" in r.err
