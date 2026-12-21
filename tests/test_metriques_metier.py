"""Métriques métier (4.77.0) : `todo report metrics` (texte, JSON, Prometheus), le cache du serveur, et leur place dans
GET /api/v1/metrics."""
import fcntl
import json
import os

from todo_cli import metriques_metier
from test_metriques import analyser, client, lire as lire_metriques, valeur  # noqa: F401  (fixture client)


def preparer(todo):
    """default : une tâche en retard dans la boîte (estimée 2 h, 45 min passées), une en cours (reste 1 h), une terminée
    puis archivée, une annulée ; perso : une tâche."""
    todo("add", "Payer la facture #inbox", "--due", "2020-01-01", "--estimate", "2h")
    todo("add", "Écrire le rapport", "--estimate", "3h")
    todo("add", "Ranger le garage")
    todo("add", "Vieux projet")
    facture, rapport, garage, vieux = (todo.id_de(t) for t in ("Payer la facture", "Écrire le rapport", "Ranger le garage",
                                                              "Vieux projet"))
    assert todo("task", "log", facture, "45m").code == 0
    assert todo("task", "start", rapport).code == 0
    assert todo("task", "remaining", rapport, "1h").code == 0
    assert todo("done", garage).code == 0
    assert todo("archive", "add").code == 0
    assert todo("task", "cancel", vieux).code == 0
    assert todo("project", "create", "perso").code == 0
    assert todo("-p", "perso", "add", "Appeler le plombier").code == 0


def test_rapport_json_et_prometheus(todo):
    preparer(todo)
    r = todo("report", "metrics", "--format", "json")
    assert r.code == 0, r.texte
    donnees = r.json()
    default, perso = sorted(donnees["projets"], key=lambda p: p["projet"])
    t = default["taches"]
    total = {e: t["etats"][e]["list"] + t["etats"][e]["archive"] for e in t["etats"]}
    assert total == {"todo": 1, "doing": 1, "paused": 0, "done": 1, "cancelled": 1}
    assert t["etats"]["done"]["archive"] == 1
    assert t["en_retard"] == 1 and t["boite"] == 1 and t["estimation"] == 300 and t["reste"] == 60
    assert t["sans_reste"] == 1 and t["passe"] == 45                     # la facture : estimée, reste jamais saisi
    assert perso["taches"]["etats"]["todo"]["list"] == 1 and default["lu"] and default["sauvegardes"] >= 1
    assert donnees["couchdb"] == {} and donnees["ia"]["jetons_du_mois"] == 0

    p = todo("report", "metrics", "--format", "prometheus")
    assert p.code == 0, p.texte
    familles = analyser(p.out)
    assert valeur(familles, "todo_project_tasks", project="default", state="doing", location="list") == 1
    assert valeur(familles, "todo_project_tasks", project="perso", state="todo") == 1
    assert valeur(familles, "todo_project_tasks_overdue", project="default") == 1
    assert valeur(familles, "todo_project_estimate_seconds", project="default") == 300 * 60
    assert valeur(familles, "todo_project_remaining_seconds", project="default") == 3600
    assert valeur(familles, "todo_project_time_spent_seconds", project="default") == 45 * 60
    assert valeur(familles, "todo_project_read_ok", project="perso") == 1
    assert valeur(familles, "todo_storage_free_bytes") > 0
    series = "\n".join(l for l in p.out.splitlines() if not l.startswith("#"))
    assert "Payer" not in series and "inbox" not in series.replace("todo_project_tasks_inbox", "")   # ni titre ni tag


def test_rapport_texte(todo):
    preparer(todo)
    r = todo("report", "metrics", "--format", "text", "--no-pager")
    assert r.code == 0, r.texte
    assert "MÉTRIQUES" in r.sortie and "perso" in r.sortie and "CouchDB non activé" in r.sortie
    lignes = todo("report", "metrics", "--format", "plain").sortie.splitlines()
    assert lignes[0].split("\t")[:3] == ["default", "1", "1"]


def test_projet_verrouille(todo):
    preparer(todo)
    verrou = os.open(os.path.join(todo.db_dir, "projects", "perso", "todo.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(verrou, fcntl.LOCK_EX)
        r = todo("report", "metrics", "--format", "json", env={"TODO_GENERAL_LOCK_TIMEOUT": "0"})
    finally:
        os.close(verrou)
    assert r.code == 0, r.texte
    projets = {p["projet"]: p for p in r.json()["projets"]}
    assert projets["perso"]["lu"] is False and projets["default"]["lu"] is True
    familles = analyser(metriques_metier.texte_prometheus(r.json()))
    assert valeur(familles, "todo_project_read_ok", project="perso") == 0
    assert valeur(familles, "todo_project_tasks", project="perso") is None    # rien plutôt que des zéros trompeurs


def test_ia_additionnee_par_modele_et_voie():
    donnees = {"projets": [], "stockage": {}, "couchdb": {"perso": {"dernier_envoi": 1000.0, "en_attente": 3}},
               "ia": {"totaux": {"m|direct|fetch_enrich": {"appels_ok": 2, "appels_echec": 1, "entree": 100, "sortie": 10,
                                                           "cache_ecriture": 0, "cache_lecture": 5, "duree": 1.5, "essais": 1},
                                 "m|direct|inbox_enrich": {"appels_ok": 1, "appels_echec": 0, "entree": 50, "sortie": 5,
                                                           "cache_ecriture": 0, "cache_lecture": 0, "duree": 0.5, "essais": 0}},
                      "echecs": {"invalid_json": 2}, "dernier_appel": {"direct": 1234.0}, "jetons_du_mois": 170,
                      "budget": 1000}}
    familles = analyser(metriques_metier.texte_prometheus(donnees))
    assert familles["todo_ai_tokens_total"]["type"] == "counter"
    assert valeur(familles, "todo_ai_tokens_total", model="m", via="direct", type="input") == 150
    assert len([s for s in familles["todo_ai_tokens_total"]["series"] if s[1]["type"] == "input"]) == 1
    assert valeur(familles, "todo_ai_requests_total", command="fetch_enrich", result="error") == 1
    assert valeur(familles, "todo_ai_request_duration_seconds_total", model="m") == 2.0
    assert valeur(familles, "todo_ai_failures_total", reason="invalid_json") == 2
    assert valeur(familles, "todo_ai_monthly_token_budget") == 1000
    assert valeur(familles, "todo_couchdb_pending_changes", project="perso") == 3
    assert valeur(familles, "todo_couchdb_last_push_time_seconds", project="perso") == 1000


def test_cache():
    appels, maintenant = [], [0.0]

    def lire():
        appels.append(1)
        if len(appels) == 3:
            raise RuntimeError("le CLI a échoué")
        return {"projets": [], "stockage": {"libre": 5, "total": 10}, "ia": {}}
    cache = metriques_metier.Cache(lire, duree=30, horloge=lambda: maintenant[0])
    texte = "\n".join(cache()) + "\n"
    assert "todo_storage_free_bytes 5" in texte and "todo_business_metrics_up 1" in texte
    maintenant[0] = 29
    cache()
    assert len(appels) == 1                                               # moins de 30 s : pas de nouvelle lecture
    maintenant[0] = 30
    cache()
    maintenant[0] = 60
    texte = "\n".join(cache()) + "\n"
    assert len(appels) == 3 and "todo_storage_free_bytes" not in texte and "todo_business_metrics_up 0" in texte
    analyser(texte)


def test_metrics_du_serveur(client, todo):
    preparer(todo)
    c = client()
    familles = lire_metriques(c)
    assert valeur(familles, "todo_business_metrics_up") == 1
    assert valeur(familles, "todo_project_tasks", project="default", state="cancelled") == 1
    familles = lire_metriques(c)                                          # moins de 30 s après : le cache sert
    assert valeur(familles, "todo_cli_duration_seconds_count", command="report metrics") == 1
    familles = lire_metriques(client(TODO_METRICS_BUSINESS="false"))
    assert "todo_business_metrics_up" not in familles and "todo_project_tasks" not in familles


def test_json_valide_sans_projet(todo):
    r = todo("report", "metrics", "--format", "json")
    assert r.code == 0, r.texte
    json.dumps(r.json())
    assert [p["projet"] for p in r.json()["projets"]] == ["default"]
