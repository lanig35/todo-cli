# RabbitMQ : exemples

| Fichier | Quoi |
|---|---|
| `envoyer.py` | un producteur avec **pika seul** : envoie une tâche (texte ou JSON) dans la file d'un projet, sans todo |
| `worker.py` | un worker avec **pika seul** : prend les étapes des tâches `#worker`, les « fait » (attente simulée ou commande), renvoie le résultat |
| `ia_worker.py` | un worker IA avec **pika et requests seuls** : prend les demandes d'enrichissement de `todo.ia`, appelle l'API d'Anthropic avec sa clé, renvoie la réponse |
| `todo-amqp-consume.service` | `todo amqp consume` en service utilisateur systemd : l'entrée de tâches par RabbitMQ, en permanence |

Le consommateur tourne sur la machine qui porte la base todo ; le broker (RabbitMQ 3.8 ou plus récent) peut être ailleurs.
Un producteur peut avoir son propre compte RabbitMQ, limité en écriture à l'exchange `todo.taches` : voir
[`docs/amqp.md`](../../docs/amqp.md), sections « Un compte par producteur » et « Un compte par worker ».
