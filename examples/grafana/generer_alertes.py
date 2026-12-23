#!/usr/bin/env python3
"""Écrit les règles d'alerte de todo-cli pour Grafana (examples/grafana/alertes/todo-regles.json) — todo-cli 4.81.0.

Le JSON est la forme que Grafana provisionne ; ce script est sa source : on modifie une règle ici, puis
`python3 examples/grafana/generer_alertes.py`. Le test tests/test_exemples_grafana.py vérifie que le JSON est à jour et
que chaque métrique citée existe.

Chaque règle est une requête Prometheus instantanée qui ne renvoie une série que pour ce qui ne va pas (ou une valeur
comparée à un seuil) : pas de série = tout va bien (`noDataState: OK`). Une source injoignable donne une alerte
« DatasourceError » (`execErrState: Error`). Gravités : `critique` (courriel répété toutes les heures), `avertissement`
(toutes les 4 h), `info` (une fois par jour) ; voir alertes/todo-courriel.yaml.
"""
import json
import pathlib

DOSSIER = pathlib.Path(__file__).resolve().parent / "alertes"
J = '{job="todo"}'


def regle(uid, titre, expr, seuil, pendant, gravite, resume, description, plage=600):
    """Alerte quand une série de `expr` dépasse `seuil` pendant `pendant`."""
    return {
        "uid": f"todo-{uid}", "title": titre, "condition": "C", "for": pendant, "isPaused": False,
        "noDataState": "OK", "execErrState": "Error",
        "labels": {"severity": gravite, "service": "todo"},
        "annotations": {"summary": resume, "description": description},
        "data": [
            {"refId": "A", "datasourceUid": "prometheus", "relativeTimeRange": {"from": plage, "to": 0},
             "model": {"refId": "A", "expr": expr, "instant": True, "range": False, "intervalMs": 30000,
                       "maxDataPoints": 43200}},
            {"refId": "C", "datasourceUid": "__expr__", "relativeTimeRange": {"from": 0, "to": 0},
             "model": {"refId": "C", "type": "threshold", "expression": "A",
                       "conditions": [{"evaluator": {"type": "gt", "params": [seuil]}}]}},
        ],
    }


REGLES = [
    # ---------------------------------------------------------------- service
    regle("serveur", "todo serve injoignable",
          f'(1 - up{J}) or absent(up{J})', 0, "5m", "critique",
          "todo serve ne répond pas aux collectes ({{ $labels.instance }})",
          "Alloy n'obtient plus /api/v1/metrics : todo serve arrêté, jeton de lecture refusé, ou Alloy arrêté sur le Pi 4 "
          "(absent). Voir `systemctl status todo alloy` et `journalctl -u alloy -n 50`."),
    regle("erreurs-5xx", "Erreurs 5xx",
          'sum by (instance) (increase(todo_http_requests_total{job="todo", status=~"5.."}[15m]))', 5, "5m", "avertissement",
          "Plus de 5 erreurs 5xx en 15 min",
          "Tableau « todo — Service », panneau « Erreurs par code » ; détail dans le journal (tableau Exploitation)."),
    regle("latence", "Latence élevée",
          'histogram_quantile(0.95, sum by (le, instance) (rate(todo_http_request_duration_seconds_bucket{job="todo"}[10m])))',
          2, "15m", "avertissement",
          "95 % des requêtes prennent plus de 2 s",
          "Souvent le verrou d'écriture ou un appel au CLI lent : panneaux « Attente du verrou » et « Durée des appels au "
          "CLI » du tableau Service."),
    regle("acces-refuses", "Accès refusés en nombre",
          'sum by (instance) (increase(todo_auth_failures_total{job="todo", reason=~"unauthorized|too_many_attempts|web_login"}[15m]))',
          20, "0s", "avertissement",
          "Plus de 20 accès refusés en 15 min",
          "Jetons faux ou mots de passe essayés en série. `todo redis logins` montre les adresses bloquées."),
    # ---------------------------------------------------------------- connecteurs
    regle("ecouteur-silencieux", "Écouteur silencieux",
          f"todo_connector_enabled{J} == 1 unless on(instance, connector) "
          f"(time() - todo_connector_heartbeat_time_seconds{J} < 120)", 0, "1m", "critique",
          "{{ $labels.connector }} activé mais sans signe de vie depuis plus de 2 min",
          "Écouteur arrêté (todo_connector_up = 0), planté (= 1) ou jamais lancé. Le relancer, ou désactiver le "
          "connecteur s'il est arrêté exprès (ou mettre l'alerte en sourdine)."),
    regle("files-en-attente", "Événements en attente de renvoi",
          "sum by (instance, queue, project) (todo_queue_pending{job=\"todo\"})", 0, "30m", "avertissement",
          "File {{ $labels.queue }} du projet {{ $labels.project }} non vide depuis 30 min",
          "Le webhook sortant ou le broker MQTT est injoignable : les événements attendent leur renvoi."),
    # ---------------------------------------------------------------- données
    regle("metriques-metier", "Métriques métier illisibles",
          f"1 - todo_business_metrics_up{J}", 0, "5m", "avertissement",
          "`todo report metrics` échoue",
          "Les séries métier (projets, IA, CouchDB) manquent. Lancer `todo report metrics` à la main sur le Pi 4."),
    regle("projet-illisible", "Projet illisible",
          f"1 - todo_project_read_ok{J}", 0, "15m", "avertissement",
          "Projet {{ $labels.project }} illisible ou verrouillé depuis 15 min",
          "Un verrou tenu longtemps ou une base abîmée : `todo -p <projet> doctor`."),
    regle("place-todo", "Place faible pour todo",
          f"todo_storage_free_bytes{J} / todo_storage_size_bytes{J} < 0.1", 0, "30m", "critique",
          "Moins de 10 % de place libre sur le disque de todo",
          "Purger l'archive, les sauvegardes anciennes, ou agrandir le support."),
    regle("couchdb", "Envoi CouchDB ancien",
          f"time() - todo_couchdb_last_push_time_seconds{J} > 86400", 0, "30m", "avertissement",
          "Pas d'envoi complet vers CouchDB depuis 24 h ({{ $labels.project }})",
          "Timer `todo-couchdb-push` arrêté ou CouchDB injoignable : `journalctl --user -u todo-couchdb-push`."),
    # ---------------------------------------------------------------- IA
    regle("budget-ia", "Budget IA presque atteint",
          f"todo_ai_month_tokens{J} / (todo_ai_monthly_token_budget{J} > 0)", 0.8, "0s", "info",
          "Plus de 80 % du budget mensuel de jetons consommé",
          "Les enrichissements continuent au-delà de 100 % (simple avertissement, [ai] monthly_token_budget)."),
    regle("echecs-ia", "Échecs de l'IA",
          'sum by (instance) (increase(todo_ai_failures_total{job="todo"}[1h]))', 3, "0s", "avertissement",
          "Plus de 3 échecs de l'IA en 1 h",
          "Raisons dans le tableau « todo — IA » (http_429 : limite de débit ; http_529 : API surchargée ; "
          "invalid_json : réponse à revoir)."),
    # ---------------------------------------------------------------- machines et supervision
    regle("disque", "Disque presque plein",
          'node_filesystem_avail_bytes{fstype=~"ext4|xfs|btrfs"} / node_filesystem_size_bytes{fstype=~"ext4|xfs|btrfs"} < 0.1',
          0, "30m", "critique",
          "{{ $labels.instance }} : moins de 10 % libres sur {{ $labels.mountpoint }}",
          "Sur le Pi 3, Prometheus s'arrête à 8 Go et Loki garde 7 jours : voir `du -sh /mnt/supervision/*`."),
    regle("temperature", "Température élevée",
          "max by (instance) (node_thermal_zone_temp) > 75", 0, "15m", "avertissement",
          "{{ $labels.instance }} au-dessus de 75 °C",
          "Le Raspberry Pi ralentit vers 80 °C : boîtier, ventilation."),
    regle("supervision", "Composant de supervision arrêté",
          '1 - up{job=~"prometheus|loki|grafana|node"}', 0, "5m", "critique",
          "{{ $labels.job }} ne répond plus ({{ $labels.instance }})",
          "Sur le Pi 3 : `systemctl status prometheus loki grafana-server prometheus-node-exporter`."),
]


def construire():
    """Grafana remplace les variables d'environnement ($NOM) dans les fichiers provisionnés : le `$` des modèles de
    message ({{ $labels.x }}) s'écrit donc `$$`."""
    groupe = {"orgId": 1, "name": "todo", "folder": "todo", "interval": "1m", "rules": REGLES}
    texte = json.dumps({"apiVersion": 1, "groups": [groupe]}, ensure_ascii=False, indent=2) + "\n"
    return texte.replace("{{ $labels.", "{{ $$labels.")


def main():
    DOSSIER.mkdir(exist_ok=True)
    (DOSSIER / "todo-regles.json").write_text(construire(), encoding="utf-8")
    print(f"écrit : {DOSSIER / 'todo-regles.json'}")


if __name__ == "__main__":
    main()
