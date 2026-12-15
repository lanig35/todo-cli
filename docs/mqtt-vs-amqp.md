# MQTT ou RabbitMQ ? Les deux connecteurs de todo comparés

todo-cli parle à deux sortes de brokers : **MQTT 5** (depuis la 4.25.0, avec un Mosquitto par exemple ; voir
[`mqtt.md`](mqtt.md)) et **RabbitMQ** en AMQP 0-9-1 (de la 4.29.0 à la 4.34.0 ; voir [`amqp.md`](amqp.md)). Les deux font en
partie la même chose : publier les modifications, recevoir des tâches de l'extérieur. Ils ont été gardés côte à côte
volontairement, pour comparer deux modèles de messagerie sur une même application. Ce document fait cette comparaison : ce
que chacun fait dans todo, comment, et lequel choisir pour quel usage.

En une phrase : **MQTT diffuse un état et des faits à des appareils légers ; RabbitMQ achemine du travail entre des
programmes qui ne doivent rien perdre.**

## 1. Deux modèles

| | MQTT | RabbitMQ (AMQP 0-9-1) |
|---|---|---|
| Unité d'adressage | le **topic** (`todo/maison/stats/a_faire`) : une adresse hiérarchique, rien à déclarer | l'**exchange** (où l'on publie) et la **file** (d'où l'on consomme), reliés par des **liaisons** ; tout se déclare |
| Qui garde les messages ? | le broker, pour une **session** de client (persistante ou non) et pour le dernier message **retenu** de chaque topic | la **file**, tant que personne ne l'a consommée (ou jusqu'à expiration) |
| Plusieurs abonnés au même flux | chacun reçoit sa copie | chacun reçoit sa copie **s'il a sa file** ; plusieurs consommateurs d'**une même** file se **partagent** les messages |
| Filtrage | jokers `+` (un niveau) et `#` (la suite) sur le topic | jokers `*` (un mot) et `#` (la suite) sur la clé de routage, exchange `topic` |
| Message sans destinataire | perdu (sauf s'il est retenu) | perdu, ou dévié vers un *alternate exchange* (todo : `todo.inconnu`) |
| Message refusé | pas de notion de refus côté abonné | `nack` / `reject`, puis *dead-lettering* (todo : `todo.rejets`) |
| Garantie de livraison | QoS 0, 1 (au moins une fois), 2 (exactement une fois) | accusés du consommateur (`ack`) et confirmations de publication (*publisher confirms*) : au moins une fois |
| Poids | quelques octets d'en-tête ; pensé pour les microcontrôleurs et les réseaux fragiles | plus riche et plus lourd ; pensé pour des serveurs |

La différence de fond est la **file**. En MQTT, un message va vers *tous* les abonnés présents (ou dont la session est gardée).
En AMQP, un message va dans des files, et *une* file peut avoir plusieurs consommateurs qui se répartissent le travail
(*competing consumers*). C'est ce qui permet à RabbitMQ de distribuer des étapes ou des appels à l'IA entre plusieurs workers ;
MQTT 5 a bien des abonnements partagés (`$share/…`), mais sans file à inspecter, sans refus, sans limite de livraisons.

## 2. Ce que todo fait avec chacun

| Fonction | MQTT | RabbitMQ |
|---|---|---|
| **État des projets** (compteurs, prochaine tâche, tâche en cours) | oui : messages **retenus** sous `todo/<projet>/…`, plus un document `etat` | non : pas d'équivalent du message retenu ; `todo amqp publish` envoie un événement `resync` complet à la demande |
| **Événements** (une modification = un message) | `todo/<projet>/events/<commande>`, QoS 1, `[mqtt] events` | `todo.events`, clé `<projet>.<commande>`, `[amqp] events` |
| **Alertes** (retards, échéances du jour) | `todo mqtt remind` (cron) → `todo/<projet>/alerts/…` | non |
| **Entrée de tâches** | `todo mqtt listen` : texte en saisie rapide sur `todo/<projet>/inbox` | `todo amqp consume` : JSON (champs de `POST /api/v1/tasks`) ou texte sur `todo.taches`, clé = projet |
| **Accusé à l'expéditeur** | oui : *response topic* et *correlation data* (MQTT 5), `mosquitto_rr` | non dans todo (le producteur reçoit seulement la confirmation du broker) |
| **Messages refusés** | journalisés et acquittés (rien n'est gardé) | copiés dans `todo.rejets` avec la raison ; `todo amqp rejects` (lister, corriger avec `--edit`, republier, supprimer) |
| **Travail réparti** | non | étapes des tâches `#worker` (`todo.etapes.*` → `todo.resultats`), enrichissement IA (`todo.ia` → `todo.ia.resultats`) |
| **Observer le trafic** | `todo mqtt watch` (avec `--hex` : les paquets octet par octet) | `todo amqp watch` (file temporaire exclusive, ou `--durable NOM`) |
| **File d'attente locale** si le broker est absent | `mqtt_queue.json` (événements et alertes ; l'état est recalculé), `todo mqtt flush` | `amqp_outbox.json` (événements et étapes), `todo amqp flush` |
| **Présence** | testament (*Last Will*) de l'écouteur : `todo/listener/status` = `online` / `offline` | non ; l'onglet *Connections* de l'interface de gestion montre les connexions nommées (`todo consume (machine)`) |
| **Projets renommés ou supprimés** | les topics retenus sont effacés ou republiés ; `todo mqtt clear` | les files suivent (déclarées, supprimées si vides) ; `todo amqp setup` rattrape |

Les deux connecteurs partagent les mêmes principes : désactivés par défaut, jamais bloquants (broker injoignable = un
avertissement et une file locale, jamais une commande en échec), et le texte reçu n'est jamais une commande (il est passé à
`todo inbox add` ou `todo add` dans un sous-processus, avec `TODO_VIA=mqtt` ou `amqp` dans l'historique).

## 3. Les mêmes problèmes, deux solutions

### Ne rien perdre pendant une absence

- **MQTT** : l'écouteur a un identifiant de client fixe, une **session persistante** (`clean start` à 0, `[mqtt]
  session_expiry`, 7 jours) et s'abonne en QoS 1. Le broker garde pour lui les captures publiées en QoS 1. Condition : le
  producteur publie en QoS 1, et Mosquitto a `persistence true` pour survivre à son propre redémarrage.
- **RabbitMQ** : la file `todo.taches.<projet>` est **durable** (quorum) et existe indépendamment du consommateur. Les messages
  s'y accumulent qu'il soit là ou non ; `todo amqp status` les compte.

La file AMQP se *voit* (taille, consommateurs, dans `status` et l'interface de gestion) ; la session MQTT est invisible de
l'extérieur.

### Au moins une fois, sans doublon

Les deux acquittent **après** la création de la tâche : un plantage entre les deux fait revenir le message.

- **MQTT** : le PUBACK part après `inbox add` ; un renvoi porte le drapeau DUP. Le doublon est écarté par l'anti-doublon de
  `inbox add` (même texte encore dans la boîte).
- **RabbitMQ** : `basic_ack` après la création. En plus de l'anti-doublon de `inbox add`, `amqp_recus.json` garde le
  `message_id` des messages traités pendant `[amqp] retention` jours ; un JSON peut donc revenir sans recréer la tâche, même si
  son titre a été modifié entre-temps.

### Un message qui ne passe pas

- **MQTT** : un projet inconnu, un message vide, trop long ou **retenu** (il ressortirait à chaque reconnexion) est refusé,
  journalisé et acquitté. Il n'en reste rien sur le broker.
- **RabbitMQ** : le refus est *conservé*. Une erreur définitive est copiée dans `todo.rejets` avec `x-todo-reason` ; une erreur
  passagère (base verrouillée) est rendue à la file, et la file quorum met le message de côté après 5 livraisons
  (`x-delivery-limit`, en-tête `x-death`). Une clé sans file (projet inexistant) arrive dans `todo.inconnu`. On peut corriger
  un message (`rejects --id … --edit`) et le republier.

C'est l'écart le plus net entre les deux dans todo : avec MQTT, l'expéditeur doit regarder l'accusé (s'il l'a demandé) ou le
journal de l'écouteur ; avec RabbitMQ, l'erreur attend qu'on s'en occupe.

### Des messages qui ne valent plus rien

Les deux savent dater la fin d'un message : `message_expiry_interval` en MQTT 5 (`[mqtt] expiry`, 12 h), propriété
`expiration` en AMQP (`[amqp] events_ttl`, 12 h ; `[ai] amqp_ttl` pour les demandes à l'IA). Dans les deux cas, todo cesse
aussi de renvoyer depuis sa file locale un message expiré. Particularité de RabbitMQ : un message expiré n'est retiré qu'**en
tête de file** (derrière un message sans limite, il reste compté, sans être livré ; `x-message-ttl` sur la file donne une limite
stricte).

### Qui a le droit de faire quoi

- **Mosquitto** : une liste de contrôle d'accès par compte et par **topic** (`read`, `write`, `readwrite`), avec des motifs
  (`%u` = nom du compte). Un bouton peut écrire sur `todo/maison/inbox` et rien d'autre.
- **RabbitMQ** : des permissions par **vhost** en trois expressions régulières (*configure*, *write*, *read*) sur les noms
  d'exchanges et de files, plus des **permissions de topic** sur les clés de routage d'un exchange `topic`. Un producteur peut
  écrire sur `todo.taches` pour les seuls projets `maison` et `perso`.

Les deux permettent un compte par processus et par producteur ; Mosquitto raisonne sur une seule notion (le topic), RabbitMQ
sur deux (les ressources, puis les clés).

## 4. Le code

| | MQTT | RabbitMQ |
|---|---|---|
| Client | **écrit à la main** (`todo_cli/mqtt.py`) : encodage des paquets, MQTT 5, QoS 1, propriétés ; aucune dépendance | **pika** (bibliothèque de l'équipe RabbitMQ), extra `amqp`, `BlockingConnection` |
| Taille | `mqtt.py` ≈ 700 lignes, `mqtt_etat.py` ≈ 1 000 | `amqp.py` ≈ 1 900 lignes |
| Tests sans réseau | un petit broker MQTT écrit pour les tests (`tests/serveur_mqtt.py`) | un faux pika (`tests/faux_pika/`) qui imite le routage, les refus, le *dead-lettering*, l'expiration |
| Tests contre un vrai broker | manuels | `-m rabbitmq` avec `TODO_TEST_AMQP_URL` (manuels aussi) |
| Ce que le code apprend | le protocole lui-même : `todo mqtt watch --hex` montre chaque octet | la topologie : exchanges, files, liaisons, arguments (`x-delivery-limit`, `alternate-exchange`…) |

Écrire le client MQTT soi-même était faisable parce que le protocole est petit. AMQP 0-9-1 est beaucoup plus vaste (canaux,
méthodes, cadres, confirmations) : pika a été retenu dès la conception.

## 5. Lequel choisir ?

| Besoin | Choix | Pourquoi |
|---|---|---|
| Afficher l'état sur un tableau de bord (Home Assistant, Node-RED, écran sur un Raspberry Pi) | **MQTT** | messages retenus : l'état est là dès l'abonnement |
| Capturer une tâche depuis le téléphone, un bouton, un ESP32 | **MQTT** | client léger, saisie rapide en texte, accusé avec `mosquitto_rr` |
| Être prévenu d'un retard le matin sur le téléphone | **MQTT** | alertes de `todo mqtt remind`, avec durée de vie |
| Savoir si la capture sera traitée tout de suite | **MQTT** | statut de l'écouteur par le testament |
| Recevoir des tâches d'une autre application, d'un script métier | **RabbitMQ** | JSON structuré, rejets gardés et corrigeables, droits par projet |
| Confier des étapes ou des appels à l'IA à plusieurs machines | **RabbitMQ** | files de travail partagées, `prefetch`, reprise si un worker tombe |
| Alimenter un programme qui ne doit manquer aucun événement | **RabbitMQ** | sa propre file durable, visible et mesurable |
| Comprendre un protocole de messagerie de l'intérieur | **MQTT** | `todo mqtt watch --hex` et la section « Sous le capot » de `mqtt.md` |

Les deux peuvent être actifs en même temps : rien ne les oppose dans todo. Pour un seul broker sur un petit réseau domestique,
MQTT couvre l'essentiel (état, événements, capture). RabbitMQ devient utile dès qu'il y a du **travail à répartir** ou des
messages qu'on veut **retrouver après une erreur**.

À noter : RabbitMQ sait aussi parler MQTT (extension `rabbitmq_mqtt`). todo ne s'en sert pas : chaque connecteur vise le broker
de son protocole, et la comparaison reste nette.

## 6. Voir les deux à l'œuvre

Avec les deux connecteurs activés (`[mqtt] events = true`, `[amqp] events = true`) :

```bash
# terminal 1 : les événements MQTT
todo mqtt watch -t 'todo/+/events/#'
# terminal 2 : les mêmes, côté RabbitMQ
todo amqp watch -e events -k '#'
# terminal 3 : une modification
todo add "Comparer MQTT et RabbitMQ #veille"
```

Le même `add` apparaît des deux côtés : sur le topic `todo/<projet>/events/add` et avec la clé `<projet>.add`. Le corps est
presque le même (celui du webhook) ; RabbitMQ y ajoute `delivery`, repris comme `message_id`.

Pour la capture, publier une tâche par chaque voie et comparer ce qui reste quand le projet n'existe pas :

```bash
mosquitto_pub -h <broker> -u telephone -P '…' -q 1 -t todo/nulle-part/inbox -m 'Perdue ?'
rabbitmqadmin -V todo -u producteur -p '…' publish exchange=todo.taches routing_key=nulle-part payload='Perdue ?'
todo amqp rejects             # la seconde est dans todo.inconnu ; la première n'a laissé qu'une ligne dans le journal de l'écouteur
```

---

Redis (4.53.0) est une troisième entrée de tâches, par les Streams : tableau comparatif des trois écouteurs dans
[`redis.md`](redis.md#6-mqtt-rabbitmq-et-redis-pour-lentrée-de-tâches).
