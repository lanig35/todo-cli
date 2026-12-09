# MQTT : l'état des projets sur un broker Mosquitto

Depuis la 4.25.0, todo-cli peut publier l'état de chaque projet (compteurs, prochaine tâche) sur un broker MQTT de votre réseau,
par exemple un Mosquitto sur un Raspberry Pi. Un tableau de bord (Home Assistant, Node-RED, MQTT Explorer, une application sur le
téléphone) s'y abonne et affiche toujours la situation à jour.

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
| `todo/<projet>/etat` | `{"a_faire": 12, …}` | tout cela en un document JSON, avec `projet` et `maj` (date de publication) |

**Retenu** veut dire que le broker garde le dernier message de chaque topic et le donne aussitôt à tout nouvel abonné : un
tableau de bord qui démarre n'attend pas la prochaine modification pour s'afficher. Une **charge vide** publiée en retenu
**efface** le message gardé : s'il n'y a pas de prochaine tâche, `prochaine/id` disparaît du broker au lieu de valoir `""`.

## 1. Installer Mosquitto sur le Raspberry Pi

```bash
sudo apt install mosquitto mosquitto-clients
```

Depuis la version 2.0, Mosquitto n'écoute que sur `localhost` et refuse les clients anonymes tant qu'aucun `listener` n'est
déclaré. Créez `/etc/mosquitto/conf.d/reseau.conf` :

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
todo mqtt check                                    # ✅ Connexion acceptée par raspberrypi.local:1883, utilisateur « todo ».
todo mqtt publish                                  # publie tout de suite l'état du projet courant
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
```

```text
 ─── 👀 todo/# · raspberrypi.local:1883 ───
  Les messages retenus arrivent d'abord, puis les nouveaux. Ctrl+C pour arrêter.
  20:58:58  retenu   todo/perso/stats/a_faire  1
  20:58:58  retenu   todo/perso/prochaine/titre  Appeler Paul
  …
  20:59:00  nouveau  todo/perso/stats/a_faire  2
```

**Retenu ou nouveau ?** À l'abonnement, le broker envoie d'abord le message gardé de chaque topic qui correspond au filtre, avec
le drapeau RETAIN à 1 : c'est l'état connu, pas un événement. Les messages publiés ensuite arrivent avec RETAIN à 0, même s'ils
ont été publiés en retenu : en MQTT 3.1.1, le broker remet ce drapeau à 0 pour un abonné déjà présent. Une charge vide montre
qu'un message retenu vient d'être effacé.

Ou avec les outils de Mosquitto, depuis n'importe quelle machine du réseau :

```bash
mosquitto_sub -h raspberrypi.local -u telephone -P '…' -t 'todo/#' -v
```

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

## 5. Après minuit : republier par cron

Les compteurs « en retard » et « aujourd'hui » changent au changement de jour sans qu'aucune commande ne modifie la base. Une
ligne de crontab les tient à jour :

```cron
5 0 * * *   todo mqtt publish --all-projects --format plain >/dev/null
```

## 6. Projets renommés ou supprimés

`project rename` efface les topics de l'ancien nom et publie ceux du nouveau ; `project delete` efface ceux du projet supprimé.
Si le broker était injoignable à ce moment-là, les messages retenus restent : `todo mqtt clear --name ancien-nom` les retire.

## 7. TLS (facultatif)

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

## 8. Sous le capot : les paquets MQTT 3.1.1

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

Les étapes suivantes (QoS 1 avec PUBACK, *Last Will*, écoute entrante) sont décrites dans la feuille de route du projet.
