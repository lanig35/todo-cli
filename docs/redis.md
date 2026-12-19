# Redis : le connecteur de todo-cli

Redis est un connecteur **optionnel** de todo, comme MQTT et RabbitMQ : rien ne change tant que `[redis] enabled` est faux, et
un Redis injoignable ne fait échouer aucune commande ordinaire. La base locale (dbm) reste la seule source de vérité.

| Version | Ce que fait Redis |
|---|---|
| 4.52.0 | le connecteur : réglages `[redis]`, `todo redis ping`, `status`, `setup` |
| 4.53.0 | l'**entrée de tâches** : un message ajouté au stream `todo:inbox:<projet>` devient une tâche de la boîte (`todo redis listen`, `send`, `rejects`) |
| 4.54.0 | les **compteurs** de chaque projet dans `todo:stats:<projet>`, comme l'état retenu sur MQTT (`[redis] stats`, `todo redis resync`) |
| 4.57.0 | la **limitation des tentatives de connexion** de `todo serve` (`/login` et jeton de l'API), par adresse IP (`todo redis logins`) |

Ce document décrit la mise en place sur la machine qui porte la base (un Raspberry Pi qui fait tourner `todo serve`), puis
l'entrée de tâches. Les exemples sont dans [`examples/redis/`](../examples/redis/).

## 1. Installer Redis 8

Le dépôt de Raspberry Pi OS (et de Debian) peut avoir un Redis plus ancien ; le dépôt officiel de Redis fournit la version 8 :

```sh
sudo apt-get install -y lsb-release curl gpg
curl -fsSL https://packages.redis.io/gpg | sudo gpg --dearmor -o /usr/share/keyrings/redis-archive-keyring.gpg
echo "deb [signed-by=/usr/share/keyrings/redis-archive-keyring.gpg] https://packages.redis.io/deb $(lsb_release -cs) main" \
  | sudo tee /etc/apt/sources.list.d/redis.list
sudo apt-get update && sudo apt-get install -y redis
redis-server --version
```

Configuration : `/etc/redis/redis.conf` ; service : `redis-server`. Dans `redis.conf`, gardez la persistance pour que les
messages en attente survivent à un redémarrage :

```conf
appendonly yes
appendfsync everysec
```

## 2. Des comptes et des droits (ACL)

Après l'installation, il n'existe qu'un utilisateur, `default`, qui a tous les droits sans mot de passe. On le remplace par
des comptes, chacun avec le strict nécessaire, décrits dans un fichier `/etc/redis/users.acl`.

**Ce fichier ne contient que des lignes `user …`.** Pas de commentaire, pas de ligne vide en trop : sur toute autre ligne,
Redis refuse de démarrer (`should start with user keyword followed by the username`).

### Les mots de passe

Chaque compte a un mot de passe ; c'est lui que l'on tape (`redis-cli --askpass`) ou que l'on donne à todo
(`TODO_REDIS_PASSWORD`). Dans `users.acl`, il s'écrit de l'une de deux façons :

- `>le-mot-de-passe` : en clair ;
- `#` suivi de son **empreinte SHA-256** (64 caractères hexadécimaux, sans espace ni chevron) : le fichier ne contient alors
  aucun secret lisible. Redis calcule l'empreinte de ce que le client envoie et la compare.

```sh
openssl rand -hex 24                                   # un mot de passe solide, à garder dans un gestionnaire
echo -n 'le-mot-de-passe' | sha256sum | cut -d' ' -f1  # son empreinte (-n : sans saut de ligne, sinon elle est fausse)
```

Une phrase de passe que l'on retient (plusieurs mots sans rapport) convient pour le compte `admin`, que l'on tape soi-même ;
elle doit être longue : l'empreinte SHA-256 se calcule très vite, et Redis ne freine pas les essais. Pour les comptes de todo,
personne ne tape le mot de passe : gardez celui d'`openssl`.

Pour écrire une ligne sans faute de copie (le mot de passe est demandé sans être affiché) :

```sh
read -rs -p "Mot de passe de todo : " MDP; echo
echo "user todo on #$(echo -n "$MDP" | sha256sum | cut -d' ' -f1) ~todo:* +@read +@write +@connection -@dangerous +info +acl|whoami +multi +exec" \
  | sudo tee -a /etc/redis/users.acl
unset MDP
```

### Les comptes

`todo redis setup --dry-run` affiche les lignes adaptées à vos projets et à votre préfixe ; modèle :
[`examples/redis/users.acl.exemple`](../examples/redis/users.acl.exemple).

| Compte | Pour qui | Droits |
|---|---|---|
| `admin` | vous (`redis-cli`, `ACL LOAD`) | tout : `~* &* +@all` |
| `todo` | les commandes todo et le web | les clés `todo:*` ; `+@connection` (PING, HELLO), `+info`, `+acl\|whoami`, `+multi +exec` (compteurs) |
| `todo-listen` | `todo redis listen` | streams d'entrée, rejets, présence, compteurs ; seulement les commandes qu'il utilise |
| `domotique` | un producteur | `XADD` sur `todo:inbox:<son projet>` seulement |
| `lecteur` | un tableau de bord, un script | lecture des compteurs `todo:stats:*` seulement |
| `default` | — | `user default off` |

`+@read +@write -@dangerous` seul ne suffit pas : PING et HELLO sont dans la catégorie `@connection`, INFO et ACL WHOAMI dans
`@dangerous`, MULTI et EXEC dans `@transaction`. Sans `+@connection`, todo ne peut même pas vérifier la connexion.

**Depuis 4.54.0**, les règles de `todo` (`+multi +exec`) et de `todo-listen` (`~todo:stats:*`, `+hset +multi +exec +scan`) ont
changé : remplacez ces deux lignes de `users.acl` par celles de `todo redis setup --dry-run`, puis `ACL LOAD`.

### Mettre en service

```sh
sudo chown redis:redis /etc/redis/users.acl && sudo chmod 640 /etc/redis/users.acl
sudo nano /etc/redis/redis.conf        # aclfile /etc/redis/users.acl ; requirepass en commentaire ; aucune ligne « user … »
sudo systemctl restart redis-server
redis-cli ping                         # NOAUTH Authentication required.
redis-cli --user admin --askpass ACL LIST
```

Si Redis ne démarre pas, la raison est dans son journal, pas dans les lignes de systemd :

```sh
sudo tail -n 20 /var/log/redis/redis-server.log   # ou : sudo journalctl -u redis-server -n 50 | grep -i abort
sudo systemctl reset-failed redis-server          # après 5 échecs, systemd refuse de relancer : remise à zéro
```

| Message | Cause |
|---|---|
| `should start with user keyword followed by the username` | un commentaire ou une autre ligne dans `users.acl` |
| `The password hash must be exactly 64 characters…` | `#` suivi d'autre chose qu'une empreinte (`#<…>`, empreinte tronquée) |
| `opening file '/etc/redis/users.acl': Permission denied` | fichier illisible pour l'utilisateur `redis` |

Pour ajouter un compte plus tard : une ligne de plus dans `users.acl`, puis `redis-cli --user admin --askpass ACL LOAD`
(sans redémarrer ; en cas d'erreur, Redis garde les règles en place). Pour revenir en arrière en cas de blocage : `aclfile` en
commentaire et redémarrage.

### Le réseau

Tant que seul todo, sur le Pi, se sert de Redis : `bind 127.0.0.1 -::1`. Pour des producteurs sur d'autres machines, ajoutez
l'adresse du Pi (`bind 127.0.0.1 -::1 192.168.1.20`) et gardez `protected-mode yes` ; ouvrez le port 6379 au seul réseau local.

## 3. Brancher todo

```sh
pip install 'todo-cli[redis]'
todo config set redis.enabled true
todo config set redis.url redis://todo@localhost:6379/0
todo config set redis.listener_username todo-listen
# mots de passe : TODO_REDIS_PASSWORD et TODO_REDIS_LISTENER_PASSWORD (ou redis.password, redis.listener_password)
todo redis ping          # latence et version
todo redis setup         # groupe « todo » de chaque stream d'entrée (idempotent) + lignes ACL
todo redis status        # streams, messages en attente, rejets, présence de l'écouteur
```

| Réglage | Défaut | Rôle |
|---|---|---|
| `enabled` | `false` | coupe tout le connecteur |
| `url` | vide | `redis://utilisateur@hote:6379/0`, `rediss://` en TLS ; sinon `host` (`localhost`) et `port` (6379) |
| `username`, `password` | vides | compte des commandes todo ; prioritaires sur ceux de l'URL |
| `listener_username`, `listener_password` | vides | compte de `todo redis listen` ; vides = les précédents |
| `timeout` | 3 | secondes pour se connecter, puis pour chaque commande, sans nouvel essai |
| `prefix` | `todo:` | début de toutes les clés |
| `max_deliveries` | 5 | au-delà, un message en échec part dans les rejets |
| `stats` | `false` | tenir les compteurs de chaque projet dans `todo:stats:<projet>` (section 5) |
| `login_limit` | 10 | échecs d'authentification permis par adresse IP avant un refus 429 ; `0` = pas de limitation (section 6) |
| `login_window` | 900 | secondes de la fenêtre de comptage, à partir du premier échec ; aussi la durée du blocage |

## 4. L'entrée de tâches

### Envoyer

Un message est une entrée du stream `todo:inbox:<projet>` avec l'un de ces champs :

| Champ | Contenu |
|---|---|
| `text` | saisie rapide, comme `todo inbox add` : une ligne = une tâche, `demain`, `#tag`, `!haute`… |
| `task` | un objet JSON aux champs de `POST /api/v1/tasks` : `titre`, `description`, `priorite`, `date_echeance`, `date_debut`, `tags`, `etapes`, `recurrence`, `apres`, `estimation` (4.66.0 : minutes ou `"1h30"`) |
| `id` | facultatif : identifiant du message chez le producteur ; un message dont l'`id` a déjà été traité est ignoré (renvoi sans doublon) |

```sh
redis-cli --user domotique --askpass XADD todo:inbox:maison '*' text 'Acheter du pain demain #courses'
redis-cli --user domotique --askpass XADD todo:inbox:maison '*' task '{"titre": "Rappeler le garage", "date_echeance": "2026-12-16"}' id garage-1
todo -p maison redis send "Appeler Paul vendredi"                 # depuis todo (compte todo)
todo -p maison redis send --json '{"titre": "Facture", "priorite": "high"}'
python3 examples/redis/envoyer.py maison "Arroser les plantes"   # redis-py seul
```

Un stream n'est lu que si le projet existe sur la machine de l'écouteur et que son groupe a été créé (`todo redis setup`, ou
l'écouteur lui-même, qui crée les groupes des projets nouveaux toutes les 30 s). `todo redis send` prévient s'il n'y a pas
de groupe.

### Écouter

`todo redis listen` tourne en permanence sur la machine qui porte la base (service :
[`examples/redis/todo-redis-listen.service`](../examples/redis/todo-redis-listen.service)) :

1. il crée au besoin le groupe `todo` de chaque stream et signale sa présence (`SET todo:listener:status … EX 90`, toutes
   les 30 s : la clé disparaît seule s'il s'arrête sans prévenir) ;
2. il reprend les messages restés en attente : les siens (lus avant un arrêt, `XREADGROUP … 0`), puis ceux d'un autre
   consommateur inactif depuis une minute (`XAUTOCLAIM`) ;
3. il attend les nouveaux messages (`XREADGROUP … BLOCK 5000`) ;
4. pour chacun, il crée les tâches **par la CLI**, dans un sous-processus (boîte de réception, historique `via redis`), puis
   acquitte et supprime le message (`XACK` puis `XDEL`) ;
5. un refus définitif (JSON invalide, champ inconnu, message trop long) part tout de suite dans `todo:rejets` avec la raison ;
   un échec passager (base verrouillée) laisse le message en attente : il est repris 30 s plus tard, et au-delà de
   `max_deliveries` livraisons il part à son tour dans les rejets.

Redis injoignable : l'écouteur réessaie (1 s, 2 s, 5 s… jusqu'à 5 min). Droits ACL insuffisants : il s'arrête avec le code 1.
`--count N` et `--seconds S` servent aux essais ; `--format json` écrit un événement par ligne.

### Un projet qui n'existe pas

`XADD` crée le stream s'il n'existe pas, sans erreur : Redis ne connaît pas les projets de todo. L'écouteur ne lit que les
streams des projets existants ; le message attend, ni traité ni rejeté. Ménage à la main :

```sh
redis-cli --user admin --askpass --scan --pattern 'todo:inbox:*'   # lister les streams
redis-cli --user admin --askpass XRANGE todo:inbox:inconnu - +     # contenu d'un stream
redis-cli --user admin --askpass DEL todo:inbox:inconnu            # le supprimer
```

Ou `todo project create inconnu` : l'écouteur crée le groupe en partant du début du stream et range les messages dans la
boîte. Un compte producteur limité à ses projets (`~todo:inbox:maison`) reçoit `NOPERM` s'il écrit ailleurs.

### Les rejets

```sh
todo redis rejects                     # rejet, projet, raison, contenu
todo redis rejects --id garage --retry # remettre dans le stream d'origine (compteur de livraisons neuf)
todo redis rejects --purge             # supprimer
```

## 5. Les compteurs

Avec `todo config set redis.stats true`, Redis tient pour chaque projet un hash `todo:stats:<projet>` : les mêmes compteurs que
l'état retenu sur MQTT (même calcul), à lire par n'importe quel programme, sans jeton ni appel au CLI, avec le compte `lecteur` :

```sh
redis-cli --user lecteur --askpass HGET todo:stats:maison en_retard      # 3
redis-cli --user lecteur --askpass HGETALL todo:stats:maison
```

| Champ | Contenu |
|---|---|
| `a_faire` | tâches à faire visibles (hors tâches masquées par une date de début) |
| `en_retard`, `aujourdhui` | dont l'échéance est passée / aujourd'hui |
| `en_cours` | démarrées (`task start`), pas terminées |
| `a_trier` | dans la boîte de réception |
| `masquees` | masquées jusqu'à leur date de début |
| `terminees_aujourdhui` | terminées aujourd'hui |
| `prochaine_id`, `prochaine_titre`, `prochaine_echeance` | la tâche que `todo next` propose (vides s'il n'y en a pas) |
| `active` | la dernière tâche démarrée, en JSON (`{"id", "titre", "depuis"}`), vide sinon |
| `projet`, `maj` | le projet, l'heure du calcul |

- **Après chaque commande qui modifie des tâches**, les compteurs du projet (et du projet de destination d'un `task move`)
  partent en une transaction (`MULTI`, `DEL`, `HSET`, `EXEC`), par un petit client écrit à la main : importer redis-py
  coûterait ≈ 140 ms sur un PC, ≈ 0,5 s sur le Pi, à chaque écriture ; ainsi, le surcoût mesuré est de quelques
  millisecondes. Un projet renommé ou supprimé : sa clé suit.
- **Redis injoignable ou refus** (mot de passe, droits) : un avertissement, jamais une commande en échec ; délai de 0,5 s ;
  après un échec, plus d'essai pendant 60 s (fichier `redis_pause.json` du dossier de stockage), pour qu'une panne de Redis
  ne ralentisse pas chaque commande. `todo redis status` signale la pause.
- **`todo redis resync`** recalcule les compteurs de tous les projets, retire les clés des projets disparus et lève la pause.
- **`todo redis listen`** lance ce `resync` toutes les 30 s, avec son propre compte : il rattrape une panne, et fait avancer
  `en_retard` et `aujourdhui` au passage de minuit, quand rien n'est modifié. Sans écouteur, un `resync` en cron fait l'affaire.

## 6. Les tentatives de connexion

Dès que le connecteur est activé (et `login_limit` > 0), `todo serve` compte les **échecs d'authentification par adresse
IP** — mauvais jeton sur `/login` (interface web) ou sur l'API (`Authorization: Bearer …`) — dans `todo:login:<ip>` :

1. avant de comparer le jeton, il lit le compteur (`GET`) ; à partir de `login_limit`, il répond **429** avec `Retry-After`
   (durée restante, `TTL`), **sans comparer le jeton** : sinon un bon jeton passerait et l'attaquant verrait la différence ;
2. jeton faux : `INCR`, puis `EXPIRE <login_window> NX` dans la même transaction — la fenêtre part du premier échec, les
   suivants ne la repoussent pas, et la clé disparaît seule ;
3. jeton bon : `DEL` si un compteur existait (rien n'est écrit pour les requêtes ordinaires).

```sh
todo redis logins                         # adresses suivies : échecs, temps restant, bloquée ou non
todo redis logins --unblock 192.168.1.30  # débloquer une adresse (dix fautes de frappe, TUI avec un jeton faux…)
todo redis logins --unblock-all
```

- `todo serve` importe redis-py une fois, au démarrage, et garde ses connexions : environ 0,2 ms par vérification en local.
- Un jeton de lecture (`[server] read_token`) n'est pas un échec, même quand une écriture est refusée (403).
- **Redis injoignable** : pas de limitation (une panne ne doit pas fermer l'interface au propriétaire), un avertissement dans
  le journal, plus d'essai pendant 60 s ; `/login` retrouve alors son ancienne attente d'une seconde après un échec.
- **L'adresse IP** : sans proxy, celle de la connexion (impossible à falsifier). Derrière un proxy (nginx, Caddy…), réglez
  `[server] proxy = true` : l'adresse vient alors de `X-Forwarded-For`. **Sans ce réglage, toutes les requêtes semblent
  venir du proxy (127.0.0.1) : un seul attaquant bloquerait tout le monde.** Sans proxy, `X-Forwarded-For` est ignoré.
- Aucun droit ACL nouveau : `INCR`, `EXPIRE`, `TTL`, `GET`, `DEL` font partie de `@read` / `@write` du compte `todo`.

## 7. MQTT, RabbitMQ et Redis pour l'entrée de tâches

| | `mqtt listen` | `amqp consume` | `redis listen` |
|---|---|---|---|
| Stockage pendant l'arrêt de l'écouteur | session persistante du broker (QoS 1) | file quorum durable | stream, jusqu'à l'acquittement |
| Accusé de réception | PUBACK après la création | `basic_ack` après la création | `XACK` après la création |
| Message qui échoue toujours | géré par todo | file de rejet du broker (`x-delivery-limit`) | compteur de `XPENDING`, puis `todo:rejets` écrit par todo |
| Doublons | registre | registre `amqp_recus.json` | registre `redis_recus.json` |
| Droits par projet | ACL du broker par sujet | permissions par vhost et clé de routage | ACL par motif de clé |
| Relire l'historique | non | non | `XRANGE`, tant que le message n'est pas supprimé |
| Présence de l'écouteur | testament (will) | consommateurs visibles sur la file | clé avec expiration |
| Dépendance côté todo | aucune (client écrit à la main) | `pika` (extra) | `redis-py` (extra) |

Pub/Sub seul a été écarté pour l'entrée : il ne stocke rien et n'acquitte rien, un message publié pendant que l'écouteur est
arrêté est perdu sans erreur. Comparaison détaillée de MQTT et RabbitMQ : [`mqtt-vs-amqp.md`](mqtt-vs-amqp.md).

## 8. Tests

- `tests/test_redis.py`, `tests/test_redis_entree.py`, `tests/test_redis_compteurs.py`, `tests/test_redis_connexions.py` : faux redis-py
  (`tests/faux_redis/`, placé devant le vrai par PYTHONPATH) ; pour l'envoi direct des compteurs, un faux serveur RESP sur un
  port local.
- `tests/test_redis_serveur.py` : contre un vrai Redis, avec le vrai redis-py, si `TODO_TEST_REDIS_URL` désigne une base de
  test (clés `todotest:*`, supprimées après chaque test ; le test des règles ACL demande un compte qui a le droit `ACL`) :

  ```sh
  TODO_TEST_REDIS_URL=redis://admin:secret@pi.local:6379/15 pytest -m redis
  ```
