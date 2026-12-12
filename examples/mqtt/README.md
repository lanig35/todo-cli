# MQTT : automatisation

| Fichier | Quoi |
|---|---|
| `todo-mqtt-listen.service` | `todo mqtt listen` en service utilisateur systemd : la boîte de capture par MQTT, en permanence |
| `crontab.txt` | l'état republié après minuit, les alertes du matin, la file d'attente renvoyée |

Le mot de passe MQTT (`TODO_MQTT_PASSWORD`) va dans un fichier lisible par vous seul, jamais en argument de ligne de commande.
L'écouteur tourne sur la machine qui porte la base todo ; le broker peut être ailleurs (PC, Raspberry Pi, machine virtuelle dans
le cloud). Voir [`docs/mqtt.md`](../../docs/mqtt.md), section « La boîte de capture par MQTT ».
