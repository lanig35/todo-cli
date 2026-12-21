# Déploiement de l'API et de l'interface web

`todo serve` lance le serveur de **développement** de Flask : pratique pour essayer, pas pour un usage permanent (pas de
redémarrage automatique, pas de TLS, une seule adresse d'écoute, journaux sommaires). Ce guide décrit une installation durable
sur Debian/Ubuntu : **gunicorn** derrière un **proxy HTTPS**, lancé par **systemd**.

```
navigateur / curl / TUI ──HTTPS──► Caddy ou nginx ──HTTP local──► gunicorn (1 processus, N threads) ──► todo (CLI) ──► base DBM
```

Ce qui compte :

- **Un seul processus gunicorn** (`-w 1`) et plusieurs threads. Le serveur sérialise les écritures avec un verrou *de processus* et
  vérifie `If-Match` sous ce verrou ; avec plusieurs processus, deux écritures pourraient s'entrelacer entre la vérification et
  l'écriture. Le CLI garde de toute façon son propre verrou sur la base (pas de corruption), mais l'`ETag` ne serait plus
  garanti. Un seul processus suffit largement : chaque requête lance un `todo` en sous-processus.
- **Le proxy fait le HTTPS**, pas l'application : le jeton et le cookie de session ne doivent jamais circuler en clair.
- L'application n'écoute que sur `127.0.0.1` (ou une socket Unix) : seul le proxy est exposé.

## 1. Installation

```bash
sudo useradd --system --create-home --home-dir /var/lib/todo --shell /usr/sbin/nologin todo
sudo python3 -m venv /opt/todo
sudo /opt/todo/bin/pip install 'todo-cli[deploy]'      # Flask + gunicorn (depuis PyPI ou : pip install '/chemin/vers/todo-cli[deploy]')
sudo /opt/todo/bin/todo --version
```

La base vit dans `/var/lib/todo` (réglage `TODO_DB_DIR`), propriété de l'utilisateur `todo`.

## 2. Jeton et configuration

Générez un jeton long et gardez-le dans un fichier réservé à root (lu par systemd, jamais en argument de ligne de commande) :

```bash
sudo install -d -m 0750 /etc/todo
python3 -c 'import secrets; print("TODO_SERVER_TOKEN=" + secrets.token_urlsafe(32))' | sudo tee /etc/todo/todo.env >/dev/null
sudo tee -a /etc/todo/todo.env >/dev/null <<'EOT'
TODO_DB_DIR=/var/lib/todo
TODO_SERVER_PROXY=1
EOT
sudo chmod 0600 /etc/todo/todo.env
```

| Variable | Rôle |
|---|---|
| `TODO_SERVER_TOKEN` | jeton de l'API et mot de passe de l'interface web (obligatoire) |
| `TODO_DB_DIR` | dossier de la base |
| `TODO_SERVER_PROXY=1` | derrière un proxy HTTPS de confiance : lit `X-Forwarded-For/Proto/Host`, cookie de session « Secure » |
| `TODO_SERVER_WEB=0` | API seule (pas d'interface web) |
| `TODO_SERVER_TIMEOUT` | secondes accordées à une requête (30 par défaut) |
| `TODO_SERVER_MAX_BODY` | taille maximale d'un corps de requête (65536 octets) |

**N'activez `TODO_SERVER_PROXY=1` que derrière un proxy qui écrase les en-têtes `X-Forwarded-*` envoyés par les clients** (c'est
le cas des configurations ci-dessous) : sinon un client pourrait les falsifier. Changer le jeton déconnecte toutes les sessions web.

## 3. gunicorn

La fabrique `todo_cli.serveur:creer_application()` lit les réglages `[server]` et l'environnement :

```bash
/opt/todo/bin/gunicorn --workers 1 --threads 16 --timeout 60 --bind 127.0.0.1:8765 \
    --access-logfile - 'todo_cli.serveur:creer_application()'
```

- `--workers 1` : voir plus haut (indispensable).
- `--threads 16` : requêtes simultanées ; les lectures s'exécutent en parallèle, les écritures une par une (et voir *Flux de changements* ci-dessous : les flux longs occupent des threads).
  Depuis 4.49.0, l'interface web a en plus son propre pool de deux fils pour lancer en même temps les lectures d'une page : il ne compte pas dans `--threads`.
- `--timeout 60` : doit **dépasser** `TODO_SERVER_TIMEOUT` (30 s), sinon gunicorn tue le processus avant la réponse 504 propre.
- Socket Unix à la place d'un port : `--bind unix:/run/todo/todo.sock` (et `proxy_pass http://unix:/run/todo/todo.sock` côté nginx).

### Flux de changements : budget de threads

Le long polling (`GET /changes?feed=longpoll`) et les flux SSE (`feed=eventsource`, utilisés par la TUI et chaque onglet web ouvert sur la liste) **gardent un thread occupé**
tant qu'ils sont connectés. Deux réglages bornent leur nombre : `[server] changes_max_feeds` (4) et `changes_max_streams` (4) ; au-delà, 503 `too_many_feeds`
(la TUI et la page web continuent alors de fonctionner, sans mise à jour en direct). Pour que les requêtes ordinaires ne soient jamais affamées :

> `--threads` ≥ `changes_max_feeds` + `changes_max_streams` + 4

Avec les valeurs par défaut (4 + 4), c'est `--threads 12` au minimum : l'exemple `--threads 8` ci-dessus laisse **zéro** thread libre si les huit flux sont ouverts.
Préférez `--threads 16`, ou baissez les deux limites (une équipe de deux personnes n'a pas besoin de 8 flux). Les threads gunicorn (`gthread`) sont légers : les augmenter ne coûte presque rien.
Sans effet sur `--timeout` : en mode `gthread`, le délai de gunicorn surveille le processus, pas la durée d'une requête, et un flux SSE peut rester ouvert des heures.
Pour couper tous les flux d'un coup, il suffit de redémarrer le service (les clients se reconnectent seuls, avec `Last-Event-ID`).

## 4. Service systemd

`/etc/systemd/system/todo.service` :

```ini
[Unit]
Description=todo-cli : API REST et interface web
After=network.target

[Service]
User=todo
Group=todo
EnvironmentFile=/etc/todo/todo.env
WorkingDirectory=/var/lib/todo
ExecStart=/opt/todo/bin/gunicorn --workers 1 --threads 16 --timeout 60 \
    --bind 127.0.0.1:8765 --access-logfile - 'todo_cli.serveur:creer_application()'
Restart=on-failure
RestartSec=3

# Durcissement : le service ne peut écrire que dans sa base
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/todo
ProtectKernelTunables=true
ProtectControlGroups=true
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
LockPersonality=true

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now todo
systemctl status todo
journalctl -u todo -f                      # journaux (requêtes, erreurs)
curl -s http://127.0.0.1:8765/api/v1/health
```

**Hooks** : ils s'exécutent avec l'identité et le durcissement du service. Un script de hook doit être lisible par `todo`, et
ne peut écrire que dans `ReadWritePaths` (ajoutez-y d'autres dossiers si besoin). Les hooks et le webhook se configurent
dans le fichier de configuration de l'utilisateur `todo` (`/var/lib/todo/.config/todo/config.ini`) ou par `TODO_HOOKS_*` dans `todo.env`.

**Sans droits root** : un service utilisateur (`~/.config/systemd/user/todo.service`, sans `User=` ni durcissement système, puis
`systemctl --user enable --now todo` et `loginctl enable-linger $USER`) convient pour un usage personnel.

## 5. Proxy HTTPS

### Caddy (certificat Let's Encrypt automatique)

`/etc/caddy/Caddyfile` :

```
todo.example.org {
    request_body {
        max_size 64KB
    }
    reverse_proxy 127.0.0.1:8765 {
        flush_interval -1                 # pas de tampon : indispensable au flux SSE des changements
        transport http {
            response_header_timeout 60s
        }
    }
    header Strict-Transport-Security "max-age=31536000"
}
```

Caddy envoie `X-Forwarded-For/Proto/Host` et écrase ceux du client.

### nginx (+ certbot)

```nginx
server {
    listen 443 ssl http2;
    server_name todo.example.org;
    ssl_certificate     /etc/letsencrypt/live/todo.example.org/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/todo.example.org/privkey.pem;
    add_header Strict-Transport-Security "max-age=31536000" always;

    client_max_body_size 64k;

    # Freine les essais de jeton sur la page de connexion et l'API
    location = /login {
        limit_req zone=todo_login burst=5 nodelay;
        include /etc/nginx/snippets/todo-proxy.conf;
    }
    # Flux de changements (SSE de la TUI et de l'interface web, long polling) : sans tampon, connexion longue
    location ~ ^/(api/v1/changes|events)$ {
        include /etc/nginx/snippets/todo-proxy.conf;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_buffering off;
        proxy_read_timeout 75s;           # > changes_heartbeat (15 s) et > changes_max_wait (30 s)
    }
    location / {
        include /etc/nginx/snippets/todo-proxy.conf;
    }
}
```

Le serveur envoie déjà `X-Accel-Buffering: no` (nginx n'y met pas les réponses SSE en tampon même sans `proxy_buffering off`), mais le bloc ci-dessus rend l'intention explicite et fixe
le délai de lecture : un proxy qui coupe une connexion silencieuse plus vite que `changes_heartbeat` provoque des reconnexions en boucle (sans perte : `Last-Event-ID`).

`/etc/nginx/snippets/todo-proxy.conf` (et, dans le bloc `http {}` : `limit_req_zone $binary_remote_addr zone=todo_login:10m rate=10r/m;`) :

```nginx
proxy_pass http://127.0.0.1:8765;
proxy_set_header Host              $host;
proxy_set_header X-Forwarded-For   $remote_addr;
proxy_set_header X-Forwarded-Proto $scheme;
proxy_read_timeout 60s;
```

(`$remote_addr` et non `$proxy_add_x_forwarded_for` : on n'accepte pas la valeur envoyée par le client.)

Certificat : `sudo certbot --nginx -d todo.example.org`.

### Réduire la surface exposée

- **API seule, ou interface seule** : `TODO_SERVER_WEB=0` coupe l'interface web ; ou bien, côté proxy, ne publiez que `/api/` (ou
  que `/` hors `/api/`).
- **Pas d'Internet du tout** : laissez `127.0.0.1` et utilisez un tunnel SSH (`ssh -L 8765:127.0.0.1:8765 serveur`, puis
  `http://127.0.0.1:8765/` ou `todo tui`), WireGuard ou Tailscale. Aucun proxy ni certificat n'est alors nécessaire.
- **Pare-feu** : n'ouvrez que 443 (`sudo ufw allow 443/tcp`) ; le port 8765 reste local.

## 6. Vérifier l'installation

```bash
curl -s https://todo.example.org/api/v1/health                                   # {"ok":true,"version":"…"}
curl -s -o /dev/null -w '%{http_code}\n' https://todo.example.org/api/v1/tasks    # 401 : le jeton est exigé
curl -s -H "Authorization: Bearer $TODO_SERVER_TOKEN" https://todo.example.org/api/v1/tasks
curl -si https://todo.example.org/login | grep -i set-cookie                      # …; Secure; HttpOnly; SameSite=Lax
```

### Métriques pour Prometheus (4.75.0)

`GET /api/v1/metrics` rend les métriques du serveur au format texte de Prometheus : requêtes par méthode, **modèle** de route
(`/api/v1/tasks/<id_>`, jamais un identifiant) et code, durées, requêtes en cours, appels au CLI et leurs échecs, attente du
verrou d'écriture, authentifications refusées, connexions bloquées (avec la limitation Redis), flux de changements, webhook
entrant. Il faut un jeton : celui **de lecture** suffit et c'est celui à donner à Prometheus.

```bash
curl -s -H "Authorization: Bearer $TODO_SERVER_READ_TOKEN" https://todo.example.org/api/v1/metrics | head
```

Côté Prometheus, le jeton est lu dans un fichier (lisible par l'utilisateur `prometheus` seulement, jamais dans `prometheus.yml`) :

```yaml
scrape_configs:
  - job_name: todo
    metrics_path: /api/v1/metrics
    scheme: https                       # par le proxy ; http et 127.0.0.1:8765 si Prometheus tourne sur la même machine
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/todo_read_token
    static_configs:
      - targets: ["todo.example.org"]
```

- Le serveur n'écoute que sur `127.0.0.1` : un Prometheus installé sur **une autre machine** passe par le proxy HTTPS (ou un
  VPN) ; une règle du proxy peut réserver `/api/v1/metrics` à l'adresse de cette machine.
- Les compteurs sont en mémoire : ils repartent de zéro au redémarrage du serveur, ce que `rate()` et `increase()` gèrent.
  C'est aussi pour cela que gunicorn doit garder **un seul processus** (`-w 1`).
- `[metrics] enabled = false` (ou `TODO_METRICS_ENABLED=0`) coupe la route (404). Lu au démarrage.

### Écouteurs des connecteurs (4.76.0)

`amqp consume`, `amqp ai-worker`, `redis listen` et `mqtt listen` tiennent chacun un fichier
`<stockage>/compteurs/<connecteur>.json` (aucun texte de tâche) : le nombre de chacun de leurs événements (ceux de
`--format json`), l'heure du démarrage, un **signe de vie** au moins toutes les 30 s, et l'heure de l'arrêt propre. La même
route `/api/v1/metrics` les rend, sans jamais se connecter à un broker :

| Métrique | Sens |
|---|---|
| `todo_connector_enabled{connector}` | 1 si les réglages attendent l'écouteur (`[amqp] enabled`, `[redis] enabled`, MQTT configuré et activé) |
| `todo_connector_up{connector}` | 1 en marche, 0 arrêté proprement (Ctrl+C, SIGTERM, `--count`, `--seconds`) |
| `todo_connector_connected{connector}` | 1 connecté au broker, 0 en attente de reconnexion |
| `todo_connector_heartbeat_time_seconds{connector}` | dernier signe de vie (secondes Unix) |
| `todo_connector_start_time_seconds{connector}`, `todo_connector_stop_time_seconds{connector}` | dernier démarrage, dernier arrêt propre |
| `todo_connector_events_total{connector,event}` | événements : `created`, `rejected`, `retry`, `disconnected`, `capture`, `ai_done`… |

`connector` vaut `amqp_consume`, `amqp_ai_worker`, `redis_listen` ou `mqtt_listen`. Ce que l'on voit selon le cas :

- **connecteur non activé et jamais lancé** : aucune série, aucune alerte ;
- **activé mais écouteur jamais lancé** : `todo_connector_enabled` vaut 1 et il n'y a pas de signe de vie ;
- **écouteur arrêté ou planté** : le signe de vie vieillit. Un arrêt propre met `todo_connector_up` à 0 (« arrêté ») ; un
  plantage le laisse à 1 (« planté »). Les totaux restent dans le fichier d'un lancement à l'autre.

Une seule règle d'alerte couvre les deux derniers cas (à mettre en sourdine, ou désactiver le connecteur, pour un arrêt voulu) :

```yaml
- alert: TodoEcouteurSilencieux
  expr: todo_connector_enabled == 1 unless on(connector) (time() - todo_connector_heartbeat_time_seconds < 120)
  for: 1m
```

Les fichiers sont lus par `todo serve` : les écouteurs doivent utiliser **le même stockage** (`TODO_DB_DIR`), ce qui est déjà
le cas pour qu'ils créent des tâches. Un `amqp ai-worker` lancé sur une **autre machine** écrit son fichier là-bas : pour lui,
surveillez le nombre de consommateurs de la file `<préfixe>.ia` dans les métriques de RabbitMQ (0 consommateur avec des
demandes en attente = alerte). De même, des messages qui s'accumulent dans RabbitMQ ou dans les streams Redis se voient dans
les métriques des brokers eux-mêmes.

### Métriques métier (4.77.0)

`todo report metrics` lit **tous les projets** sur le disque, sans réseau, chacun sous un verrou partagé rendu aussitôt, et
donne de quoi tracer les tableaux de bord « Projets » et « IA » :

| Métrique | Sens |
|---|---|
| `todo_project_tasks{project,state,location}` | tâches par état (`todo`, `doing`, `paused`, `done`, `cancelled`), dans la liste ou l'archive |
| `todo_project_tasks_overdue{project}`, `todo_project_tasks_inbox{project}` | tâches ouvertes en retard, dans la boîte |
| `todo_project_estimate_seconds`, `todo_project_remaining_seconds`, `todo_project_tasks_without_remaining` | temps estimé et reste à faire des tâches ouvertes (burn-down), tâches estimées sans reste saisi |
| `todo_project_time_spent_seconds{project}` | temps passé saisi (`task log`), liste et archive |
| `todo_project_size_bytes`, `todo_project_backups`, `todo_project_last_backup_time_seconds`, `todo_project_last_change_sequence` | place, sauvegardes automatiques, activité |
| `todo_project_read_ok{project}` | 0 si le projet était verrouillé trop longtemps ou illisible (ses autres séries sont alors absentes) |
| `todo_storage_free_bytes`, `todo_storage_size_bytes` | disque du stockage |
| `todo_queue_pending{queue,project}` | événements webhook / MQTT en attente de renvoi |
| `todo_couchdb_last_push_time_seconds`, `todo_couchdb_pending_changes` | CouchDB (projets retenus), sans réseau |
| `todo_ai_requests_total`, `todo_ai_tokens_total{model,via,type}`, `todo_ai_request_duration_seconds_total`, `todo_ai_retries_total`, `todo_ai_failures_total{reason}`, `todo_ai_last_call_time_seconds`, `todo_ai_month_tokens`, `todo_ai_monthly_token_budget` | usage de l'IA (`compteurs/ia.json`) |

Aucun titre, tag ni identifiant de tâche : seulement les noms des projets. `todo serve` lance `todo report metrics` au plus
une fois toutes les 30 s (sous-processus) et ajoute ces séries à `/api/v1/metrics` ; `todo_business_metrics_up` vaut 0 si la
dernière lecture a échoué (les autres séries métier sont alors absentes plutôt que périmées) et
`todo_business_metrics_duration_seconds` donne sa durée. `[metrics] business = false` les retire.

Sans `todo serve`, le *textfile collector* de node_exporter fait le même travail :

```bash
# crontab de l'utilisateur todo, toutes les minutes ; écriture puis renommage pour ne jamais exposer un fichier à moitié écrit
* * * * * todo report metrics --format prometheus > /var/lib/node_exporter/todo.prom.$$ && mv /var/lib/node_exporter/todo.prom.$$ /var/lib/node_exporter/todo.prom
```

### Journal vers Loki (4.78.0)

Grafana Alloy, sur la machine de `todo serve`, envoie le journal à Loki. Deux cas :

- **journald** (cas du service systemd) : rien à changer dans todo. `loki.source.journal` lit les messages ; avec le paquet
  `python3-systemd`, les champs `TODO_COMMAND`, `TODO_EVENT`, `TODO_PROJECT`… sont structurés. Sans lui, le message est une
  ligne `commande clé=valeur…` que `stage.logfmt` sait découper.
- **fichier** (machine sans journald, conteneur) : `[log] target = file` et `[log] format = json`, une ligne JSON par
  message.

```alloy
loki.source.file "todo" {
  targets    = [{__path__ = "/var/log/todo/todo.log", job = "todo"}]   // la valeur de [log] file
  forward_to = [loki.process.todo.receiver]
}

loki.process "todo" {
  stage.json {
    expressions = {level = "level", command = "command", event = "event", project = "project", ts = "ts"}
  }
  stage.timestamp {
    source = "ts"
    format = "RFC3339"
  }
  stage.labels {                      // étiquettes bornées seulement : jamais `ids`, `reason` ou `titres`
    values = {level = "", command = "", event = ""}
  }
  forward_to = [loki.write.pi3.receiver]
}
```

`project` reste dans la ligne (filtre `| json | project="perso"` dans LogQL) plutôt qu'en étiquette, pour ne pas multiplier
les flux de Loki.

Installation de Prometheus, Loki, Grafana et Alloy : `docs/grafana.md`.

Coût estimé de l'IA : à calculer dans Grafana à partir de `todo_ai_tokens_total` et du prix par million de jetons de chaque
modèle (variables du tableau de bord), jamais dans todo.

## 7. Sauvegardes

Tout est dans `/var/lib/todo` : la base de chaque projet, ses sauvegardes automatiques (`backups/`), `attachments/`, les vues
(`views.json`) et la file du webhook. Chaque écriture de l'API fait déjà une sauvegarde interne et reste annulable avec `todo undo`
(`sudo -u todo env TODO_DB_DIR=/var/lib/todo /opt/todo/bin/todo undo`), mais ces sauvegardes sont sur le même disque : faites aussi
une copie extérieure. Pour qu'elle soit cohérente, arrêtez le service pendant la copie (quelques secondes) :

```bash
sudo systemctl stop todo
sudo tar czf /srv/sauvegardes/todo-$(date +%F).tgz -C /var/lib todo
sudo systemctl start todo
```

(à mettre dans une tâche cron ou un timer systemd quotidien). Si vous préférez ne pas interrompre le service, copiez seulement le
dossier `backups/`, constitué de copies déjà figées.

## 8. Mise à jour

```bash
sudo /opt/todo/bin/pip install -U 'todo-cli[deploy]'
sudo systemctl restart todo
curl -s http://127.0.0.1:8765/api/v1/health            # la version a changé
```

## 9. OpenAPI

L'API est décrite par `todo_cli/openapi.json` (OpenAPI 3.0), servie **sans jeton** sur `GET /api/v1/openapi.json` (le champ `servers` suit
l'hôte et le schéma vus par le serveur, y compris derrière un proxy avec `[server] proxy`).

**Swagger UI intégrée** : `https://todo.example.org/api/v1/docs` (page publique, comme le document). Cliquer sur « Authorize » et saisir
le jeton pour tester les routes (« Try it out »). Swagger UI vient de jsDelivr (version fixée, empreintes SRI) : si les postes clients n'ont
pas accès à Internet, servir plutôt `swagger-ui-dist` vous-même. Pas de réglage CSP à adapter côté proxy, sauf si vous en imposez une :
autoriser `cdn.jsdelivr.net` en `script-src` et `style-src`.

Autres usages :

```bash
curl -s https://todo.example.org/api/v1/openapi.json > openapi.json
# Documentation interactive (Swagger UI) en local, sans rien installer d'autre que Docker :
docker run --rm -p 8080:8080 -e SWAGGER_JSON=/spec/openapi.json -v "$PWD":/spec swaggerapi/swagger-ui
# Client dans un autre langage :
npx @openapitools/openapi-generator-cli generate -i openapi.json -g typescript-fetch -o client-ts
```

Postman, Insomnia, Bruno et Redoc l'importent directement. Les tests du projet vérifient que le document décrit exactement les
routes réelles et que les réponses respectent ses schémas.

## 10. Synchroniser plusieurs machines

`todo sync` fait de l'instance décrite ci-dessus la **machine de référence** : les autres machines (portable, poste de bureau, Raspberry…)
se synchronisent avec elle, en étoile. Les règles de fusion sont dans le README (« Synchronisation entre machines ») ; cette section
décrit la mise en place et l'exploitation.

### Prérequis

- **Versions** : toutes les machines en 4.5 ou plus (archive), 4.6 ou plus de préférence côté référence (correction de `--dry-run --create-project`).
  Le client refuse une référence trop ancienne avec un message clair.
- **Un nom par machine** : `[sync] machine = "portable"` (minuscules, chiffres, `-` et `_`). Sans réglage, un identifiant aléatoire est gardé dans
  `machine_id` ; il suffit, mais des noms lisibles rendent les rapports d'écrasement compréhensibles.
- **Horloges à l'heure** (NTP activé partout). L'horloge hybride tolère un décalage, mais une machine en **avance** gagne les conflits qu'elle
  ne devrait pas gagner (voir « Limites »).
- **Jeton** : celui de la référence (`TODO_SERVER_TOKEN`), donné aux clients dans `TODO_CLIENT_TOKEN` ou `[client] token` (fichier de
  configuration lisible par vous seul, jamais en argument). **HTTPS** dès que le trafic sort du réseau privé (section 5).
- **Réseau** : la référence doit écouter sur une interface joignable (`--host 0.0.0.0` sans proxy, sur un réseau de confiance) et son port
  doit passer le pare-feu (voir « Dépannage »).

### Première synchronisation

Faites une copie de la base de chaque côté avant de commencer (section 7 ; les écritures d'un pull restent aussi annulables par `todo undo`), puis, depuis le client :

```bash
export TODO_CLIENT_TOKEN=…
URL=https://todo.example.org
todo sync --pull --dry-run "$URL"                         # ce qui arriverait ici, sans rien modifier
todo sync --pull "$URL"                                   # la référence fait foi pour ce qu'elle a déjà
todo sync --push --create-project --dry-run "$URL"        # ce qui partirait vers la référence
todo sync --push --create-project "$URL"                  # crée le projet à la référence s'il y manque, puis envoie
```

Si les deux machines ont déjà des tâches, c'est normal : chaque tâche est comparée par identifiant, et deux tâches créées séparément restent deux tâches.

### Marche courante

| Besoin | Solution | Fichiers |
|---|---|---|
| modifications visibles en quelques secondes | `todo sync --follow` en service | `examples/sync/todo-sync.service` |
| pas de processus permanent, référence parfois injoignable | timer systemd toutes les 15 min | `todo-sync.timer` + `todo-sync-oneshot.service` |
| pas de systemd | cron avec `flock` | `examples/sync/crontab.txt` |

Surveillez avec `todo reminder check` (ligne « Dernière synchronisation », alerte au-delà de `[sync] stale_after` heures) et, pour un service,
`journalctl --user -u todo-sync -f`. Une coupure de la référence ne demande aucune intervention : le suivi reprend seul (essais espacés de 5 s
jusqu'à 5 min).

### Absences et reprise

- **Absence courte** : rien à faire, le prochain échange reprend au point de reprise.
- **Absence plus longue que le journal** (`[changes] max_entries` / `retention`, 410) : le client relit tout automatiquement. Les suppressions
  ne se perdent pas : elles voyagent par les **tombes**, conservées `[sync] tombstone_retention` mois (3 par défaut).
- **Absence plus longue que les tombes** : la suppression n'est plus transmise. La tâche reste chez la machine absente et revient à la référence
  dès qu'on la modifie là-bas. Avant de rebrancher une machine absente depuis plus longtemps que `tombstone_retention`, faites
  `todo sync --pull --dry-run` et relisez ce qu'elle a encore ; augmentez la durée (ou `0` = jamais purgées) si vos absences sont longues.
- **Base locale abîmée ou restaurée** : `todo sync --pull --full` relit tout ; `sync_<empreinte>.json` peut être supprimé sans perte (tout est relu).
- Après une restauration de la **référence** depuis une sauvegarde (`admin restore`, non couvert par le garde-fou), faites `todo sync --pull --full`
  sur chaque client avant tout envoi.

### Dépannage

| Symptôme | Cause probable | Vérification |
|---|---|---|
| délai dépassé, rien dans les journaux du serveur | pare-feu de la référence | `curl -v --max-time 5 URL/api/v1/health` depuis le client |
| `connection refused` | le serveur n'écoute que `127.0.0.1` | `ss -ltn` / `netstat -an` : il faut `0.0.0.0:PORT` |
| `curl` répond mais `todo` expire | variable de proxy (`HTTP_PROXY`, `HTTPS_PROXY` en majuscules : lues par `todo`, pas par `curl`) | `env \| grep -i proxy`, puis `NO_PROXY=adresse-de-la-référence` |
| 401 | jeton absent ou différent | `TODO_CLIENT_TOKEN`, ou `[client] token` |
| `le projet 'x' n'existe pas` | projet absent de la référence (ou renommé là-bas) | `--create-project`, ou `--remote-project NOM` |
| « référence trop ancienne » | référence avant 4.5 | mise à jour de la référence (section 8) |
| 503 sur le flux | trop de flux ouverts (budget de threads, section 3) | le suivi continue avec les vérifications périodiques |

**Windows** : ouvrir le port dans le pare-feu avec une règle entrante pour le profil réseau réellement utilisé
(`Get-NetConnectionProfile` : un réseau « Public » bloque tout par défaut), par exemple
`New-NetFirewallRule -DisplayName "todo serve" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow -Profile Private`. Une règle de blocage
sur `python.exe` (popup du pare-feu refusée) l'emporte sur toute règle d'autorisation.

### Limites

- Topologie en étoile uniquement ; un seul arbitre (la référence).
- La version la plus récente gagne **par tâche entière** ; seules les notes sont fusionnées. Chaque écrasement est signalé, avec une nuance :
  un `--pull --push` enchaîné qui garde la version locale annonce « gardée(s) » côté pull, mais ne nomme pas la version perdue à la référence
  (un `--push` seul la nomme).
- **Horloge en avance** : une machine dont l'horloge avance gagne les conflits tant que l'écart dure, même contre une modification réellement
  plus récente. Une horloge en retard ne fait jamais reculer une tâche (l'horloge hybride ne recule pas pour une même tâche).
- Renommage et suppression de projet, pièces jointes (fichiers) et `admin restore` ne sont pas propagés ni couverts ; voir le README.

## 11. Limites à connaître

- Flux de changements : un thread par flux ouvert (voir *budget de threads* ci-dessus) ; le journal (`changes.jsonl`, un par projet) est borné par `[changes] max_entries` et `retention` : un client absent plus longtemps
  reçoit 410 et doit relire toutes les tâches.
- Pas de TLS dans l'application, pas de limitation de débit intégrée (voir `limit_req` ci-dessus) : c'est le rôle du proxy.
- Un seul processus gunicorn (voir plus haut) ; chaque requête lance un sous-processus Python (quelques dizaines de ms) : adapté
  à un usage personnel ou d'équipe réduite, pas à une charge importante.
- Un seul jeton partagé (pas de comptes ni de rôles).
- L'interface web n'a besoin d'aucun accès à Internet : Bootstrap et les polices (Atkinson Hyperlegible) sont servis par `todo serve`
  lui-même (`static/vendor/`, depuis 4.37.0), avec un cache d'un an (dossiers versionnés). Seule la page Swagger UI de l'API (`/api/v1/docs`)
  vient encore de jsDelivr.
