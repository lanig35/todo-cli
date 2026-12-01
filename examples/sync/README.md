# Synchronisation automatique

Trois façons de lancer `todo sync` sans y penser (voir « Synchronisation entre machines » dans le README principal) :

| Fichier | Quoi | Quand |
|---|---|---|
| `todo-sync.service` | `todo sync --follow` en service utilisateur systemd | modifications reçues et envoyées en quelques secondes ; la référence doit être joignable en continu |
| `todo-sync.timer` + `todo-sync-oneshot.service` | une synchronisation toutes les 15 minutes | pas de processus permanent ; à privilégier si la référence n'est pas toujours joignable |
| `crontab.txt` | idem avec cron et `flock` | machines sans systemd |

Le jeton (`TODO_CLIENT_TOKEN`) va dans un fichier lisible par vous seul, jamais en argument de ligne de commande. `todo reminder check` signale
quand la dernière synchronisation date de plus de `[sync] stale_after` heures (24 par défaut) : utile pour détecter une automatisation en panne.
