# Supervision avec Grafana

Ce guide installe la supervision de todo-cli : **Prometheus** (métriques), **Loki** (journal) et **Grafana** (tableaux de
bord) sur un Raspberry Pi dédié, et **Grafana Alloy** sur la machine de `todo serve`. Les métriques exposées par todo sont
décrites dans `docs/deploiement.md`, section 6.

```
Pi 4 (todo serve)                                        Pi 3 B+ de supervision (192.168.1.27)
┌─────────────────────────────────────────┐              ┌──────────────────────────────────────────────┐
│ todo serve 127.0.0.1:8765               │              │ Prometheus :9090 (15 jours)  ◄── node :9100   │
│   GET /api/v1/metrics ◄── Alloy ────────┼─ remote ────►│                                              │
│ journald (todo, todo*.service) ◄── Alloy┼─ write/push ►│ Loki :3100 (7 jours)                         │
│ machine (exportateur unix)  ◄── Alloy   │              │ Grafana :3000 ──► Prometheus, Loki           │
└─────────────────────────────────────────┘              └──────────────────────────────────────────────┘
```

Pourquoi Alloy **pousse** au lieu que Prometheus vienne collecter : `todo serve` n'écoute que sur `127.0.0.1` du Pi 4
(seul le proxy HTTPS est exposé), et le jeton de lecture reste sur le Pi 4. Prometheus reçoit les séries par *remote
write* (`--web.enable-remote-write-receiver`) ; il ne collecte lui-même que le Pi 3.

## 1. Le Pi de supervision

- **Raspberry Pi 3 Model B+** (1 Go), **Raspberry Pi OS 64 bits Lite** (Raspberry Pi Imager : « Raspberry Pi OS (other) »
  → « Lite (64-bit) » ; activer SSH dans les réglages de l'image). Le 64 bits est nécessaire : Prometheus et Grafana ne
  publient plus de version 32 bits récente pour ce Pi. Raspberry Pi OS « Bookworm » (Debian 12) ou « Trixie » (Debian 13)
  conviennent tous deux ; ce qui compte est `dpkg --print-architecture` = **`arm64`** (`uname -m` ne suffit pas : un
  système 32 bits peut tourner sur un noyau 64 bits).
- **Adresse fixe 192.168.1.27** : par une réservation DHCP sur la box (le plus simple), ou avec NetworkManager :
  `sudo nmcli con mod "Wired connection 1" ipv4.method manual ipv4.addresses 192.168.1.27/24 ipv4.gateway 192.168.1.1 ipv4.dns 192.168.1.1`.
- **Ethernet filaire** plutôt que le Wi-Fi, et un boîtier ventilé.
- **Données sur un support USB** (clé ou SSD), pour ménager la carte SD : Prometheus et Loki écrivent sans arrêt. Formaté en
  **ext4** (pas en vfat : ni droits ni liens, l'installation refuse) :

```bash
lsblk                                         # repérer le support, par exemple /dev/sda1
sudo mkfs.ext4 -L supervision /dev/sda1       # EFFACE le support
sudo mkdir -p /mnt/supervision
echo 'LABEL=supervision /mnt/supervision ext4 defaults,noatime,nofail 0 2' | sudo tee -a /etc/fstab
sudo mount -a && findmnt /mnt/supervision
```

## 2. Installer Prometheus, Loki et Grafana (Pi 3)

```bash
git clone https://github.com/lanig35/todo-cli.git && cd todo-cli/examples/grafana/pi-supervision
sudo DONNEES=/mnt/supervision ./installer.sh
```

Le script (relançable) :

- installe **Prometheus 3.13.5** (version LTS, maintenue jusqu'au 2027-07-31) depuis l'archive officielle, dont il vérifie
  la somme SHA-256 ; **Loki** et **Grafana** depuis le dépôt APT de Grafana ; **prometheus-node-exporter** depuis Debian ;
- copie les configurations : `/etc/prometheus/prometheus.yml`, `/etc/loki/config.yml`,
  `/etc/grafana/provisioning/datasources/todo.yaml` (sources Prometheus et Loki), quelques réglages de Grafana dans
  `/etc/default/grafana-server`. Un fichier remplacé est gardé en `.avant-<date>` ;
- vérifie la configuration (`promtool check config`, `loki -verify-config`), démarre les services et attend qu'ils
  répondent.

| Service | Port | Rétention | Mémoire visée |
|---|---|---|---|
| Prometheus | 9090 | 15 jours ou 8 Go | 400 Mio (`GOMEMLIMIT`) |
| Loki | 3100 | 7 jours | ≈ 150 Mio |
| Grafana | 3000 | — (SQLite) | ≈ 150 Mio |
| node exporter | 9100 | — | ≈ 15 Mio |

Grafana : `http://192.168.1.27:3000`, `admin` / `admin` au premier passage, mot de passe à changer aussitôt.

## 3. Les tableaux de bord et les alertes

`installer.sh` charge cinq tableaux dans le dossier **todo** de Grafana (menu *Dashboards*). Chacun a la variable
**Machine** (`instance`) ; « Projets » et « Exploitation » ont aussi **Projet** (multi-sélection) ; le menu *Tableaux de
todo* en haut passe de l'un à l'autre en gardant la période et les variables.

| Tableau | Ce qu'il montre |
|---|---|
| **todo — Service** | serveur joignable, version, démarré depuis, requêtes / s, erreurs 5xx, latence p95 ; requêtes par route, erreurs par code, latence p50/p95/p99, requêtes en cours et flux de changements ; durée des appels au CLI par commande, attente du verrou d'écriture, échecs du CLI ; authentifications refusées, adresses bloquées, webhook entrant |
| **todo — Projets** | tâches ouvertes, en cours, en retard, dans la boîte, reste à faire, temps passé ; tableau par projet ; tâches ouvertes par état, terminées par jour, burn-down (reste à faire face à l'estimé), rythme des modifications, archive |
| **todo — Connecteurs** | écouteurs (attendu, en marche, connecté, âge du signe de vie), écouteurs silencieux, événements en attente de renvoi ; événements des écouteurs, files d'envoi ; RabbitMQ (messages prêts, non acquittés, consommateurs des files `todo.*`) et Redis (mémoire, clients, streams), vides tant que ces sources ne sont pas collectées |
| **todo — IA** | jetons du mois, part du budget, coût estimé (24 h et période), échecs, dernier appel ; appels par jour et par modèle, jetons par type, durée moyenne, échecs par raison, tentatives ; lignes du journal sur l'IA |
| **todo — Exploitation** | âge de la plus ancienne dernière sauvegarde, dernier envoi CouchDB, place libre, lecture des métriques métier ; projets illisibles, durée de lecture, taille des projets ; processeur, mémoire et température des deux Pi ; avertissements, erreurs et exceptions du journal |

Le **coût estimé** de l'IA utilise les quatre prix en dollars par million de jetons, réglables en haut du tableau « IA »
(entrée, sortie, écriture et lecture du cache ; valeurs par défaut à remplacer par le tarif du modèle utilisé). Un seul
tarif vaut pour tous les modèles : avec plusieurs modèles de prix différents, le coût est approché.

Les tableaux se modifient **dans le dépôt**, pas dans Grafana (une modification faite dans l'interface serait perdue) :
éditer `examples/grafana/generer_tableaux.py`, lancer `python3 examples/grafana/generer_tableaux.py`, puis relancer
`installer.sh` (ou copier les JSON dans `/etc/grafana/dashboards/todo/` : Grafana les relit en une minute). Pour essayer
une idée dans l'interface : *Save as* sous un autre nom, hors du dossier todo.

### Alertes par courriel

`installer.sh` charge 15 règles d'alerte (dossier todo, menu *Alerting*), évaluées chaque minute par Grafana. Elles
partent par courriel, avec **le même serveur SMTP que `rappel-courriel.sh`** :

```bash
sudo ./configurer-courriel.sh      # dans examples/grafana/pi-supervision ; valeurs proposées lues dans ~/.msmtprc
```

Le script demande le serveur, le port, le compte, l'expéditeur, le destinataire et le mot de passe SMTP (saisie
masquée). msmtp ne peut pas servir tel quel : Grafana parle SMTP lui-même, et `passwordeval` de `~/.msmtprc` ne lui est
pas lisible. Le mot de passe va dans `/etc/grafana/smtp-password` (640, `root:grafana`), lu par Grafana avec
`$__file{…}` ; le reste dans `/etc/default/grafana-server`. Le point de contact `todo-courriel` n'est installé qu'à ce
moment-là (sans adresse, Grafana refuserait de démarrer). Essai : *Alerting → Contact points → todo-courriel → Test*.

| Gravité | Courriel répété tant que l'alerte dure | Règles |
|---|---|---|
| `critique` | toutes les heures | todo serve injoignable (ou Alloy arrêté), écouteur silencieux, place faible pour todo, disque presque plein, composant de supervision arrêté |
| `avertissement` | toutes les 4 h | erreurs 5xx, latence p95 > 2 s, accès refusés en nombre, événements en attente de renvoi, métriques métier illisibles, projet illisible, envoi CouchDB de plus de 24 h, échecs de l'IA, température > 75 °C |
| `info` | une fois par jour | budget IA consommé à plus de 80 % |

Un second courriel part quand l'alerte est résolue. Une alerte voulue (écouteur arrêté exprès…) se met en sourdine dans
*Alerting → Silences*. Les règles se modifient dans `examples/grafana/generer_alertes.py`, puis
`python3 examples/grafana/generer_alertes.py` et `installer.sh`, comme les tableaux.

## 4. Le jeton de lecture de todo (Pi 4)

Alloy lit `/api/v1/metrics` avec le **jeton de lecture** (`[server] read_token`, qui ne permet aucune écriture). S'il
n'existe pas encore :

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'      # un jeton
todo config set server.read_token '<le jeton>'                    # puis redémarrer todo serve
curl -s -H "Authorization: Bearer <le jeton>" http://127.0.0.1:8765/api/v1/metrics | head -5
```

Avec le service systemd de `docs/deploiement.md`, mettez-le plutôt dans le fichier d'environnement du service
(`TODO_SERVER_READ_TOKEN=…`), réservé à root.

## 5. Installer Alloy (Pi 4)

```bash
cd todo-cli/examples/grafana/pi-todo
sudo SUPERVISION=192.168.1.27 ./installer-alloy.sh       # demande le jeton de lecture (saisie masquée)
```

Le script installe le paquet `alloy` (dépôt APT de Grafana), range le jeton dans `/etc/alloy/todo-read-token` (600,
utilisateur `alloy`), copie `config.alloy`, met `SUPERVISION=192.168.1.27` dans `/etc/default/alloy`, limite l'interface
d'Alloy à `127.0.0.1:12345`, ajoute `alloy` au groupe `systemd-journal`, puis vérifie que Prometheus et Loki du Pi 3
répondent.

`config.alloy` envoie :

| Quoi | Job / étiquettes | Fréquence |
|---|---|---|
| `GET /api/v1/metrics` de todo (HTTP, CLI, connecteurs, métier, IA) | `job="todo"`, `instance="pi4"` | 30 s |
| Machine (processeur, mémoire, disque, réseau, température) | `job="node"`, `instance="pi4"` | 30 s |
| Journal : CLI (`SYSLOG_IDENTIFIER=todo`) et services `todo*.service` | `job="todo"`, `unit`, `level`, `command` | continu |

Les autres messages de la machine restent dans journald. Les étiquettes de Loki sont bornées (jamais un identifiant de
tâche ni un nom de projet) : filtrez le reste dans la ligne, par exemple `{job="todo"} |= "project=perso"`.

## 6. Vérifier

Dans Grafana, **Explore** :

| Source | Requête | Attendu |
|---|---|---|
| Prometheus | `up` | `job="todo"`, `job="node"` (pi3 et pi4), `prometheus`, `loki`, `grafana` à 1 |
| Prometheus | `todo_build_info` | la version de todo |
| Prometheus | `sum by (project) (todo_project_tasks{location="list"})` | les tâches de chaque projet |
| Prometheus | `todo_business_metrics_duration_seconds` | durée de lecture de tous les projets sur le Pi 4 |
| Loki | `{job="todo"}`, puis `{job="todo", command="add"}` | les messages de todo (une commande `todo add` doit apparaître) |

Sans résultat : `journalctl -u alloy -n 50` sur le Pi 4 (jeton refusé = 401 ; Pi 3 injoignable = « connection
refused »), interface d'Alloy par `ssh -L 12345:127.0.0.1:12345 pi@<pi4>` puis `http://127.0.0.1:12345`.

## 7. Sources facultatives

- **RabbitMQ** (serveur Windows 192.168.1.16) : `rabbitmq-plugins enable rabbitmq_prometheus` (greffon livré avec 3.8.0),
  pare-feu Windows ouvert sur **15692** pour 192.168.1.27 seulement, puis décommenter les deux jobs `rabbitmq` de
  `/etc/prometheus/prometheus.yml` et `curl -X POST http://127.0.0.1:9090/-/reload`. Le nombre de consommateurs de la file
  `todo.ia` (`/metrics/per-object`) dit si un `amqp ai-worker` distant tourne.
- **Redis** (Pi 4) : l'exportateur embarqué dans Alloy est prêt mais commenté dans `config.alloy`. Il lui faut un compte ACL
  `metrics` en lecture seule (commandes `INFO`, `XINFO`… et aucune donnée lisible), à définir et essayer d'abord sur un
  Redis local : un compte trop strict fait échouer l'exportateur sans bruit. Ce sera fait avec les tableaux de bord.

## 8. Essai sur un PC avec Docker

Pour tout essayer avant le Pi (Linux, Docker Compose v2, `todo serve` lancé sur le PC) :

```bash
cd examples/grafana/docker
./preparer.sh               # mêmes fichiers que sur le Pi, demande le jeton de lecture
docker compose up -d
```

`compose.yaml` lance Prometheus, Loki, Grafana et Alloy avec les mêmes versions que sur le Pi (Grafana en `latest` : à
fixer pour un usage durable). Grafana sur `http://127.0.0.1:3000`. Tous les conteneurs sont sur le réseau de l'hôte : les adresses sont celles du Pi.
`docker compose down -v` efface tout (volumes compris).

## 9. Sécurité, entretien

- **Ports ouverts sur le réseau local, sans authentification** : 9090 (Prometheus, y compris l'écriture *remote write*),
  3100 (Loki), 9100. Sur un réseau domestique, c'est l'usage courant ; pour les limiter au Pi 4 (Grafana reste ouvert) :

```bash
sudo apt install nftables
sudo tee /etc/nftables.conf >/dev/null <<'EOF'
#!/usr/sbin/nft -f
flush ruleset
table inet filtre {
  chain entree {
    type filter hook input priority 0; policy accept;
    iif lo accept
    tcp dport { 9090, 3100, 9100 } ip saddr != <adresse du Pi 4> drop
  }
}
EOF
sudo systemctl enable --now nftables
```

- **Mises à jour** : `sudo apt upgrade` pour Loki, Grafana, Alloy ; Prometheus en changeant `PROMETHEUS_VERSION` et
  `PROMETHEUS_SHA256` dans `installer.sh` (sommes dans `sha256sums.txt` de la version), puis en relançant le script.
- **Sauvegarde** : seul Grafana a quelque chose à garder (`$DONNEES/grafana/grafana.db` : utilisateurs, réglages ; les
  tableaux de bord seront dans le dépôt). Les métriques et le journal se reconstituent.
- **Place** : `du -sh /mnt/supervision/*` ; Prometheus s'arrête à 8 Go (`--storage.tsdb.retention.size`).
