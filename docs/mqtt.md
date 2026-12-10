# MQTT : l'état des projets sur un broker Mosquitto

Depuis la 4.25.0, todo-cli peut publier l'état de chaque projet (compteurs, prochaine tâche) sur un broker MQTT de votre réseau,
par exemple un Mosquitto sur un Raspberry Pi. Un tableau de bord (Home Assistant, Node-RED, MQTT Explorer, une application sur le
téléphone) s'y abonne et affiche toujours la situation à jour. Depuis la 4.27.0, todo parle **MQTT 5** et publie aussi des
**événements** (chaque modification) et des **alertes** (tâches en retard, du jour), livrés en QoS 1 avec une durée de vie.

Ce document décrit l'installation du broker, la configuration de todo et ce qui circule sur le réseau. Le client MQTT de todo est
écrit à la main (`todo_cli/mqtt.py`, aucune dépendance) : la dernière partie détaille les paquets échangés, octet par octet, et
`todo mqtt watch --hex` les montre en direct.

## Ce qui est publié

Après chaque commande qui modifie quelque chose (`add`, `done`, `task start`, `undo`, `import`…), todo publie un message **retenu**
(*retain*) par valeur :

| Topic | Exemple | Contenu |
|---|---|---|
| `todo/<projet>/stats/a_faire` | `12` | tâches à faire visibles (hors tâches masquées par `--wait`) |
| `todo/<projet>/stats/en_retard` | `3` | dont l'échéance est passée |
| `todo/<projet>/stats/aujourdhui` | `1` | dont l'échéance est aujourd'hui |
| `todo/<projet>/stats/en_cours` | `1` | démarrées (`task start`), pas terminées |
| `todo/<projet>/stats/a_trier` | `2` | dans la boîte de capture (tag `inbox`) |
| `todo/<projet>/stats/masquees` | `4` | masquées jusqu'à leur date de début |
| `todo/<projet>/stats/terminees_aujourdhui` | `5` | terminées aujourd'hui |
| `todo/<projet>/prochaine/id` | `3f9a…` | la tâche que propose `todo next` |
| `todo/<projet>/prochaine/titre` | `Appeler Paul` | son titre (pas avec `payload = ids`) |
| `todo/<projet>/prochaine/echeance` | `2026-12-10` | son échéance |
| `todo/<projet>/active` | `{"id": …, "titre": "Rapport", "depuis": "2026-12-10 09:12"}` | la dernière tâche démarrée (`task start`) ; absent sinon |
| `todo/<projet>/etat` | `{"a_faire": 12, …}` | tout cela en un document JSON, avec `projet` et `maj` (date de publication) |

**Retenu** veut dire que le broker garde le dernier message de chaque topic et le donne aussitôt à tout nouvel abonné : un
tableau de bord qui démarre n'attend pas la prochaine modification pour s'afficher. Une **charge vide** publiée en retenu
**efface** le message gardé : s'il n'y a pas de prochaine tâche, `prochaine/id` disparaît du broker au lieu de valoir `""`.

`active` sert par exemple à un petit script sur le Raspberry Pi qui allume une LED ou affiche la tâche en cours sur un écran :
il s'abonne à `todo/+/active` et reçoit aussitôt l'état courant, puis chaque changement.

### Événements et alertes : des faits, pas un état

| Topic | Quand | Contenu (JSON) |
|---|---|---|
| `todo/<projet>/events/<commande>` | après chaque modification (`events/add`, `events/done`, `events/start`…) | `event`, `project`, `count`, `ids`, `titles`, `time` |
| `todo/<projet>/alerts/en_retard` | `todo mqtt remind` (cron), s'il y a des retards | `message` (« 3 tâches en retard : … »), `count`, `tasks` |
| `todo/<projet>/alerts/aujourdhui` | `todo mqtt remind`, s'il y a des échéances du jour | idem |

Ces messages ne sont **pas retenus** : un abonné qui arrive demain n'a pas à recevoir l'ajout d'une tâche d'aujourd'hui. Ils
partent en **QoS 1** : le broker accuse réception (PUBACK). Sans accusé (broker éteint, réseau coupé), todo les garde dans une
**file d'attente** et les renvoie à la prochaine connexion. En MQTT 5, ils portent une **durée de vie** (12 h par défaut,
`[mqtt] expiry`) : passé ce délai, le broker ne les remet plus, et todo ne les renvoie plus depuis sa file. Une alerte du matin
n'arrive donc pas le soir sur un téléphone resté hors ligne.

Ils portent aussi des **propriétés** MQTT 5 : type de contenu `application/json`, charge en texte UTF-8, et deux propriétés
« utilisateur » libres, `source=todo-cli` et `version=…`. `todo mqtt watch` les affiche.

## 1. Installer Mosquitto sur le Raspberry Pi

```bash
sudo apt install mosquitto mosquitto-clients
```

Mosquitto gère MQTT 5 depuis la version 1.6.0 : rien à configurer, c'est le client qui choisit sa version dans CONNECT, et des
clients 3.1.1 et 5 cohabitent. Depuis la version 2.0, Mosquitto n'écoute que sur `localhost` et refuse les clients anonymes tant
qu'aucun `listener` n'est déclaré (en 1.6, c'est l'inverse : il écoute partout et accepte les anonymes, d'où l'intérêt de ce
fichier). Créez `/etc/mosquitto/conf.d/reseau.conf` :

```conf
listener 1883
allow_anonymous false
password_file /etc/mosquitto/passwd
acl_file /etc/mosquitto/acl
```

## 2. Des comptes et des droits (ACL)

Un compte par usage : le poste de travail **publie**, le téléphone ou le tableau de bord **lit seulement**.

```bash
sudo mosquitto_passwd -c /etc/mosquitto/passwd todo      # -c crée le fichier : seulement pour le premier compte
sudo mosquitto_passwd /etc/mosquitto/passwd telephone
sudo chown mosquitto: /etc/mosquitto/passwd && sudo chmod 600 /etc/mosquitto/passwd
```

`/etc/mosquitto/acl` :

```conf
# le poste de travail écrit (et lit) sous todo/
user todo
topic readwrite todo/#

# le téléphone ne fait que lire
user telephone
topic read todo/#
```

```bash
sudo systemctl restart mosquitto
journalctl -u mosquitto -f       # en cas de souci
```

## 3. Configurer todo

```bash
todo config set mqtt.host raspberrypi.local
todo config set mqtt.username todo
todo config set mqtt.password 'le-mot-de-passe'   # ou TODO_MQTT_PASSWORD, pour ne pas l'écrire dans le fichier
todo mqtt check                                    # ✅ Connexion acceptée par raspberrypi.local:1883, utilisateur « todo », MQTT 5.
todo mqtt publish                                  # publie tout de suite l'état du projet courant
```

En MQTT 5, `todo mqtt check` montre aussi ce que le broker annonce dans son CONNACK :

```text
  Capacités annoncées dans CONNACK (« défaut » : non annoncée, valeur de la norme) :
    QoS maximale                             2  (défaut)
    messages retenus                         oui  (défaut)
    messages QoS 1/2 en vol au plus          20
    alias de topic                           10
```

| Réglage `[mqtt]` | Défaut | Rôle |
|---|---|---|
| `host` | (vide) | broker ; vide = publication désactivée |
| `port` | `0` | 0 = port standard : 1883, ou 8883 avec `tls` |
| `username`, `password` | (vides) | identifiants ; `config show` masque le mot de passe |
| `tls` | `false` | connexion chiffrée, certificat du broker vérifié |
| `ca_file` | (vide) | autorité (PEM) d'un certificat auto-signé |
| `topic_prefix` | `todo` | début des topics (`maison/todo` → `maison/todo/<projet>/…`) |
| `payload` | `full` | `ids` : ne jamais publier de titre (seulement compteurs et identifiants) |
| `timeout` | `3` | secondes au plus pour joindre le broker |
| `keepalive` | `60` | secondes annoncées au broker ; `mqtt watch` envoie un PINGREQ à mi-parcours quand il n'a rien envoyé |
| `protocol` | `5` | `3.1.1` pour un broker qui ne connaît pas MQTT 5 (ni propriétés ni durée de vie côté broker) |
| `events` | `true` | publier chaque modification sur `events/<commande>` |
| `expiry` | `43200` | durée de vie des événements et alertes, en secondes (12 h) ; `0` = sans limite |
| `queue_max` | `500` | messages gardés au plus dans la file d'attente (les plus anciens sautent) |
| `enabled` | `true` | interrupteur général (`TODO_MQTT_ENABLED=0`) |

Chaque réglage a sa variable d'environnement : `TODO_MQTT_HOST`, `TODO_MQTT_PORT`…

**Jamais bloquant.** Un broker éteint ou un mot de passe refusé donnent un avertissement sur stderr (et dans le journal), jamais
un échec de la commande : `todo add` réussit même si le Raspberry Pi dort. `todo mqtt publish` rattrape ensuite.

## 4. Regarder ce qui circule

Avec todo lui-même (depuis la 4.26.0) :

```bash
todo mqtt watch                                   # tout ce que publie todo (filtre <topic_prefix>/#), jusqu'à Ctrl+C
todo mqtt watch -t 'todo/+/stats/en_retard'       # un filtre, avec jokers ; -t est répétable
todo mqtt watch --seconds 2                       # l'état retenu, puis s'arrêter
todo mqtt watch --count 5 --format json           # une ligne JSON par message, pour jq
todo mqtt watch --hex                             # en plus, chaque paquet envoyé (→) et reçu (←), en hexadécimal, sur stderr
todo mqtt watch --new-only -t 'todo/+/events/#'   # seulement ce qui arrive à partir de maintenant (pas l'état retenu)
```

```text
 ─── 👀 todo/# · raspberrypi.local:1883 ───
  Les messages retenus arrivent d'abord, puis les nouveaux. Ctrl+C pour arrêter.
  20:58:58  retenu   todo/perso/stats/a_faire  1
  20:58:58  retenu   todo/perso/prochaine/titre  Appeler Paul
  …
  20:59:00  nouveau  todo/perso/stats/a_faire  2
  20:59:00  nouveau  todo/perso/events/add  {"event": "add", …}  [QoS 1 · expire dans 12 h · application/json · source=todo-cli · version=4.27.0]
```

`--new-only` utilise une option d'abonnement de MQTT 5, le *retain handling* : avec la valeur 2, le broker n'envoie pas les
messages retenus. En 3.1.1, cette option n'existe pas : todo les reçoit et ne les affiche pas.

**Retenu ou nouveau ?** À l'abonnement, le broker envoie d'abord le message gardé de chaque topic qui correspond au filtre, avec
le drapeau RETAIN à 1 : c'est l'état connu, pas un événement. Les messages publiés ensuite arrivent avec RETAIN à 0, même s'ils
ont été publiés en retenu : en MQTT 3.1.1, le broker remet ce drapeau à 0 pour un abonné déjà présent. Une charge vide montre
qu'un message retenu vient d'être effacé.

Ou avec les outils de Mosquitto, depuis n'importe quelle machine du réseau :

```bash
mosquitto_sub -h raspberrypi.local -u telephone -P '…' -t 'todo/#' -v
mosquitto_sub -h raspberrypi.local -V mqttv5 -i mon-poste -t 'todo/#' -v      # en MQTT 5 : toujours un identifiant (-i)
```

**Mosquitto 1.6 et l'identifiant vide.** Sans `-i`, `mosquitto_sub` laisse le broker attribuer un identifiant, ce que MQTT 5
permet. Mosquitto 1.6.7 refuse pourtant ce CONNECT : journal `Sending CONNACK (0, 128)` (code 0x80, « erreur non précisée »),
puis `Client <unknown> disconnected due to protocol error`. Avec `-i`, tout rentre dans l'ordre. Le client de todo envoie
toujours un identifiant (`todo-<pid>-…`) et n'est pas concerné.

Les **jokers** ne servent qu'à s'abonner :

| Abonnement | Reçoit |
|---|---|
| `todo/#` | tout, tous projets confondus (`#` : n'importe quelle suite de niveaux, en dernière position) |
| `todo/+/stats/en_retard` | le nombre de retards de chaque projet (`+` : exactement un niveau) |
| `todo/perso/stats/#` | tous les compteurs du projet `perso` |
| `todo/+/etat` | le document JSON de chaque projet |

Avec `-F '%r %t %p'`, `mosquitto_sub` affiche aussi le drapeau *retain* (`1` pour un message retenu reçu à l'abonnement).
MQTT Explorer (application graphique) montre l'arborescence des topics, c'est très parlant.

En dehors de todo, `todo mqtt publish --dry-run` affiche les topics et les valeurs sans rien envoyer (aucun broker nécessaire) :

```text
 ─── 📡 ÉTAT · perso ───
  todo/perso/stats/a_faire               12
  todo/perso/stats/en_retard             3
  …
  Simulation (--dry-run) : rien n'a été envoyé.
```

## 5. Par cron : l'état après minuit, les alertes du matin

Les compteurs « en retard » et « aujourd'hui » changent au changement de jour sans qu'aucune commande ne modifie la base. Une
ligne de crontab les tient à jour ; une autre publie les alertes chaque matin :

```cron
5 0 * * *   todo mqtt publish --all-projects --format plain >/dev/null
30 7 * * *  todo mqtt remind --all-projects --format plain >/dev/null
```

`todo mqtt remind --dry-run` montre les alertes sans rien envoyer. Un projet sans retard ni échéance du jour ne publie rien.

## 6. File d'attente

```bash
todo mqtt queue            # messages QoS 1 non acquittés : topic, âge, essais, durée de vie restante
todo mqtt flush            # les renvoyer maintenant (sinon : à la prochaine modification)
todo mqtt queue --drop     # les abandonner
```

La file (`mqtt_queue.json`, dans le dossier du projet) ne contient que des événements et des alertes : l'état n'y va jamais,
il est recalculé et republié à chaque fois. Au renvoi, chaque message part avec le drapeau **DUP** (« peut-être un doublon » :
le broker l'avait peut-être reçu sans que son accusé arrive) et sa **durée de vie restante**, pas sa durée initiale ; un message
expiré est abandonné. Un refus explicite du broker (PUBACK avec un code ≥ 0x80, par exemple 0x87 « non autorisé » si l'ACL
interdit le topic) est définitif : le message est abandonné avec un avertissement, pas renvoyé en boucle.

## 7. Projets renommés ou supprimés

`project rename` efface les topics de l'ancien nom et publie ceux du nouveau ; `project delete` efface ceux du projet supprimé.
Si le broker était injoignable à ce moment-là, les messages retenus restent : `todo mqtt clear --name ancien-nom` les retire.

## 8. TLS (facultatif)

Sur un réseau local de confiance, la connexion en clair suffit souvent. Pour chiffrer, avec un certificat auto-signé :

```conf
# /etc/mosquitto/conf.d/reseau.conf
listener 8883
cafile   /etc/mosquitto/certs/ca.crt
certfile /etc/mosquitto/certs/broker.crt
keyfile  /etc/mosquitto/certs/broker.key
```

```bash
todo config set mqtt.tls true
todo config set mqtt.ca_file ~/.config/todo/ca.crt    # le certificat de l'autorité, copié depuis le Raspberry Pi
todo mqtt check                                        # ✅ Connexion acceptée par raspberrypi.local:8883 (TLS), …
```

Le nom de `mqtt.host` doit figurer dans le certificat du broker (subjectAltName), sinon la connexion est refusée.

**Créer l'autorité et le certificat du broker.** Depuis Python 3.13, la vérification est stricte : une autorité sans extension
`keyUsage` est refusée (« CA cert does not include key usage extension »). Ces commandes, sur le Raspberry Pi, produisent des
certificats acceptés (remplacez `raspberrypi.local` par le nom que vous mettez dans `mqtt.host`) :

```bash
cd /etc/mosquitto/certs
# l'autorité, valable 10 ans
sudo openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -keyout ca.key -out ca.crt -subj "/CN=Autorite MQTT maison" \
     -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"
# le certificat du broker, signé par l'autorité
sudo openssl req -newkey rsa:2048 -nodes -keyout broker.key -out broker.csr -subj "/CN=raspberrypi.local"
printf "subjectAltName=DNS:raspberrypi.local\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nauthorityKeyIdentifier=keyid\n" > /tmp/ext
sudo openssl x509 -req -in broker.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out broker.crt -days 825 -extfile /tmp/ext
sudo chown mosquitto: broker.key && sudo chmod 600 broker.key ca.key
```

Seul `ca.crt` est à copier sur les postes clients (`mqtt.ca_file`) ; `ca.key` reste sur le Raspberry Pi.

## 9. Sous le capot : les paquets MQTT

Le client (`todo_cli/mqtt.py`, environ 200 lignes) se connecte, publie en **QoS 0** et se déconnecte. Chaque paquet commence par
un octet « type + drapeaux », puis la **longueur restante** en entier de longueur variable : 7 bits par octet, le bit de poids
fort indiquant qu'un octet suit.

| Longueur | Octets |
|---|---|
| 0 | `00` |
| 127 | `7f` |
| 128 | `80 01` |
| 16 383 | `ff 7f` |
| 16 384 | `80 80 01` |

**CONNECT** (client `todo-4242-a1b2c3`, utilisateur `todo`, mot de passe `secret`) :

```text
10 2a                                     type 1 (CONNECT), drapeaux 0 ; 42 octets suivent
00 04 4d 51 54 54                         nom du protocole « MQTT » (longueur sur 2 octets, puis UTF-8)
04                                        niveau 4 = MQTT 3.1.1
c2                                        drapeaux : 1100 0010 = utilisateur, mot de passe, session propre
00 3c                                     keepalive : 60 s
00 10 74 6f 64 6f 2d 34 32 …              identifiant du client (16 octets)
00 04 74 6f 64 6f                         « todo »
00 06 73 65 63 72 65 74                   « secret » (en clair sur le réseau : d'où TLS)
```

Le broker répond **CONNACK** `20 02 00 00` : le dernier octet est le code de retour (0 = accepté, 4 = identifiants
incorrects, 5 = non autorisé).

**PUBLISH** retenu de `12` sur `todo/perso/stats/a_faire` :

```text
31 1c                                     type 3 (PUBLISH), drapeaux 0001 : DUP=0, QoS=00, RETAIN=1 ; 28 octets suivent
00 18 74 6f 64 6f 2f 70 65 72 73 6f …     topic (24 octets)
31 32                                     charge utile : « 12 » (en QoS 0, pas d'identifiant de paquet)
```

**DISCONNECT** : `e0 00`. En QoS 0 il n'y a aucun accusé de réception : todo envoie DISCONNECT puis attend que le broker ferme
la connexion, signe qu'il a lu tout ce qui précédait.

### S'abonner : SUBSCRIBE, SUBACK, PINGREQ

`todo mqtt watch --hex` affiche ces échanges. **SUBSCRIBE** du filtre `todo/#` en QoS 0 :

```text
82 0b                                     type 8 (SUBSCRIBE), drapeaux 0010 (imposés par la norme) ; 11 octets suivent
00 01                                     identifiant du paquet : 1 (le SUBACK reprendra le même)
00 06 74 6f 64 6f 2f 23                   filtre « todo/# »
00                                        QoS demandée : 0
```

Le broker répond **SUBACK** `90 03 00 01 00` : identifiant `00 01`, puis la QoS accordée pour chaque filtre (`00`), ou `80` si
l'abonnement est refusé (ACL : un compte qui n'a pas le droit de lire ces topics).

Les messages arrivent ensuite en **PUBLISH**, comme ceux que todo envoie. Le premier octet porte le drapeau RETAIN :

```text
31 1d 00 1a 74 6f 64 6f 2f …  31          31 = PUBLISH + RETAIN : message retenu, reçu parce qu'on vient de s'abonner
30 1d 00 1a 74 6f 64 6f 2f …  32          30 = PUBLISH sans RETAIN : message nouveau
31 b1 02 00 11 …                          longueur b1 02 = 0x31 + 2 × 128 = 305 octets : la longueur tient sur deux octets
```

**Keepalive.** CONNECT annonce un délai (`00 3c` = 60 s, réglage `[mqtt] keepalive`). Un broker qui ne reçoit rien d'un client
pendant 1,5 fois ce délai coupe la connexion. Un abonné qui ne fait qu'écouter n'envoie rien : `watch` envoie donc **PINGREQ**
`c0 00` quand il n'a rien envoyé depuis la moitié du délai, et le broker répond **PINGRESP** `d0 00`. Sans réponse dans
`[mqtt] timeout` secondes, la connexion est considérée comme perdue. Pour le voir : `TODO_MQTT_KEEPALIVE=4 todo mqtt watch --hex`.

### MQTT 5 : propriétés, codes de raison, QoS 1

MQTT 5 change peu de choses à la structure des paquets, mais il ajoute presque partout un **bloc de propriétés** : sa longueur
(entier de longueur variable), puis des couples (identifiant, valeur). Un bloc vide tient en un octet : `00`.

**CONNECT** en MQTT 5 (même client que plus haut) :

```text
10 2b 00 04 4d 51 54 54                   CONNECT ; « MQTT »
05                                        niveau 5 = MQTT 5 (au lieu de 04)
c2 00 3c                                  drapeaux et keepalive, inchangés
00                                        propriétés : aucune
00 10 74 6f 64 6f 2d …                    identifiant, utilisateur, mot de passe, inchangés
```

Le **CONNACK** porte lui aussi des propriétés : `20 09 00 00 06 22 00 0a 21 00 14` se lit « session absente, succès, 6 octets
de propriétés : `22 00 0a` alias de topic au plus 10, `21 00 14` au plus 20 messages QoS 1 en vol ». C'est ce que
`todo mqtt check` affiche.

**PUBLISH d'un événement**, QoS 1 avec durée de vie :

```text
32 32                                     PUBLISH, drapeaux 0010 : QoS 1 (pas de RETAIN) ; 50 octets suivent
00 11 74 6f 64 6f 2f … 61 64 64           topic « todo/p/events/add »
00 01                                     identifiant de paquet : 1 (en QoS 1 seulement)
1a                                        26 octets de propriétés :
   01 01                                     payload format indicator = 1 (texte UTF-8)
   02 00 00 a8 c0                            message expiry interval = 43 200 s (12 h)
   03 00 10 61 70 70 6c … 6e                 content type = « application/json »
7b 7d                                     charge : {}
```

Le broker répond **PUBACK** `40 02 00 01` (succès, identifiant 1). En MQTT 5, il peut ajouter un code de raison :
`40 03 00 01 10` veut dire « reçu, mais aucun abonné ne correspond » (0x10), ce qui reste un succès. Un code ≥ 0x80 est un
refus. Le journal de Mosquitto le montre : `Sending PUBACK to todo-… (m1, rc16)`. Au renvoi depuis la file, le premier octet
devient `3a` : le bit DUP (0x08) est levé.

**SUBSCRIBE** avec `--new-only` : `82 0c 00 01 00 00 06 74 6f 64 6f 2f 23 21`. Après l'identifiant (`00 01`), un bloc de
propriétés vide (`00`), le filtre, puis l'octet d'options `21` = `0010 0001` : QoS 1 (bits 0-1) et *retain handling* 2 (bits
4-5), « ne pas envoyer les messages retenus ».

Quand le broker coupe la session, MQTT 5 lui permet de dire pourquoi : il envoie un **DISCONNECT** avec un code de raison, par
exemple 0x8E (« session reprise par une autre connexion » : un autre client a pris le même identifiant). `todo mqtt watch`
affiche alors cette raison au lieu d'un simple « connexion perdue ».

La prochaine étape de la feuille de route (*Last Will*, écoute entrante) s'appuiera sur ces mêmes briques.
