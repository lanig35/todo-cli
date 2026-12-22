#!/usr/bin/env python3
"""Écrit les tableaux de bord de todo-cli (examples/grafana/dashboards/*.json) — todo-cli 4.80.0.

Les fichiers JSON sont la forme que Grafana provisionne ; ce script est leur source : on modifie un tableau ici, puis
`python3 examples/grafana/generer_tableaux.py`, et le test tests/test_exemples_grafana.py vérifie que les JSON du dépôt
sont à jour et que chaque métrique citée existe dans todo (ou chez Prometheus, node exporter, Loki, RabbitMQ).

Conventions : sources `prometheus` et `loki` (uid provisionnés par grafana-datasources.yaml), variables `instance` et
`project` (multi-sélection, « All » = tout) ; durées en secondes ; une ligne de panneaux = 24 colonnes.
"""
import json
import pathlib

DOSSIER = pathlib.Path(__file__).resolve().parent / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
T = '{job="todo", instance=~"$instance"}'          # sélecteur commun aux séries de todo
TP = '{job="todo", instance=~"$instance", project=~"$project"}'


# ---------------------------------------------------------------------------------------------------- briques
class Grille:
    """Place les panneaux de gauche à droite, à la ligne quand les 24 colonnes sont pleines."""

    def __init__(self):
        self.x = self.y = self.hauteur = 0
        self.panneaux = []

    def ajouter(self, panneau, largeur, hauteur):
        if self.x + largeur > 24:
            self.x, self.y, self.hauteur = 0, self.y + self.hauteur, 0
        panneau["id"] = len(self.panneaux) + 1
        panneau["gridPos"] = {"x": self.x, "y": self.y, "w": largeur, "h": hauteur}
        self.panneaux.append(panneau)
        self.x += largeur
        self.hauteur = max(self.hauteur, hauteur)

    def ligne(self, titre):
        self.x, self.y, self.hauteur = 0, self.y + self.hauteur, 0
        self.ajouter({"type": "row", "title": titre, "collapsed": False, "panels": []}, 24, 1)
        self.x, self.y, self.hauteur = 0, self.y + 1, 0


def cible(expr, legende="", instant=False, ref="A"):
    c = {"refId": ref, "datasource": PROM, "expr": expr, "legendFormat": legende or "__auto"}
    if instant:
        c.update(instant=True, range=False, format="table")
    return c


def cibles(*paires, instant=False):
    return [cible(e, l, instant, chr(ord("A") + i)) for i, (e, l) in enumerate(paires)]


def stat(titre, expr, unite="none", legende="", seuils=None, description="", couleur_fond=True):
    return {"type": "stat", "title": titre, "description": description, "datasource": PROM,
            "targets": [cible(expr, legende)],
            "fieldConfig": {"defaults": {"unit": unite, "thresholds": {"mode": "absolute", "steps": seuils or [
                {"color": "green", "value": None}]}}, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                        "colorMode": "background" if couleur_fond else "value", "graphMode": "none",
                        "textMode": "auto", "justifyMode": "auto", "orientation": "auto"}}


def courbe(titre, *paires, unite="none", empile=False, description="", barres=False, minimum=0):
    defauts = {"unit": unite, "min": minimum,
               "custom": {"drawStyle": "bars" if barres else "line", "fillOpacity": 30 if (empile or barres) else 10,
                          "lineWidth": 1, "showPoints": "never", "spanNulls": True,
                          "stacking": {"mode": "normal" if empile else "none", "group": "A"}}}
    return {"type": "timeseries", "title": titre, "description": description, "datasource": PROM,
            "targets": cibles(*paires), "fieldConfig": {"defaults": defauts, "overrides": []},
            "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                        "tooltip": {"mode": "multi", "sort": "desc"}}}


def tableau(titre, *paires, description="", unite="none"):
    """Une ligne par valeur d'étiquette, une colonne par requête (titrée par sa légende)."""
    noms = {f"Value #{chr(ord('A') + i)}": legende for i, (_, legende) in enumerate(paires)}
    return {"type": "table", "title": titre, "description": description, "datasource": PROM,
            "targets": cibles(*paires, instant=True),
            "fieldConfig": {"defaults": {"unit": unite}, "overrides": []},
            "transformations": [{"id": "merge", "options": {}},
                                {"id": "organize", "options": {"excludeByName": {"Time": True}, "renameByName": noms}}],
            "options": {"showHeader": True, "cellHeight": "sm"}}


def barres(titre, expr, legende, unite="none", description=""):
    return {"type": "bargauge", "title": titre, "description": description, "datasource": PROM,
            "targets": [cible(expr, legende, instant=True)],
            "fieldConfig": {"defaults": {"unit": unite, "min": 0}, "overrides": []},
            "options": {"orientation": "horizontal", "displayMode": "gradient", "showUnfilled": True,
                        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}}}


def journal(titre, expr, description=""):
    return {"type": "logs", "title": titre, "description": description, "datasource": LOKI,
            "targets": [{"refId": "A", "datasource": LOKI, "expr": expr}],
            "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                        "dedupStrategy": "none"}}


def variable_prom(nom, etiquette, requete, tout=True):
    return {"name": nom, "label": etiquette, "type": "query", "datasource": PROM,
            "query": {"query": requete, "refId": "V"}, "definition": requete, "refresh": 2, "sort": 1,
            "multi": True, "includeAll": tout, "allValue": ".*",
            "current": {"selected": True, "text": ["All"], "value": ["$__all"]}}


def variable_prix(nom, etiquette, valeur):
    return {"name": nom, "label": etiquette, "type": "textbox", "query": valeur,
            "current": {"text": valeur, "value": valeur}, "description": "Dollars par million de jetons (tarif du modèle)"}


INSTANCE = variable_prom("instance", "Machine", "label_values(todo_build_info, instance)")
PROJET = variable_prom("project", "Projet", "label_values(todo_project_tasks, project)")


def tableau_de_bord(uid, titre, description, grille, variables=(INSTANCE, PROJET), rafraichir="1m", periode="now-24h"):
    liens = [{"title": "Tableaux de todo", "type": "dashboards", "tags": ["todo"], "asDropdown": True,
              "includeVars": True, "keepTime": True}]
    return {"uid": uid, "title": titre, "description": description, "tags": ["todo"], "editable": False,
            "schemaVersion": 39, "version": 1, "timezone": "browser", "refresh": rafraichir, "graphTooltip": 1,
            "time": {"from": periode, "to": "now"}, "links": liens, "panels": grille.panneaux,
            "templating": {"list": list(variables)}, "annotations": {"list": []}}


VERT, ORANGE, ROUGE = "green", "orange", "red"


def paliers(*couples):
    return [{"color": c, "value": v} for v, c in couples]


# ---------------------------------------------------------------------------------------------------- tableaux
def service():
    g = Grille()
    g.ajouter(stat("Serveur joignable", f"min(up{T})", seuils=paliers((None, ROUGE), (1, VERT)),
                   description="1 : Alloy lit /api/v1/metrics ; 0 : todo serve arrêté ou jeton refusé"), 4, 4)
    g.ajouter(stat("Version", f"todo_build_info{T}", legende="{{version}}", couleur_fond=False), 4, 4)
    g.ajouter(stat("Démarré depuis", f"time() - max(todo_process_start_time_seconds{T})", unite="s",
                   couleur_fond=False), 4, 4)
    g.ajouter(stat("Requêtes / s", f"sum(rate(todo_http_requests_total{T}[$__rate_interval]))", unite="reqps",
                   couleur_fond=False), 4, 4)
    g.ajouter(stat("Erreurs 5xx (1 h)", 'sum(increase(todo_http_requests_total{job="todo", instance=~"$instance", '
                   'status=~"5.."}[1h])) or vector(0)', seuils=paliers((None, VERT), (1, ORANGE), (10, ROUGE))), 4, 4)
    g.ajouter(stat("Latence p95", f"histogram_quantile(0.95, sum by (le) (rate("
                   f"todo_http_request_duration_seconds_bucket{T}[$__rate_interval])))", unite="s",
                   seuils=paliers((None, VERT), (0.5, ORANGE), (2, ROUGE))), 4, 4)
    g.ligne("HTTP")
    g.ajouter(courbe("Requêtes par route", (f"sum by (route) (rate(todo_http_requests_total{T}[$__rate_interval]))",
                                            "{{route}}"), unite="reqps", empile=True), 12, 8)
    g.ajouter(courbe("Erreurs par code", (
        'sum by (status) (rate(todo_http_requests_total{job="todo", instance=~"$instance", status=~"[45].."}'
        "[$__rate_interval]))", "{{status}}"), unite="reqps", empile=True), 12, 8)
    g.ajouter(courbe("Latence", *[(f"histogram_quantile({q}, sum by (le) (rate("
                                   f"todo_http_request_duration_seconds_bucket{T}[$__rate_interval])))", f"p{int(q * 100)}")
                                  for q in (0.5, 0.95, 0.99)], unite="s"), 12, 8)
    g.ajouter(courbe("Requêtes en cours, flux de changements", (f"max(todo_http_requests_in_flight{T})", "en cours"),
                     (f"sum by (kind) (todo_changes_feeds_open{T})", "flux {{kind}}"),
                     (f"sum by (kind) (increase(todo_changes_feeds_rejected_total{T}[$__rate_interval]))",
                      "refusés {{kind}}"),
                     description="Un flux refusé : plus de flux ouverts que [server] changes_max_feeds / max_streams"), 12, 8)
    g.ligne("CLI et verrou")
    g.ajouter(courbe("Durée des appels au CLI (p95)", (
        f"histogram_quantile(0.95, sum by (le, command) (rate(todo_cli_duration_seconds_bucket{T}[$__rate_interval])))",
        "{{command}}"), unite="s"), 12, 8)
    g.ajouter(courbe("Attente du verrou d'écriture", (
        f"histogram_quantile(0.95, sum by (le) (rate(todo_write_lock_wait_seconds_bucket{T}[$__rate_interval])))", "p95"),
        (f"histogram_quantile(0.5, sum by (le) (rate(todo_write_lock_wait_seconds_bucket{T}[$__rate_interval])))", "p50"),
        unite="s"), 12, 8)
    g.ajouter(courbe("Échecs du CLI par raison", (f"sum by (reason) (increase(todo_cli_failures_total{T}[$__rate_interval]))",
                                                  "{{reason}}"), barres=True), 12, 8)
    g.ligne("Accès")
    g.ajouter(courbe("Authentifications refusées", (
        f"sum by (reason) (increase(todo_auth_failures_total{T}[$__rate_interval]))", "{{reason}}"), barres=True), 12, 8)
    g.ajouter(courbe("Adresses bloquées (Redis)", (f"max(todo_login_blocked_addresses{T})", "bloquées maintenant"),
                     (f"sum(increase(todo_login_blocked_total{T}[$__rate_interval]))", "nouveaux blocages"),
                     description="Vide sans [redis] enabled : la limitation des connexions n'est pas active"), 6, 8)
    g.ajouter(courbe("Webhook entrant", (f"sum by (source, result) (increase(todo_webhook_in_total{T}[$__rate_interval]))",
                                         "{{source}} {{result}}"), barres=True), 6, 8)
    return tableau_de_bord("todo-service", "todo — Service", "Le serveur HTTP : disponibilité, trafic, latence, CLI, accès.",
                           g, variables=(INSTANCE,))


def projets():
    g = Grille()
    for titre, expr, seuils in (
            ("Tâches ouvertes", 'sum(todo_project_tasks{job="todo", instance=~"$instance", project=~"$project", '
                                'location="list", state=~"todo|doing|paused"})', None),
            ("En cours", 'sum(todo_project_tasks{job="todo", instance=~"$instance", project=~"$project", state="doing"})',
             None),
            ("En retard", f"sum(todo_project_tasks_overdue{TP})", paliers((None, VERT), (1, ORANGE), (5, ROUGE))),
            ("Dans la boîte", f"sum(todo_project_tasks_inbox{TP})", paliers((None, VERT), (10, ORANGE), (30, ROUGE))),
            ("Reste à faire", f"sum(todo_project_remaining_seconds{TP})", None),
            ("Temps passé", f"sum(todo_project_time_spent_seconds{TP})", None)):
        g.ajouter(stat(titre, expr, unite="s" if "seconds" in expr else "none", seuils=seuils,
                       couleur_fond=seuils is not None), 4, 4)
    g.ligne("Par projet")
    g.ajouter(tableau("Projets", *[(f"sum by (project) ({e})", t) for e, t in (
        ('todo_project_tasks{job="todo", instance=~"$instance", project=~"$project", state="todo"}', "À faire"),
        ('todo_project_tasks{job="todo", instance=~"$instance", project=~"$project", state="doing"}', "En cours"),
        ('todo_project_tasks{job="todo", instance=~"$instance", project=~"$project", state="paused"}', "Suspendues"),
        ('todo_project_tasks{job="todo", instance=~"$instance", project=~"$project", state="done"}', "Terminées"),
        (f"todo_project_tasks_overdue{TP}", "En retard"),
        (f"todo_project_tasks_inbox{TP}", "Boîte"))]), 24, 7)
    g.ligne("Évolution")
    g.ajouter(courbe("Tâches ouvertes par état", (
        'sum by (state) (todo_project_tasks{job="todo", instance=~"$instance", project=~"$project", location="list", '
        'state=~"todo|doing|paused"})', "{{state}}"), empile=True), 12, 8)
    g.ajouter(courbe("Terminées par jour", (
        'sum(delta(todo_project_tasks{job="todo", instance=~"$instance", project=~"$project", state="done"}[1d]))',
        "terminées"), barres=True,
        description="Variation du nombre de tâches terminées (liste et archive) sur 24 h ; une purge de l'archive la "
                    "fait baisser"), 12, 8)
    g.ajouter(courbe("Burn-down : reste à faire", (f"sum by (project) (todo_project_remaining_seconds{TP})", "{{project}}"),
                     (f"sum by (project) (todo_project_estimate_seconds{TP})", "estimé {{project}}"), unite="s",
                     description="Reste à faire saisi des tâches ouvertes, face au temps estimé"), 12, 8)
    g.ajouter(courbe("Rythme des modifications", (
        f"sum by (project) (rate(todo_project_last_change_sequence{TP}[1h])) * 3600", "{{project}}"),
        unite="none", description="Entrées du journal des changements par heure"), 12, 8)
    g.ajouter(courbe("En retard et boîte", (f"sum by (project) (todo_project_tasks_overdue{TP})", "retard {{project}}"),
                     (f"sum by (project) (todo_project_tasks_inbox{TP})", "boîte {{project}}")), 12, 8)
    g.ajouter(barres("Archive par projet", 'sum by (project) (todo_project_tasks{job="todo", instance=~"$instance", '
                     'project=~"$project", location="archive"})', "{{project}}"), 12, 8)
    return tableau_de_bord("todo-projets", "todo — Projets", "Contenu des projets : états, retards, boîte, temps.", g,
                           periode="now-7d", rafraichir="5m")


def connecteurs():
    g = Grille()
    g.ajouter(tableau("Écouteurs", (f"max by (connector) (todo_connector_enabled{T})", "Attendu"),
                      (f"max by (connector) (todo_connector_up{T})", "En marche"),
                      (f"max by (connector) (todo_connector_connected{T})", "Connecté"),
                      (f"time() - max by (connector) (todo_connector_heartbeat_time_seconds{T})", "Signe de vie (s)"),
                      description="Attendu = 1 et signe de vie de plus de 120 s : écouteur arrêté (En marche = 0) ou "
                                  "planté (En marche = 1)"), 14, 7)
    g.ajouter(stat("Écouteurs silencieux", f"count(todo_connector_enabled{T} == 1 unless on(connector) "
                   f"(time() - todo_connector_heartbeat_time_seconds{T} < 120)) or vector(0)",
                   seuils=paliers((None, VERT), (1, ROUGE))), 5, 7)
    g.ajouter(stat("Événements en attente de renvoi", f"sum(todo_queue_pending{T}) or vector(0)",
                   seuils=paliers((None, VERT), (1, ORANGE), (50, ROUGE)), description="Files du webhook et de MQTT"),
              5, 7)
    g.ajouter(courbe("Événements des écouteurs", (
        f"sum by (connector, event) (increase(todo_connector_events_total{T}[$__rate_interval]))", "{{connector}} {{event}}"),
        barres=True), 12, 8)
    g.ajouter(courbe("Files d'envoi", (f"sum by (queue, project) (todo_queue_pending{T})", "{{queue}} {{project}}")), 12, 8)
    g.ligne("RabbitMQ (si le greffon rabbitmq_prometheus est collecté)")
    g.ajouter(courbe("Messages prêts par file", (
        'sum by (queue) (rabbitmq_queue_messages_ready{queue=~"todo.*"})', "{{queue}}")), 8, 8)
    g.ajouter(courbe("Non acquittés par file", (
        'sum by (queue) (rabbitmq_queue_messages_unacked{queue=~"todo.*"})', "{{queue}}")), 8, 8)
    g.ajouter(courbe("Consommateurs par file", (
        'sum by (queue) (rabbitmq_queue_consumers{queue=~"todo.*"})', "{{queue}}"),
        description="todo.ia à 0 avec des demandes en attente : aucun ai-worker ne tourne"), 8, 8)
    g.ligne("Redis (si l'exportateur d'Alloy est activé)")
    g.ajouter(courbe("Mémoire", ('max(redis_memory_used_bytes{job="redis"})', "utilisée"), unite="bytes"), 8, 8)
    g.ajouter(courbe("Clients connectés", ('max(redis_connected_clients{job="redis"})', "clients")), 8, 8)
    g.ajouter(courbe("Longueur des streams", ('max by (stream) (redis_stream_length{job="redis"})', "{{stream}}")), 8, 8)
    return tableau_de_bord("todo-connecteurs", "todo — Connecteurs", "Écouteurs, files d'envoi, RabbitMQ, Redis.", g,
                           variables=(INSTANCE,))


def ia():
    g = Grille()
    prix = (variable_prix("prix_entree", "Prix entrée", "3"), variable_prix("prix_sortie", "Prix sortie", "15"),
            variable_prix("prix_cache_ecriture", "Prix écriture cache", "3.75"),
            variable_prix("prix_cache_lecture", "Prix lecture cache", "0.30"))
    cout = ('(sum(increase(todo_ai_tokens_total{job="todo", instance=~"$instance", type="input"}[{p}])) * $prix_entree'
            ' + sum(increase(todo_ai_tokens_total{job="todo", instance=~"$instance", type="output"}[{p}])) * $prix_sortie'
            ' + sum(increase(todo_ai_tokens_total{job="todo", instance=~"$instance", type="cache_creation"}[{p}]))'
            " * $prix_cache_ecriture"
            ' + sum(increase(todo_ai_tokens_total{job="todo", instance=~"$instance", type="cache_read"}[{p}]))'
            " * $prix_cache_lecture) / 1e6")
    g.ajouter(stat("Jetons ce mois", f"max(todo_ai_month_tokens{T})", couleur_fond=False), 4, 4)
    g.ajouter(stat("Part du budget", f"max(todo_ai_month_tokens{T}) / max(todo_ai_monthly_token_budget{T} > 0)",
                   unite="percentunit", seuils=paliers((None, VERT), (0.8, ORANGE), (1, ROUGE)),
                   description="Vide sans [ai] monthly_token_budget"), 4, 4)
    g.ajouter(stat("Coût estimé (24 h)", cout.replace("{p}", "1d"), unite="currencyUSD", couleur_fond=False,
                   description="Prix réglés dans les variables du tableau ; un seul tarif pour tous les modèles"), 4, 4)
    g.ajouter(stat("Coût estimé (période)", cout.replace("{p}", "$__range"), unite="currencyUSD", couleur_fond=False), 4, 4)
    g.ajouter(stat("Échecs (24 h)", f"sum(increase(todo_ai_failures_total{T}[1d])) or vector(0)",
                   seuils=paliers((None, VERT), (1, ORANGE), (5, ROUGE))), 4, 4)
    g.ajouter(stat("Dernier appel", f"time() - max(todo_ai_last_call_time_seconds{T})", unite="s", couleur_fond=False),
              4, 4)
    g.ligne("Usage")
    g.ajouter(courbe("Appels par jour et par modèle", (
        'sum by (model) (increase(todo_ai_requests_total{job="todo", instance=~"$instance", result="ok"}[1d]))',
        "{{model}}"), barres=True), 12, 8)
    g.ajouter(courbe("Jetons par type", (f"sum by (type) (increase(todo_ai_tokens_total{T}[$__rate_interval]))", "{{type}}"),
                     empile=True, barres=True), 12, 8)
    g.ajouter(courbe("Durée moyenne d'un appel", (
        f"sum(rate(todo_ai_request_duration_seconds_total{T}[1h])) / sum(rate(todo_ai_requests_total{T}[1h]))", "moyenne"),
        unite="s"), 8, 8)
    g.ajouter(courbe("Échecs par raison", (f"sum by (reason) (increase(todo_ai_failures_total{T}[$__rate_interval]))",
                                           "{{reason}}"), barres=True), 8, 8)
    g.ajouter(courbe("Nouvelles tentatives et appels en erreur", (
        f"sum(increase(todo_ai_retries_total{T}[$__rate_interval]))", "tentatives"),
        ('sum(increase(todo_ai_requests_total{job="todo", instance=~"$instance", result="error"}[$__rate_interval]))',
         "en erreur"), barres=True), 8, 8)
    g.ligne("Journal")
    g.ajouter(journal("Passages d'enrichissement", '{job="todo"} |~ "enrich|ai_"',
                      description="Lignes du journal de todo qui parlent de l'IA (enrich, ai_budget, ai-worker)"), 24, 8)
    return tableau_de_bord("todo-ia", "todo — IA", "Appels à l'API de Claude : jetons, coût estimé, budget, échecs.", g,
                           variables=(INSTANCE, *prix), periode="now-30d", rafraichir="5m")


def exploitation():
    g = Grille()
    g.ajouter(stat("Dernière sauvegarde (plus ancienne des projets)",
                   f"time() - min(todo_project_last_backup_time_seconds{TP})", unite="s",
                   seuils=paliers((None, VERT), (2 * 86400, ORANGE), (7 * 86400, ROUGE))), 6, 4)
    g.ajouter(stat("Dernier envoi CouchDB", f"time() - min(todo_couchdb_last_push_time_seconds{TP})", unite="s",
                   seuils=paliers((None, VERT), (86400, ORANGE), (3 * 86400, ROUGE)),
                   description="Vide si CouchDB n'est pas activé"), 6, 4)
    g.ajouter(stat("Place libre (stockage de todo)", f"min(todo_storage_free_bytes{T}) / min(todo_storage_size_bytes{T})",
                   unite="percentunit", seuils=paliers((None, ROUGE), (0.1, ORANGE), (0.2, VERT))), 6, 4)
    g.ajouter(stat("Lecture des métriques métier", f"min(todo_business_metrics_up{T})",
                   seuils=paliers((None, ROUGE), (1, VERT)),
                   description="0 : `todo report metrics` a échoué ; voir le journal"), 6, 4)
    g.ajouter(courbe("Projets illisibles ou verrouillés", (f"count(todo_project_read_ok{TP} == 0) or vector(0)", "projets")),
              8, 8)
    g.ajouter(courbe("Durée de lecture des métriques métier", (f"max(todo_business_metrics_duration_seconds{T})", "durée"),
                     unite="s"), 8, 8)
    g.ajouter(courbe("Taille des projets", (f"sum by (project) (todo_project_size_bytes{TP})", "{{project}}"),
                     unite="bytes", empile=True), 8, 8)
    g.ligne("Machines")
    g.ajouter(courbe("Processeur", ('1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[$__rate_interval]))',
                                    "{{instance}}"), unite="percentunit"), 8, 8)
    g.ajouter(courbe("Mémoire disponible", ("node_memory_MemAvailable_bytes", "{{instance}}"), unite="bytes"), 8, 8)
    g.ajouter(courbe("Température", ("max by (instance) (node_thermal_zone_temp)", "{{instance}}"), unite="celsius",
                     minimum=None), 8, 8)
    g.ligne("Journal")
    g.ajouter(journal("Avertissements et erreurs", '{job="todo", level=~"warning|err|crit|alert|emerg"}'), 16, 10)
    g.ajouter(journal("Exceptions", '{job="todo", level=~"crit|alert|emerg"}',
                      description="Erreurs inattendues du CLI (niveau critique, avec la trace)"), 8, 10)
    return tableau_de_bord("todo-exploitation", "todo — Exploitation",
                           "Sauvegardes, CouchDB, place, lecture des métriques, machines, journal.", g)


TABLEAUX = {"service": service, "projets": projets, "connecteurs": connecteurs, "ia": ia, "exploitation": exploitation}


def construire():
    return {nom: json.dumps(f(), ensure_ascii=False, indent=2) + "\n" for nom, f in TABLEAUX.items()}


def main():
    DOSSIER.mkdir(exist_ok=True)
    for nom, texte in construire().items():
        (DOSSIER / f"todo-{nom}.json").write_text(texte, encoding="utf-8")
        print(f"écrit : {DOSSIER / f'todo-{nom}.json'}")


if __name__ == "__main__":
    main()
