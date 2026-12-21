# RabbitMQ : le connecteur AMQP de todo

Depuis la 4.29.0, todo-cli sait se connecter à un broker **RabbitMQ** (protocole AMQP 0-9-1). Le connecteur est **optionnel** :
désactivé par défaut, il demande la bibliothèque `pika`, et sans lui todo fonctionne exactement comme avant.

La 4.29.0 a posé les fondations : la configuration, la connexion, et la **topologie** (exchanges, files et liaisons). La
4.30.0 fait **entrer des tâches** par une file par projet : n'importe quel programme qui sait publier un message AMQP (un
script, un automate, une autre application) peut créer des tâches dans la boîte de réception, même quand todo ne tourne pas.

| Version | Ce qu'elle ajoute |
|---|---|
| 4.29.0 | connecteur : `[amqp]`, `todo amqp check`, `setup`, `status`, `admin doctor` |
| 4.30.0 | entrée de tâches : `todo amqp consume`, `send`, `rejects` ; files suivant les projets créés, renommés, supprimés |
| 4.31.0 | étapes confiées à des workers (`[amqp] steps`, `push-steps`, `flush`) ; `rejects --id`, `--edit` |
| 4.32.0 | `todo amqp watch` : regarder passer les messages d'un exchange |
| 4.33.0 | événements (`[amqp] events`, `events_ttl`, `events_payload`), `todo amqp publish` |
| 4.34.0 | enrichissement IA réparti entre des workers (`[ai] via = amqp`, `todo amqp ai-worker`) — fin de l'intégration |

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
 producteur ──(clé « maison »)──► todo.taches (topic) ──► todo.taches.maison (quorum) ──► todo amqp consume ──► tâche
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

Pour voir le routage : dans l'interface de gestion, exchange `todo.taches`, *Publish message* avec la clé `maison`, puis
`todo amqp status` montre 1 message dans `todo.taches.maison` ; avec la clé `nimporte`, il arrive dans `todo.inconnu`.

### Un élément « existe déjà avec d'autres réglages »

RabbitMQ refuse de redéclarer un élément avec d'autres propriétés (code 406, `PRECONDITION_FAILED`) : par exemple une file
`todo.inconnu` créée à la main, non durable. `setup` signale l'élément et continue avec les autres. Supprimez-le dans
l'interface de gestion (onglet *Queues* ou *Exchanges*, *Delete*) s'il ne contient rien d'utile, puis relancez `setup`.

## 5. Entrée de tâches (4.30.0)

### Envoyer

```sh
todo -p maison amqp send "Acheter du pain demain #courses"            # texte : saisie rapide, une ligne = une tâche
todo -p maison amqp send --json '{"titre": "Réparer le vélo", "priorite": "high", "etapes": ["Roue", "Chambre à air"]}'
echo "Appeler le plombier" | todo -p maison amqp send                 # depuis l'entrée standard
AMQP_URL=amqp://producteur:…@serveur/todo examples/amqp/envoyer.py maison "…"   # sans todo : pika seul
```

`send` publie sur `todo.taches` avec le nom du projet comme clé de routage, un message **persistant** (`delivery_mode = 2`), un
`message_id`, `app_id = todo-cli` et `user_id` (le broker vérifie qu'il correspond au compte connecté), et attend la
**confirmation du broker** (*publisher confirms*) : un ✅ veut dire que RabbitMQ a le message, même si le consommateur est
arrêté. Un JSON mal formé est refusé avant l'envoi.

L'interface de gestion suffit aussi : exchange `todo.taches`, *Publish message*, *Routing key* = le projet, et le texte dans
*Payload*.

### Les deux formats de message

| `content_type` | Corps | Ce que fait le consommateur |
|---|---|---|
| `text/plain` (ou absent) | une ou plusieurs lignes en saisie rapide (`Payer la facture demain !high #maison`) | `todo inbox add -` : une ligne = une tâche, ligne indentée = description, 20 tâches au plus, doublons de la boîte ignorés |
| `application/json` (ou absent, avec un corps qui commence par `{`) | un objet aux **mêmes champs que `POST /api/v1/tasks`** : `titre` (obligatoire), `description`, `priorite`, `date_echeance`, `date_debut`, `recurrence`, `tags`, `apres`, `etapes`, `estimation` (4.66.0 : minutes ou `"1h30"`), `saisie_rapide` | `todo add` avec les options correspondantes ; le titre est pris tel quel (sauf `"saisie_rapide": true`) |

Dans les deux cas, la tâche porte le tag `inbox` (elle passe par le tri, comme un courriel ou une capture MQTT), et son
historique note **`via amqp`** (`todo task history`). Le projet vient de la file, jamais du contenu : un message ne peut pas
viser un autre projet que celui de sa clé de routage. 10 000 octets au plus.

### Consommer : `todo amqp consume`

```console
$ todo amqp consume
2026-12-12 14:36:38  👂 Consommation des files todo.taches.<projet> sur serveur-windows:5672, vhost « todo »
2026-12-12 14:36:38  ✅ Connecté à serveur-windows:5672 (RabbitMQ 3.8.0) ; 2 file(s) : todo.taches.default, todo.taches.maison
2026-12-12 14:36:38  📥 maison : « Acheter du pain » (9ebf408f)
2026-12-12 14:36:38  ⚠️  maison : « titre » est obligatoire → todo.rejets
2026-12-12 14:36:38  ·  maison : déjà dans la boîte (doublon ignoré)
^C
2026-12-12 14:40:02  👋 Arrêt : 3 message(s) traité(s), 1 tâche(s) créée(s), 1 refus.
```

Le consommateur s'abonne à la file de chaque projet, sur un seul canal, et traite les messages un par un :

1. **Création par la CLI**, dans un sous-processus (`todo inbox add` ou `todo add`, avec `TODO_VIA=amqp`), comme
   `todo mqtt listen` et l'API REST : le texte reçu n'est qu'une donnée, jamais une commande ; hooks, webhook, MQTT et journal
   des changements réagissent comme pour une saisie au clavier.
2. **Acquittement après la création** (`basic_ack`) : si le consommateur s'arrête ou plante avant, le message n'est pas perdu,
   RabbitMQ le redonne au prochain consommateur.
3. **Refus définitif** (JSON invalide, champ inconnu, titre vide, date illisible, message vide ou trop long, projet disparu) :
   une copie part dans `todo.rejets` avec la raison dans l'en-tête `x-todo-reason` (et `x-todo-project`, `x-todo-queue`),
   confirmée par le broker, puis l'original est acquitté. `todo amqp rejects` affiche la raison.
4. **Échec passager** (base verrouillée par une autre commande, délai dépassé) : après 2 s, le message est rendu au broker
   (`basic_nack`, `requeue`). La file **quorum** compte les livraisons : au-delà de `x-delivery-limit` (5), RabbitMQ envoie lui-même
   le message vers `todo.rejets` (*dead-lettering*), avec l'en-tête `x-death` (`reason = delivery_limit`). Un message qui
   échoue sans fin ne bloque donc pas la file.
5. **Une seule fois par message** : la livraison est « au moins une fois » (un arrêt entre la création et l'acquittement fait
   revenir le message). Le consommateur garde dans `amqp_recus.json` (dossier de stockage) le `message_id` des messages traités,
   par projet, pendant `[amqp] retention` jours (7) ; un message sans `message_id` est reconnu à l'empreinte de son contenu. Et
   pour le texte, l'anti-doublon de `inbox add` ignore une ligne identique à une tâche encore dans la boîte.

Et autour :

- **`prefetch`** (`[amqp] prefetch`, 10) : nombre de messages que le broker confie d'avance au consommateur, avant
  acquittement (`basic.qos`). Avec `--count N`, jamais plus que N : les messages non traités restent dans la file.
- **Nouveaux projets** : la liste des projets est relue toutes les `[amqp] refresh` secondes (60) ; la file d'un projet créé
  est déclarée et écoutée, celle d'un projet supprimé abandonnée.
- **Connexion perdue ou broker injoignable** : le consommateur ne s'arrête pas, il réessaie (1 s, 2 s, 5 s… jusqu'à 5 min) ;
  les messages en cours non acquittés reviennent dans leur file.
- **Arrêt** : Ctrl+C ou SIGTERM (arrêt du service) finissent le message en cours, puis ferment la connexion ; code 0.
  `--count N` et `--seconds S` pour un essai. `--format json` : une ligne JSON par événement (`start`, `connected`, `created`,
  `duplicate`, `rejected`, `retry`, `disconnected`, `stop`).
- **Service systemd** : `examples/amqp/todo-amqp-consume.service`, sur la machine qui porte la base todo.
- **Sans topologie** (`setup` jamais lancé) : le consommateur le dit et réessaie, sans rien créer d'autre que la file des projets.

### Les messages mis de côté : `todo amqp rejects`

```console
$ todo amqp rejects --format plain
todo.rejets	maison	« titre » est obligatoire	{"titre": "", "priorite": "high"}
todo.rejets	maison	échecs répétés (x-delivery-limit atteint) (todo.taches.maison)	Bloquée par le verrou
todo.inconnu	nulle	aucune file pour cette clé : projet inconnu du broker	Perdu
```

- Sans option, la liste ne retire rien : les messages sont lus (`basic_get`) puis rendus.
- `--requeue` les republie **dans leur file d'origine** (tâches, étapes ou résultats, d'après `x-todo-queue` ou `x-death`),
  avec leur clé d'origine, sans les en-têtes `x-todo-*` ni `x-death` : après avoir créé le projet manquant, ou levé le verrou,
  ils sont traités normalement. Un message toujours invalide revient en rejet.
- `--drop` les supprime.
- `--id MESSAGE_ID` (le début suffit, voir la colonne `message_id`) ne vise que ce message : `--id 3f2a --drop` en retire un
  seul, `--id 3f2a --requeue` n'en republie qu'un.
- **`--id MESSAGE_ID --edit`** corrige un message : il s'ouvre dans l'éditeur (`$VISUAL`, `$EDITOR`, sinon `vi`) ; à la
  sortie, la version corrigée est republiée dans sa file d'origine (même `message_id`) et l'original est retiré. Inchangé ou
  vidé : rien n'est republié. Un JSON encore invalide est refusé avant l'envoi, le message reste en rejet.

```console
$ todo amqp rejects --id aaa5 --edit          # « date_echeance": "jamais" » → « demain », puis :wq
 ✏️  Message aaa5e990-3ce2-4506-aa2c-3a63831ac8a9 corrigé et republié sur todo.taches (clé « default ») ; l'original est retiré.
```

### Les files suivent les projets

Si le connecteur est activé, `todo project create` déclare la file du nouveau projet ; `rename` déclare la nouvelle file et
supprime l'ancienne si elle est vide (une file ne se renomme pas dans RabbitMQ) ; `delete` supprime la file si elle est vide.
Une file qui contient encore des messages est gardée, avec un avertissement. Broker injoignable : un avertissement, jamais un
échec de la commande ; `todo amqp setup` rattrapera.

### Un compte par producteur

Un script ou un automate qui ne fait qu'envoyer des tâches n'a pas besoin du compte `todo`. Un compte qui ne peut **qu'écrire
sur `todo.taches`**, et seulement pour certains projets grâce aux **permissions de topic** (RabbitMQ 3.7 et plus, pour les
exchanges de type `topic`) :

```bat
rabbitmqctl.bat add_user producteur "son-mot-de-passe"
rabbitmqctl.bat set_permissions -p todo producteur "^$" "^todo\.taches$" "^$"
rabbitmqctl.bat set_topic_permissions -p todo producteur todo.taches "^(maison|perso)$" "^$"
```

Les trois premières expressions : *configure* rien, *write* seulement `todo.taches`, *read* rien. La dernière ligne limite les
clés de routage (les projets) auxquelles il peut écrire : une publication vers `default` est refusée par le broker (403,
`write access to topic 'default' in exchange 'todo.taches' … refused`). Avec `rabbitmqadmin` :
`declare permission vhost=todo user=producteur configure='^$' write='^todo\.taches$' read='^$'` puis
`declare topic_permission vhost=todo user=producteur exchange=todo.taches write='^(maison|perso)$' read='^$'`.

## 6. Étapes confiées à des workers (4.31.0)

Une tâche peut déléguer ses étapes à des programmes (des **workers**) : chaque étape part dans une **file de travail**, un
worker la prend, fait le travail, renvoie un résultat, et `todo amqp consume` coche l'étape.

```ini
[amqp]
steps = true                    # désactivé par défaut ; puis `todo amqp setup` pour déclarer les nouvelles files
# steps_tag = worker            # tag qui désigne les tâches concernées
# steps_mode = sequential       # ou parallel
```

```text
todo add "Réparer le vélo #worker #atelier" --step "Démonter" --step "Remonter"
   │ (hook, après la commande)
   ▼
todo.etapes (topic) ──(clé default.atelier)──► todo.etapes.default (quorum) ──► worker(s) ──┐
                                                                                            │ résultat (reply_to,
todo amqp consume ◄── todo.resultats (quorum) ◄── todo.resultats (fanout) ◄─────────────────┘  correlation_id)
   │ todo step done … (sous-processus)
   ▼
étape cochée ──► (mode séquentiel) l'étape suivante part
```

### Quelles tâches, quelles étapes

- Les tâches qui portent le tag **`#worker`** (`[amqp] steps_tag`) : à la création, quand on ajoute le tag (`task edit
  --add-tag worker`) ou une étape, ses étapes **ouvertes** partent. Sans le tag, rien ne part.
- **`sequential`** (défaut) : une seule étape à la fois. La suivante part quand la précédente est **cochée**, par un worker ou à
  la main (`todo step done`) : c'est le hook de la commande qui coche qui l'envoie.
- **`parallel`** : toutes les étapes ouvertes partent d'un coup ; plusieurs workers avancent en même temps.
- Les étapes envoyées et pas encore cochées sont notées dans `amqp_etapes.json` (dossier de stockage) : une modification de la
  tâche ne renvoie rien qui soit déjà chez un worker. Tâche terminée, supprimée ou sans le tag : oubliée.

### Le message d'une étape

- Exchange `todo.etapes` (`topic`), clé **`<projet>.<catégorie>`** : la catégorie est le premier autre tag de la tâche
  (`atelier`), sinon `general`. La file `todo.etapes.<projet>` est liée à `<projet>.#` ; un worker spécialisé peut lier sa
  propre file à `*.atelier`.
- Corps JSON : `{"projet", "tache": {"id", "titre", "tags"}, "etape": {"id": "s1", "texte", "rang": 1, "total": 2}, "mode"}`.
- **`correlation_id`** = `<projet>/<tâche>/<étape>` et **`reply_to`** = `todo.resultats` : le schéma RPC de RabbitMQ.
  `message_id` = `<correlation_id>/<n>`, où `n` compte les envois de cette étape (un worker reconnaît un renvoi).
- Persistant, avec confirmation du broker. Broker injoignable : les messages attendent dans **`amqp_outbox.json`** ; ils
  repartent à la prochaine étape envoyée, ou avec **`todo amqp flush`**.

### Le résultat d'un worker

Le worker publie sur l'exchange `todo.resultats` (celui de `reply_to`) un JSON `{"statut": "fait" | "echec", "note": "…"}`,
avec **le même `correlation_id`** et son nom dans `app_id`, puis acquitte l'étape. `todo amqp consume` (qui écoute aussi la file
`todo.resultats` quand les étapes sont activées) :

- **`fait`** : ajoute la note éventuelle (« Étape « Démonter » (atelier-1) : … »), puis coche l'étape par la CLI
  (`todo step done`, historique `via amqp`) ; en mode séquentiel, la suivante part aussitôt.
- **`echec`** : laisse l'étape ouverte et ajoute une note « Étape « … » : échec (atelier-1) — raison ». L'étape n'est **pas
  renvoyée d'elle-même** (un worker qui échoue toujours tournerait en boucle) ; en mode séquentiel, elle bloque la suite.
  **`todo amqp push-steps ID`** la renvoie quand la cause est réglée (ou cochez-la à la main).
- Étape déjà cochée, tâche ou étape disparue : acquitté, ignoré.
- `correlation_id` absent ou mal formé, statut inconnu : copie dans `todo.rejets` avec la raison (`todo amqp rejects`).

### `examples/amqp/worker.py`

```sh
export AMQP_URL='amqp://worker:…@serveur/todo'
./worker.py default                              # « travail » simulé : 3 s par étape, puis fait
./worker.py default maison --commande ./faire-etape.sh --nom atelier-1
```

Avec pika seul. `prefetch_count = 1` (un worker ne prend une étape qu'après avoir fini la précédente : un worker lent ne retient
rien), acquittement **après** le résultat (un worker arrêté en plein travail rend l'étape, un autre la reprend). Lancez-en deux
sur la même file pour voir la répartition. `--commande` reçoit l'étape par l'environnement (`TODO_STEP_TEXT`, `TODO_TASK_TITLE`…)
et le message JSON sur l'entrée standard ; code 0 = fait, la dernière ligne de sortie devient la note.

### Un compte par worker

```bat
rabbitmqctl.bat add_user worker "son-mot-de-passe"
rabbitmqctl.bat set_permissions -p todo worker "^$" "^todo\.resultats$" "^todo\.etapes\..*"
```

*configure* rien, *write* seulement l'exchange des résultats, *read* seulement les files d'étapes.

## 7. Observer : `todo amqp watch` (4.32.0)

L'équivalent de `todo mqtt watch` : voir en direct ce qui passe par un exchange.

```console
$ todo amqp watch                       # tout ce qui passe par todo.taches
 ─── 👀 todo.taches · motif(s) # · serveur-windows:5672 ───
  File todo.watch.pi4-4812 (temporaire) : une copie de chaque message, les autres consommateurs ne perdent rien. Ctrl+C pour arrêter.
  17:17:32  todo.taches → maison  Acheter du pain demain
            message_id=db58d5df-37b8-4b37-8332-94fe1b2753d5 · app_id=todo-cli
  17:17:40  todo.taches → maison  {"titre": "Vélo", "priorite": "high"}
            message_id=322ab4fa-1fc9-49cb-a08b-72645fe17ee1 · app_id=envoyer.py
```

```sh
todo amqp watch -e etapes -k 'maison.#'     # les étapes envoyées aux workers du projet maison
todo amqp watch -e etapes -k '*.atelier'    # celles de la catégorie atelier, tous projets
todo amqp watch -e resultats                # les réponses des workers (correlation_id, app_id)
todo amqp watch -e rejets                   # les messages mis de côté, avec leur raison
todo amqp watch --durable archive           # file gardée : rattrape ce qui est passé pendant l'absence
todo amqp watch --format json | jq .body    # une ligne JSON par message, pour un script
```

**Une copie, pas une prise.** `watch` déclare **sa propre file** et la lie à l'exchange : chaque message routé est copié dans
toutes les files liées qui correspondent (*publish/subscribe*). `consume` et les workers reçoivent toujours le leur ;
`todo amqp status` le montre. C'est toute la différence avec une file de travail, où les consommateurs d'une **même** file se
partagent les messages.

**Les motifs** (`-k`, répétable, `#` par défaut) suivent les règles des exchanges `topic` : les mots sont séparés par des
points, `*` remplace exactement un mot, `#` zéro ou plusieurs. `maison.#` prend `maison.general` et `maison.atelier` ;
`*.atelier` prend `maison.atelier` et `default.atelier`. Sur un exchange `fanout` (`rejets`, `resultats`, `inconnu`), le motif
est ignoré : tout arrive.

**File temporaire ou durable :**

| | Sans option | `--durable NOM` |
|---|---|---|
| Nom | `todo.watch.<machine>-<pid>` | `todo.watch.NOM` |
| Vie | `exclusive` : supprimée par le broker dès la déconnexion | durable : gardée entre deux lancements |
| Pendant l'absence | rien n'est reçu | les messages s'accumulent (10 000 au plus : `x-max-length`, les plus anciens partent) |

Pour voir la différence : `todo amqp watch --durable essai --seconds 1`, puis quelques `todo amqp send`, puis
`todo amqp watch --durable essai` : les messages envoyés entre-temps arrivent d'un coup. Une file durable dont on n'a plus
besoin se supprime dans l'interface de gestion (onglet *Queues*, *Delete*). Les liaisons s'ajoutent d'un lancement à l'autre :
relancer avec un autre `-k` élargit ce que reçoit la file.

**Pourquoi la file a un nom choisi par todo.** Une file sans nom reçoit du broker un nom `amq.gen-…` ; le compte `todo`, limité
à `^todo\..*`, n'aurait pas le droit de la déclarer. `watch` nomme donc la sienne sous le préfixe de todo.

Affichage : heure, exchange, clé de routage, première ligne du message (`--full` : en entier), et les propriétés utiles
(`message_id`, `correlation_id`, `reply_to`, `app_id`, raison d'un rejet). Chaque message affiché est acquitté (retiré de la file
de `watch`, jamais des autres). `--count N`, `--seconds S` ; Ctrl+C ou SIGTERM pour arrêter.

## 8. Événements (4.33.0)

Avec `[amqp] events = true`, chaque commande qui modifie quelque chose publie un **événement** sur l'exchange topic
`todo.events`, clé **`<projet>.<commande>`** : `maison.add`, `perso.done`, `travail.step_done`, `default.task_move`…

```ini
[amqp]
events = true                   # désactivé par défaut ; puis `todo amqp setup` pour déclarer l'exchange
# events_ttl = 43200            # durée de vie (s) d'un événement dans la file d'un abonné ; 0 = sans limite
# events_payload = full         # full : les tâches (20 au plus) et leurs titres ; ids : seulement les identifiants
```

- **Le corps** est celui du webhook : `{"event", "project", "count", "ids", "tasks", "titles", "version", "time", "delivery"}`
  (`tasks` et `titles` seulement en `full`). `delivery` est aussi le `message_id` : un abonné reconnaît un doublon.
- **Propriétés** : `type` = la commande, `app_id = todo-cli`, persistant, confirmé par le broker, en-tête `x-todo-project`.
- **Personne n'est abonné par défaut** : un événement publié sans file liée est simplement perdu, c'est voulu (rien ne
  s'accumule). Chaque abonné lie **sa** file et reçoit sa copie : `todo amqp watch -e events -k 'maison.*'`, ou un programme.
- **Broker injoignable** : l'événement attend dans `amqp_outbox.json`, avec les étapes ; `todo amqp flush` le renvoie. La
  commande ne s'en trouve jamais bloquée ni en échec.
- **`todo amqp publish`** publie un événement **`resync`** par projet (`--all-projects` : tous), avec toutes ses tâches : un
  abonné qui arrive repart d'un état complet. `--dry-run` montre l'événement sans rien envoyer.

### La durée de vie : `events_ttl`

Chaque événement porte la propriété AMQP **`expiration`** (en millisecondes, et en texte : `"43200000"` pour 12 h). Dans la
file d'un abonné, un événement plus vieux que sa durée de vie n'est **jamais livré** : un abonné arrêté une semaine ne retrouve
pas une semaine d'événements périmés, et sa file ne grossit pas sans fin. `0` = sans limite. `todo amqp watch` affiche la
durée de vie de chaque message.

Une subtilité de RabbitMQ : un message expiré n'est retiré **qu'en tête de file**. Dans une file où un message sans limite
précède des messages expirés, ceux-ci restent comptés (`todo amqp status`, interface de gestion) jusqu'à ce qu'ils arrivent en
tête ; ils ne sont jamais livrés pour autant. Pour une limite stricte par file, l'abonné peut déclarer sa file avec
l'argument `x-message-ttl`.

### MQTT ou RabbitMQ ?

| | MQTT 5 (`[mqtt] events`, 4.27) | RabbitMQ (`[amqp] events`) |
|---|---|---|
| Abonné absent | ne reçoit les événements manqués que s'il a une session persistante | sa file durable les a gardés |
| Filtre | topic `todo/<projet>/events/<commande>`, jokers `+` et `#` | clé `<projet>.<commande>`, jokers `*` et `#` |
| Durée de vie | `message_expiry_interval` (`[mqtt] expiry`) | `expiration` (`[amqp] events_ttl`) |
| Usage typique | domotique, tableaux de bord, appareils légers | programmes qui ne doivent rien perdre, plusieurs consommateurs par file |

Les deux peuvent être actifs en même temps. Comparaison complète des deux connecteurs : [`mqtt-vs-amqp.md`](mqtt-vs-amqp.md).

## 9. Enrichissement IA réparti (4.34.0)

`todo inbox enrich` appelle l'IA lui-même, une tâche après l'autre : dix courriels, dix appels lents, et la clé d'API sur la
machine qui porte la base. Avec **`[ai] via = amqp`**, il **dépose une demande par courriel** dans la file `todo.ia` et rend
la main ; des **workers** se partagent les demandes, appellent l'API avec **leur** clé, et renvoient la réponse ;
`todo amqp consume` l'applique.

```ini
[ai]
enabled = true                  # inchangé : le texte des courriels quitte la machine (vers un worker, puis l'API)
via = amqp                      # direct (défaut) : comme avant ; amqp : par des workers. Puis `todo amqp setup`
                                # sans le connecteur ([amqp] enabled = false), via = amqp est ignoré : appel direct
# amqp_ttl = 3600               # une demande qu'aucun worker n'a prise est abandonnée au bout de ce délai (s)
```

```text
todo inbox enrich ──► todo.ia (fanout + file quorum) ──► todo amqp ai-worker (clé d'API ici) ──► API Anthropic
                                                              │ proposition (correlation_id, reply_to)
todo amqp consume ◄── todo.ia.resultats ◄─────────────────────┘
   │ todo inbox enrich --apply -   (validation par todo, une modification annulable)
   ▼
tâche enrichie (titre, étapes, tags, échéance, priorité, note) — ou #ia-echec avec la raison
```

- **La demande** contient tout ce qu'il faut pour appeler l'API : `modele`, `systeme` (les consignes de todo), `message` (le
  courriel entre balises), `max_tokens`, et `tache` (`id`, `titre`, `rev`). Un worker n'a besoin **ni de la base ni de la
  configuration** de todo. `correlation_id` = `<projet>/<tâche>/<révision>`, `reply_to` = `todo.ia.resultats`, et une
  durée de vie de `[ai] amqp_ttl` secondes (propriété `expiration`).
- **Une seule demande par tâche** à la fois : `amqp_ia.json` note les tâches confiées ; un nouveau `inbox enrich` les saute
  (« déjà confiée à un worker ») jusqu'au résultat ou à l'expiration. Un identifiant donné explicitement, ou `--force`,
  renvoie quand même.
- **La réponse** : `{"statut": "fait", "proposition": {…}}` ou `{"statut": "echec", "raison": "…"}`, et depuis la 4.74.0 un
  champ facultatif `"appel": {"ok", "modele", "usage", "duree", "essais", "code"}` (jetons de l'appel, objet `usage` de
  l'API) : `consume` les compte dans `todo report ai`, une seule fois, sur la machine de référence. `consume` l'applique par
  la CLI (`todo inbox enrich --apply -`, dans un sous-processus, comme le reste) : **la proposition est validée par todo**
  (longueurs, dates, tags réservés…) exactement comme en direct, en **une** modification annulable (`task revert`, `undo`).
  Une tâche modifiée entre-temps (autre révision) est laissée telle quelle ; un échec donne `#ia-echec` et une note.
- **Ce que RabbitMQ apporte** : deux workers divisent le temps par deux ; la clé d'API ne vit que chez les workers ; le
  nombre de workers (et `prefetch_count = 1`) borne les appels simultanés à l'API ; un worker qui s'arrête en plein appel rend
  la demande, un autre la reprend ; `x-delivery-limit` met de côté une demande qui fait tomber les workers.
- **Les deux voies restent disponibles.** `[ai] via = amqp` ne vaut que si le connecteur RabbitMQ est activé : avec
  `[amqp] enabled = false`, `inbox enrich` (et `inbox fetch --enrich`) appelle l'IA d'ici, exactement comme en 4.33.0 (il
  faut alors la clé et `requests` sur cette machine). On passe donc d'une voie à l'autre par `todo config set amqp.enabled`.
- `todo inbox enrich --via direct` force l'appel d'ici, même connecteur activé ; `--via amqp` force les workers, et refuse
  (avec un message clair) si le connecteur est désactivé.

### Les workers

```sh
# Une machine avec la clé d'API, pika et requests (pip install 'todo-cli[amqp,ai]') :
export ANTHROPIC_API_KEY='sk-ant-…'
todo amqp ai-worker --name gpu-1          # Ctrl+C pour arrêter ; --count N pour un essai

# Ou sans todo du tout, avec pika et requests seulement :
AMQP_URL='amqp://worker:…@serveur/todo' ANTHROPIC_API_KEY='sk-ant-…' examples/amqp/ia_worker.py --nom gpu-2
```

`todo amqp ai-worker` utilise la section `[amqp]` (broker) et la clé de **sa** machine (`ANTHROPIC_API_KEY`,
`[ai] api_key_file`) ; il n'a pas besoin de `[ai] enabled`. `examples/amqp/ia_worker.py` montre le même contrat en 90 lignes :
n'importe quel programme qui le respecte peut servir de worker.

Droits d'un compte de worker IA : *read* sur `^todo\.ia$`, *write* sur `^todo\.ia\.resultats$`, *configure* rien.

## 10. Choix techniques

- **pika**, la bibliothèque AMQP 0-9-1 de l'équipe RabbitMQ, en dépendance **optionnelle** (`pip install 'todo-cli[amqp]'`),
  importée seulement par `todo_cli/amqp.py`, et seulement quand une commande `todo amqp` en a besoin.
- **`BlockingConnection`** : l'adaptateur synchrone, présent de pika 1.0 à 1.5, suffit à des commandes courtes et à un
  consommateur à un seul fil. Pika 1.5 l'annonce comme obsolète au profit de `pika.Connection`, qui fait tourner la boucle
  d'événements dans un fil d'arrière-plan et n'existe pas dans les versions des distributions (Debian 12 : 1.3) ; todo tait
  l'avertissement. Le passage se fera quand pika 2.0 approchera.
- **Un seul essai de connexion**, borné par `[amqp] timeout` : une commande ne reste jamais bloquée sur un broker absent.
- **Nom de connexion** : chaque connexion se présente comme `todo check (machine)`, `todo setup (machine)`… dans l'onglet
  *Connections* de l'interface de gestion.

## 11. Tests

- `tests/test_amqp.py`, `tests/test_amqp_entree.py`, `tests/test_amqp_etapes.py`, `tests/test_amqp_watch.py`,
  `tests/test_amqp_evenements.py` et `tests/test_amqp_ia.py` (avec la fausse API Anthropic de `test_exemple_ia.py`) : un faux pika (`tests/faux_pika/`, placé devant le vrai par
  `PYTHONPATH`) imagine un broker dans un fichier JSON. Il répond comme RabbitMQ aux déclarations (404, 406, 403), route les
  messages (exchange par défaut, `fanout`, `topic` avec `*` et `#`, *alternate exchange*), gère consommateurs, acquittements,
  refus, *dead-lettering* avec `x-death` et `x-delivery-limit`, l'expiration des messages (`expiration`), et peut couper la
  connexion ou être injoignable. Aucun réseau.
- `tests/test_amqp_rabbitmq.py` : les mêmes commandes contre un **vrai** RabbitMQ, ignorés sans broker de test :

  ```sh
  rabbitmqctl add_vhost todo-test
  rabbitmqctl set_permissions -p todo-test todo ".*" ".*" ".*"
  TODO_TEST_AMQP_URL=amqp://todo:…@serveur/todo-test python -m pytest -m rabbitmq
  ```
