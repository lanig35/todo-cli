# RabbitMQ : le connecteur AMQP de todo

Depuis la 4.29.0, todo-cli sait se connecter à un broker **RabbitMQ** (protocole AMQP 0-9-1). Le connecteur est **optionnel** :
désactivé par défaut, il demande la bibliothèque `pika`, et sans lui todo fonctionne exactement comme avant.

Cette première étape pose les fondations : la configuration, la connexion, et la **topologie** (exchanges, files et liaisons)
que les étapes suivantes utiliseront pour faire entrer des tâches par une file par projet. Rien n'est encore publié ni consommé.

| Version | Ce qu'elle ajoute |
|---|---|
| 4.29.0 | connecteur : `[amqp]`, `todo amqp check`, `setup`, `status`, `admin doctor` |
| 4.30.0 (prévu) | entrée de tâches : `todo amqp consume`, `send`, `rejects` |
| 4.31.0 (prévu) | étapes confiées à des workers |
| 4.32.0 à 4.35.0 (prévu) | `watch`, événements, logs, enrichissement IA réparti |

## 1. Préparer RabbitMQ (serveur Windows, RabbitMQ 3.8)

Les commandes suivantes se tapent dans **RabbitMQ Command Prompt (sbin dir)** (menu Démarrer), en administrateur. Sous Linux,
ce sont les mêmes, sans `.bat`, précédées de `sudo`.

```bat
:: Un vhost réservé à todo, un utilisateur, et des droits limités aux noms qui commencent par « todo. »
rabbitmqctl.bat add_vhost todo
rabbitmqctl.bat add_user todo "un-mot-de-passe-solide"
rabbitmqctl.bat set_permissions -p todo todo "^todo\..*" "^todo\..*" "^todo\..*"

:: L'interface de gestion (http://serveur:15672), pratique pour voir les files et y publier un message à la main
rabbitmq-plugins.bat enable rabbitmq_management
rabbitmqctl.bat set_user_tags todo management
```

Les trois expressions de `set_permissions` sont, dans l'ordre, les droits **configure** (déclarer et supprimer), **write**
(publier, lier une file) et **read** (consommer, lier depuis un exchange). `^todo\..*` limite l'utilisateur aux exchanges et
files dont le nom commence par `todo.` : un compte todo compromis ne peut rien toucher d'autre sur le broker. Si vous changez
`[amqp] prefix`, adaptez l'expression.

Ouvrir le port dans le pare-feu Windows (PowerShell administrateur) :

```powershell
New-NetFirewallRule -DisplayName "RabbitMQ AMQP" -Direction Inbound -Protocol TCP -LocalPort 5672 -Action Allow
New-NetFirewallRule -DisplayName "RabbitMQ gestion" -Direction Inbound -Protocol TCP -LocalPort 15672 -Action Allow
```

Trois pièges connus :

- **Le compte `guest`** n'est accepté que depuis le serveur lui-même (`loopback_users`). Depuis une autre machine, il faut un
  utilisateur dédié : `todo amqp check` le rappelle quand `guest` est refusé.
- **Les files quorum** sont arrivées avec la 3.8. Sur un RabbitMQ **mis à jour** depuis la 3.7, leur *feature flag* peut être
  resté éteint : `rabbitmqctl.bat list_feature_flags`, puis `rabbitmqctl.bat enable_feature_flag quorum_queue`. Sur une
  installation neuve en 3.8, il est déjà actif.
- **`rabbitmqctl` ne joint pas le nœud** (« unable to perform an operation on node ») : sous Windows, le service et votre
  session n'ont pas le même fichier `.erlang.cookie`. Copiez celui de `C:\Windows\system32\config\systemprofile` dans votre
  dossier `%USERPROFILE%`.

## 2. Configurer todo

```sh
pip install 'todo-cli[amqp]'                   # ou : sudo apt install python3-pika
todo config set amqp.enabled true
todo config set amqp.url 'amqp://todo:un-mot-de-passe-solide@serveur-windows/todo'
```

Ou dans le fichier de configuration (`todo config path`) :

```ini
[amqp]
enabled = true
url = amqp://todo:un-mot-de-passe-solide@serveur-windows/todo
# Ou champ par champ, si url est vide :
# host = serveur-windows
# port = 0                     # 0 = 5672, ou 5671 avec tls
# vhost = todo
# username = todo
# password = …
# tls = false                  # AMQPS ; ca_file : autorité d'un certificat auto-signé
# timeout = 3                  # secondes pour joindre le broker
# prefix = todo                # début des noms : todo.taches, todo.taches.<projet>…
```

Dans l'URL, un caractère spécial du mot de passe ou du vhost s'écrit encodé (`@` → `%40`, `/` → `%2F`) ; `amqps://` active
TLS. `todo config show` masque le mot de passe (`amqp://todo:****@…`) ; `todo config get amqp.url` le donne, pour un script.
Toutes les clés ont leur variable : `TODO_AMQP_ENABLED`, `TODO_AMQP_URL`, `TODO_AMQP_PASSWORD`…

## 3. Vérifier et déclarer

```console
$ todo amqp check
 ✅ Connexion acceptée par serveur-windows:5672, vhost « todo », utilisateur « todo ».
    Serveur : RabbitMQ 3.8.0
    Topologie : 0/7 éléments présents ; manquants : exchange todo.rejets, file todo.rejets, …
    `todo amqp setup` les déclare.

$ todo amqp setup
┌──────────┬─────────────────────┬─────────────────────────────────────────────────────────────────────┬──────────┐
│ Élément  │ Nom                 │ Détail                                                              │ Résultat │
├──────────┼─────────────────────┼─────────────────────────────────────────────────────────────────────┼──────────┤
│ exchange │ todo.rejets         │ fanout                                                              │ créé     │
│ file     │ todo.rejets         │ classic                                                             │ créé     │
│ liaison  │ todo.rejets         │ todo.rejets → todo.rejets                                           │ lié      │
│ exchange │ todo.inconnu        │ fanout                                                              │ créé     │
│ file     │ todo.inconnu        │ classic                                                             │ créé     │
│ liaison  │ todo.inconnu        │ todo.inconnu → todo.inconnu                                         │ lié      │
│ exchange │ todo.taches         │ topic ; alternate-exchange = todo.inconnu                           │ créé     │
│ file     │ todo.taches.default │ quorum ; x-dead-letter-exchange = todo.rejets, x-delivery-limit = 5 │ créé     │
│ liaison  │ todo.taches.default │ todo.taches → todo.taches.default (clé « default »)                 │ lié      │
│ file     │ todo.taches.maison  │ quorum ; x-dead-letter-exchange = todo.rejets, x-delivery-limit = 5 │ créé     │
│ liaison  │ todo.taches.maison  │ todo.taches → todo.taches.maison (clé « maison »)                   │ lié      │
└──────────┴─────────────────────┴─────────────────────────────────────────────────────────────────────┴──────────┘

 ✅ 7 élément(s) créé(s), 0 refus, sur 11.

$ todo amqp status
┌─────────────────────┬─────────┬──────────┬───────────────┬────────────────────────────────────────────────┐
│ File                │ Type    │ Messages │ Consommateurs │ Rôle                                           │
├─────────────────────┼─────────┼──────────┼───────────────┼────────────────────────────────────────────────┤
│ todo.rejets         │ classic │ 0        │ 0             │ messages refusés, ou en échec trop souvent     │
│ todo.inconnu        │ classic │ 0        │ 0             │ messages adressés à un projet qui n'existe pas │
│ todo.taches.default │ quorum  │ 0        │ 0             │ tâches du projet default                       │
│ todo.taches.maison  │ quorum  │ 0        │ 0             │ tâches du projet maison                        │
└─────────────────────┴─────────┴──────────┴───────────────┴────────────────────────────────────────────────┘
```

- `check` se connecte, lit la version annoncée par le serveur, et vérifie la présence de chaque exchange et de chaque file par
  une déclaration **passive** (« existe-t-il ? », sans rien créer). Version antérieure à 3.8 : signalée.
- `setup` est **idempotent** : relancé, il répond `existant` pour ce qui est déjà là. Relancez-le après `todo project create`
  pour la file du nouveau projet. `--dry-run` montre ce qui serait déclaré, sans pika ni broker.
- `status` donne, file par file, les messages en attente et le nombre de consommateurs.
- Formats `text`, `plain` et `json` pour les trois commandes ; code de sortie 1 en cas d'échec ou de refus.
- `todo admin doctor` signale, si le connecteur est activé, pika absent, une URL invalide ou un `ca_file` introuvable (sans se
  connecter : c'est le rôle de `check`).

## 4. La topologie expliquée

```text
 producteur ──(clé « maison »)──► todo.taches (topic) ──► todo.taches.maison (quorum) ──► [4.30 : todo amqp consume]
                                       │                         │
                     aucune file liée  │                         │ refusé, ou 5 livraisons sans succès
                                       ▼                         ▼
                              todo.inconnu (fanout)      todo.rejets (fanout)
                                       │                         │
                                       ▼                         ▼
                              file todo.inconnu          file todo.rejets
```

| Élément | Pourquoi |
|---|---|
| **exchange `todo.taches`, type `topic`** | le producteur publie sur l'exchange avec le nom du projet comme clé de routage ; il ne connaît pas les files. Un second abonné (archive, `watch`) pourra recevoir une copie sans rien changer au producteur. |
| **une file par projet, `todo.taches.<projet>`** | liée à l'exchange par la clé `<projet>`. Le projet d'une tâche vient de la file, jamais du contenu du message. |
| **file *quorum*** | conçue pour la sûreté des messages (journal sur disque ; répliquée si le cluster compte plusieurs nœuds, ce qui n'est pas le cas d'un serveur seul) ; surtout, elle **compte les livraisons** : `x-delivery-limit = 5` met de côté un message qui échoue sans fin au lieu de le reprendre en boucle. |
| **`x-dead-letter-exchange = todo.rejets`** | un message refusé par le consommateur, ou livré 5 fois sans succès, part dans la file `todo.rejets` avec l'en-tête `x-death` (raison, file d'origine, nombre). Rien n'est perdu en silence. |
| **`alternate-exchange = todo.inconnu`** | un message dont la clé ne correspond à aucune file (projet inexistant, faute de frappe) n'est pas jeté : il arrive dans `todo.inconnu`. |
| **noms `todo.rejets` et `todo.inconnu`** | un exchange et une file peuvent porter le même nom (deux espaces de noms). Ils ne sont pas sous `todo.taches.` pour qu'aucun projet (`rejets`, `inconnu`) ne puisse les heurter. |

Tout est **durable** : exchanges, files et liaisons survivent à un redémarrage du broker.

Pour voir le routage sans attendre la 4.30.0 : dans l'interface de gestion, exchange `todo.taches`, *Publish message* avec la
clé `maison`, puis `todo amqp status` montre 1 message dans `todo.taches.maison` ; avec la clé `nimporte`, il arrive dans
`todo.inconnu`.

### Un élément « existe déjà avec d'autres réglages »

RabbitMQ refuse de redéclarer un élément avec d'autres propriétés (code 406, `PRECONDITION_FAILED`) : par exemple une file
`todo.inconnu` créée à la main, non durable. `setup` signale l'élément et continue avec les autres. Supprimez-le dans
l'interface de gestion (onglet *Queues* ou *Exchanges*, *Delete*) s'il ne contient rien d'utile, puis relancez `setup`.

## 5. Choix techniques

- **pika**, la bibliothèque AMQP 0-9-1 de l'équipe RabbitMQ, en dépendance **optionnelle** (`pip install 'todo-cli[amqp]'`),
  importée seulement par `todo_cli/amqp.py`, et seulement quand une commande `todo amqp` en a besoin.
- **`BlockingConnection`** : l'adaptateur synchrone, présent de pika 1.0 à 1.5, suffit à des commandes courtes et à un
  consommateur à un seul fil. Pika 1.5 l'annonce comme obsolète au profit de `pika.Connection`, qui fait tourner la boucle
  d'événements dans un fil d'arrière-plan et n'existe pas dans les versions des distributions (Debian 12 : 1.3) ; todo tait
  l'avertissement. Le passage se fera quand pika 2.0 approchera.
- **Un seul essai de connexion**, borné par `[amqp] timeout` : une commande ne reste jamais bloquée sur un broker absent.
- **Nom de connexion** : chaque connexion se présente comme `todo check (machine)`, `todo setup (machine)`… dans l'onglet
  *Connections* de l'interface de gestion.

## 6. Tests

- `tests/test_amqp.py` : un faux pika (`tests/faux_pika/`, placé devant le vrai par `PYTHONPATH`) imagine un broker dans un
  fichier JSON. Il répond comme RabbitMQ aux déclarations (404, 406, 403), simule un broker injoignable ou un refus
  d'identifiants, et note chaque connexion. Aucun réseau.
- `tests/test_amqp_rabbitmq.py` : les mêmes commandes contre un **vrai** RabbitMQ, ignorés sans broker de test :

  ```sh
  rabbitmqctl add_vhost todo-test
  rabbitmqctl set_permissions -p todo-test todo ".*" ".*" ".*"
  TODO_TEST_AMQP_URL=amqp://todo:…@serveur/todo-test python -m pytest -m rabbitmq
  ```
