"""RabbitMQ : étapes confiées à des workers (`[amqp] steps`), résultats lus par `consume`, `push-steps`, `flush`, et
`rejects --id` / `--edit` (4.31.0).

Même faux pika que `test_amqp.py`. Le parcours avec le vrai `examples/amqp/worker.py` : `test_amqp_rabbitmq.py`.
"""
import json

import pytest

from test_amqp import FauxRabbit
from test_amqp_entree import contenu, consommer, deposer


@pytest.fixture
def rabbit(todo, tmp_path):
    """Faux broker, étapes activées, topologie déclarée."""
    r = FauxRabbit(tmp_path / "rabbit.json")
    base = r.env

    def env(**autres):
        return base(**{"TODO_AMQP_STEPS": "1", **autres})
    r.env = env
    assert todo("amqp", "setup", env=r.env()).code == 0
    return r


def etapes_publiees(rabbit):
    return [p for p in rabbit.etat()["publications"] if p["exchange"] == "todo.etapes"]


def resultat(rabbit, projet, tache, etape, statut, note="", worker="atelier-1"):
    """Dépose un résultat de worker dans la file des résultats."""
    etat = rabbit.etat()
    etat["files"]["todo.resultats"].setdefault("contenu", []).append(
        {"corps": json.dumps({"statut": statut, "note": note}), "cle": "", "exchange": "todo.resultats", "retours": 0,
         "proprietes": {"content_type": "application/json", "correlation_id": f"{projet}/{tache}/{etape}", "app_id": worker}})
    rabbit.ecrire(etat)


def registre(todo):
    chemin = todo.db_dir / "amqp_etapes.json"
    return json.loads(chemin.read_text(encoding="utf-8")) if chemin.exists() else {}


def ajouter(todo, rabbit, titre, *etapes, **env):
    args = ["add", titre]
    for e in etapes:
        args += ["--step", e]
    r = todo(*args, env=rabbit.env(**env))
    assert r.code == 0, r.texte
    return todo.une(titre.split(" #")[0])["id"]


# ---------------------------------------------------------------------------------------------- topologie, envoi
def test_setup_declare_les_files_d_etapes(todo, rabbit):
    etat = rabbit.etat()
    assert etat["exchanges"]["todo.etapes"] == {"type": "topic", "durable": True, "arguments": {"alternate-exchange": "todo.inconnu"}}
    assert etat["exchanges"]["todo.resultats"]["type"] == "fanout"
    assert etat["files"]["todo.etapes.default"]["arguments"]["x-queue-type"] == "quorum"
    assert etat["files"]["todo.resultats"]["arguments"]["x-dead-letter-exchange"] == "todo.rejets"
    assert ["todo.etapes.default", "todo.etapes", "default.#"] in etat["liaisons"]
    assert ["todo.resultats", "todo.resultats", ""] in etat["liaisons"]


def test_tache_worker_envoie_la_premiere_etape(todo, rabbit):
    tid = ajouter(todo, rabbit, "Réparer le vélo #worker #atelier", "Démonter la roue", "Changer la chambre à air")
    (p,) = etapes_publiees(rabbit)
    assert p["cle"] == "default.atelier" and p["confirme"]
    corps = json.loads(p["corps"])
    assert corps["projet"] == "default" and corps["tache"]["id"] == tid and corps["tache"]["titre"] == "Réparer le vélo"
    assert corps["etape"] == {"id": "s1", "texte": "Démonter la roue", "rang": 1, "total": 2} and corps["mode"] == "sequential"
    pr = p["proprietes"]
    assert pr["correlation_id"] == f"default/{tid}/s1" and pr["message_id"] == f"default/{tid}/s1/1"
    assert pr["reply_to"] == "todo.resultats" and pr["delivery_mode"] == 2 and pr["content_type"] == "application/json"
    assert [m["corps"] for m in contenu(rabbit, "todo.etapes.default")] == [p["corps"]]       # routé dans la file de travail
    assert registre(todo)[tid]["en_cours"] == {"s1": 1}


def test_mode_parallele_envoie_tout(todo, rabbit):
    ajouter(todo, rabbit, "Préparer le salon #worker", "Ranger", "Aspirer", "Laver les vitres", TODO_AMQP_STEPS_MODE="parallel")
    assert [json.loads(p["corps"])["etape"]["texte"] for p in etapes_publiees(rabbit)] == ["Ranger", "Aspirer", "Laver les vitres"]
    assert etapes_publiees(rabbit)[0]["cle"] == "default.general"


def test_sans_tag_ni_reglage_rien_ne_part(todo, rabbit):
    ajouter(todo, rabbit, "Sans tag", "Une étape")
    ajouter(todo, rabbit, "Étapes désactivées #worker", "Une étape", TODO_AMQP_STEPS=None)
    ajouter(todo, rabbit, "Connecteur désactivé #worker", "Une étape", TODO_AMQP_ENABLED=None)
    assert etapes_publiees(rabbit) == []
    assert len(rabbit.etat()["connexions"]) == 1                                  # seulement celle de setup


def test_sequentiel_attend_puis_enchaine(todo, rabbit):
    tid = ajouter(todo, rabbit, "Rustine #worker", "Trouver le trou", "Mettre la colle")
    todo("step", "add", tid[:8], "Poser", env=rabbit.env())
    assert len(etapes_publiees(rabbit)) == 1                                       # une étape est déjà chez un worker
    todo("step", "done", tid[:8], "1", env=rabbit.env())                         # cochée à la main : la suivante part
    assert [json.loads(p["corps"])["etape"]["texte"] for p in etapes_publiees(rabbit)] == ["Trouver le trou", "Mettre la colle"]
    assert registre(todo)[tid]["en_cours"] == {"s2": 1}
    todo("task", "edit", tid[:8], "--remove-tag", "worker", env=rabbit.env())                  # plus de tag : oubliée
    assert tid not in registre(todo)


def test_tag_ajoute_apres_coup(todo, rabbit):
    tid = ajouter(todo, rabbit, "Plus tard", "Étape un")
    assert etapes_publiees(rabbit) == []
    todo("task", "edit", tid[:8], "--add-tag", "worker", env=rabbit.env())
    assert len(etapes_publiees(rabbit)) == 1


# ---------------------------------------------------------------------------------------------- résultats
def test_resultat_fait_coche_et_enchaine(todo, rabbit):
    tid = ajouter(todo, rabbit, "Réparer le vélo #worker", "Démonter la roue", "Remonter")
    resultat(rabbit, "default", tid, "s1", "fait", note="roue arrière démontée")
    r = consommer(todo, rabbit, "--count", "1")
    assert r.code == 0, r.texte
    assert "✔️  default : étape « Démonter la roue » faite (atelier-1)" in r.sortie and "1 étape(s) cochée(s)" in r.sortie
    t = todo.une("Réparer le vélo")
    assert [e["fait"] for e in t["etapes"]] == [True, False]
    assert t["notes"][0]["texte"] == "Étape « Démonter la roue » (atelier-1) : roue arrière démontée"
    publiees = etapes_publiees(rabbit)
    assert [json.loads(p["corps"])["etape"]["texte"] for p in publiees] == ["Démonter la roue", "Remonter"]   # la suivante
    assert contenu(rabbit, "todo.resultats") == []


def test_resultat_echec_note_sans_renvoi_puis_push_steps(todo, rabbit):
    tid = ajouter(todo, rabbit, "Rustine #worker", "Mettre la colle", "Poser")
    resultat(rabbit, "default", tid, "s1", "echec", note="plus de colle")
    r = consommer(todo, rabbit, "--count", "1")
    assert "✖️  default : étape « Mettre la colle » en échec (atelier-1) : plus de colle" in r.sortie
    t = todo.une("Rustine")
    assert t["notes"][0]["texte"] == "Étape « Mettre la colle » : échec (atelier-1) — plus de colle"
    assert not t["etapes"][0]["fait"] and len(etapes_publiees(rabbit)) == 1      # pas de renvoi automatique (pas de boucle)
    assert registre(todo)[tid]["echecs"] == ["s1"]
    r = todo("amqp", "push-steps", tid[:8], env=rabbit.env())
    assert r.code == 0 and "Étape 1/2 « Mettre la colle » envoyée" in r.sortie
    p = etapes_publiees(rabbit)[-1]
    assert p["proprietes"]["message_id"] == f"default/{tid}/s1/2"               # deuxième envoi de cette étape
    assert registre(todo)[tid]["echecs"] == [] and registre(todo)[tid]["en_cours"] == {"s1": 2}


@pytest.mark.parametrize("correlation, corps, raison", [
    ("", '{"statut": "fait"}', "correlation_id manquant ou invalide"),
    ("default/x/s1", '{"statut": "peut-être"}', "statut attendu : fait ou echec"),
    ("default/x/s1", "pas du json", "statut attendu"),
])
def test_resultat_invalide_vers_les_rejets(todo, rabbit, correlation, corps, raison):
    etat = rabbit.etat()
    etat["files"]["todo.resultats"]["contenu"] = [{"corps": corps, "cle": "", "exchange": "todo.resultats", "retours": 0,
                                                  "proprietes": {"correlation_id": correlation} if correlation else {}}]
    rabbit.ecrire(etat)
    r = consommer(todo, rabbit, "--count", "1")
    assert raison in r.sortie
    (rejet,) = contenu(rabbit, "todo.rejets")
    assert raison in rejet["proprietes"]["headers"]["x-todo-reason"]
    assert rejet["proprietes"]["headers"]["x-todo-queue"].startswith("todo.")


def test_resultat_pour_une_tache_disparue_ignore(todo, rabbit):
    tid = ajouter(todo, rabbit, "Éphémère #worker", "Étape")
    todo("task", "remove", tid[:8], "-y", env=rabbit.env())
    resultat(rabbit, "default", tid, "s1", "fait")
    r = consommer(todo, rabbit, "--count", "1")
    assert "disparue, résultat ignoré" in r.sortie and contenu(rabbit, "todo.resultats") == [] and contenu(rabbit, "todo.rejets") == []


def test_consume_ecoute_les_resultats(todo, rabbit):
    r = consommer(todo, rabbit, "--seconds", "1")
    assert "2 file(s) : todo.taches.default, todo.resultats" in r.sortie


def test_push_steps_refus(todo, rabbit):
    tid = ajouter(todo, rabbit, "Sans tag", "Étape")
    assert "n'a pas le tag #worker" in todo("amqp", "push-steps", tid[:8], env=rabbit.env()).err
    assert "désactivées" in todo("amqp", "push-steps", tid[:8], env=rabbit.env(TODO_AMQP_STEPS=None)).err


# ---------------------------------------------------------------------------------------------- broker absent, file de sortie
def test_broker_absent_file_de_sortie_puis_flush(todo, rabbit):
    rabbit.regler(mode="injoignable")
    r = todo("add", "Hors ligne #worker", "--step", "Étape", env=rabbit.env())
    assert r.code == 0 and "1 message(s) d'étape en file d'attente" in r.err
    sortie = json.loads((todo.db_dir / "amqp_outbox.json").read_text(encoding="utf-8"))
    assert len(sortie) == 1 and sortie[0]["exchange"] == "todo.etapes"
    assert "toujours en file d'attente" in todo("amqp", "flush", env=rabbit.env()).err
    rabbit.regler(mode="ok")
    r = todo("amqp", "flush", env=rabbit.env())
    assert r.code == 0 and "1 message(s) renvoyé(s), 0 en attente" in r.sortie
    assert not (todo.db_dir / "amqp_outbox.json").exists() and len(contenu(rabbit, "todo.etapes.default")) == 1
    assert "File de sortie vide" in todo("amqp", "flush", env=rabbit.env()).sortie


# ---------------------------------------------------------------------------------------------- rejects --id, --edit
def rejet_json(todo, rabbit, corps, mid):
    deposer(rabbit, "todo.taches.default", corps, content_type="application/json", message_id=mid)
    consommer(todo, rabbit, "--count", "1")


def test_rejects_id(todo, rabbit):
    rejet_json(todo, rabbit, '{"titre": ""}', "aaa-1")
    rejet_json(todo, rabbit, '{"titre": "x", "champ": 1}', "bbb-2")
    d = todo("amqp", "rejects", "--id", "bbb", "--format", "json", env=rabbit.env()).json()
    assert [m["message_id"] for m in d["messages"]] == ["bbb-2"]
    assert d["messages"][0]["requeue_to"] == {"exchange": "todo.taches", "routing_key": "default"}
    r = todo("amqp", "rejects", "--id", "aaa", "--drop", env=rabbit.env())
    assert "1 message(s) supprimé(s)" in r.sortie
    assert [m["proprietes"]["message_id"] for m in contenu(rabbit, "todo.rejets")] == ["bbb-2"]   # l'autre est resté


def test_rejects_edit(todo, rabbit, tmp_path):
    rejet_json(todo, rabbit, '{"titre": "Vélo", "date_echeance": "jamais"}', "ccc-3")
    editeur = f"sed -i s/jamais/demain/"
    r = todo("amqp", "rejects", "--id", "ccc", "--edit", env=rabbit.env(EDITOR=editeur, VISUAL=None))
    assert r.code == 0, r.texte
    assert "Message ccc-3 corrigé et republié sur todo.taches (clé « default ») ; l'original est retiré." in r.sortie
    assert contenu(rabbit, "todo.rejets") == []
    (remis,) = contenu(rabbit, "todo.taches.default")
    assert remis["corps"] == '{"titre": "Vélo", "date_echeance": "demain"}' and remis["proprietes"]["message_id"] == "ccc-3"
    assert consommer(todo, rabbit, "--count", "1").code == 0
    assert todo.une("Vélo")["date_echeance"]


def test_rejects_edit_refus(todo, rabbit):
    rejet_json(todo, rabbit, '{"titre": ""}', "ddd-4")
    assert "précisez --id" in todo("amqp", "rejects", "--edit", env=rabbit.env()).err
    assert "désigne 0 message(s)" in todo("amqp", "rejects", "--id", "zzz", "--edit", env=rabbit.env()).err
    r = todo("amqp", "rejects", "--id", "ddd", "--edit", env=rabbit.env(EDITOR="true", VISUAL=None))       # rien changé
    assert "Message inchangé" in r.sortie and len(contenu(rabbit, "todo.rejets")) == 1
    r = todo("amqp", "rejects", "--id", "ddd", "--edit", env=rabbit.env(EDITOR="sed -i s/}/,/", VISUAL=None))   # JSON cassé
    assert r.code == 1 and "JSON invalide après modification" in r.err and len(contenu(rabbit, "todo.rejets")) == 1


def test_rejects_requeue_vers_la_file_d_origine(todo, rabbit):
    resultat(rabbit, "default", "x", "s1", "peut-être")                      # résultat refusé → rejets
    consommer(todo, rabbit, "--count", "1")
    d = todo("amqp", "rejects", "--format", "json", env=rabbit.env()).json()
    assert d["messages"][0]["requeue_to"] == {"exchange": "todo.resultats", "routing_key": ""}
    todo("amqp", "rejects", "--requeue", env=rabbit.env())
    (remis,) = contenu(rabbit, "todo.resultats")
    assert remis["proprietes"]["correlation_id"] == "default/x/s1"               # propriétés RPC gardées
