# Webhook entrant : recopier des éléments externes dans un projet

`POST /api/v1/hooks/<source>` (depuis 4.55.0) recopie dans un projet l'**état** d'éléments venus d'ailleurs : issues
GitHub, alertes de Home Assistant, articles d'un flux, sorties d'un script maison. Rien n'y est propre à une source : celle-ci
envoie un état dans un **format neutre**, et todo l'applique.

Le cas qui a motivé cette route : répliquer les issues d'un dépôt GitHub dans un projet todo, **sans ouvrir à Internet** la
machine qui exécute `todo serve`. Un script interroge GitHub avec `gh` à intervalle régulier (timer systemd ou cron) et pousse
chaque issue modifiée au webhook, en local. todo n'a besoin ni d'un jeton GitHub ni d'une commande propre à GitHub.

## 1. Réglages

```ini
[inbound]
sources = github=todo-dev, maison=perso    # source=projet ; vide = route désactivée (404)
secret =                                   # secret commun, facultatif (TODO_INBOUND_SECRET)
```

- **Nom d'une source** : minuscules, chiffres, `-` et `_`, 20 caractères au plus, commence par une lettre. Il sert dans
  l'adresse (`/api/v1/hooks/github`), en tag sur les tâches créées, et dans l'historique (`add (via github)`).
- **Secret** : `TODO_INBOUND_SECRET_<SOURCE>` (majuscules, `-` devient `_` : `TODO_INBOUND_SECRET_GITHUB`) donne un secret
  propre à une source ; sinon `[inbound] secret`, commun à toutes. **Sans secret, la source est refusée** (503 `no_secret`) :
  une source non signée n'est jamais acceptée. `config show` masque `[inbound] secret`.
- Le projet doit exister (`todo project create todo-dev`) ; sinon 404 `unknown_project`.
- **Changer `[inbound]` sans redémarrer** (depuis 4.56.0) : `todo serve` relit le fichier de configuration quand il a changé,
  à la requête suivante du webhook. Les variables d'environnement (`TODO_INBOUND_SOURCES`, `TODO_INBOUND_SECRET_…`), elles,
  ne sont lues qu'au démarrage du serveur : après les avoir changées, redémarrer `todo serve`.

Pour un service systemd, mettre le secret dans un fichier d'environnement lisible par le seul compte du service :

```ini
# /etc/todo/serve.env (chmod 600)
TODO_INBOUND_SECRET_GITHUB=…
```

```ini
# extrait de l'unité de todo serve
EnvironmentFile=/etc/todo/serve.env
```

## 2. La requête

```http
POST /api/v1/hooks/github
Content-Type: application/json
X-Todo-Signature: sha256=<HMAC-SHA256 hexadécimal du corps brut, avec le secret de la source>

{"id": "github:lanig35/todo-cli#145",
 "title": "#145 Le menu déborde",
 "state": "open",
 "url": "https://github.com/lanig35/todo-cli/issues/145",
 "tags": ["bug", "web"],
 "description": "Texte facultatif",
 "updated": "2026-12-15T19:40:00Z"}
```

| Champ | Obligatoire | Rôle |
|---|---|---|
| `id` | oui | Identifiant stable chez la source (200 caractères au plus). Préfixer par la source et le dépôt évite les collisions. |
| `title` | oui | Titre de la tâche (500 caractères au plus). |
| `updated` | oui | Date de dernière modification, ISO 8601 (`Z` accepté, sans fuseau = UTC). |
| `state` | non | `open` (défaut), `closed` (fermé, fait) ou `cancelled` (fermé **sans être fait**, 4.66.0 : la tâche est annulée au lieu d'être terminée). |
| `url` | non | Adresse de l'élément (http ou https), écrite dans la description à la création. |
| `tags` | non | Liste de tags (20 au plus) ; mis en minuscules, virgules remplacées par des espaces. |
| `description` | non | Texte écrit dans la description, à la création seulement (4 000 caractères au plus). |
| `started` | non | `true` : tâche démarrée ; `false` : démarrage annulé (« arrêtée ») ; absent : sans avis (depuis 4.58.0). |

Un champ inconnu est refusé (400), comme dans le reste de l'API. **Pas de jeton** : la signature le remplace, et le jeton de
l'API (qui ouvre tout) n'a pas à être confié au script.

Calcul de la signature en shell :

```bash
sig=$(printf %s "$corps" | openssl dgst -sha256 -hmac "$TODO_INBOUND_SECRET_GITHUB" -r | cut -d' ' -f1)
curl -sS -X POST http://127.0.0.1:8765/api/v1/hooks/github -H 'Content-Type: application/json' \
     -H "X-Todo-Signature: sha256=$sig" --data-binary "$corps"
```

En Python : `"sha256=" + hmac.new(secret.encode(), corps, hashlib.sha256).hexdigest()` (`corps` en octets, ceux qui partent).

## 3. Ce que todo en fait : un état, pas un événement

Un script qui interroge une source à intervalle régulier ne voit pas « l'issue a été fermée », il voit « l'issue est fermée ».
Le webhook **applique donc un état**, en le comparant au dernier état reçu pour le même `id` :

| Situation | Résultat | `action` |
|---|---|---|
| `id` inconnu, `open` | tâche créée dans la **liste** du projet (pas dans la boîte), tags reçus + nom de la source, adresse et description dans la description | `created` (201) |
| `id` inconnu, `closed` ou `cancelled` | rien (un premier passage sur tout l'historique ne crée pas des dizaines de tâches terminées) ; créée plus tard si l'élément est rouvert | `ignored`, `reason: closed` |
| `id` connu, `updated` pas plus récent | rien | `unchanged` |
| `id` connu, `updated` plus récent | ses **changements** sont appliqués (voir ci-dessous) | `updated` ou `unchanged` |
| tâche supprimée à la main | rien, **jamais recréée** | `ignored`, `reason: deleted` |

Changements appliqués, chacun **seulement s'il a changé chez la source** depuis l'envoi précédent :

- titre modifié → `task edit --title` (`changes: title`) ;
- tags ajoutés ou retirés → `--add-tag` / `--remove-tag` (`tags_added`, `tags_removed`) ; les tags ajoutés à la main dans todo
  restent ;
- `open` → `closed` : tâche terminée (`done --force` : la fermeture fait foi, même s'il reste des étapes) (`done`) ;
- `open` → `cancelled` : tâche annulée (`task cancel` ; `cancelled`) — elle ne bloque plus ses dépendantes et s'archive comme une terminée ;
- `closed` ou `cancelled` → `open` : tâche rouverte (`reopened`), sortie de l'archive d'abord si elle y était (`restored`) ;
- `started` passé à `true` : `task start` (`started`), sauf si la tâche est terminée ou déjà démarrée ; passé à `false` :
  `task unstart` (`stopped`), avant la fermeture s'il y en a une (la tâche terminée n'a plus de date de démarrage).
  `started` absent garde la dernière valeur connue ; un premier `false` après des envois sans `started` ne fait rien
  (todo ne sait pas qui a démarré la tâche). Une tâche rouverte alors que l'élément est `started: true` est redémarrée.

Conséquence voulue : **ce qui a été fait à la main n'est pas écrasé**. Une tâche terminée à la main alors que l'issue reste
ouverte n'est pas rouverte tant que l'issue ne change pas d'état ; un titre retouché dans todo n'est remplacé que si le titre
change chez la source. Une tâche terminée et archivée ne reçoit plus les changements de titre et de tags (ils sont ignorés),
seulement la réouverture ; ceux qui arrivent avec la réouverture sont appliqués après la sortie de l'archive.

**Renvoyer le même état ne fait rien** : un script peut tout renvoyer après une panne, ou recommencer un passage interrompu,
sans créer de doublon. Rejouer un vieux corps signé ne fait rien non plus (`updated` plus ancien).

Réponse :

```json
{"ok": true, "source": "github", "project": "todo-dev", "id": "github:lanig35/todo-cli#145",
 "action": "updated", "task": "4aed4815-…", "changes": ["title", "done"]}
```

## 4. Correspondances

todo garde, pour chaque projet, la correspondance élément → tâche et le dernier état reçu dans
`entrees_externes.json`, dans le dossier du projet (il suit le projet s'il est renommé). Changer le projet d'une source dans
`[inbound] sources` repart de zéro dans le nouveau projet. Effacer une entrée de ce fichier fait oublier l'élément : il sera
recréé à son prochain changement s'il est ouvert.

## 5. Ce qui passe par le CLI

Comme toute l'API, le webhook ne touche pas lui-même à la base : il lance `add`, `task edit`, `done`, `task undone`,
`archive restore`, `show` et `archive list`, sous le verrou d'écriture du serveur. Hooks (`before_add` compris), webhook
sortant, MQTT, compteurs Redis, journal, historique (`via` = nom de la source), sauvegardes et `todo undo` s'appliquent donc
comme pour une commande tapée. Le fichier des correspondances suppose un seul processus serveur (`gunicorn -w 1`, comme le
reste de `todo serve`).

## 6. Exposer ou non le serveur

Pour GitHub, le choix retenu est de **ne pas exposer** la machine : le script tourne à côté de `todo serve` et lui parle en
local. Un vrai webhook GitHub (GitHub qui appelle todo) demanderait d'exposer le serveur à Internet (tunnel) et de traduire le
JSON de GitHub dans le format neutre ; la logique d'application resterait la même.

## 7. Recopier les issues GitHub : `examples/hooks/github-issues.sh`

Le script d'exemple (4.56.0) tourne sur la machine de `todo serve`, à intervalle régulier :

1. il lit la date de son dernier passage réussi (`~/.local/state/todo/github-<propriétaire>-<nom>.since` ; aucune la
   première fois) ;
2. il demande à `gh` les issues modifiées depuis (`gh api --paginate "repos/…/issues?state=all&since=…"`) et les met au
   format neutre avec le jq intégré à `gh` : pull requests écartées (l'API `issues` les renvoie aussi), titre `#<numéro>
   <titre>`, labels en tags (20 au plus), texte de l'issue en description si `GITHUB_WITH_BODY=1` ;
3. il envoie chaque issue, signée (HMAC calculé par `python3`, le secret ne passe pas sur la ligne de commande) ;
4. si tout est passé, il enregistre l'heure du **début** du passage moins 5 minutes (écart d'horloge avec GitHub) comme
   prochaine date de reprise. Relire quelques issues deux fois ne coûte rien : todo ignore un état qu'il a déjà.

| Réponse de todo | Le script |
|---|---|
| 200 / 201 | compte l'issue (créée, mise à jour, inchangée, ignorée) |
| 400 / 422 (cette issue seulement : titre trop long…) | la signale et passe à la suivante ; la reprise avance |
| 401, 404, 503, 5xx, serveur injoignable | s'arrête avec le code 1 ; la reprise **n'avance pas**, le passage suivant recommence |

GitHub injoignable : code 1, la reprise n'avance pas non plus. Deux passages ne se chevauchent pas (`flock`).

**Réglages** (variables d'environnement ; fichier `github-issues.env` pour le service) : `GITHUB_REPO` (obligatoire),
`GITHUB_QUERY` (filtres de l'API GitHub, ajoutés à la requête : `assignee=lanig35`, `labels=bug`, `milestone=3`…),
`GITHUB_WITH_BODY`, `TODO_URL` (défaut `http://127.0.0.1:8765`), `TODO_HOOK_SOURCE` (défaut `github`), le secret
(`TODO_HOOK_SECRET`, sinon `TODO_INBOUND_SECRET_<SOURCE>`, la même variable que pour `todo serve`), `GITHUB_STATE_FILE`,
`GITHUB_CANCELLED_REASONS` (4.66.0 : raisons de fermeture GitHub qui **annulent** la tâche — défaut `not_planned,duplicate` ;
vide = toujours terminer ; une issue fermée « completed » termine toujours la tâche ; serveur todo ≥ 4.66.0, sinon `422`).
Options : `--dry-run` (affiche les corps, n'envoie rien, n'avance pas la reprise), `--full` (tout relire).

**Mise en place sur le Pi** (installation détaillée en tête de `github-issues.service`) :

```bash
todo project create todo-dev
todo config set inbound.sources github=todo-dev
# même secret pour todo serve (son fichier d'environnement) et pour le script (github-issues.env) :
openssl rand -hex 24
cp examples/hooks/github-issues.sh ~/.local/bin/ && chmod +x ~/.local/bin/github-issues.sh
cp examples/hooks/github-issues.{service,timer} ~/.config/systemd/user/
cp examples/hooks/github-issues.env.exemple ~/.config/todo/github-issues.env && chmod 600 ~/.config/todo/github-issues.env
systemctl --user daemon-reload && systemctl --user enable --now github-issues.timer
systemctl --user start github-issues && journalctl --user -u github-issues -n 20
```

`gh` doit être connecté pour le compte qui lance le service (`gh auth status`) ; si son jeton est dans un trousseau que le
service ne voit pas, mettre `GH_TOKEN=…` dans `github-issues.env`. Dépôt public : aucun droit particulier ; dépôt privé :
lecture des issues. Un passage sans changement coûte une requête à l'API GitHub (5 000 par heure pour un compte connecté).

### Avec un tableau GitHub Projects : la colonne démarre ou arrête la tâche (4.58.0)

Avec `GITHUB_PROJECT=<numéro du tableau>` (le numéro est dans l'adresse : `github.com/users/<compte>/projects/<numéro>`), le
script lit les **éléments du tableau** par l'API REST des projets, au lieu des issues du dépôt, et envoie `started` selon la
colonne :

| Colonne (champ `Status`) | `started` | Effet dans todo |
|---|---|---|
| In progress (`GITHUB_STARTED_STATUSES`) | `true` | tâche démarrée |
| toute autre : Backlog, Ready, In review, Done… | `false` | démarrage annulé (tâche « arrêtée ») |
| aucune colonne | absent | rien |

La fermeture de l'issue reste ce qui **termine** la tâche. Passer la carte en *Done* l'arrête seulement ; pour qu'elle soit
aussi terminée, activer dans le tableau le workflow « Auto-close issue » (une carte passée en Done ferme l'issue), ou fermer
l'issue.

- **Toutes les issues du tableau à chaque passage** : déplacer une carte ne change pas la date de l'issue, `since` ne
  verrait rien. todo n'applique que ce qui a changé (`updated` = la plus récente de la date de l'issue et de celle de
  l'élément du tableau). Seules les issues **présentes sur le tableau** sont recopiées : activer le workflow « Auto-add to
  project » du tableau pour y ajouter les nouvelles issues du dépôt. Les brouillons, les pull requests, les issues d'autres
  dépôts et les éléments archivés du tableau sont écartés.
- **Portée du jeton** : `read:project` en plus de `repo` (`gh auth refresh -s read:project`). Jeton fine-grained : « Projects :
  Read-only » (compte ou organisation) et « Issues : Read-only ».
- Réglages : `GITHUB_PROJECT_OWNER` (défaut : propriétaire du dépôt), `GITHUB_PROJECT_KIND` (`users` ou `orgs`),
  `GITHUB_STATUS_FIELD` (défaut `Status`), `GITHUB_STARTED_STATUSES` (défaut `In progress`, plusieurs séparés par des
  virgules, sans tenir compte des majuscules).
- Vérifier avant d'activer : `sh github-issues.sh --dry-run` avec `GITHUB_PROJECT` : une ligne par issue du tableau, avec
  `"started": true` pour celles de la colonne In progress. Puis déplacer une carte et relancer : sa date `updated` doit
  avoir avancé.

Même principe pour d'autres sources : un script qui sait lire la source (Gitea avec `tea` ou `curl`, un flux RSS, Home
Assistant) et pousse le même format à `/api/v1/hooks/<source>`, avec sa propre ligne dans `[inbound] sources`.
