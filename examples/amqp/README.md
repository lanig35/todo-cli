# RabbitMQ : exemples

| Fichier | Quoi |
|---|---|
| `envoyer.py` | un producteur avec **pika seul** : envoie une tâche (texte ou JSON) dans la file d'un projet, sans todo |
| `todo-amqp-consume.service` | `todo amqp consume` en service utilisateur systemd : l'entrée de tâches par RabbitMQ, en permanence |

Le consommateur tourne sur la machine qui porte la base todo ; le broker (RabbitMQ 3.8 ou plus récent) peut être ailleurs.
Un producteur peut avoir son propre compte RabbitMQ, limité en écriture à l'exchange `todo.taches` : voir
[`docs/amqp.md`](../../docs/amqp.md), section « Un compte par producteur ».
