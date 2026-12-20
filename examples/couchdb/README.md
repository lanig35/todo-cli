# Envoi automatique vers CouchDB

Deux façons de lancer `todo couchdb push` sans y penser, **sur la machine de référence** (celle qui exécute `todo serve` ; les
autres refusent : `[couchdb] machine`). Guide complet : [`docs/couchdb.md`](../../docs/couchdb.md).

| Fichier | Quoi | Quand |
|---|---|---|
| `todo-couchdb-push.timer` + `todo-couchdb-push.service` | un envoi toutes les 15 minutes, service utilisateur systemd | à privilégier (journal dans `journalctl`, pas de processus permanent) |
| `crontab.txt` | idem avec cron et `flock`, plus une comparaison complète (`--full`) chaque semaine | machines sans systemd |

- Un envoi sans changement ne coûte qu'une requête par projet retenu (vérifier que sa base existe) : 15 minutes est un bon
  compromis ; descendez à 5 si quelque chose lit CouchDB en temps réel.
- Le mot de passe du compte `todo` va dans le fichier de `[couchdb] password_file` (droits 600), jamais en argument.
- Avant d'activer le timer : `todo couchdb init` (une fois), puis `todo couchdb push --dry-run` et `todo couchdb push` à la main.
- **Surveillance** : `todo reminder check` signale quand le dernier envoi complet du projet courant date de plus de
  `[couchdb] stale_after` heures (24 par défaut ; 0 = jamais) ; `todo admin status` et la page Système montrent la date du plus
  ancien des derniers envois ; `todo couchdb status` donne, projet par projet, la date et le nombre d'entrées en attente.
- Une erreur (serveur arrêté, base absente) n'avance pas le point de reprise : l'envoi suivant reprend au même point.
