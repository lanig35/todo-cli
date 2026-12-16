# Exemples autour des hooks et des webhooks

| Fichier | Rôle |
|---|---|
| `flask_webhook.py` | récepteur du webhook **sortant** de todo (`[hooks] webhook_url`) : vérifie jeton et signature, journalise |
| `redis_hook.py` | hook `on_change` qui copie chaque modification dans Redis (sans dépendance) |
| `github-issues.sh` | recopie les issues d'un dépôt GitHub dans un projet, par le webhook **entrant** (`POST /api/v1/hooks/github`) ; `gh`, curl, python3 |
| `github-issues.service`, `github-issues.timer` | le lancer toutes les 10 minutes (service utilisateur systemd ; installation en tête du `.service`) |
| `github-issues.env.exemple` | ses réglages (dépôt, secret, adresse de `todo serve`, filtres) |

Webhook entrant, format et règles : [`docs/hooks-entrants.md`](../../docs/hooks-entrants.md).
