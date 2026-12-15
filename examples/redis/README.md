# Exemples Redis

Entrée de tâches par Redis (todo-cli 4.53.0) : un producteur ajoute un message au stream `todo:inbox:<projet>`,
`todo redis listen` le range dans la boîte de réception. Mise en place complète (installation de Redis sur un Raspberry Pi,
fichier ACL, réseau) : [`docs/redis.md`](../../docs/redis.md).

| Fichier | Rôle |
|---|---|
| `todo-redis-listen.service` | service utilisateur systemd de `todo redis listen` (installation en tête du fichier) |
| `envoyer.py` | producteur avec redis-py seul, sans todo : texte en saisie rapide ou `--json` |
| `users.acl.exemple` | fichier ACL de Redis : admin, todo, écouteur, un producteur limité au projet `maison`, un lecteur des compteurs, default désactivé |

**`users.acl` ne contient que des lignes `user …`** : Redis refuse de démarrer sur une ligne de commentaire. Remplacez chaque
`>MOT_DE_PASSE_…` par `>le-mot-de-passe`, ou mieux par `#` suivi de son empreinte SHA-256
(`echo -n 'le-mot-de-passe' | sha256sum`). Les règles à jour pour vos projets et votre préfixe : `todo redis setup --dry-run`.

Avec `redis-cli`, sans rien installer :

```sh
redis-cli --user domotique --askpass XADD todo:inbox:maison '*' text 'Acheter du pain demain #courses'
redis-cli --user domotique --askpass XADD todo:inbox:maison '*' task '{"titre": "Rappeler le garage", "date_echeance": "2026-12-16"}' id garage-1
```
