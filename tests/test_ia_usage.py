"""Usage de l'IA (4.74.0) : jetons et appels comptés dans <stockage>/compteurs/ia.json, `todo report ai`, budget du mois.

Fausse API Anthropic (`test_exemple_ia.py`) et faux pika (`test_amqp.py`) : aucun réseau.
"""
import json
from datetime import date, datetime, timedelta

import pytest

from test_amqp_entree import consommer
from test_amqp_ia import PROPOSITION, rabbit, recevoir as recevoir_amqp, worker  # noqa: F401  (fixture rabbit)
from test_ia_enrichir import api, recevoir  # noqa: F401  (fixture api)


def compteurs(todo):
    return json.loads((todo.db_dir / "compteurs" / "ia.json").read_text(encoding="utf-8"))


def rapport(todo, *options, env=None):
    r = todo("report", "ai", "--format", "json", *options, env=env)
    assert r.code == 0, r.texte
    return r.json()


# ---------------------------------------------------------------- appel direct (`inbox enrich`)
def test_enrich_compte_les_jetons(todo, api):
    recevoir(todo)
    api.usage = {"input_tokens": 1234, "output_tokens": 210, "cache_read_input_tokens": 40}
    r = todo("inbox", "enrich")
    assert r.code == 0, r.texte
    assert "1 appel(s), 1\u202f484 jetons (entrée 1\u202f234, sortie 210) → todo report ai" in r.sortie
    c = compteurs(todo)
    t = c["totaux"]["claude-haiku-5-5|direct|inbox_enrich"]
    assert (t["appels_ok"], t["appels_echec"], t["entree"], t["sortie"], t["cache_lecture"], t["cache_ecriture"]) == (1, 0, 1234, 210, 40, 0)
    assert c["jours"][date.today().isoformat()]["claude-haiku-5-5"]["appels"] == 1
    assert c["echecs"] == {} and "direct" in c["dernier_appel"]


def test_aucun_texte_de_tache_dans_les_compteurs(todo, api):
    recevoir(todo, objet="Rendez-vous chez le notaire", corps="Signature de l'acte mardi")
    assert todo("inbox", "enrich").code == 0
    brut = (todo.db_dir / "compteurs" / "ia.json").read_text(encoding="utf-8")
    assert "notaire" not in brut and "acte" not in brut and "facture" not in brut.lower()


def test_json_du_passage_contient_l_usage(todo, api):
    recevoir(todo)
    r = todo("inbox", "enrich", "--format", "json")
    assert r.json()["usage"] == {"appels": 1, "entree": 1000, "sortie": 200, "cache_ecriture": 0, "cache_lecture": 0}


def test_simulation_comptee_aussi(todo, api):
    recevoir(todo)
    assert todo("inbox", "enrich", "--dry-run").code == 0                    # l'appel a bien eu lieu : il coûte
    assert compteurs(todo)["totaux"]["claude-haiku-5-5|direct|inbox_enrich"]["appels_ok"] == 1


def test_appel_en_echec_compte_avec_sa_raison(todo, api):
    recevoir(todo)
    api.prevoir((400, "requête invalide"))
    assert todo("inbox", "enrich").code == 1
    c = compteurs(todo)
    (t,) = c["totaux"].values()
    assert t["appels_ok"] == 0 and t["appels_echec"] == 1 and t["entree"] == 0
    assert c["echecs"] == {"http_4xx": 1}


def test_surcharge_puis_reussite_compte_une_nouvelle_tentative(todo, api):
    recevoir(todo)
    api.prevoir((529, "surchargé"), (200, PROPOSITION))
    assert todo("inbox", "enrich").code == 0
    (t,) = compteurs(todo)["totaux"].values()
    assert t["appels_ok"] == 1 and t["essais"] == 1 and t["entree"] == 1000


def test_reponse_inutilisable_jetons_comptes_et_echec_note(todo, api):
    recevoir(todo)
    api.prevoir((200, "désolé, je ne peux pas"))                             # pas de JSON : appel payé, réponse inutilisable
    assert todo("inbox", "enrich").code == 1
    c = compteurs(todo)
    (t,) = c["totaux"].values()
    assert t["appels_ok"] == 1 and t["entree"] == 1000 and c["echecs"] == {"invalid_json": 1}


def test_proposition_refusee_par_la_validation(todo, api):
    recevoir(todo)
    api.prevoir((200, {"tags": ["ia"], "priorite": "urgente"}))
    assert todo("inbox", "enrich").code == 1
    assert compteurs(todo)["echecs"] == {"rejected": 1}


def test_journal_du_passage_porte_les_jetons(todo, api):
    recevoir(todo)
    assert todo("inbox", "enrich", env={"TODO_LOG_TARGET": "file"}).code == 0
    journal = todo.fichier_log.read_text(encoding="utf-8")
    assert "ai_in_tokens=1000" in journal and "ai_out_tokens=200" in journal


# ---------------------------------------------------------------- budget (avertir seulement)
def test_budget_depasse_avertit_sans_bloquer(todo, api):
    recevoir(todo)
    r = todo("inbox", "enrich", env={"TODO_AI_MONTHLY_TOKEN_BUDGET": "1000"})
    assert r.code == 0, r.texte                                             # l'enrichissement a eu lieu
    assert "budget mensuel de l'IA dépassé : 1\u202f200 jetons sur 1\u202f000 (120 %)" in r.texte
    assert todo.une("Payer la facture d'électricité")["priorite"] == "high"


def test_budget_presque_atteint(todo, api):
    recevoir(todo)
    r = todo("inbox", "enrich", env={"TODO_AI_MONTHLY_TOKEN_BUDGET": "1400"})
    assert "presque atteint" in r.texte and "(86 %)" in r.texte


def test_sans_budget_aucun_avertissement(todo, api):
    recevoir(todo)
    assert "budget" not in todo("inbox", "enrich").texte


# ---------------------------------------------------------------- `todo report ai`
def test_rapport_vide(todo):
    r = rapport(todo)
    assert r["jours"] == 30 and r["periode"]["total"] == 0 and len(r["par_jour"]) == 30 and r["mois"]["budget"] == 0
    assert "Aucun appel à l'IA" in todo("report", "ai", "--format", "text", "--no-pager").sortie


def test_rapport_apres_enrichissement(todo, api):
    recevoir(todo)
    todo("inbox", "enrich")
    r = rapport(todo, "--days", "7", env={"TODO_AI_MONTHLY_TOKEN_BUDGET": "10000"})
    assert r["periode"] == {"appels": 1, "entree": 1000, "sortie": 200, "cache_ecriture": 0, "cache_lecture": 0, "total": 1200}
    assert r["par_modele"] == [{"modele": "claude-haiku-5-5", "appels": 1, "entree": 1000, "sortie": 200, "cache_ecriture": 0,
                                "cache_lecture": 0, "total": 1200}]
    assert r["par_voie"] == [{"voie": "direct", "appels": 1, "jetons": 1200}]
    assert r["mois"] == {"jetons": 1200, "budget": 10000}
    texte = todo("report", "ai", "--format", "text", "--no-pager", env={"TODO_AI_MONTHLY_TOKEN_BUDGET": "10000"}).sortie
    assert "claude-haiku-5-5 : 1 appel(s), 1\u202f200 jetons" in texte and "ce mois : 1\u202f200 / 10\u202f000 (12 %)" in texte
    plain = todo("report", "ai", "--format", "plain").sortie.strip().split("\t")
    assert plain == [date.today().isoformat(), "claude-haiku-5-5", "1", "1000", "200", "0", "0"]


@pytest.mark.parametrize("jours", ["0", "91"])
def test_rapport_jours_bornes(todo, jours):
    r = todo("report", "ai", "--days", jours)
    assert r.code == 1 and "entre 1 et 90" in r.texte


def test_detail_par_jour_garde_90_jours(todo):
    import os
    import subprocess
    import sys
    vieux = (datetime.now() - timedelta(days=120)).isoformat()
    code = ("from datetime import datetime\nfrom todo_cli import ia_usage\n"
            f"ia_usage.enregistrer('m', 'direct', 'inbox_enrich', {{'input_tokens': 5}}, maintenant=datetime.fromisoformat({vieux!r}))\n"
            "ia_usage.enregistrer('m', 'direct', 'inbox_enrich', {'input_tokens': 7})\n")
    env = todo._env(None)
    env["PYTHONPATH"] = os.pathsep.join([str(todo.dossier.parent), env.get("PYTHONPATH", "")])
    from outils import SCRIPT
    subprocess.run([sys.executable, "-c", code], env=env, cwd=SCRIPT.parent, check=True)
    c = compteurs(todo)
    assert list(c["jours"]) == [date.today().isoformat()]                   # le jour de 120 jours est élagué
    assert c["totaux"]["m|direct|inbox_enrich"]["entree"] == 12             # les totaux, eux, ne baissent jamais


# ---------------------------------------------------------------- workers RabbitMQ : comptés une fois, par `consume`
def test_worker_renvoie_les_jetons_et_consume_les_compte(todo, rabbit, api):  # noqa: F811
    recevoir_amqp(todo, rabbit)
    todo("inbox", "enrich", env=rabbit.env())
    worker(todo, rabbit, api, "--count", "1", "--name", "gpu-1")
    assert not (todo.db_dir / "compteurs" / "ia.json").exists()            # le worker ne compte rien lui-même
    r = consommer(todo, rabbit, "--count", "1")
    assert r.code == 0, r.texte
    c = compteurs(todo)
    assert list(c["totaux"]) == ["claude-haiku-5-5|amqp|ai_worker"]
    t = c["totaux"]["claude-haiku-5-5|amqp|ai_worker"]
    assert (t["appels_ok"], t["entree"], t["sortie"]) == (1, 1000, 200) and "amqp" in c["dernier_appel"]


def test_worker_en_echec_compte_l_echec(todo, rabbit, api):  # noqa: F811
    recevoir_amqp(todo, rabbit)
    todo("inbox", "enrich", env=rabbit.env())
    api.prevoir((400, "requête invalide"))
    worker(todo, rabbit, api, "--count", "1")
    consommer(todo, rabbit, "--count", "1")
    c = compteurs(todo)
    (t,) = c["totaux"].values()
    assert t["appels_echec"] == 1 and t["appels_ok"] == 0 and c["echecs"] == {"http_4xx": 1}


def test_apply_compte_l_appel_recu(todo):
    t = todo("add", "Courriel").code
    assert t == 0
    ident = todo.une("Courriel")["id"]
    donnees = [{"id": ident, "raison": "réponse sans JSON",
                "appel": {"ok": True, "code": "invalid_json", "modele": "claude-x", "usage": {"entree": 50, "sortie": 5},
                          "duree": 0.4, "essais": 0}}]
    todo("inbox", "enrich", "--apply", "-", entree=json.dumps(donnees))
    c = compteurs(todo)
    assert c["totaux"]["claude-x|amqp|ai_worker"]["entree"] == 50 and c["echecs"] == {"invalid_json": 1}
