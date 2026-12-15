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
| `state` | non | `open` (défaut) ou `closed`. |
| `url` | non | Adresse de l'élément (http ou https), écrite dans la description à la création. |
| `tags` | non | Liste de tags (20 au plus) ; mis en minuscules, virgules remplacées par des espaces. |
| `description` | non | Texte écrit dans la description, à la création seulement (4 000 caractères au plus). |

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
| `id` inconnu, `closed` | rien (un premier passage sur tout l'historique ne crée pas des dizaines de tâches terminées) ; créée plus tard si l'élément est rouvert | `ignored`, `reason: closed` |
| `id` connu, `updated` pas plus récent | rien | `unchanged` |
| `id` connu, `updated` plus récent | ses **changements** sont appliqués (voir ci-dessous) | `updated` ou `unchanged` |
| tâche supprimée à la main | rien, **jamais recréée** | `ignored`, `reason: deleted` |

Changements appliqués, chacun **seulement s'il a changé chez la source** depuis l'envoi précédent :

- titre modifié → `task edit --title` (`changes: title`) ;
- tags ajoutés ou retirés → `--add-tag` / `--remove-tag` (`tags_added`, `tags_removed`) ; les tags ajoutés à la main dans todo
  restent ;
- `open` → `closed` : tâche terminée (`done --force` : la fermeture fait foi, même s'il reste des étapes) (`done`) ;
- `closed` → `open` : tâche rouverte (`reopened`), sortie de l'archive d'abord si elle y était (`restored`).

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
