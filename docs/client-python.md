# Client Python

`todo_cli.client.Client` est un petit client de l'API REST (module `todo_cli/client.py`), le même que celui de la TUI. Il
nécessite `requests` (`pip install "todo-cli[tui]"` ou `pip install requests`) ; le serveur (`todo serve`) doit tourner.

```python
from todo_cli.client import Client, ErreurClient, depuis_reglages

c = Client("http://127.0.0.1:8765", jeton)                 # ou depuis_reglages() : lit [client] url / token
c.sante()                                                  # {'ok': True, 'version': '…'}

tache, etag = c.ajouter({"titre": "Appeler Paul", "priorite": "high", "date_echeance": "demain", "tags": ["pro"]})
tache, etag = c.action(tache["id"], "postpone", {"to": "+3d", "note": "il est absent"}, etag=etag)
for t in c.taches(status="todo", tag="pro", sort="due"):
    print(t["titre"], t["date_echeance"])
```

Le constructeur est `Client(url, jeton, delai=15, session=None)` (`delai` : délai d'attente en secondes ; `session` : une
`requests.Session` à vous, pour un proxy ou un certificat). La fonction `depuis_reglages(url=None)` construit un client d'après la section `[client]`
(`url`, `token` — à défaut `[server] token` ou `TODO_SERVER_TOKEN` —, `timeout`) et les variables `TODO_CLIENT_*`. Toutes les méthodes acceptent `projet=` (par défaut : le projet courant du serveur).

| Méthode | Rend | Rôle |
|---|---|---|
| `sante()` | dict | version du serveur |
| `projets()` | dict | projets et projet courant (`["courant"]`) |
| `taches(projet=None, **filtres)` | liste de tâches | mêmes filtres que `todo list`, en paramètres : `status`, `tag`, `priority`, `search`, `sort`, `limit`… |
| `tache(id_, projet=None)` | `(tâche, etag)` | une tâche, avec son ETag |
| `agenda(projet=None, jours=7)` · `stats(projet=None)` | dict | agenda et statistiques |
| `vues()` · `vue(nom)` | liste · dict | vues enregistrées et résultat d'une vue |
| `boite(projet=None)` | liste de tâches | la boîte de capture, avec `age_jours` |
| `ajouter(champs, projet=None)` | `(tâche, etag)` | champs : `titre` (obligatoire), `description`, `priorite`, `date_echeance`, `recurrence`, `tags`, `apres`, `saisie_rapide` |
| `capturer(texte, projet=None, saisie_rapide=True, doublons=False)` | liste de tâches | une capture par ligne (une ligne indentée complète la précédente) ; liste vide si tout y était déjà |
| `trier(id_, projet=None, etag=None)` | `(tâche, etag)` | marque une capture comme triée (retire le tag de la boîte) |
| `modifier(id_, champs, projet=None, etag=None)` | `(tâche, etag)` | champs de `ajouter`, plus `ajouter_tags`, `retirer_tags` et `note` |
| `supprimer(id_, projet=None, etag=None)` | `None` | supprime la tâche |
| `action(id_, action, corps=None, projet=None, etag=None)` | `(tâche, etag)` | `done`, `undone`, `start`, `unstart`, `pause`, `resume`, `cancel`, `postpone`, `move` ; `corps` : `{"to": "+3d"}` (postpone, move : projet cible), `{"at": "09:00"}` (start), `{"note": "…"}` (toutes sauf move ; pour cancel : le motif) |
| `journal_temps(id_, projet=None)` | `dict` | estimation, reste, `passe_minutes`, journal `temps`, `reste_historique` (4.62.0) |
| `noter_temps(id_, duree, date=None, note=None, reste=None, projet=None, etag=None)` | `(tâche, etag)` | temps passé : `duree` en minutes (int) ou `"1h30"` ; `reste` saisit aussi le reste à faire |
| `supprimer_temps(id_, numero, projet=None, etag=None)` | `(tâche, etag)` | supprime l'entrée n° `numero` du journal |
| `saisir_reste(id_, reste, projet=None, etag=None)` | `(tâche, etag)` | reste à faire (minutes ou `"1h"`), gardé dans l'historique (burn-down) |
| `ajouter_etapes(id_, etapes, projet=None, etag=None)` | `(tâche, etag)` | une étape (`str`) ou plusieurs (liste) à la fin de la checklist ; 20 étapes au plus par tâche |
| `cocher_etape(id_, etape, …)` · `decocher_etape(id_, etape, …)` | `(tâche, etag)` | `etape` : numéro (1 = la première) ou identifiant stable (`"s3"`) |
| `modifier_etape(id_, etape, texte, …)` · `deplacer_etape(id_, etape, vers, …)` · `supprimer_etape(id_, etape, …)` | `(tâche, etag)` | texte, position (1 = en tête), suppression (les suivantes sont renumérotées) |

Les étapes sont aussi lisibles dans chaque tâche rendue : `tache["etapes"]` (`id`, `texte`, `fait`, `date_fait`) et
`tache["progression"]` (`{"faits": 2, "total": 5}`) ; `ajouter` accepte `etapes` (liste de textes), `taches(steps="open")` filtre
(`open`, `done`, `none`) et `action(id_, "done", {"force": True})` termine malgré des étapes à cocher.

**Modifications concurrentes.** Chaque lecture ou écriture d'une tâche rend son ETag. Passé en `etag=`, il est envoyé en
`If-Match` : si la tâche a changé entre-temps, le serveur refuse au lieu d'écraser. Sans `etag`, l'écriture est inconditionnelle.

**Erreurs.** Tout refus du serveur lève `ErreurClient`, avec `statut` (HTTP), `code` (`unknown_id`, `precondition_failed`,
`too_many_lines`…), `message` et, pour un conflit, `conflit` (`True`) et `etag` (l'ETag courant, pour relire puis réessayer) :

```python
try:
    c.modifier(t["id"], {"titre": "Nouveau titre"}, etag=etag)
except ErreurClient as e:
    if e.conflit:                                          # modifiée ailleurs : on relit et on réessaie
        t, etag = c.tache(t["id"])
    else:
        raise
```

Exemples complets, sur un vrai serveur, dans [`examples/api/`](../examples/api/) :

| Fichier | Contenu |
|---|---|
| `client_python.py` | visite du client : ajout, ETag, conflit 412, actions, filtres, boîte de capture, checklist, ménage final |
| `inbox_capturer.py` | capture dans la boîte depuis un script, **sans dépendance** (`urllib`) : texte en argument ou sur l'entrée standard |
| `inbox-curl.sh` | l'API `/inbox` à la main avec `curl` : capture simple et multiple, doublons, lecture, « trié » |

Voir aussi : la section « API REST » du [README](../README.md#api-rest) (routes, curl, OpenAPI) et `examples/api/`.
