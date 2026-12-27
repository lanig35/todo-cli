# Journal des changements

Le format suit [Keep a Changelog](https://keepachangelog.com/fr/1.1.0/) et le projet le
[versionnement sémantique](https://semver.org/lang/fr/).

## [4.88.0] - 2026-12-27

**TUI : texte enrichi dans la fiche, liens cliquables (OSC 8) et touche `o`.** Deuxième et dernière branche du texte enrichi.

### Ajouté

- TUI : la fiche affiche le **Markdown léger** (4.87.0) des descriptions, notes, étapes et notes du temps passé sans sa
  syntaxe — gras, italique (`A_ITALIC` si le terminal le sait), code en couleur, listes `•` / `1.` alignées, paragraphes,
  texte coupé aux espaces. Liens soulignés.
- TUI : **liens cliquables** dans les terminaux qui connaissent **OSC 8** : après chaque rafraîchissement de curses, les liens
  visibles sont réécrits entourés de la séquence (mêmes caractères et attributs ; `ESC 7` / `ESC 8` gardent l'état de curses),
  seulement quand ils ont changé. Le texte d'un `[lien](adresse)` mène à l'adresse. Réglage **`[tui] hyperlinks`** (`auto`, `on`,
  `off`) : `auto` les coupe sur la console Linux, `dumb`, `vt*` et GNU screen hors tmux.
- TUI : **`o`** dans la fiche — les liens (ceux de la ligne choisie d'abord ; un menu s'il y en a plusieurs) ; l'adresse est
  ouverte dans le navigateur s'il y a un affichage graphique (`open`, `xdg-open`, jamais un navigateur texte) et **copiée par
  OSC 52** dans tous les cas (marche par SSH si le terminal l'accepte).
- `texte_riche` : `envelopper()` (lignes d'écran coupées aux espaces, styles gardés), `morceaux_ligne()`. TUI : `LigneRiche`
  (une chaîne qui porte ses morceaux : les tests et le code qui ne lisent que le texte ne changent pas), `riche_tronque`,
  `liens_fiche`, `hyperliens_actifs`, `copier_presse_papiers`, `ouvrir_navigateur`.

### Modifié

- `texte_riche.lien_sur` refuse une adresse qui contient un caractère de contrôle (elle casserait une séquence du terminal).

## [4.87.0] - 2026-12-27

**Texte enrichi : Markdown léger, liens cliquables et barre d'édition dans le web ; notes sur plusieurs lignes.** Première
des deux branches (la TUI suit).

### Ajouté

- **`todo_cli/texte_riche.py`** : un Markdown léger, sans dépendance, pour les descriptions, notes, étapes, notes du temps
  passé et descriptions de projet — `**gras**`, `*italique*` / `_italique_` (pas au milieu d'un mot), `` `code` ``,
  `[texte](url)`, adresses nues (`https://…`, `www.…`), listes à puces et numérotées, paragraphes. Rendu HTML **sûr** : tout
  est échappé, un lien ne mène qu'à `http`, `https` ou `mailto`. `liens()` donne les liens d'un texte, `brut()` le texte sans
  sa syntaxe (pour la TUI). Le texte reste **stocké tel quel** (CLI, API, exports et synchronisation inchangés).
- Web : **description mise en forme** en haut de la fiche ; notes, notes du temps passé, descriptions de projet et archive
  mises en forme ; **liens cliquables** (nouvel onglet, `rel="noopener noreferrer nofollow"`) ; un bouton par lien d'étape.
- Web : **barre d'édition** des descriptions et des notes (Gras, Italique, Code, Lien, listes ; un deuxième clic enlève la
  mise en forme), onglet **Aperçu** (`POST /text/preview`, rendu par le serveur), raccourcis **Ctrl+B / Ctrl+I / Ctrl+E /
  Ctrl+K**, **Ctrl+Entrée** pour enregistrer, aussi dans le texte des étapes ; `Ctrl+Z` défait une mise en forme. Sans
  JavaScript, des zones de texte ordinaires.
- Web : chaque note a **Modifier** (date gardée, « modifiée le… ») et **Supprimer** (`POST /tasks/<id>/notes/<n>/edit` et
  `…/delete`), annulables par le message.
- Icône `lien`.

### Modifié

- **Notes sur plusieurs lignes, 2000 caractères au plus** (500 avant, sur une ligne) : les retours à la ligne sont gardés
  (espaces réduits dans chaque ligne, une seule ligne vide de suite), partout (CLI, API, web, TUI par l'éditeur, MCP
  d'exemple). `note list` aligne les lignes suivantes ; `plain` et `table` gardent une note par ligne (`⏎`). Schéma
  `NoteTexte` de `openapi.json` : `maxLength` 2000. Les anciennes notes ne changent pas.
- Web : la note se saisit dans une zone de plusieurs lignes (le raccourci `n` y mène toujours) ; le motif d'annulation
  accepte 2000 caractères.

## [4.86.0] - 2026-12-26

**TUI : sélection multiple et actions groupées ; API : `POST /api/v1/tasks/bulk`.** Cinquième et dernière branche des
améliorations de la TUI (plan tiré de kanban-rs/kanban).

### Ajouté

- **API : `POST /api/v1/tasks/bulk`** — une action sur plusieurs tâches, comme les actions groupées du web (4.38.0) :
  `{"action": …, "ids": […]}` ; actions `done`, `undone`, `start`, `unstart`, `pause`, `resume`, `cancel`, `remove`,
  `postpone` et `move` (avec `to`), `prio` (avec `prio`), `add_tag` / `remove_tag` (avec `tags`), `clear` (« c'est trié »).
  500 tâches au plus, doublons ignorés, préfixes acceptés. **Une seule commande du CLI**, donc un seul `POST /undo` (sauf
  `move`). Succès partiel : `200` dès qu'une tâche a été traitée, avec `count`, `failed` et `errors` ; sinon l'erreur, comme
  pour une seule tâche. Décrit dans `openapi.json` (schéma `LotDemande`) et le README.
- TUI : **`Espace`** coche la tâche choisie (`●` en début de ligne) et passe à la suivante, **`*`** coche toutes les tâches
  chargées (ou les décoche), **`Esc`** décoche tout ; `n cochées` dans la barre de titre.
- TUI : avec des tâches cochées, **`d` `s` `z` `C` `p` `m` `x` `v` `!` agissent sur toutes**, après confirmation (« Terminer 5
  tâches cochées ? ») ; `s` propose démarrer, suspendre ou reprendre, `!` la priorité, `p` la date, `m` le projet. Un seul
  appel au serveur : **`u` annule le tout** et le décrit (« action groupée : 5 tâches terminées »). Succès partiel : le message
  dit combien n'ont pas changé, et pourquoi.
- TUI : **`#`** ajoute ou retire un tag, aux tâches cochées, sinon à la tâche choisie.
- Une tâche que le filtre cache n'est plus cochée (après chaque relecture) : une action groupée ne touche jamais une tâche
  qu'on ne voit pas.
- Client : `lot`. Modèle : `cochees`, `basculer_cochee`, `tout_cocher`, `vider_cochees`, `ids_cochees`, `action_lot`,
  `ACTIONS_LOT`.

### Tests

- `tests/test_tui_selection.py` (17 tests, stables sur 3 lancers) : route `bulk` contre un vrai serveur (terminer puis un seul
  undo, valeurs `prio` / tags / date, démarrer, succès partiel, `clear`, huit refus) ; modèle (cocher, tout cocher, vider, tâche
  cachée par un filtre décochée, action groupée et sa description pour `u`, succès partiel) ; pseudo-terminal (tout cocher,
  décocher, cocher deux tâches, `d` confirmé, `u` qui rétablit les deux).

## [4.85.0] - 2026-12-26

**TUI : vues de la liste — groupée par échéance, tableau par état, panneau des filtres.** Quatrième branche des
améliorations de la TUI (plan tiré de kanban-rs/kanban). Aucun changement de l'API.

### Ajouté

- **`V` : liste groupée par échéance** — En retard, Aujourd'hui, Demain, Cette semaine, Plus tard, Sans échéance, chaque groupe
  avec son nombre de tâches ; la sélection saute les titres de groupe. Toute la liste est chargée (et non par blocs) pour que
  les groupes soient justes ; `V` de nouveau revient à la liste simple.
- **`b` : tableau par état** (même touche que le web) — une colonne par état, selon le filtre d'état : à faire, en cours,
  suspendues pour « à faire » ; terminées, annulées pour « terminées » ; les cinq pour « toutes ». `h` / `l` changent de
  colonne, `j` / `k` de tâche ; une colonne trop étroite fait défiler les colonnes autour de la colonne choisie. `<` / `>`
  passent la tâche dans la colonne voisine : démarrer, arrêter, suspendre, reprendre, terminer (suspendue → terminée) ; un
  passage qui n'existe pas est expliqué (« démarrez-la d'abord (s) »). `Entrée` ouvre la fiche, `Esc` y ramène au tableau.
  Les touches d'action de la liste (`d`, `s`, `z`, `C`, `p`, `m`, `x`, `e`, `u`…) agissent sur la tâche choisie ; priorité
  haute (`!`) et échéance dépassée (en rouge) se voient sur chaque carte.
- **`F` : panneau des filtres** — état, priorité, échéance (en retard, aujourd'hui, d'ici 7 jours, sans échéance),
  dépendances (bloquées, prêtes), tag, recherche ; `Entrée` / `Espace` / `l` passent à la valeur suivante (`h` : précédente ;
  tag et recherche : saisie), `c` efface, `Esc` applique tout d'un coup (une seule relecture), `x` abandonne. Les nouveaux
  filtres s'affichent dans la barre de titre et sont remis à zéro par `c` dans la liste.
- Modèle (`tui_modele`) : `groupe_echeance`, `colonnes_tableau`, `passage`, `Etat.basculer_groupee`, `appliquer_filtres`,
  `deplacer_vers` ; filtres `echeance` (paramètres `overdue`, `today`, `no_due`, `due_before` de l'API) et `blocage`
  (`blocked`, `ready`). Écran : `lignes_groupees`, `carte_tableau`, `FILTRES_PANNEAU`.

### Modifié

- `F` ouvre le panneau des filtres ; avant, il changeait seulement la priorité (le choix de la priorité est dans le panneau).
- Fermer la fiche ramène à l'écran d'où elle a été ouverte (liste ou tableau).

### Non fait

- Inverser l'ordre du tri (`O`) : l'API n'a pas de paramètre pour cela, et inverser seulement les tâches chargées serait faux
  avec le chargement par blocs.

### Tests

- `tests/test_tui_vues.py` (19 tests, stables sur 3 lancers) : groupes d'échéance (bornes), lignes groupées, colonnes selon le
  filtre d'état, passages entre colonnes, cartes, paramètres des filtres ; modèle contre un vrai serveur (vue groupée qui
  charge tout et trie, chaque filtre du panneau, passages démarrer / suspendre / reprendre / arrêter et refus expliqué) ;
  pseudo-terminal (tableau, `>`, fiche et retour au tableau, panneau, vue groupée).

## [4.84.0] - 2026-12-26

**TUI : erreurs expliquées, lecture seule signalée, `u` pour annuler.** Troisième branche des améliorations de la TUI
(plan tiré de kanban-rs/kanban) ; le signalement du jeton de lecture seule est une demande du propriétaire (2026-12-13).

### Ajouté

- **API** : chaque réponse authentifiée porte l'en-tête **`X-Todo-Access`** (`full` ou `read`), le niveau du jeton
  utilisé ; un client sait dès sa première lecture s'il pourra écrire. Absent sur `health` et sur les refus (401, 403, 429).
- TUI : **`lecture seule`** dans la barre de titre dès le démarrage quand le jeton est celui de lecture
  (`[server] read_token`).
- TUI : **erreurs expliquées** — une ligne courte sur la ligne d'état, avec le remède dans le **journal des erreurs**
  (`L`, sur tous les écrans) : jeton de lecture seule (quel jeton mettre dans `TODO_CLIENT_TOKEN`), jeton refusé (401),
  adresse bloquée après des jetons faux (429, durée du blocage, `todo redis logins --unblock`), serveur injoignable (`todo
  serve`, `[client] url`). Le journal garde les 50 dernières erreurs, avec le message du serveur ; `⚠ n erreurs (L)` dans
  la barre de titre tant qu'il y en a de non lues. Une coupure des mises à jour en direct (flux SSE) y est notée au lieu
  d'être ignorée.
- TUI : **`u` annule la dernière modification du projet** (liste et fiche) : la montre d'abord (« tâche terminée
  « Essai » (11:29) », titre lu sur le serveur si la tâche n'est pas chargée), puis l'annule après confirmation par
  `POST /undo`. Si quelqu'un a modifié le projet entre-temps, rien n'est annulé (garde `last_seq`, comme le web). `u`
  après une annulation propose de la rétablir. Annuler l'ajout de la tâche ouverte ferme sa fiche.
- Client : `acces` et `lecture_seule` (d'après `X-Todo-Access`), `derniere_modification`, `annuler`. Modèle : `signaler`,
  `journal`, `non_lues`, `lire_journal`, `lecture_seule`, `preparer_annulation`, `decrire_changement`, `annuler` ;
  fonction `tui_modele.expliquer`.

### Modifié

- L'aide et le journal s'ouvrent sur une **pile d'écrans** : `?` depuis le journal, puis `q` deux fois, ramène à l'écran
  de départ, à la même position (`a_fermer_aide` devient `a_fermer_page`).
- `todo tui` qui ne peut pas démarrer (serveur injoignable, jeton refusé, adresse bloquée) affiche la même explication
  complète que le journal.

### Tests

- `tests/test_tui_fiabilite.py` (13 tests) : en-tête `X-Todo-Access` (complet, lecture, absent sur `health` et les refus) ;
  explications par code ; journal borné et indicateurs ; modèle contre un vrai serveur (lecture seule, annuler, refus
  quand le projet a changé, rétablir, fiche fermée après l'annulation d'un ajout, rien à annuler) ; pseudo-terminal avec
  le jeton de lecture (barre de titre, refus expliqué, journal) et `u` (annuler puis rétablir un ajout).

## [4.83.0] - 2026-12-26

**TUI : la fiche avec une ligne choisie et six sections.** Deuxième branche des améliorations de la TUI (plan tiré de
kanban-rs/kanban) ; l'indicateur de ligne est une demande du propriétaire. Aucun changement de l'API.

### Ajouté

- **Ligne choisie dans la fiche** : `j` / `k` (et `{` `}` `PgUp` `PgDn` `Home` `G`) déplacent une ligne en surbrillance sur
  toute la largeur, comme dans la liste, au lieu de faire seulement défiler le texte. Elle s'arrête sur chaque champ des
  détails, chaque étape, la description, chaque note, chaque pièce jointe, chaque entrée de temps ; la fiche défile pour la
  garder à l'écran. Sur une étape, elle devient l'étape sélectionnée (`▸`).
- **Six sections numérotées** (`1 · Détails`, `2 · Étapes`, `3 · Description`, `4 · Notes`, `5 · Pièces jointes`,
  `6 · Temps passé`), toujours affichées, une section vide disant ce qu'on peut y faire ; `1` à `6` y mènent directement.
- **`Entrée` / `e` agit sur la ligne choisie** : saisie du champ (titre, priorité, échéance, date de début, **récurrence**,
  temps estimé, tags, **`Après`** : les dépendances, désormais modifiables depuis la TUI), texte de l'étape, description ou
  note **dans l'éditeur** (`$VISUAL`, `$EDITOR`, sinon `vi` ; l'écran curses est suspendu le temps de l'édition),
  enregistrement d'une **pièce jointe** sur la machine de la TUI (`~/Téléchargements` s'il existe, sinon le dossier courant ;
  confirmation avant d'écraser).
- `+` ajoute dans la section de la ligne : une note écrite dans l'éditeur (Notes), un fichier joint depuis la machine de la
  TUI avec un commentaire facultatif (Pièces jointes), du temps passé (Temps passé), sinon une étape (comme avant).
- `X` supprime l'élément choisi, après confirmation : étape (comme avant), **note**, **pièce jointe** (détachée), **entrée de
  temps**. `x` supprime toujours la tâche.
- `D` ouvre la description dans l'éditeur (avant : une ligne de saisie, qui ne permettait pas plusieurs lignes).
- La fiche montre toujours `Masquée`, `Récurrence`, `Temps`, `Tags` et `Après` (avec `—` quand ils sont vides), pour qu'on
  puisse les choisir et les remplir ; la taille et la date de chaque pièce jointe.
- Client (`todo_cli/client.py`) : `modifier_note`, `supprimer_note`, `joindre` (multipart), `telecharger_piece`, `detacher`.
  Modèle (`tui_modele.Etat`) : `definir_recurrence`, `definir_dependances`, `modifier_note`, `supprimer_note`, `joindre`,
  `detacher`, `telecharger`, `supprimer_temps`.

### Modifié

- Dans la fiche, `e` modifie la ligne choisie (le titre à l'ouverture de la fiche, où la ligne choisie est le titre) ;
  dans la liste, `e` modifie toujours le titre.
- `lignes_fiche` est calculée par `elements_fiche`, qui donne en plus, pour chaque ligne, sa cible et sa section.

### Tests

- `tests/test_tui_fiche.py` (15 tests) : sections toujours présentes, sections vides choisissables, cibles de chaque ligne,
  fiche étroite ; modèle contre un vrai serveur (récurrence, dépendances, notes, pièces jointes, temps, sans fiche ouverte) ;
  pseudo-terminal avec un éditeur factice (note et description dans l'éditeur, Entrée sur la priorité, Espace sur l'étape,
  X sur la note) ; éditeur introuvable (message, la TUI continue).
- Deux tests de mise en page mis à jour pour les titres numérotés des sections.

## [4.82.0] - 2026-12-26

**TUI : une seule table des raccourcis.** Première branche des améliorations de la TUI inspirées de
[kanban-rs/kanban](https://github.com/kanban-rs/kanban). Aucun changement de l'API.

### Ajouté

- `todo_cli/tui_raccourcis.py` : la description des touches de chaque écran (liste, fiche, historique, agenda et
  statistiques, aide), seule référence. Pour chaque touche : l'action (méthode `a_<action>` de `tui.Ecran`), le texte de
  l'aide, sa section, et son texte et son rang dans la barre du bas.
- `?` montre **l'aide de l'écran où l'on est** (fiche, historique, agenda… et plus seulement celle de la liste), générée
  depuis la table et groupée par section ; `Esc` ramène à cet écran, à la même position.
- Barre du bas adaptée à la largeur du terminal : les touches essentielles d'abord, puis `… ? aide` quand le reste ne
  tient pas (avant : une liste fixe, coupée au bord de l'écran).
- Indicateurs de défilement : `↑ 12 au-dessus` / `↓ 40 en dessous · 150 pas encore chargées` dans la liste,
  `↑ / ↓ n lignes` dans la fiche, l'historique, l'agenda, les statistiques et l'aide.
- Touches `G` (fin, comme `End`) et `{` / `}` (demi-page) dans la liste et partout où l'on fait défiler ; `Home`, `PgUp`,
  `PgDn`, `End` aussi dans l'aide, l'agenda et les statistiques.

### Modifié

- `tui.Ecran` : les quatre fonctions `touche_liste`, `touche_fiche`, `touche_historique`, `touche_page` (une longue suite
  de `if/elif` chacune) sont remplacées par `touche()`, qui cherche l'action dans la table, et une méthode par action.
  Comportement inchangé pour toutes les touches existantes.
- Fermer l'aide ouverte depuis la fiche revient à la fiche (avant : à la liste).

### Tests

- `tests/test_tui_raccourcis.py`, sans terminal (62 tests, < 0,1 s) : chaque action existe dans `tui.Ecran` et chaque
  méthode `a_…` a une touche ; une touche ne sert qu'à une action par écran ; la barre tient dans la largeur et annonce
  l'aide ; l'aide cite chaque touche ; le README cite chaque touche de la liste, de la fiche et de l'historique ;
  fenêtres de défilement (sélection toujours visible, comptes justes).
- Pseudo-terminal : 40 tâches, indicateurs, `G`, aide de la fiche et retour à la fiche.

## [4.81.0] - 2026-12-22

**Alertes par courriel.** Huitième et dernière branche du chantier Grafana. Aucun changement du code de todo.

### Ajouté

- `examples/grafana/alertes/todo-regles.json` (produit par `examples/grafana/generer_alertes.py`) : 15 règles d'alerte
  gérées par Grafana, évaluées chaque minute — todo serve injoignable (ou Alloy arrêté), erreurs 5xx, latence p95,
  accès refusés en nombre, écouteur silencieux, événements en attente de renvoi, métriques métier illisibles, projet
  illisible, place faible pour todo, envoi CouchDB de plus de 24 h, budget IA à 80 %, échecs de l'IA, disque presque
  plein, température, composant de supervision arrêté. Gravités `critique` (courriel toutes les heures),
  `avertissement` (toutes les 4 h), `info` (une fois par jour) ; courriel de résolution.
- `examples/grafana/alertes/todo-courriel.yaml` : point de contact `todo-courriel` et politique d'envoi.
- `examples/grafana/pi-supervision/configurer-courriel.sh` : règle le SMTP de Grafana comme `rappel-courriel.sh`
  (valeurs proposées lues dans `~/.msmtprc`), mot de passe saisi masqué et gardé dans `/etc/grafana/smtp-password`
  (640, lu par `$__file{…}`), puis installe le point de contact. `installer.sh` charge les règles ; l'essai Docker aussi.
- `docs/grafana.md`, section 3 : les alertes, leurs gravités, le réglage du courriel, les silences.
- Tests : règles à jour avec le générateur, métriques citées existantes, `$` des modèles échappé, point de contact et
  politique cohérents.

## [4.80.0] - 2026-12-22

**Tableaux de bord Grafana.** Septième branche du chantier Grafana. Aucun changement du code de todo.

### Ajouté

- `examples/grafana/dashboards/` : cinq tableaux de bord provisionnés dans le dossier « todo » de Grafana —
  **Service** (disponibilité, trafic, erreurs, latence p50/p95/p99, flux, CLI, verrou d'écriture, accès), **Projets**
  (tâches par état et par projet, retards, boîte, terminées par jour, burn-down, rythme des modifications, archive),
  **Connecteurs** (écouteurs et signes de vie, écouteurs silencieux, files d'envoi ; RabbitMQ et Redis quand ils sont
  collectés), **IA** (jetons du mois, part du budget, coût estimé selon quatre prix réglables, appels, échecs,
  tentatives, journal) et **Exploitation** (sauvegardes, CouchDB, place libre, lecture des métriques métier, machines,
  avertissements et exceptions du journal). Variables `instance` et `project`, menu pour passer d'un tableau à l'autre.
- `examples/grafana/generer_tableaux.py` : source des tableaux (les JSON en sont la sortie) ;
  `pi-supervision/grafana-dashboards.yaml` (fournisseur, modifications dans l'interface refusées) ; `installer.sh` et
  l'essai Docker chargent les tableaux.
- `docs/grafana.md`, section 3 : les tableaux, le coût estimé, la façon de les modifier.
- Tests : JSON à jour avec le générateur, chaque métrique de todo citée existe, structure des tableaux (uid, grille,
  variables, sources).

## [4.79.0] - 2026-12-21

**Pile de supervision : Prometheus, Loki, Grafana et Alloy.** Sixième branche du chantier Grafana. Aucun changement du code
de todo.

### Ajouté

- `examples/grafana/pi-supervision/` : `installer.sh` pour le Pi de supervision (Raspberry Pi 3 Model B+, Raspberry Pi
  OS 64 bits Lite, 192.168.1.27), relançable : Prometheus 3.13.5 LTS depuis l'archive officielle (somme SHA-256
  vérifiée), Loki et Grafana depuis le dépôt APT de Grafana, prometheus-node-exporter ; données sur un support USB ext4
  (`DONNEES=…`, vfat refusé) ; configurations vérifiées par `promtool` et `loki -verify-config` avant le démarrage.
  Prometheus garde 15 jours (8 Go au plus, 400 Mio de mémoire visés) et reçoit les séries par *remote write* ; Loki garde
  7 jours ; Grafana a ses sources Prometheus et Loki provisionnées (uid `prometheus`, `loki`).
- `examples/grafana/pi-todo/` : `config.alloy` et `installer-alloy.sh` pour la machine de `todo serve` : Alloy lit
  `/api/v1/metrics` en local avec le jeton de lecture (fichier 600, jamais en argument), les métriques de la machine et le
  journal de todo (CLI et services `todo*.service`, étiquettes bornées), et les pousse au Pi de supervision. Exportateur
  Redis prêt mais commenté (compte ACL `metrics` à définir).
- `examples/grafana/docker/` : essai de la même pile sur un PC (`preparer.sh`, `compose.yaml`).
- `docs/grafana.md` : guide d'installation, vérification, sources facultatives (RabbitMQ, Redis), sécurité (nftables),
  entretien. Tests de cohérence des fichiers (`tests/test_exemples_grafana.py`).

## [4.78.0] - 2026-12-21

**Journal au format JSON.** Cinquième branche du chantier Grafana (supervision).

### Ajouté

- Réglage `[log] format` : `text` (défaut, rien ne change) ou `json`, une ligne JSON par message dans le fichier de log,
  pour Grafana Alloy / Loki (`loki.source.file` puis `stage.json`). Clés `ts` (ISO 8601 avec fuseau, millisecondes),
  `level`, `pid`, `command`, `event`, puis les champs du message avec leur type (nombres, listes d'identifiants, titres en
  liste avec `[log] titles`) et `trace` pour une exception, sur une seule ligne. Même discrétion qu'en texte. journald n'est
  pas concerné (champs structurés déjà présents).
- `docs/deploiement.md`, section 6 : envoi du journal à Loki par Alloy, depuis journald ou depuis le fichier JSON.

## [4.77.0] - 2026-12-21

**Métriques métier : `todo report metrics`.** Quatrième branche du chantier Grafana (supervision).

### Ajouté

- `todo report metrics` (nouveau module `metriques_metier.py`) : chiffres de supervision de **tous les projets**, lus sur le
  disque sans réseau, chaque projet sous un verrou partagé rendu aussitôt (un projet verrouillé trop longtemps est signalé,
  les autres passent) : tâches par état dans la liste et l'archive, en retard, dans la boîte, temps estimé, reste à faire,
  tâches estimées sans reste, temps passé ; taille, sauvegardes, dernier numéro du journal ; place libre ; files webhook et
  MQTT ; CouchDB (dernier envoi complet, entrées en attente) ; IA (`compteurs/ia.json` : appels, jetons, durées, tentatives,
  échecs, jetons du mois et budget). Formats `text`, `table`, `plain`, `json` et `prometheus` (pour un *textfile collector*).
  Aucun titre, tag ni identifiant de tâche dans les métriques.
- `GET /api/v1/metrics` ajoute ces séries (`todo_project_*`, `todo_storage_*`, `todo_queue_pending`, `todo_couchdb_*`,
  `todo_ai_*`), relues au plus toutes les 30 s par un sous-processus ; `todo_business_metrics_up` et
  `todo_business_metrics_duration_seconds` disent si la dernière lecture a réussi et combien de temps elle a pris.
- Réglage `[metrics] business` (vrai ; faux = sans métriques métier), lu au démarrage du serveur.
- `docs/deploiement.md`, section 6 : les métriques métier, et le *textfile collector* de node_exporter sans `todo serve`.

## [4.76.0] - 2026-12-21

**Compteurs et signes de vie des écouteurs.** Troisième branche du chantier Grafana (supervision).

### Ajouté

- `amqp consume`, `amqp ai-worker`, `redis listen` et `mqtt listen` écrivent `<stockage>/compteurs/<connecteur>.json`
  (nouveau module `compteurs.py`) : le nombre de chacun de leurs événements de journal, l'heure du démarrage, un signe de vie
  au moins toutes les 30 s (y compris pendant l'attente d'une reconnexion) et, à l'arrêt propre, l'heure de l'arrêt. Écrit
  sous verrou, au plus toutes les 10 s ; une erreur d'écriture ne gêne jamais l'écouteur ; aucun texte de tâche.
- `GET /api/v1/metrics` rend ces fichiers : `todo_connector_up`, `todo_connector_connected`,
  `todo_connector_heartbeat_time_seconds`, `todo_connector_start_time_seconds`, `todo_connector_stop_time_seconds`,
  `todo_connector_events_total{connector,event}`, et `todo_connector_enabled` tiré des réglages, pour voir aussi un
  connecteur activé dont l'écouteur n'a jamais été lancé.
- `docs/deploiement.md`, section 6 : ce que l'on voit quand un écouteur n'est pas lancé, et la règle d'alerte
  « écouteur silencieux ».

### Modifié

- `mqtt listen` attend les messages par tranches de 30 s (au lieu d'une attente sans limite) pour écrire son signe de vie ;
  rien ne change pour les messages.

## [4.75.0] - 2026-12-21

**Métriques Prometheus : `GET /api/v1/metrics`.** Deuxième branche du chantier Grafana (supervision).

### Ajouté

- `GET /api/v1/metrics` (jeton de lecture ou jeton complet) : métriques de `todo serve` au format d'exposition texte de
  Prometheus (0.0.4), écrit à la main (nouveau module `metriques.py`, aucune dépendance) :
  - `todo_build_info` (version de todo et de Python), `todo_process_start_time_seconds` ;
  - `todo_http_requests_total{method,route,status}`, `todo_http_request_duration_seconds{method,route}` (histogramme),
    `todo_http_requests_in_flight` — `route` est le **modèle** de la route (`/api/v1/tasks/<id_>`), jamais l'adresse
    réelle : ni identifiant ni titre dans les métriques ;
  - `todo_cli_duration_seconds{command,mode}` (appels au CLI, `read` ou `write`), `todo_cli_failures_total{reason}` (codes
    de l'API : `db_locked`, `timeout`, `unknown_id`…), `todo_write_lock_wait_seconds` (attente du verrou d'écriture) ;
  - `todo_auth_failures_total{reason}` (`unauthorized`, `read_only_token`, `too_many_attempts`, `web_login`),
    `todo_login_blocked_total` et, avec la limitation Redis, `todo_login_blocked_addresses` (adresses bloquées, gardé 30 s) ;
  - `todo_changes_feeds_open{kind}`, `todo_changes_feeds_rejected_total{kind}` (flux de changements, 503 `too_many_feeds`) ;
  - `todo_webhook_in_total{source,result}` (webhook entrant ; une source inconnue est comptée sous `(inconnue)`, jamais
    sous le nom envoyé).
- Réglage `[metrics] enabled` (vrai ; faux = 404), lu au démarrage du serveur.
- `docs/deploiement.md`, section 6 : faire collecter les métriques par Prometheus (jeton de lecture dans un fichier).
- Route décrite dans `openapi.json`.

Les métriques des projets, des connecteurs et de l'IA viendront de `todo report metrics` (branche suivante).

## [4.74.0] - 2026-12-21

**Usage de l'IA : les jetons consommés sont comptés.** Première branche du chantier Grafana (supervision) ; utile sans lui.
Chaque réponse de l'API d'Anthropic décompte ses jetons (objet `usage`) : todo ne les gardait pas, il les compte désormais.

### Ajouté

- Fichier `<stockage>/compteurs/ia.json`, un seul pour tous les projets : appels réussis et en échec, jetons d'entrée, de
  sortie, écrits et lus dans le cache, durée, nouvelles tentatives, par modèle, voie (`direct`, `amqp`) et commande
  (`inbox_enrich`, `fetch_enrich`, `ai_worker`) ; détail par jour gardé 90 jours ; raisons des échecs (`http_429`,
  `http_4xx`, `timeout`, `network`, `invalid_json`, `rejected`…). **Aucun texte** de tâche ni de courriel n'y figure. Les
  totaux ne font que croître : la future route `/api/v1/metrics` les exposera à Prometheus.
- `todo report ai [--days N] [--format …]` : jetons par jour et par modèle, échecs, consommation du mois et budget.
- Réglage `[ai] monthly_token_budget` (0 = aucun) : au-delà de 80 % puis de 100 % des jetons du mois, un avertissement
  (stderr et journal `ai_budget`) ; **rien n'est bloqué**.
- `inbox enrich` et `inbox fetch --enrich` : une ligne « N appel(s), X jetons » après le passage ; clé `usage` du JSON ;
  champs `ai_in_tokens` et `ai_out_tokens` dans la ligne du journal (Loki pourra totaliser chaque passage).
- Workers RabbitMQ : `todo amqp ai-worker` et `examples/amqp/ia_worker.py` renvoient les jetons de leur appel (`appel` de la
  réponse) ; c'est `todo amqp consume`, sur la machine de référence, qui les compte (un worker d'une autre machine est
  compté, jamais deux fois). Un worker qui n'envoie pas `appel` reste accepté (appel non compté).

### Modifié

- Une simulation (`inbox enrich --dry-run`) est comptée : l'appel à l'API a bien lieu.

## [4.73.1] - 2026-12-20

**CouchDB en HTTPS.** Correctif et guide pour chiffrer les échanges entre le Pi et CouchDB.

### Corrigé

- `[couchdb] ca_file` était ignoré quand la variable d'environnement `REQUESTS_CA_BUNDLE` ou `CURL_CA_BUNDLE` était définie :
  `requests` la faisait passer avant le certificat donné à la session. Le certificat est maintenant redonné à chaque requête.

### Ajouté

- Messages d'erreur TLS plus précis : adresse ou nom absent du certificat du serveur (`subjectAltName`), certificat expiré.
- `docs/couchdb.md`, section 10 « Activer HTTPS pas à pas » : créer sa petite autorité de certification et le certificat du
  serveur avec OpenSSL (commandes essayées), `[ssl]` de CouchDB sous Windows, pare-feu, vérification par `curl` et
  `openssl s_client`, passage de todo en `https://` avec `ca_file`, fermeture du port 5984, Fauxton en HTTPS, renouvellement.
- Tests : faux CouchDB en HTTPS (`tests/certs/`, certificats de test seulement).

## [4.73.0] - 2026-12-20

**CouchDB : envoi automatique, surveillance et guide.** Dernier des trois groupes du chantier CouchDB.

### Ajouté

- `examples/couchdb/` : `todo-couchdb-push.timer` + `todo-couchdb-push.service` (un envoi toutes les 15 minutes, service
  utilisateur systemd) et `crontab.txt` (`flock`, plus un `--full` hebdomadaire), avec leur README.
- Réglage `[couchdb] stale_after` (heures, 24 ; 0 = pas d'alerte) : `todo reminder check` affiche une alerte quand le dernier
  envoi complet du projet courant est plus ancien (sur la machine de référence, projet retenu) ; clé `couchdb` dans le JSON du
  rappel.
- `todo admin status`, la page Système et `GET /api/v1/system` : date du plus ancien des derniers envois complets des projets
  retenus (`dernier_envoi`, `heures`, `ancien`), toujours sans se connecter.
- `docs/couchdb.md` : principe, préparation du serveur, réglages, comptes et sécurité, envoi, automatisation et surveillance,
  documents et vues (exemples `curl`), Fauxton, dépannage, **migration de CouchDB 3.2 vers 3.5 sous Windows**.

### Modifié

- Le point de reprise de `couchdb push` retient à part la date du dernier envoi **complet** (`derniere_reussie`) : un envoi en
  erreur ne la fait plus avancer (`status` et les alertes s'en servent). Les points de la 4.72.0 sont relus tels quels.

## [4.72.0] - 2026-12-20

**CouchDB : l'envoi des tâches.** Deuxième des trois groupes du chantier CouchDB : `todo couchdb push` copie vers CouchDB ce qui a
changé dans les projets retenus, depuis la machine de référence.

### Ajouté

- `todo couchdb push [PROJET…] [--full] [--dry-run]` (compte `todo`) : un document par tâche (`type: "task"`, `project`,
  `location` `list`/`archive`, `task` avec tous ses champs, `todo` avec `rev`/`origine`/`maj`, `exported_at`, `exported_by`).
  - **Incrémental** : suit `changes.jsonl` de chaque projet depuis le dernier envoi ; n'envoie que les tâches dont la version ou
    l'emplacement a changé (`POST /{db}/_all_docs` pour les révisions, puis `_bulk_docs` par lots de `[couchdb] batch`, 200).
  - **Suppressions** : tâche supprimée, ou déplacée vers un projet non retenu → document supprimé (`_deleted`) ; archivée →
    `location: "archive"` ; rendue à la liste → `list`.
  - **Relecture de tout le projet** : premier envoi, commande qui touche la base en bloc (entrée `resync`), journal purgé ou
    désactivé, journal recréé, envoi précédent interrompu. `--full` compare en plus à ce que CouchDB contient vraiment (base
    vidée ou modifiée à la main) et supprime les documents de tâche qui n'existent plus ici.
  - **Point de reprise** `couchdb_<empreinte>.json` par projet (serveur + base ; versions envoyées, sans aucun contenu) : il
    n'avance qu'une fois tout le projet envoyé ; après une erreur, le prochain envoi reprend au même point. Un conflit de
    révision est retenté une fois.
  - **Base absente** : erreur de ce projet (« lancez `todo couchdb init` »), les autres partent ; code de sortie 1.
  - Chaque projet est lu sous un verrou partagé rendu avant le réseau : un serveur lent ne retient jamais les écritures.
  - `--dry-run` : ce qui serait envoyé ou supprimé, sans requête au serveur (sauf avec `--full`) ni point de reprise écrit.
- `todo couchdb status` : colonnes « Dernier envoi » et « En attente » (entrées du journal pas encore envoyées) ; la base
  compte les tâches, sans le document de conception.
- Réglage `[couchdb] batch`.
- Tests : `tests/test_couchdb_push.py` (faux CouchDB : `_all_docs`, `_bulk_docs`, documents supprimés) ; `-m couchdb` : envoi,
  modification et suppression contre un vrai CouchDB (la vraie `validate_doc_update` doit laisser passer le compte de todo).

## [4.71.0] - 2026-12-20

**CouchDB : le connecteur.** Premier des trois groupes du chantier CouchDB : copier les tâches des projets choisis vers CouchDB,
à sens unique, depuis la seule machine de référence (celle de `todo serve`). Cette version pose les réglages, les comptes, les
bases et leur sécurité ; l'envoi des tâches (`todo couchdb push`) vient avec la suivante.

### Ajouté

- **Réglages `[couchdb]`** (désactivé par défaut) : `url`, `username` (`todo`), `password` (ou `TODO_COUCHDB_PASSWORD`, ou
  `password_file`), `admin_username`, `reader_username` (`todo-lecteur`), `ca_file` (certificat auto-signé), `timeout`,
  `db_prefix` (`todo-`), `machine`, `include`, `exclude`. Extra `couchdb` (`requests`), importé seulement par les commandes
  `todo couchdb …`.
- **Projets retenus** : `include` (noms ou motifs `travail-*` séparés par des virgules ; **vide = aucun**, `*` = tous), moins
  `exclude`, qui l'emporte.
- **Machine de référence** : `[couchdb] machine` doit valoir l'identifiant de cette machine (`todo admin status`, ligne
  « Machine ») ; `init` et `drop` refusent ailleurs (`not_reference_machine`).
- `todo couchdb status` : connexion avec le compte de todo, version du serveur, rôles, machine de référence, et pour chaque
  projet : retenu ou non, base présente (nombre de documents) ou absente, sécurité conforme, vues à jour.
- `todo couchdb init [--reader NOM] [--dry-run]` (mot de passe de l'administrateur du serveur demandé, ou
  `TODO_COUCHDB_ADMIN_PASSWORD`, **jamais enregistré**) : comptes `todo` (rôle `todo`) et lecteur (rôle `todo_lecteur`, mot de
  passe demandé à la création ou `TODO_COUCHDB_READER_PASSWORD`) dans `_users` ; une base `<préfixe><projet>` par projet
  retenu ; sa sécurité (`todo` administrateur et membre, rôle `todo_lecteur` membre ; ce qui a été ajouté à la main est gardé) ;
  son document `_design/todo` (vues par statut, état, échéance, tag, emplacement, et `validate_doc_update` qui réserve
  l'écriture au compte de todo). Idempotent ; signale les bases du préfixe qui ne correspondent plus à un projet retenu.
  `--dry-run` montre tout, sans `requests` ni serveur.
- `todo couchdb drop PROJET [--yes]` : supprime la base d'un projet qui n'est plus retenu (administrateur du serveur).
- `admin status`, la page Système et `GET /api/v1/system` montrent le connecteur (adresse, projets retenus, machine de
  référence), **sans se connecter** ; `admin doctor` signale `requests` absent, une adresse ou un préfixe invalides, un mot de
  passe manquant, une machine qui n'est pas la référence, aucun projet retenu. `config show` masque le mot de passe.
- Tests : faux serveur CouchDB (HTTP local, `tests/faux_couchdb.py`) ; `-m couchdb` contre un vrai CouchDB
  (`TODO_TEST_COUCHDB_URL`, `TODO_TEST_COUCHDB_ADMIN`).

## [4.70.0] - 2026-12-19

**API REST : pièces jointes, archive et vues.** Dernier des quatre groupes qui comblaient les écarts entre la CLI et l'API.

### Ajouté

- **Pièces jointes** : `GET` · `POST /tasks/{id}/attachments` (téléversement `multipart/form-data` : `fichier`, `commentaire`),
  `GET` · `DELETE /tasks/{id}/attachments/{numero}`. Taille limitée par `[attachments] max_size` (`413`
  `attachment_too_large`) ; le téléchargement part toujours en pièce jointe (`application/octet-stream`, `nosniff`). Les écritures
  acceptent `If-Match` et rendent l'`ETag` de la tâche. Pas de lien vers un chemin du serveur (`--link` n'est pas exposé).
- **Archive** : `POST /archive` (`archive add` : `ids`, ou toutes les terminées, filtrables par `older_than` et `tags`),
  `POST /archive/restore` (`ids`), `POST /archive/purge` (`ids` ou `older_than`, jamais toute l'archive : `422`
  `selection_required`). Réponse : l'objet d'écriture habituel (`operation` = `add` ou `purge`).
- **Vues** : `POST /views` (`{"nom", "args": ["list", "--prio", "high"], "replace"}` : `201`, `200` si remplacée, `409`
  `view_exists`, `422` `invalid_view` si ce n'est pas une commande de lecture), `PATCH /views/{nom}` (`{"nom": "nouveau"}`),
  `DELETE /views/{nom}`.
- **CLI** : `archive add`, `archive restore` et `archive purge` acceptent `--format json` (l'objet d'écriture habituel sur
  stdout, les messages sur stderr) ; `archive list --format json` ne change pas.
- Routes décrites dans `openapi.json` (étiquettes « Pièces jointes » et « Archive »).

## [4.69.0] - 2026-12-19

**API REST : annuler.** `todo undo` existait en CLI et dans l'interface web (bouton « Annuler ») ; pas dans l'API.

### Ajouté

- **`POST /undo`** `{"last_seq": 42}` : annule la dernière modification du projet (`?project=NOM`, sinon le projet du serveur) ;
  un second appel la rétablit. Le `last_seq` est celui de `GET /changes` (ou celui que l'appel précédent renvoie) : si le journal
  a avancé depuis (autre client, CLI, TUI, synchronisation), `412` `precondition_failed` avec le `last_seq` actuel dans
  `result`, et rien n'est annulé. `409` `changes_disabled` si `[changes] enabled` est faux, `409` `nothing_to_undo` sans état
  antérieur. Réponse : `{ok, action, project, last_seq, message}`.
- Route décrite dans `openapi.json` (étiquette « Annuler »).

## [4.68.0] - 2026-12-19

**API REST : les projets.** Seule la liste des projets existait dans l'API ; sans création, un `POST /tasks/{id}/move` vers un
projet neuf était impossible. Quatre routes reprennent `todo project create | describe | rename | delete`.

### Ajouté

- **`POST /projects`** `{"nom": "travail", "description": "…"}` : crée un projet (`201`, `Location`). `409` `project_exists`,
  `422` `invalid_project_name` ou `invalid_description`.
- **`GET /projects/{nom}`** : le projet et sa description (les compteurs restent dans `GET /projects`).
- **`PATCH /projects/{nom}`** : `{"nom": "nouveau"}` renomme, `{"description": "…"}` change la description (`null` ou `""`
  l'efface) ; une seule chose par appel. Les tâches suivent le projet renommé.
- **`DELETE /projects/{nom}`** : déplace le projet dans la corbeille (`.trash/`), comme `todo project delete -y`. Refusé (`409`)
  s'il contient des tâches (`project_not_empty`, sauf `?force=1`), s'il est le projet courant du serveur (`current_project`)
  ou s'il s'appelle `default` (`reserved_project`).
- Routes décrites dans `openapi.json` (étiquette « Projets »). Le projet courant du serveur (`todo project use`) n'est pas
  modifiable par l'API : un client choisit son projet par `?project=NOM` à chaque appel.

## [4.67.0] - 2026-12-19

**API REST : les notes.** La CLI savait modifier et supprimer une note (`todo note edit`, `note delete`) ; l'API ne pouvait
qu'en ajouter une, par le champ `note` de `PATCH /tasks/{id}`. Quatre routes ferment l'écart.

### Ajouté

- **`GET /tasks/{id}/notes`** : les notes de la tâche, de la plus ancienne (n° 1) à la plus récente (`note list`).
- **`POST /tasks/{id}/notes`** `{"texte": "…"}` : ajoute une note (`201`) ; la réponse donne `note`, `numero` et `total`.
- **`PATCH /tasks/{id}/notes/{numero}`** `{"texte": "…"}` : corrige le texte ; la date d'origine est gardée et `modifiee` s'ajoute.
- **`DELETE /tasks/{id}/notes/{numero}`** : supprime la note (les suivantes sont renumérotées) ; la réponse donne `supprimee`.
- Les écritures acceptent `If-Match` et `?project=` comme les autres routes ; un numéro inconnu répond `404`
  (`invalid_note_number`), un texte vide ou de plus de 500 caractères `422` (`empty_note`, `note_too_long`). Routes décrites dans
  `openapi.json` (étiquette « Notes »).
- **`todo note add | edit | delete --format json`** rend désormais l'objet d'écriture habituel (`ok`, `action`, `tasks`,
  `errors`), avec en plus `operation` (`add`, `edit`, `delete`), `numero` et `total`.

### Compatibilité

- La sortie JSON de `note add | edit | delete` reste un sur-ensemble de l'ancienne : `id`, `titre`, `note` (ou `supprimee`) et
  `total` y sont toujours. `note list --format json` ne change pas.

## [4.66.0] - 2026-12-19

**Connecteurs : états et temps de travail.** Dernière étape du cycle de vie des tâches : le webhook entrant sait annuler,
RabbitMQ et Redis acceptent l'estimation, et le serveur MCP d'exemple suspend, reprend, annule et note du temps.

### Ajouté

- **Webhook entrant** : `state` accepte **`cancelled`** (fermé sans être fait) : la tâche est **annulée** (`task cancel`,
  changement `cancelled`) au lieu d'être terminée ; rouvrir l'élément rouvre la tâche ; un élément inconnu déjà annulé n'est pas
  créé (comme `closed`).
- **`examples/hooks/github-issues.sh`** : une issue fermée « not planned » ou en doublon est envoyée en `cancelled`
  (`GITHUB_CANCELLED_REASONS`, défaut `not_planned,duplicate` ; vide = comportement d'avant). Dans les deux modes (dépôt et tableau).
- **RabbitMQ** (`amqp consume`) et **Redis** (`redis listen`) : champ **`estimation`** dans les tâches reçues (minutes ou
  `"1h30"`), comme `POST /api/v1/tasks` dont ils reprennent les contrôles.
- **Serveur MCP d'exemple** (`TODO_MCP_WRITE=1`) : outils **`change_state`** (start, pause, resume, cancel), **`log_time`**,
  **`set_remaining`** ; `estimate` dans `add_task` et `edit_task` ; `list_tasks` filtre `doing`, `paused`, `cancelled` ; le
  résumé d'une tâche donne `etat`, `estimation`, `passe_minutes`, `reste`.

### Compatibilité

- Le script GitHub et le serveur se mettent à jour ensemble : un serveur antérieur à 4.66.0 refuse `cancelled` (`422`) ;
  `GITHUB_CANCELLED_REASONS=` (vide) garde l'ancien envoi.

## [4.65.0] - 2026-12-19

**TUI : états et temps de travail.** Cinquième étape du cycle de vie des tâches : la TUI (cliente de l'API, 4.62.0) suspend,
reprend, annule et note du temps.

### Ajouté

- **`z`** arrête (annule un démarrage posé par erreur), **`C`** annule la tâche (confirmation, motif facultatif gardé en note).
- **`T`** note du temps passé (durée, puis note et nouveau reste facultatifs), **`R`** saisit le reste à faire, **`=`** (fiche)
  règle le temps estimé.
- Filtre **`f`** : à faire, **en cours**, **suspendues**, terminées, **annulées**, toutes (paramètre `state` de l'API).
- Liste : marques `⏸` (suspendue) et `✗` (annulée), `⏱passé/estimé` (rouge en dépassement). Fiche : « État » (suspendue depuis…),
  ligne « Temps », journal du temps. Agenda : ▶ / ⏸ et reste à faire du jour. Statistiques : états et temps.

### Modifié

- **`s`** suit l'état : démarre une tâche à faire, **suspend** une tâche en cours (au lieu d'annuler son démarrage, désormais `z`),
  reprend une tâche suspendue ; sur une tâche fermée, il invite à la rouvrir (`d`).

## [4.64.0] - 2026-12-19

**`admin seed` : états et temps de travail.** Les données factices du profil `realistic` couvrent maintenant ce qu'ont ajouté
4.60.0 à 4.63.0, pour essayer les rapports, le web et l'API sur une base qui y ressemble.

### Ajouté

- Tâches **suspendues** (motif en note `pause`) et **annulées** (environ 12 % des fermées, motif en note `cancel`, étapes pas
  forcément cochées) ; `etat` et `transitions` sur toutes les tâches, dont parfois une suspension passée (délai hors suspension).
- **Estimation** (environ 45 % des tâches hors boîte et séries), **journal du temps** cohérent avec l'état et **historique du reste
  à faire** (estimation au départ, saisies au fil du travail, 0 à la fin) ; reste égal à l'estimation pour une partie des tâches
  estimées pas encore commencées.
- Bilan : `doing`, `paused`, `cancelled`, `with_estimate`, `with_time`, `with_remaining`. Proportions dans `PARTS` (`suspendue`,
  `suspension_passee`, `annulee`, `estimation`, `temps_sans_estimation`).

### Modifié

- Avec la même graine (`--seed`), les tâches générées diffèrent de celles de 4.63.0 (nouveaux tirages).

## [4.63.0] - 2026-12-19

**Interface web : états et temps de travail.** Quatrième étape du cycle de vie des tâches : suspendre, reprendre, annuler et
noter du temps depuis le navigateur, sans JavaScript.

### Ajouté

- **Tableau en quatre colonnes** : À faire, En cours, **Suspendues** (date de la suspension), Terminé ; boutons **Suspendre**
  (en cours) et **Reprendre** (suspendues). Les annulées n'y figurent pas.
- **Fiche** : état (« suspendue depuis… », « annulée »), boutons selon l'état (Démarrer, Suspendre, Reprendre, Arrêter, Terminer,
  Rouvrir), **Annuler la tâche** avec motif, délai hors suspension, champ **Temps estimé** dans le formulaire de modification.
- **Section « Temps de travail »** de la fiche : estimé, passé (dépassement en rouge), reste à faire, journal du temps (entrées
  supprimables), formulaires **Noter** (`task log` : durée, jour, note, nouveau reste) et **Reste à faire** (`task remaining`).
  Routes `POST /tasks/ID/time`, `/tasks/ID/time/N/remove`, `/tasks/ID/remaining`, avec `ETag` et « Annuler ».
- **Liste** : statuts En cours, Suspendues, Annulées ; badges « suspendue », « annulée » et `⏱ passé/estimé` ; boutons selon l'état.
- **Actions groupées** : Suspendre, Reprendre, Annuler les tâches.
- **Agenda** : reste à faire de chaque jour. **Statistiques** : en cours, suspendues, annulées, temps passé sur 7 jours, reste à
  faire, dépassements ; avancement hors annulées. **Archive** : badge « annulée », colonne « Fermée ».

### Modifié

- Sur le tableau, le bouton ⏸ d'une carte en cours **suspend** la tâche (`task pause`) au lieu de la remettre à faire
  (`task unstart`) ; « Arrêter » (annuler le démarrage) reste dans la fiche.

## [4.62.0] - 2026-12-19

**API : états et temps de travail.** Troisième étape du cycle de vie des tâches : ce que 4.60.0 et 4.61.0 ont ajouté au CLI
devient accessible par l'API REST et le client Python (avant le web et la TUI, qui passent par elle ou par le CLI).

### Ajouté

- Actions **`POST /tasks/ID/pause`**, **`resume`**, **`cancel`** (corps facultatif `note` ; pour `cancel`, le motif). Transition
  impossible : `409` `not_started`, `not_paused`, `task_done` ou `task_cancelled`.
- Filtre **`state`** de `GET /tasks` (`doing,paused`…).
- **`estimation`** dans `POST /tasks` et `PATCH /tasks/ID` (minutes ou `"1h30"` ; `null` la retire).
- **`GET /tasks/ID/time`** (journal du temps, estimation, reste et son historique), **`POST /tasks/ID/time`** (`minutes` ou
  `duree`, `date`, `note`, `reste` → `201`), **`DELETE /tasks/ID/time/N`**, **`PUT /tasks/ID/remaining`** (`{"reste": 60}`).
  `ETag` / `If-Match` et jeton de lecture comme les autres écritures. Tag « Temps de travail » dans `openapi.json`.
- Client Python : `journal_temps`, `noter_temps`, `supprimer_temps`, `saisir_reste` ; `action` accepte `pause`, `resume`, `cancel`.

### Modifié

- `note` est aussi accepté par les actions `unstart` et `undone` (comme `-m` en ligne de commande).
- **`task log ID DURÉE --format json`** et **`task remaining ID DURÉE --format json`** écrivent l'objet d'écriture habituel
  (`ok`, `action`, `tasks`…) au lieu de leur objet propre (4.61.0) ; `task log ID --format json` (lecture du journal) ne change pas.

## [4.61.0] - 2026-12-19

**Temps de travail : estimation, reste à faire, temps passé.** Deuxième étape du cycle de vie des tâches (décisions du
2026-12-19) : trois mesures saisies à la main, sans lien avec `start` / `pause` / `done` (qui donnent le délai), et quatre
rapports. Durées en minutes et en heures (`45m`, `2h`, `1h30`), stockées en minutes.

### Ajouté

- **`add --estimate`** et **`task edit --estimate`** (`none` pour retirer) : champ `estimation`.
- **`task log ID DURÉE`** (`--date`, `-m`, `--remaining`) : journal du temps passé (`temps`) ; `task log ID` le liste,
  `--delete N` retire une entrée. Champ calculé `passe_minutes` dans les sorties JSON.
- **`task remaining ID DURÉE`** : reste à faire (`reste`), jamais calculé ; chaque saisie est gardée, datée, dans
  `reste_historique`.
- **`report time`** (feuille de temps par jour, semaine, tag ou tâche), **`report estimates`** (estimé ou passé, rapport et
  médiane, par tag ou priorité), **`report load`** (charge restante par semaine d'échéance, dépassements),
  **`report burndown`** (reste à faire total jour après jour, `--tag`, `--by week`).
- Agenda : reste à faire de chaque tâche et de chaque jour (`reste_minutes` par jour en JSON).
- `list` : `⏱ passé/estimé` (rouge en dépassement) ; `show` : ligne « Temps » et lignes plain `estimation`, `passe`, `reste` ;
  colonnes `estimate`, `spent`, `remaining`.
- `report stats` : `temps_passe_7_jours`, `reste_total`, `depassements` ; revue : section « En dépassement » et temps noté
  sur la période (`temps_passe_minutes`).
- Événements de hooks et du webhook `log` et `remaining`. `openapi.json` : nouveaux champs de `Tache` et `Stats`.

### Modifié

- Synchronisation : une divergence réunit aussi les journaux du temps et les historiques du reste des deux machines (comme les
  notes) ; le reste courant devient la dernière valeur saisie.
- Export / import : les quatre champs suivent la tâche (entrées invalides écartées à l'import).

### Compatibilité

- Champs absents des tâches plus anciennes : complétés à la lecture (vides). Une version antérieure garde ces champs en
  réécrivant une tâche, sans les afficher.
- API, interface web et TUI : les champs figurent dans le JSON des tâches ; pas encore de route ni d'écran pour les saisir.

## [4.60.0] - 2026-12-19

**États des tâches : en cours, suspendue, annulée.** Première étape d'un cycle de vie plus fin (choix du propriétaire du
2026-12-19) : un champ `etat` détaille le statut, qui ne change pas (`A FAIRE` / `TERMINE`). Le suivi du temps (estimation,
reste à faire, temps passé), l'API, le web, la TUI et les connecteurs viendront dans les versions suivantes.

### Ajouté

- **Champ `etat`** : `todo`, `doing` (en cours), `paused` (suspendue) avec le statut `A FAIRE` ; `done`, `cancelled` (annulée)
  avec `TERMINE`. Présent dans les sorties JSON, `show --format plain` (ligne `etat`), l'export et l'import, et décrit dans
  `openapi.json`. Module `etats.py`.
- **`task pause`** (en cours → suspendue), **`task resume`** (suspendue → en cours ; `task start` sur une suspendue fait de même),
  **`task cancel`** (`--reason` / `-m` : le motif, gardé dans les notes). Par identifiants ou par filtre, avec `--dry-run`,
  confirmation en lot et `--format json`, comme `start`.
- **`transitions`** : chaque changement d'état daté (`instant`, `de`, `vers` ; 200 au plus).
- **Délai hors suspension** : `show`, `report active` et `report cycle` ne comptent plus les périodes suspendues ;
  `report cycle --format json` donne `suspendu_minutes` par tâche.
- **Filtre `--state`** (plusieurs états séparés par des virgules) pour `list`, `archive list` et les actions en lot.
- **`report paused`** : les suspendues, depuis quand, avec le dernier motif. **`report done --cancelled`** : les annulées.
- `report stats` : compteurs `a_faire`, `en_cours`, `suspendues`, `annulees`, `pourcentage_annule` ; ligne « États » en texte.
- `report review` : sections « Suspendues (reprendre ou annuler ?) » et « Annulées cette semaine ».
- Agenda : ▶ devant les tâches en cours, ⏸ devant les suspendues.
- Événements de hooks et du webhook `pause`, `resume`, `cancel` (`[hooks] on_pause`, `on_resume`, `on_cancel`).
- `admin doctor --fix` : corrige un `etat` incompatible avec le statut ou le démarrage (`inconsistent_state`).

### Modifié

- **Annuler** : une annulée ne bloque plus ses dépendantes ; une tâche récurrente annulée **arrête la série** (aucune occurrence
  suivante) ; `date_terminee` reçoit la date d'annulation, donc une annulée **s'archive** comme une terminée (`archive add`,
  `--older-than`, `[archive] auto_days`). `done` refuse une annulée (`undone` d'abord), `cancel` refuse une terminée.
- `task undone` rouvre aussi une annulée.
- `--started` ne retient plus que les tâches **en cours** (une suspendue n'est pas en cours). `report active` de même.
- `report done` et `report cycle` ne comptent plus les annulées ; la progression de `report stats` non plus.
- `list` marque les annulées `[✗]` et les suspendues `⏸ suspendue` ; `show` affiche « Suspendue depuis le… » ou « Annulée le ».
- Colonne `state` de `--columns` : les cinq états (elle valait `todo`, `doing` ou `done`).
- MQTT et Redis : le compteur `en_cours` et la tâche `active` ne comptent plus les suspendues.

### Compatibilité

- Aucune migration : une tâche d'avant 4.60.0 reçoit son état à la lecture (`doing` si démarrée et à faire). Le statut fait
  foi : si une version antérieure change le statut sans connaître `etat` (sur une machine synchronisée pas encore à jour),
  l'état se remet d'accord à la lecture. Une version antérieure voit une suspendue comme à faire, une annulée comme terminée.
- `--status todo` couvre à faire, en cours et suspendues ; `--status done` couvre terminées et annulées.
- API, interface web et TUI inchangées : une annulée y apparaît comme terminée, une suspendue comme en cours.

## [4.59.0] - 2026-12-18

**Tâches « en cours » : un filtre et un affichage cohérents.** `task start` ne change toujours pas le statut (`A FAIRE` /
`TERMINE` : aucun troisième statut stocké) ; « en cours » se déduit (à faire et démarrée) et s'affiche désormais comme tel.
Première étape, sans toucher au format des données, d'une réflexion plus large sur le cycle de vie des tâches.

### Modifié

- **`--started` ne retourne plus que les tâches en cours** (à faire et démarrées). Il retournait aussi les tâches terminées qui
  avaient été démarrées, ce qui obligeait à écrire `--started --status todo`. `--not-started` ne change pas.
  - Même changement pour le paramètre `started` de `GET /api/v1/tasks` et des routes qui l'acceptent.
  - Pour l'ancien comportement : `--was-started` (ou `was_started=1` dans l'API).
  - `--started --status todo` donne le même résultat qu'avant ; `--started --status done` ne retourne plus rien
    (utiliser `--was-started --status done`).
- `todo show` affiche **« [▶] En cours »** pour une tâche à faire et démarrée (la sortie `--format plain` / `json` ne change pas).

### Ajouté

- **`--was-started`** : tâches qui ont été démarrées, terminées ou non. Incompatible avec `--started` et `--not-started`.
- **Colonne `state`** pour `--columns` (`ÉTAT`) : `todo`, `doing` ou `done`. La colonne `status` garde ses valeurs `todo` / `done`.
- Paramètre `was_started` de l'API (décrit dans `openapi.json`).

### Compatibilité

- Aucune migration : le champ `demarree` et le statut stocké sont inchangés (base, export/import, synchronisation, JSON, MQTT,
  RabbitMQ, webhook, web et TUI).
- Les scripts qui appelaient `list --started` pour retrouver aussi des tâches terminées doivent passer à `--was-started`.
- Webhook entrant (4.58.0) : une tâche démarrée par `started: true` (carte *In progress* d'un tableau GitHub) est désormais
  affichée « en cours » et retournée par `--started`.

## [4.58.0] - 2026-12-18

**La colonne d'un tableau GitHub démarre ou arrête la tâche.** Demande du propriétaire : son tableau d'issues a les colonnes
Backlog, In progress, Done ; passer une carte en *In progress* doit démarrer la tâche, la renvoyer en *Backlog* ou en *Done*
doit l'arrêter.

### Ajouté

- Webhook entrant : champ facultatif **`started`** (`true` / `false`). Appliqué seulement quand il change par rapport au
  dernier envoi, comme les autres champs : `task start` (sauf tâche terminée ou déjà démarrée) ou `task unstart`, avant
  `done` si l'élément est fermé dans le même envoi. Absent : la dernière valeur connue est gardée. Une tâche rouverte alors
  que l'élément est en cours est redémarrée. `changes` : `started`, `stopped`. Décrit dans `openapi.json`.
- `examples/hooks/github-issues.sh`, **mode tableau** (`GITHUB_PROJECT`) : lit les éléments du tableau par l'API REST des
  projets (`…/projectsV2/<n>/fields`, puis `…/items?fields=<id du champ Status>`), garde les issues du dépôt (ni
  brouillons, ni PR, ni éléments archivés), envoie `started` selon la colonne (`GITHUB_STARTED_STATUSES`, défaut
  `In progress`), `updated` = la plus récente des dates de l'issue et de l'élément (déplacer une carte ne change pas la
  date de l'issue). Toutes les issues du tableau à chaque passage. Réglages `GITHUB_PROJECT_OWNER`, `GITHUB_PROJECT_KIND`
  (`users` / `orgs`), `GITHUB_STATUS_FIELD`. Portée `read:project` nécessaire.
- Documentation : `docs/hooks-entrants.md` (champ `started`, section 7 « Avec un tableau GitHub Projects »), README,
  `github-issues.env.exemple`.

### Tests

- `tests/test_hooks_entrants.py` : 8 tests de `started` (création, changement seul, absent, premier `false` sans avis,
  fermer et arrêter ensemble, réouverture en cours, tâche terminée à la main, type).
- `tests/test_exemple_github_issues.py` : 5 tests du mode tableau, avec un faux `gh` qui répond au format de l'API REST
  des projets tel que documenté (la session de développement n'a accès ni à GraphQL ni aux projets : **non essayé contre
  un vrai tableau**).

## [4.57.0] - 2026-12-16

**Redis : limiter les tentatives de connexion.** Quatrième branche de l'intégration Redis : `todo serve` compte les échecs
d'authentification par adresse IP et refuse une adresse qui en accumule trop.

### Ajouté

- **`[redis] login_limit`** (10 ; 0 = pas de limitation) et **`login_window`** (900 s) : dès que le connecteur Redis est activé,
  `todo serve` compte dans `todo:login:<ip>` les jetons faux reçus sur `/login` et par l'API. Au-delà de la limite, toute
  requête de l'adresse reçoit **429** (`too_many_attempts` dans l'API, message « Trop d'essais… réessayez dans N min » sur la
  page de connexion) avec `Retry-After`, **sans que le jeton soit comparé**.
  - Fenêtre fixe à partir du premier échec : `INCR` puis `EXPIRE … NX` dans une transaction ; la clé disparaît seule.
  - Bon jeton : le compteur est effacé (`DEL`), seulement s'il existait ; une requête ordinaire ne coûte qu'un `GET`.
  - Un jeton de lecture n'est pas un échec, même quand une écriture est refusée (403). `/api/v1/health` et la documentation ne
    sont pas comptés.
  - `todo serve` importe redis-py une fois au démarrage et garde ses connexions (délai 0,3 s, aucun nouvel essai).
  - Redis injoignable : pas de limitation, avertissement dans le journal (`redis_login_unavailable`), plus d'essai pendant 60 s ;
    `/login` retrouve alors l'attente d'une seconde après un échec. Une adresse qui atteint la limite est notée
    (`login_blocked`).
- **`todo redis logins`** : adresses suivies (échecs, temps restant, bloquée ou non) ; `--unblock IP`, `--unblock-all`.
- `docs/redis.md`, section « Les tentatives de connexion » (dont l'adresse IP derrière un proxy : `[server] proxy`) ;
  description du jeton dans `openapi.json`.

### Modifié

- `/login` : avec Redis, plus d'attente d'une seconde après un jeton faux (elle immobilisait un fil du serveur) ; le compteur
  la remplace.

### Tests

- `tests/test_redis_connexions.py` (16) : application Flask dans le processus du test avec le faux redis-py (qui connaît
  maintenant `INCR`, `EXPIRE NX`, `TTL`) — blocage même avec le bon jeton, remise à zéro, pas d'écriture pour une requête
  ordinaire, jeton de lecture, adresses indépendantes, fenêtre, `/login`, compteur partagé avec l'API, panne, réglages,
  proxy et `X-Forwarded-For`, `todo redis logins`.
- `tests/test_redis_serveur.py` (`-m redis`) : limitation contre un vrai Redis.

## [4.56.1] - 2026-12-16

### Corrigé

- `examples/hooks/github-issues.sh` : le premier passage (et `--full`) ne trouvait **aucune issue**. Il demandait
  `since=1970-01-01T00:00:00Z`, et GitHub ne renvoie rien pour cet instant 0 (alors que `since=1970-01-02…` ou l'absence du
  paramètre renvoient tout). Désormais, pas de paramètre `since` au premier passage. Les passages suivants n'étaient pas
  touchés, mais aucun n'arrivait jusque-là avec des issues. Signalé par le propriétaire, essayé de bout en bout contre le vrai
  dépôt (issue #148 recopiée, second passage sans rien à envoyer).

### Tests

- `tests/test_exemple_github_issues.py` : le premier passage et `--full` n'envoient pas de `since`. Le faux `gh` ne pouvait
  pas montrer le comportement de GitHub ; il vérifie maintenant la requête envoyée.

## [4.56.0] - 2026-12-16

**Recopier les issues GitHub dans un projet**, par le webhook entrant de 4.55.0, sans exposer le serveur à Internet ni
ajouter de commande propre à GitHub : un script interroge GitHub avec `gh` et pousse en local.

### Ajouté

- **`examples/hooks/github-issues.sh`** (sh, `gh`, curl, python3) : demande les issues modifiées depuis le dernier passage
  (`state=all`, `since`, pages suivies), écarte les pull requests, envoie chacune au format neutre (`#<numéro> <titre>`,
  labels en tags, texte de l'issue avec `GITHUB_WITH_BODY=1`), signée ; résumé « n créée(s), n mise(s) à jour… ».
  Réglages par l'environnement : `GITHUB_REPO`, `GITHUB_QUERY` (filtres de GitHub : `assignee=`, `labels=`…), `TODO_URL`,
  `TODO_HOOK_SOURCE`, `TODO_HOOK_SECRET` ou `TODO_INBOUND_SECRET_<SOURCE>`, `GITHUB_STATE_FILE`. Options `--dry-run`,
  `--full`.
- Reprise sûre : la date du passage (son début, moins 5 minutes) n'est enregistrée que si tout est passé ; GitHub ou todo
  injoignable, secret refusé : code 1 et le passage suivant recommence. Une issue refusée seule (400 / 422) est signalée
  sans bloquer les autres. Pas de passages qui se chevauchent (`flock`). Secret jamais sur la ligne de commande.
- **`github-issues.service`** et **`github-issues.timer`** (toutes les 10 minutes, service utilisateur systemd),
  `github-issues.env.exemple`, `examples/hooks/README.md`.
- Documentation : `docs/hooks-entrants.md` (section 7, mise en place sur le Pi), README.

### Corrigé

- Webhook entrant : `todo config set inbound.sources …` fait pendant que `todo serve` tourne était ignoré jusqu'au
  redémarrage du serveur (réponse 404 `unknown_source`), le fichier de configuration n'étant lu qu'une fois par processus.
  La route le relit désormais quand il a changé (date ou taille : `reglages.relire_si_change`). La lecture du fichier remplit
  le cache d'un coup, pour qu'un autre fil du serveur ne voie jamais une lecture à moitié faite. Les variables
  d'environnement restent lues au démarrage.

### Tests

- `tests/test_exemple_github_issues.py` (6) : le script contre un vrai serveur, avec un faux `gh` dont le filtre passe par
  le vrai `jq` — premier passage (PR écartée, issue fermée non créée), reprise, changements, même état renvoyé, `--dry-run`,
  `--full`, filtres, mauvais secret, GitHub en panne, serveur injoignable, issue refusée, réglages manquants.
- `tests/test_hooks_entrants.py` : `config set inbound.sources` pris en compte par un serveur déjà lancé (régression).

## [4.55.0] - 2026-12-15

**Webhook entrant générique.** Une source extérieure (un script, Home Assistant, n8n…) pousse l'**état** de ses éléments dans un
format neutre ; todo le recopie dans un projet. Premier usage visé : répliquer les issues GitHub d'un dépôt, poussées en local
par un script qui interroge GitHub avec `gh` (script d'exemple dans une prochaine branche), sans exposer le serveur à Internet.

### Ajouté

- **`POST /api/v1/hooks/<source>`** : corps `{"id", "title", "state", "url", "tags", "description", "updated"}` (`id`, `title`
  et `updated` obligatoires). Élément inconnu et ouvert : tâche créée dans la **liste** du projet de la source (pas dans la
  boîte), avec ses tags et le nom de la source en tag, l'adresse et la description dans la description. Élément connu et
  `updated` plus récent : seuls ses changements sont appliqués — titre, tags ajoutés ou retirés, tâche terminée à la
  fermeture (`done --force`), rouverte à la réouverture (sortie de l'archive au besoin). Réponse : `action` (`created`,
  `updated`, `unchanged`, `ignored`), `task`, `changes`, `reason`.
- Ce qui a été fait à la main n'est pas écrasé : une tâche terminée à la main reste terminée tant que l'élément ne change pas
  d'état ; un tag ajouté à la main reste. Un élément inconnu déjà fermé n'est pas créé ; une tâche supprimée à la main n'est
  jamais recréée ; renvoyer le même état ne fait rien.
- **Signature au lieu du jeton** : `X-Todo-Signature: sha256=<HMAC-SHA256 du corps>` (comme le webhook sortant), avec le secret
  de la source (`TODO_INBOUND_SECRET_<SOURCE>`, sinon `[inbound] secret`) ; sans secret, la source est refusée (503). Une
  source n'écrit que dans son projet.
- Réglages **`[inbound] sources`** (`source=projet`, séparés par des virgules ; vide = désactivé) et **`[inbound] secret`**
  (masqué par `config show`).
- Correspondances élément → tâche et dernier état reçu dans `entrees_externes.json`, dans le dossier du projet.
- Écritures par le CLI, comme le reste de l'API : hooks, journal, sauvegardes, `undo`, historique `add (via github)`.
- `docs/hooks-entrants.md`, section du README, route décrite dans `openapi.json` (étiquette « Webhook entrant »).

### Tests

- `tests/test_hooks_entrants.py` (29) : signature, sources, secrets, création, idempotence, changements, fermeture et
  réouverture (archive comprise), tâche terminée ou supprimée à la main, validation du corps.
- `tests/test_openapi.py` : la route est publique (signée, sans jeton).

## [4.54.0] - 2026-12-15

**Redis : les compteurs de chaque projet.** Troisième branche de l'intégration Redis. Le document de conception prévoyait un
miroir de toutes les tâches ; le propriétaire a choisi de s'en tenir aux compteurs, comme l'état retenu sur MQTT.

### Ajouté

- **`[redis] stats`** (faux par défaut) : Redis tient pour chaque projet un hash `todo:stats:<projet>` — `a_faire`, `en_retard`,
  `aujourdhui`, `en_cours`, `a_trier`, `masquees`, `terminees_aujourdhui`, `prochaine_id`, `prochaine_titre`,
  `prochaine_echeance`, `active` (JSON), `projet`, `maj` —, calculés comme l'état MQTT (`mqtt_etat.calculer_etat`).
- Mis à jour **après chaque commande qui modifie des tâches** (projet courant, et destination d'un `task move`), en une
  transaction `MULTI` / `DEL` / `HSET` / `EXEC`, par un petit client RESP écrit à la main (`redis_todo.envoyer_direct`) :
  importer redis-py coûte ≈ 140 ms sur un PC (≈ 0,5 s sur le Pi) à chaque écriture ; mesuré sur un PC, `todo add` passe de
  100 à 104 ms avec les compteurs (262 ms avec redis-py). Projet renommé ou supprimé : la clé suit.
- **Panne** : un avertissement, jamais une commande en échec ; délai de 0,5 s ; après un échec, plus d'essai pendant 60 s
  (`redis_pause.json`), signalé par `todo redis status`.
- **`todo redis resync`** : recalcule les compteurs de tous les projets, retire les clés des projets disparus, lève la pause.
- **`todo redis listen`** lance `resync` toutes les 30 s (sous-processus, avec le compte de l'écouteur) : rattrape une panne,
  fait avancer `en_retard` et `aujourdhui` au passage de minuit.
- `todo redis status` : colonne « Compteurs (maj) » et pause en cours ; en JSON `stats`, `stats_paused`, `stats_updated`.
- `docs/redis.md`, section « Les compteurs ».
- README et `docs/redis.md` : message envoyé à un projet qui n'existe pas (le stream est créé, le message attend) ;
  commandes `redis-cli` pour lister les streams, voir leur contenu et les supprimer.

### Modifié

- **Règles ACL** (`todo redis setup`) : `todo` gagne `+multi +exec` ; `todo-listen` gagne `~todo:stats:*` et
  `+hset +multi +exec +scan` ; `lecteur` ne lit plus que `~todo:stats:*`. **À reporter dans `users.acl`**, puis `ACL LOAD`.
- `examples/redis/users.acl.exemple` : règles à jour, compte `lecteur`.
- `examples/hooks/redis_hook.py` : renvoie vers les compteurs intégrés.
- Nettoyage d'un commentaire dupliqué dans `cli.py` (4.53.0).

### Tests

- `tests/test_redis_compteurs.py` (18) : faux serveur RESP (AUTH, SELECT, MULTI / EXEC, DEL, HSET) pour l'envoi direct ;
  chiffres identiques à MQTT, `task move`, projets renommés et supprimés, pas d'envoi sans le réglage ni pour une lecture,
  préfixe et base, redis-py jamais importé, panne puis pause, refus (NOAUTH, NOPERM, WRONGPASS), `resync`, `status`,
  rattrapage par l'écouteur, règles ACL. Le faux redis-py connaît les hashes, `SCAN` et les transactions.
- `tests/test_redis_serveur.py` (`-m redis`) : écriture directe puis `resync` contre un vrai Redis.

## [4.53.0] - 2026-12-14

**Redis : l'entrée de tâches par les Streams.** Deuxième branche de l'intégration Redis : un message ajouté au stream
`todo:inbox:<projet>` devient une tâche de la boîte de réception, comme avec `todo mqtt listen` et `todo amqp consume`.

### Ajouté

- **`todo redis listen`** : écouteur permanent (service systemd), groupe de consommateurs `todo`, consommateur
  `todo-<machine>`. Crée les groupes des projets (et des projets nouveaux, toutes les 30 s), reprend au démarrage les messages
  restés en attente (les siens par `XREADGROUP … 0`, ceux d'un consommateur inactif depuis une minute par `XAUTOCLAIM`), puis
  attend les nouveaux (`XREADGROUP … BLOCK 5000`). Chaque message est traité **par la CLI**, dans un sous-processus, comme
  `amqp consume` : boîte de réception, historique `via redis` ; puis `XACK` et `XDEL` (Redis 8.0 n'a pas `XACKDEL`).
  - Champs d'un message : `text` (saisie rapide) ou `task` (objet JSON aux champs de `POST /api/v1/tasks`), et `id`
    facultatif : un message dont l'`id` (ou, à défaut, l'identifiant dans le stream) a déjà été traité est ignoré (registre
    `redis_recus.json`, 7 jours).
  - Refus définitif (JSON invalide, champ inconnu, message de plus de 10 000 octets, projet inconnu) : copie dans
    `todo:rejets` avec le projet, le stream, l'identifiant, la raison et le contenu, puis acquittement. Échec passager (base
    verrouillée) : message laissé en attente, repris 30 s plus tard ; au-delà de `[redis] max_deliveries` livraisons (5),
    rejeté à son tour.
  - Présence : `SET todo:listener:status <json> EX 90` toutes les 30 s, retirée à l'arrêt propre ; `todo redis status` la montre.
  - Redis injoignable : nouvelle tentative après 1 s, 2 s, 5 s… jusqu'à 5 min. Refus des ACL : code 1. Ctrl+C, SIGTERM :
    arrêt propre. `--count`, `--seconds`, `--format json` (un événement par ligne).
- **`todo redis send`** : ajoute un message au stream du projet (`-p`), texte ou `--json`, avec un `id` ; prévient si le stream
  n'a pas encore de groupe.
- **`todo redis rejects`** : liste `todo:rejets` ; `--retry` remet les messages dans leur stream d'origine, `--purge` les
  supprime ; `--id` vise un rejet par son identifiant, celui du message ou celui du producteur.
- **Réglages** `[redis] listener_username`, `listener_password` (compte de l'écouteur, limité aux streams ; `config show` masque
  le mot de passe), `max_deliveries`.
- **`examples/redis/`** : service systemd de l'écouteur, producteur avec redis-py seul (`envoyer.py`), fichier ACL d'exemple.
- **`docs/redis.md`** : installation de Redis 8 sur le Pi, fichier `users.acl` (mots de passe et empreintes SHA-256, comptes,
  erreurs de démarrage et leur cause), réseau, réglages, entrée de tâches, rejets, comparaison MQTT / RabbitMQ / Redis.

### Modifié

- Règle ACL de l'écouteur proposée par `todo redis setup` : `+del` en plus (retirer la présence à l'arrêt) ; son nom suit
  `[redis] listener_username`.
- `amqp.executer_cli` et `amqp.creer_taches` prennent la source à noter dans l'historique (`via`), partagés avec Redis.

### Tests

- `tests/test_redis_entree.py` (33) : création, historique, groupes et présence, compte de l'écouteur, doublons, reprises,
  livraisons, refus, `--count`, reconnexion, ACL, panne, `send`, `rejects`, exemples. Le faux redis-py connaît maintenant les
  streams (groupes, messages en attente, compteurs de livraisons, `XAUTOCLAIM`).
- `tests/test_redis_serveur.py` (`-m redis`) : bout en bout `send` → `listen` → `rejects` avec le vrai redis-py ; règles
  de `users.acl.exemple` acceptées par Redis.

## [4.52.1] - 2026-12-14

### Corrigé

- **`todo redis setup` : des lignes ACL qu'on peut coller telles quelles.** Chaque règle était précédée d'un commentaire
  `# compte : rôle`. Or un fichier ACL de Redis n'accepte que des lignes `user …` : collé dans `users.acl`, ce commentaire
  empêchait Redis de démarrer (« should start with user keyword followed by the username »). Les rôles des comptes sont
  maintenant listés à part, et le bloc à copier ne contient que des lignes `user …`, dont `user default off`.
- Le bloc propose aussi un compte `admin` (tous les droits) : sans lui, désactiver `default` ne laissait plus aucun compte
  pour administrer Redis (`ACL LOAD`, `CONFIG`).

## [4.52.0] - 2026-12-14

**Redis : le connecteur (optionnel).** Première branche de l'intégration Redis : le module, les réglages et les commandes de
contrôle, sans fonction visible encore. Viendront ensuite l'entrée de tâches par les Streams (`todo redis listen`), le miroir de
l'état et la limitation des tentatives de connexion.

### Ajouté

- **Section `[redis]`** : `enabled` (faux par défaut : rien ne change), `url` (`redis://…` ou `rediss://…` en TLS, base comprise),
  sinon `host` et `port` ; `username` et `password` (ou `TODO_REDIS_PASSWORD`), prioritaires sur ceux de l'URL ; `timeout`
  (3 s, pour la connexion puis chaque commande, **sans nouvel essai**) ; `prefix` (`todo:`, début de toutes les clés).
- **Extra `redis`** (`pip install 'todo-cli[redis]'`, redis-py) ; tout le code est dans `todo_cli/redis_todo.py` (et non
  `redis.py`, qui masquerait la bibliothèque), importé seulement par `todo redis …`, `admin doctor` et `admin status` quand le
  connecteur est activé. Un test vérifie que `import todo_cli.cli` ne charge ni l'un ni l'autre.
- **`todo redis ping`** : latence et version ; seule commande où une panne de Redis donne le code 1. Redis 8.0 ou plus récent est
  attendu ; une version plus ancienne est signalée, pas refusée. Version lue par `HELLO` (permis à tous), car `INFO` est dans la
  catégorie @dangerous des ACL.
- **`todo redis status`** : serveur, utilisateur ACL, mémoire, pour chaque projet le stream `todo:inbox:<projet>` (messages, en
  attente et consommateurs du groupe `todo`), rejets, présence de l'écouteur. INFO ou ACL WHOAMI refusés : « ? » au lieu d'une erreur.
- **`todo redis setup`** : crée le groupe de consommateurs `todo` de chaque stream d'entrée (`XGROUP CREATE … 0 MKSTREAM`,
  idempotent) et affiche les règles ACL à coller dans `users.acl` (todo, écouteur, un producteur limité à un projet, lecteur) ;
  ne touche jamais aux ACL. `--dry-run` : sans redis-py ni serveur.
- **`admin doctor`** signale redis-py absent, une URL ou un préfixe invalides (sans se connecter) ; **`admin status`**, la page
  Système et `GET /api/v1/system` montrent le connecteur Redis (actif, adresse sans mot de passe), sans se connecter non plus.
- Tests : faux redis-py (`tests/faux_redis/`, comme le faux pika) dans `tests/test_redis.py` ; tests contre un vrai Redis avec
  `pytest -m redis` et `TODO_TEST_REDIS_URL` (`tests/test_redis_serveur.py`).

### Corrigé

- `config show` et `admin status` affichaient `None:****` pour une adresse avec un mot de passe mais sans utilisateur
  (`redis://:secret@hote`) ; c'est maintenant `redis://:****@hote`.

## [4.51.0] - 2026-12-14

**Le menu de l'interface web ne relance plus le CLI quand rien n'a changé.**

Audit de toutes les pages (appels au CLI comptés par Server-Timing) dans quatre situations : cache chaud, après plus de 10 s,
après une écriture au terminal, après une écriture dans le web. Sur le Raspberry Pi 4, chaque appel coûte ~320 ms.

### Modifié

- **Plus de relecture du menu toutes les 10 s.** Avant, au-delà de 10 s entre deux pages (le cas courant), chaque page relançait
  `project list` et `view list`. La liste des projets et les vues suivent maintenant, comme le compteur de la boîte, des indices
  lus sur le disque sans lancer le CLI : dossier `projects/` (création, renommage, suppression), fichier de configuration
  (projet courant), `projet.json` (description), signature de chaque projet (compteurs) et `views.json`. Un filet de sécurité
  relit tout au-delà de 5 minutes (`web.DUREE_SECURITE`).
- **Plus de doublons** : les pages Boîte, Vues et Projets lisent ce que le menu affiche (compteur de la boîte, vues, projets) ;
  leur lecture remplit le menu, qui ne la refait plus (`_LECTURES_PARTAGEES`). Page Boîte sur le Pi : deux `inbox list` simultanés
  (410 et 434 ms) remplacés par un seul.

Résultat de l'audit : après 10 s, plus aucun appel du menu sur aucune page (tableau : 4 appels → 2, page des tâches : 3 → 1) ;
seule une écriture (dans le web ou ailleurs) fait relire, une fois, la liste des projets et le compteur de la boîte, dont les
nombres affichés ont changé.

### Ajouté

- Tests (`tests/test_web_rapide.py`) : pas de relecture avec le temps, filet de sécurité, vue enregistrée et projet créé au
  terminal visibles aussitôt, une seule lecture par commande sur les pages Boîte, Vues et Projets.

## [4.50.0] - 2026-12-14

**Le CLI démarre plus vite : un tiers de moins par appel, pour le terminal, la TUI, les hooks et chaque page web.**

Troisième étape de l'étude de performance. Sur un Raspberry Pi 4, un appel coûtait ~560 ms, dont ~150 ms pour construire
l'analyseur de commandes et ~220 ms d'imports, avant tout travail utile. Mesuré ici sur un PC (médiane de 15 appels, mêmes données)
contre 4.49.0 : `list` 122 → 81 ms, `next` 112 → 72 ms, `project list` 111 → 71 ms, `inbox list` 109 → 70 ms (environ −35 %).

### Modifié

- **Analyseur construit pour la seule commande visée** (`cli._branche`, `cli._construire(mots)`) : l'arbre argparse complet
  (107 commandes, 11 raccourcis) coûtait ~20 ms sur un PC et ~150 ms sur le Pi ; la branche utile seule ~0,6 ms. L'arbre complet
  reste construit pour l'aide générale (`todo --help`), la complétion du shell et une commande inconnue ; un groupe sans verbe
  connu (`todo task --help`, verbe mal écrit) est construit en entier : aide et messages d'erreur inchangés.
- **Modules coûteux importés à la demande** : `urllib.request` et `urllib.parse` (webhook : seulement à l'envoi), `socket` et
  `ssl` (MQTT : seulement à la connexion), `diagnostic` (seulement pour `admin doctor`), `statistics` (seulement pour le rapport
  des délais). Imports de `todo_cli.cli` : ~60 → ~35 ms sur un PC. `http.client`, `email`, `ssl` et `socket` ne sont plus chargés
  par une commande qui ne publie rien.

### Ajouté

- `tests/test_demarrage.py` : pour chaque commande, la branche construite seule est identique à celle de l'arbre complet (options,
  défauts, texte d'aide) ; messages d'erreur et aides complets ; options globales avant la commande ; aucun module coûteux chargé
  au démarrage.

## [4.49.0] - 2026-12-14

**Interface web plus rapide : lectures en parallèle, cache lié au journal, appels redondants supprimés.**

Deuxième étape de l'étude de performance (pistes 1 à 3). Mesuré avec `examples/perf/mesurer_web.py` contre 4.48.0, sur les mêmes
données (60 tâches, médiane de 5 affichages, cache plein) : tableau 227 → 122 ms, statistiques 328 → 182 ms, Système
343 → 191 ms ; pages à une seule lecture inchangées. Avec le client de test : liste à froid 635 → 258 ms, fiche 343 → 159 ms,
action « terminer » 323 → 114 ms (une seule commande au lieu de deux).

### Modifié

- **Lectures en parallèle** : les lectures d'une page partent en même temps, au plus 3 appels au CLI (le fil de la requête et un
  pool de deux fils, `web.PARALLELE`) : tableau (deux listes), fiche (tâche et liste des dépendances), statistiques (rapport,
  liste, archive), Système (état, diagnostic, réglages), comparaison de deux versions. Leurs durées restent comptées dans
  `Server-Timing`.
- **Menu préparé d'avance** : les lectures du menu dont le cache est périmé (projets, vues, compte de la boîte) partent dès le
  début de la requête (`prechauffer`), pendant que la page fait sa propre lecture.
- **Cache lié au journal des changements** : la liste des projets (avec leurs compteurs) et le compte de la boîte sont gardés
  tant que la `signature` du projet ne change pas (dernière séquence de `changes.jsonl`, ou date et taille des fichiers de la base
  avec `[changes] enabled = false`). Une écriture n'efface plus tout le cache, et une écriture faite ailleurs (terminal, TUI,
  synchronisation) se voit à la page suivante au lieu d'attendre jusqu'à 10 s. Projets et vues sont relus toutes les 10 s ; une
  commande `view …` ou `project …` faite par le web les relit aussitôt.
- **Un appel de moins par action** : `last_seq` (garde de « Annuler ») est lu directement dans `changes.jsonl`, comme le faisait
  déjà `GET /changes`, au lieu de lancer `todo changes`.
- **`examples/perf/mesurer_web.py` réécrit avec `requests`** (plus lisible que `urllib` ; `pip install requests` ou l'extra `tui`).

### Ajouté

- Tests : `tests/test_web_rapide.py` (nombre d'appels par page, écriture faite ailleurs, journal désactivé, action, annulation,
  lectures parallèles comptées, erreur d'une lecture parallèle) ; `tests/test_exemple_perf.py` (le script contre un vrai serveur).

## [4.48.0] - 2026-12-14

**Temps de réponse mesurés : en-tête `Server-Timing` et script de mesure de l'interface web.**

Première étape de l'étude de performance : disposer d'une mesure de référence avant d'accélérer l'interface web.

### Ajouté

- **En-tête `Server-Timing`** sur chaque réponse authentifiée de `todo serve` (API et pages web) : une entrée `cliN` par appel au
  CLI (nom de la commande et durée), puis `total`. Visible dans l'onglet Réseau du navigateur. Seul le nom de la commande est
  publié, jamais ses arguments (`serveur.nom_commande`) ; rien sans jeton ni session valide (`/login`, `/health`, 401), rien sur
  les flux SSE. Réglage `[server] timing` (`TODO_SERVER_TIMING`, vrai par défaut).
- **Durées dans le journal** : avec `[log] level = debug`, une ligne par requête authentifiée (`serve requete`, méthode, route
  sans paramètres, statut, durée, nombre d'appels et détail). Nouvelle fonction `journal.deboguer`.
- **`examples/perf/mesurer_web.py`** : se connecte comme un navigateur, affiche chaque page plusieurs fois (lecture seule) et
  donne médiane, pire cas et détail des appels ; `--enregistrer` garde une référence, `--comparer` montre l'écart.
- README : section « Temps de réponse (Server-Timing) » ; réglage dans la table des réglages.

## [4.47.0] - 2026-12-13

**`todo admin seed` produit des données qui couvrent toutes les fonctions de todo.**

### Modifié

- **`todo admin seed` génère par défaut un jeu de données réaliste** (profil `realistic`) : historique simulé sur 90 jours
  (`--days`), environ un tiers de tâches terminées et les plus anciennes archivées, titres par domaine avec tags assortis, notes,
  étapes, dépendances (bloquées ou prêtes), récurrences, tâches démarrées, en attente (`--wait`), dans la boîte de réception (dont
  des courriels avec leur `source`), tâches `#worker`, plusieurs versions dans l'historique. Les rapports `done`, `cycle`, `active`,
  `blocked`, `steps`, `stale` et `review`, les graphiques des statistiques web, la Boîte, l'archive et l'historique ont enfin de quoi
  afficher. Avant, toutes les tâches étaient à faire, créées à l'instant, sans aucun de ces champs. `--profile minimal` garde
  l'ancien comportement (tests de charge).
- Le nombre de tâches doit être au moins 1 : `todo admin seed 0` ou `-3` échoue (code 2) au lieu d'annoncer une injection réussie.
- Les tâches sont écrites en une seule ouverture de la base (2 000 tâches : environ 3 s au lieu de 4,7 s ; l'historique des versions prend le reste).

### Ajouté

- Options de `admin seed` : `--seed N` (résultat reproductible, identifiants compris), `--attachments` (petites pièces jointes à
  environ 5 % des tâches), `--days N`, `--locale`, `--dry-run` (bilan sans écriture), `--format json` (bilan par fonction).
- `tests/test_seed.py` : reproductibilité, cohérence (dépendances, ordre des dates, étapes, `admin doctor` sans constat), rapports
  non vides, Boîte et courriels, historique, pièces jointes, profil minimal, nombre invalide, `-p`, pages web sur une base générée.
- README : section « Données factices (`admin seed`) ».

## [4.46.0] - 2026-12-13

**Python 3.13 minimum ; vérification du code par ruff ; comparaison MQTT / RabbitMQ.**

### Modifié

- **Python 3.13 ou plus est requis** (`requires-python = ">=3.13"`, avant `>=3.11`). Seule la 3.13 était testée par l'intégration
  continue ; la 3.11 n'est plus prise en charge.
- Les erreurs traduites en message pour l'utilisateur (arguments de la ligne de commande, relève IMAP, vues enregistrées, courriel
  refusé) ne portent plus l'exception d'origine en contexte (`raise … from None`) : même message, trace plus courte en cas d'erreur
  non rattrapée.

### Ajouté

- **ruff** : configuration dans `pyproject.toml` (`[tool.ruff]`, règles E, F, B et UP ; lignes larges, plusieurs instructions par
  ligne, lambdas nommées, noms `l`/`O`/`I` et `zip()` sans `strict=` écartés ; dans les tests, fixtures importées tolérées), ruff dans
  l'extra `dev`, job `ruff` dans l'intégration continue (constats affichés sur les lignes de la PR). README : section « Tests ».
- **`docs/mqtt-vs-amqp.md`** : comparaison des connecteurs MQTT et RabbitMQ (modèles, fonctions de todo de chaque côté, perte,
  doublons, refus, durée de vie, droits, code et tests, lequel choisir selon l'usage, essai côte à côte). Liens depuis le README,
  `docs/mqtt.md` et `docs/amqp.md`.

### Corrigé

- `todo amqp watch` avec plusieurs motifs `-k` : la fonction passée pour lier la file recevait le motif par la variable de boucle
  (B023) ; elle le reçoit désormais en argument. Sans effet constaté (la fonction est appelée tout de suite), mais fragile.
- Code mort retiré : imports inutiles, variables jamais lues (`nb_modifiees` dans `task edit`, `resultats` dans `sync --pull`),
  variables de boucle inutilisées renommées, `f`-strings sans champ, imports en milieu de fichier dans `tests/test_hooks.py`.
  Syntaxe modernisée (`X | None`, `tuple[…]`, `TimeoutError` au lieu de `socket.timeout`, `datetime.UTC`).

## [4.45.0] - 2026-12-13

**Aperçu de la saisie rapide : CLI, API et interface web.**

### Ajouté

- **`todo task parse TEXTE…`** (texte, `plain`, `--format json`) : ce que la saisie rapide comprendrait, sans rien créer ni
  lire la base (aucun verrou) : titre, échéance (texte saisi et date), priorité (trouvée et effective, avec `[add] priority`),
  tags, répétition et son libellé, chaque mot avec sa nature (`ignore` pour un marqueur remplacé par le dernier de même nature),
  avertissements (plusieurs dates, priorités ou répétitions ; échéance passée ; titre fait seulement de marqueurs ; dates sans
  `@` avec `date_prefix = required`). Options : `--literal`, `--keep due,prio,tags,repeat`, `--inbox` ; plusieurs titres.
- **`GET /api/v1/parse`** (`text`, `literal`, `inbox`, `keep`) ; jeton de lecture accepté ; décrite dans `openapi.json`.
- **Aperçu pendant la frappe dans l'interface web** (`app.js`, 300 ms après la dernière touche ; fragment
  `GET /quick-entry/preview`) : sous le champ de capture de la liste, sous le titre d'une nouvelle tâche (marqueurs qui
  resteraient dans le titre si « Saisie rapide » n'est pas cochée ; champs remplis à part pris en compte) et sous la zone de
  la Boîte (une ligne par tâche, 20 au plus, avec étapes et description). Pastilles pastel avec libellé écrit, zone
  `aria-live="polite"` reliée au champ par `aria-describedby`.
- Tests : `tests/test_apercu_saisie.py`, dont la comparaison de l'aperçu avec les tâches réellement créées par `add` et
  `inbox add` ; axe-core passe les deux aperçus.

### Modifié

- `saisie.analyser_titre` s'appuie sur une fonction qui classe chaque mot (`_classer`) ; résultats identiques (vérifié sur
  448 combinaisons).

## [4.44.1] - 2026-12-13

**TUI : correction d'un plantage à la saisie.**

### Corrigé

- **`todo tui` plantait avec `_curses.error: no input`** quand on laissait passer plus de 400 ms avant de taper dans une saisie
  (`a`, `i`, `/`, `p`, `e`…), une confirmation (`x`, « Terminer quand même ? ») ou un menu (`P`, `m`). Depuis 3.34.0, l'écran se réveille
  toutes les 400 ms pour suivre les changements faits ailleurs ; ce délai s'appliquait aussi à ces attentes, et la fin du délai sans
  touche n'y était pas traitée. Elles attendent désormais la touche sans limite (`Ecran.lire_touche`) et se redessinent si le terminal
  change de taille. Test de non-régression dans un pseudo-terminal, avec une pause d'une seconde avant chaque touche.

## [4.44.0] - 2026-12-13

**État du système : commande, API et page web « Système ».**

### Ajouté

- **`todo admin status`** (texte, `--format json`) : version, Python et plateforme, identifiant de machine, stockage et espace libre,
  fichier de configuration, projets (tâches, archivées, place, dernière séquence), sauvegardes du projet, journal des changements
  (état, séquences, taille, 10 dernières entrées), files d'attente du webhook et de MQTT (en attente, échecs, prochain essai),
  connecteurs (MQTT, RabbitMQ, IA, relève IMAP), points de reprise de la synchronisation, rappels. **Lecture seule** (verrou partagé,
  pas d'archivage automatique ; une file illisible est signalée, jamais mise de côté) et **sans secret** (adresses sans mot de passe,
  webhook réduit à son hôte). Module `todo_cli/etat_systeme.py`.
- **API** : `GET /api/v1/system` (`admin status` + l'état du serveur : version, lancement, processus, jeton de lecture configuré, proxy,
  limites), `GET /api/v1/system/doctor` (`admin doctor` en lecture seule, `attachments`, `all_projects` ; 200 même si le diagnostic
  trouve des erreurs), `GET /api/v1/system/config` (`config show`, **jeton complet seulement** : 403 `full_token_required` avec le jeton
  de lecture). Décrites dans `openapi.json` (étiquette « Système »).
- **Page web « Système »** (`/system`, menu) : diagnostic (constats avec lien vers la tâche, diagnostic complet avec les pièces jointes
  sur demande), serveur, stockage (part du disque occupée), projets, sauvegardes, journal, connecteurs avec **Renvoyer maintenant** pour
  les files du webhook et de MQTT (`POST /system/queues/<webhook|mqtt>/flush`), réglages modifiés puis tous, par section.
- Tests : `tests/test_systeme.py` ; axe-core passe aussi `/system`.

### Modifié

- `config show` masque le mot de passe de **toutes** les adresses (`*.url` : `hooks.webhook_url`, `client.url`…), plus seulement
  `amqp.url`.

### Corrigé

- Une sauvegarde illisible faisait planter `todo admin restore` (liste) sous Python 3.13 : `except (dbm.error, OSError)` lève
  `TypeError`, `dbm.error` étant déjà un tuple. Elle est maintenant signalée « illisible ».

## [4.43.0] - 2026-12-13

**Interface web : pièces jointes, dépendances et vues enregistrées.**

### Ajouté

- **Pièces jointes dans la fiche** : joindre un fichier avec un commentaire (`attachment add`, formulaire `multipart`), le télécharger
  (`attachment save` dans un dossier temporaire, puis envoi en `application/octet-stream` avec `Content-Disposition: attachment`, nom en
  UTF-8 selon la RFC 6266, et `X-Content-Type-Options: nosniff` : un HTML ou un SVG joint ne s'exécute jamais sous l'origine du site), le
  retirer (`attachment remove`). Ajout et retrait sont annulables (le fichier retiré est repris dans la corbeille). Tailles en français
  (« 12,1 Ko »). La section est toujours présente, même sans pièce jointe, pour en joindre une.
- **Limite de taille propre au téléversement** : `POST /tasks/<id>/attachments` accepte `[attachments] max_size` Mo (+ 64 Ko pour le reste
  du formulaire) au lieu de `[server] max_body`, qui reste la limite de tout le reste (Flask ≥ 3.1 : `request.max_content_length`).
- **Dépendances dans la fiche** : carte « À faire après » (état de chaque tâche attendue, « Retirer », liste « Attendre aussi… » des tâches
  à faire), et « Elle bloque » (tâches à faire qui l'attendent). Une seule commande `task edit --after` (qui remplace la liste) par geste ;
  annulable. Le « Bloquée par » de la colonne de droite disparaît (même information, mieux présentée).
- **Filtres « Bloquées » et « Prêtes »** dans la liste (`list --blocked` / `--ready`).
- **Vues enregistrées depuis le web** : « Enregistrer ces filtres comme vue » sous les filtres de la liste (`view save NOM list …`, case
  « Remplacer »), page `/views` « Gérer les vues… » (menu « Vues » ; commande de chaque vue, renommer, supprimer), lien « Renommer ou
  supprimer » sur la page d'une vue.
- Tests : `tests/test_web_fiche.py` ; axe-core passe aussi la fiche avec dépendance et pièce jointe, `/views`, une vue, le filtre
  « Bloquées » et le panneau « Enregistrer la vue » ouvert.

## [4.42.0] - 2026-12-13

**Interface web : choix d'affichage, et graphiques dans les statistiques.**

### Ajouté

- **Réglages `[web] theme`** (`auto`, `light`, `dark` ; `TODO_WEB_THEME`) **et `[web] density`** (`compact`, `comfortable` ;
  `TODO_WEB_DENSITY`). Le thème imposé est posé dès le serveur (`data-bs-theme` sur `<html>`, sans éclair de la mauvaise couleur) et
  `app.js` ne suit le système qu'en `auto`. La densité `comfortable` (classe `densite-comfortable` du `<body>`) reprend les tailles d'avant
  l'affichage dense : texte à 17 px, lignes de 63 px, boutons d'action de 36 px, plus d'espace. Valeur inconnue : le défaut.
- **Deux graphiques SVG dans les statistiques** (`todo_cli/web_graphiques.py`), dessinés par le serveur, sans bibliothèque ni JavaScript,
  sur les 12 dernières semaines : tâches terminées par semaine (colonnes, moyenne des semaines complètes en pointillé, semaine en cours en
  plus clair) et tâches en retard en fin de semaine (ligne sur un voile léger). Calculés à partir de la liste (masquées comprises) et de
  l'archive. Accessibles : `role="img"` avec titre et résumé, infobulle native par semaine, tableau « Voir les données ». Couleurs par
  classes CSS (pas d'attribut `style`, interdit par la CSP), contraste d'au moins 3:1 en clair et en sombre. Les chiffres restent.
- Tests : `tests/test_web_graphiques.py` (séries, graduations, SVG, page, réglages) ; un passage axe-core en thème sombre imposé et densité
  confortable dans `tests/test_accessibilite.py`.

## [4.41.0] - 2026-12-13

**Interface web : l'agenda en un seul tableau.**

### Modifié

- **Agenda en un seul tableau** au lieu d'une carte par jour : colonnes alignées d'un jour à l'autre, un groupe (`<tbody>`) par jour avec
  sa ligne d'en-tête (`<th scope="rowgroup">` : « lundi 14 décembre », « aujourd'hui » / « demain », nombre de tâches), « En retard » en
  tête (en pêche). Plus de colonne Échéance (le jour la donne) : pour les retards, « en retard de 3 j » est écrit à côté du titre.
  Une seule barre d'actions groupées, et un « tout cocher » par groupe en plus de celui du tableau. Sur téléphone, l'en-tête de groupe
  passe en bandeau au-dessus de ses tâches.
- Gabarits : la ligne d'une tâche devient la macro `ligne` (options `colonne_echeance`, `retard_dans_titre`), partagée par la liste, les
  vues et l'agenda ; `case_tout` prend un libellé.

## [4.40.0] - 2026-12-13

**Interface web : icônes SVG à la place des emojis.**

### Modifié

- **Jeu d'icônes dessiné pour todo-cli** (`templates/_icones.html`, sprite SVG en ligne, une copie par page hors de `<main>`) : 24 icônes
  au trait de 2 px (coche, lecture, pause, arrêt, rouvrir, récurrence, synchro, alerte, boîte, note, trombone, calendrier, cadenas,
  dossier, horloge, crayon, flèches, croix, cases, masquée, restaurer) et le logo de l'onglet repris dans la barre de menu. Macro
  `icone(nom, libelle=None)` : décorative par défaut (`aria-hidden`), image nommée avec un libellé.
- Tous les emojis et pictogrammes des gabarits (✅ 📥 📝 📎 📅 🔒 📁 🕘 💤 🔄 ⚠️ ✓ ▶ ⏸ ■ ↺ ↻ ↩ ☑ ☐ ✎ ↑ ↓ ✕) sont remplacés : même rendu
  partout, couleur du texte (pastels, thème sombre, survol), plus d'annonce parasite des lecteurs d'écran (« plateau de réception »…).
  Les flèches typographiques du texte (« 13 déc. → 26 déc. », « Suivant → ») restent du texte.
- Macro `bouton` : paramètre `ic` (icône) à côté du texte visible.
- Un test vérifie qu'aucun gabarit ne contient plus d'emoji et que chaque icône utilisée existe.

### Corrigé

- Tests : trois tests de `test_pagination.py` échouaient depuis 4.38.0 (la case à cocher de chaque ligne répète le titre de la tâche
  dans son `aria-label`, et le test comptait les titres dans tout le HTML) ; ils lisent maintenant le texte des liens. Ces tests ne font pas
  partie de `-m smoke` : l'intégration continue ne l'avait pas vu.

## [4.39.0] - 2026-12-13

**Interface web : raccourcis clavier, et accessibilité vérifiée par axe-core.**

### Ajouté

- **Raccourcis clavier**, alignés sur la TUI : `j` / `k` (tâche suivante, précédente ; la ligne courante est mise en évidence),
  `Espace` (cocher), `d` (terminer, rouvrir), `s` (démarrer, arrêter), `v` (trié, dans la boîte) ; sur la fiche `e` (titre), `n` (note),
  `p` (reporter), `x` (supprimer, annulable), `H` (historique), `h` (retour) ; partout `/` (rechercher), `t` (tag), `a` (nouvelle tâche),
  `i` (capturer), `L` `I` `b` `g` `S` (tâches, boîte, tableau, agenda, statistiques), `?` (aide). Déclarés dans les gabarits
  (`data-raccourci`) : pour une touche de ligne, c'est le bouton de la ligne courante qui est activé. Jamais pendant une saisie (`Échap` quitte
  le champ) ni avec Ctrl, Alt ou ⌘.
- **Aide des raccourcis** (`<dialog>`, touche `?` ou lien du pied de page), avec un interrupteur pour **couper les raccourcis à une touche**
  (WCAG 2.1.4 ; choix gardé dans le navigateur). Les éléments annoncent leur touche (`aria-keyshortcuts`), retirée si les raccourcis sont coupés.
- **Tests d'accessibilité** `tests/test_accessibilite.py` (marque `accessibilite`) : axe-core 4.14 (WCAG 2.0, 2.1, 2.2, A et AA) sur toutes
  les pages, en thème clair et sombre, plus la page de connexion et les états ouverts (barre des actions groupées et « Plus d'actions »,
  message avec « Annuler », aide) ; et les raccourcis (navigation, cocher, terminer, globaux, fiche, désactivation, saisie non interceptée).
  Playwright + Chromium + axe-core (`TODO_TEST_AXE`), ignorés sinon ; extra `a11y` ; job `accessibilite` dans l'intégration continue.

### Corrigé

- Fiche : le bouton « ■ Arrêter » avait pour nom accessible « Annuler le démarrage », qui ne contient pas le texte visible (gênant avec la
  commande vocale) ; c'est désormais « Arrêter (annuler le démarrage) ». Même chose pour « ✓ Trié » dans la boîte. C'était la seule
  violation trouvée par axe-core.

## [4.38.0] - 2026-12-13

**Interface web : actions groupées sur les tâches cochées.**

### Ajouté

- **Cases à cocher** dans la liste, l'agenda, les vues enregistrées et la boîte (dans la cellule du titre : pas de colonne en plus, rien ne
  change sur téléphone), rattachées à un formulaire unique par l'attribut `form`. « Tout cocher » par tableau (état intermédiaire
  si une partie seulement est cochée) et Maj+clic pour une plage (avec JavaScript).
- **Barre d'actions** au-dessus du tableau, collée en haut pendant le défilement, qui n'apparaît qu'une fois une tâche cochée et dit combien :
  Terminer, Démarrer, Supprimer (boîte : Triées, Terminer, Supprimer) ; sous « Plus d'actions » : reporter (date), priorité, ajouter /
  retirer un tag, déplacer vers un autre projet (avec confirmation). Entrée dans un champ déclenche son bouton (`data-entree`).
- Route `POST /tasks/bulk` (`action`, `ids` répété) : **une seule commande du CLI** pour tout le lot (`done`, `task undone|start|unstart|
  postpone|edit|move|remove`, `inbox clear`), donc une seule sauvegarde et un seul **Annuler** pour toutes les tâches (pas pour le
  déplacement). Messages accordés (« 3 tâches terminées. »), tâches non modifiées signalées. 500 tâches au plus, identifiants dédoublonnés.

### Corrigé

- `app.js` : un formulaire dont un bouton s'appelle `action` masquait `form.action` (l'envoi partait vers `/[object RadioNodeList]`) ; les
  attributs sont lus par `getAttribute`. Le repli sur l'envoi classique garde le bouton cliqué.

## [4.37.0] - 2026-12-13

**Interface web : plus besoin d'Internet.**

### Modifié

- **Bootstrap 5.3.3 et les polices Atkinson Hyperlegible Next et Mono sont fournis avec todo-cli** (`todo_cli/static/vendor/`) et servis par
  `todo serve`, au lieu de jsDelivr. L'interface marche sur un réseau local sans Internet, et aucune requête ne part vers un service extérieur.
  - Fichiers Bootstrap identiques à ceux du CDN (mêmes empreintes SRI), sans la ligne `sourceMappingURL` ; licence MIT fournie.
  - Polices : sous-ensembles latin et latin-ext en woff2, graisses 400, 600, 700 et 800 (la 700 manquait : le navigateur la simulait) et
    Mono 400 ; `fonts.css` écrit pour ces seuls fichiers ; licence SIL OFL fournie.
  - Dossiers versionnés (`bootstrap-5.3.3/`, `atkinson-hyperlegible-5.3.1/`) servis avec `Cache-Control: public, max-age=31536000, immutable`.
- **CSP limitée au serveur** : `style-src 'self'; script-src 'self'; font-src 'self'` (plus de `cdn.jsdelivr.net`).
- Paquet : `static/vendor/*/*` ajouté aux données du paquet.
- La page Swagger UI de l'API (`/api/v1/docs`) reste chargée depuis jsDelivr (page pour développeurs, 1,5 Mo).

## [4.36.0] - 2026-12-13

**Interface web : annuler au lieu de confirmer, sans recharger la page ; dates lisibles.**

### Ajouté

- **Bouton « Annuler »** dans le message qui suit une action (terminer, rouvrir, démarrer, reporter, supprimer, modifier, noter,
  trier, restaurer, revenir à une version, ajouter, capturer, étapes) ; après l'annulation, **« Rétablir »**. Route `POST /undo`, qui lance
  `todo undo`, **seulement si la dernière modification du projet est toujours celle de ce navigateur** : le serveur retient le numéro du
  journal des changements après l'action (`changes --since now`) et le compare, sous le verrou d'écriture, avant d'annuler. Sinon : refus
  expliqué (une autre interface est passée entre-temps). Le formulaire porte le numéro de l'offre : un double clic n'annule pas puis rétablit.
  Pas d'« Annuler » pour le déplacement vers un autre projet (deux projets touchés) ni pour la suppression définitive dans l'archive.
- **Actions sans rechargement** (`static/app.js`) : formulaires envoyés par `fetch`, puis menu, contenu et messages remplacés par ceux de la
  page renvoyée. Défilement gardé, focus remis sur la ligne au même rang (ou sur « Rétablir » après une annulation), adresse mise à jour.
  Repli sur l'envoi classique en cas d'erreur ; rien ne change côté serveur ni sans JavaScript.
- **Dates lisibles** (`todo_cli/web_dates.py`, filtres Jinja `date_relative`, `date_courte`, `date_longue`, `date_retard`, `moment`) :
  « aujourd'hui », « demain », « jeudi », « jeudi dernier », « 24 déc. », « en retard de 3 j », « hier à 21:12 ». Date exacte dans
  `<time datetime>` et en infobulle. Liste, tableau, agenda (titres des jours : « lundi 14 décembre »), fiche, archive.

### Modifié

- Les messages s'affichent **en bas de l'écran** (zone `aria-live`, hors du contenu : ils ne le décalent plus) et s'effacent seuls : 8 s,
  15 s s'ils proposent d'annuler, jamais pour une erreur ; pas tant que la souris ou le focus clavier est dessus.
- Plus de confirmation pour supprimer une tâche ni pour restaurer une version : l'annulation la remplace. Elle reste si le journal des
  changements est coupé (`[changes] enabled = false`), et pour le déplacement et la suppression définitive.

### Corrigé

- Le bandeau « modifiée ailleurs — Actualiser » (flux d'événements SSE) ne s'affichait jamais : `app.js`, chargé dans `<head>` pour poser le
  thème, cherchait le bandeau avant que la page soit lue. Il démarre maintenant une fois la page chargée.

## [4.35.0] - 2026-12-12

**Interface web : thème « Surligneurs », plus doux et plus accessible.**

### Modifié

- **Nouveau thème** (`todo_cli/static/app.css`) : encre bleue sur un fond gris-bleu clair, priorités et états en
  couleurs pastel. Il redéfinit les variables de Bootstrap 5.3 ; aucune page n'est réécrite. Thème sombre complet, qui
  suit toujours le réglage du système.
  - Texte toujours foncé sur les pastels (et clair sur fond sombre) : tous les couples passent le niveau AA des WCAG
    (5,8:1 au plus bas). Le badge « basse » (blanc sur cyan) ne l'atteignait pas.
  - Police **Atkinson Hyperlegible Next** (Mono pour la syntaxe de capture), conçue pour les lecteurs malvoyants, servie
    par jsDelivr comme Bootstrap (la CSP l'autorisait déjà) ; texte courant à 17 px.
  - Contour de focus clavier de 3 px sur tous les éléments ; boutons d'action de ligne de 36 px ; animations coupées si
    le système demande moins de mouvement.
  - Sur téléphone, chaque tâche de la liste devient un bloc (titre et actions, puis priorité, échéance et tags) au lieu
    d'un tableau qui défile de côté.
- **La couleur n'est plus le seul indice** : la priorité porte une icône de trois barres (classes `prio prio-<niveau>`),
  une échéance dépassée affiche « en retard » en toutes lettres et celle du jour « aujourd'hui ».
- Le menu signale la page en cours (`aria-current="page"`, pastille lilas) ; la fiche d'une tâche et son historique
  soulignent « Tâches », la fiche archivée « Archive », et une vue enregistrée allume le menu « Vues ».
- Toutes les pages reprennent le thème : boutons pleins et de suppression en pastel (fiche, archive, projets), en-tête
  « En retard » de l'agenda surligné, version choisie de l'historique en lilas, barres de progression (statistiques,
  étapes), menu déroulant, bouton désactivé lisible (« Ouvrir » du projet affiché).
- Sur téléphone, la boîte et l'archive passent aussi en blocs (classe `liste`), avec les libellés « Âge », « Terminée »
  et « Archivée » devant les valeurs ; projets, synchronisation et historique gardent un tableau qui défile de côté.

- **Affichage plus dense**, pour voir à peu près deux fois plus de tâches sans défiler : texte courant à 15 px,
  dates et métadonnées à 13 px, lignes de liste de 42 px au lieu de 63, barre de menu, champs et marges resserrés,
  filtres de la liste sur une seule ligne. Sur le tableau, les boutons passent à droite du titre (une ligne de moins
  par carte). Boutons d'action de 28 px à la souris (au-dessus des 24 px du WCAG 2.2), 36 px sur écran tactile.

### Ajouté

- **Icône d'onglet** : une coche menthe sur un carré bleu encre (`static/favicon.svg`, lilas en thème sombre), avec
  `favicon-32.png` et `apple-touch-icon.png` pour les navigateurs qui ne prennent pas le SVG et pour l'écran d'accueil
  des téléphones. `/favicon.ico` sert la version PNG, sans connexion.

## [4.34.0] - 2026-12-12

**RabbitMQ : l'enrichissement IA réparti entre des workers. Fin de l'intégration RabbitMQ (la copie du journal est abandonnée).**

### Ajouté

- **`[ai] via`** (`direct` par défaut, ou `amqp`) et **`inbox enrich --via`** : avec `amqp` **et le connecteur RabbitMQ
  activé**, `inbox enrich` n'appelle plus l'IA ; connecteur désactivé, `[ai] via = amqp` est ignoré et l'IA est appelée
  d'ici comme en 4.33.0 (les deux voies restent disponibles ; `--via direct` force l'appel d'ici, `--via amqp` refuse sans
  connecteur). Par les workers, il dépose une demande par courriel dans la file quorum `todo.ia` (exchange fanout du même nom, déclarés par
  `setup`) et rend la main. Ni `requests` ni clé d'API ne sont alors nécessaires sur la machine de la base.
  - La demande porte `modele`, `systeme`, `message` (le courriel entre balises), `max_tokens` et `tache` (`id`, `titre`,
    `rev`) : un worker n'a besoin ni de la base ni de la configuration de todo. `correlation_id` =
    `<projet>/<tâche>/<révision>`, `reply_to` = `todo.ia.resultats`.
  - **`[ai] amqp_ttl`** (3 600 s) : durée de vie d'une demande (propriété `expiration`) ; registre `amqp_ia.json` pour ne
    confier qu'une demande par tâche à la fois (un identifiant explicite ou `--force` renvoie quand même).
- **`todo amqp ai-worker`** (`--name`, `--count`) : prend les demandes une à une (`prefetch_count = 1`), appelle l'API avec la
  clé de sa machine, renvoie `{"statut": "fait", "proposition"}` ou `{"statut": "echec", "raison"}` sur `todo.ia.resultats`,
  puis acquitte. N'a pas besoin de `[ai] enabled`.
- `todo amqp consume` écoute `todo.ia.resultats` quand `[ai] via = amqp` et applique chaque proposition par la CLI :
  **`todo inbox enrich --apply FICHIER`** (- : entrée standard) valide la proposition comme en direct et l'écrit en une
  modification annulable ; tâche modifiée entre-temps : ignorée ; échec : `#ia-echec` et une note qui nomme le worker.
- `examples/amqp/ia_worker.py` : le même worker avec pika et requests seulement, qui documente le contrat.
- `docs/amqp.md` : section « Enrichissement IA réparti ». `todo amqp watch -e ia` et `-e ia.resultats`.

### Modifié

- `ia.appeler` accepte le modèle et les consignes d'une demande reçue ; l'écriture des résultats d'enrichissement est
  factorisée (`ia.ecrire`), commune à l'enrichissement direct et à `--apply`.

### Abandonné

- La copie du journal vers RabbitMQ (`[log] amqp`, `todo amqp logs`), prévue au document de conception, n'est pas réalisée.

## [4.33.0] - 2026-12-12

**RabbitMQ : les événements, optionnels, avec une durée de vie réglable.**

### Ajouté

- **Événements** (`[amqp] events`, désactivé par défaut) : après chaque commande qui modifie quelque chose, un événement part
  sur l'exchange topic `todo.events` (déclaré par `setup`), clé `<projet>.<commande>` (`maison.add`, `perso.done`…). Corps du
  webhook (`event`, `project`, `count`, `ids`, `tasks` et `titles`, `version`, `time`, `delivery`) ; `message_id` = `delivery`,
  `type` = la commande, persistant, confirmé par le broker. Broker injoignable : file de sortie, `todo amqp flush`.
- **`[amqp] events_ttl`** (43 200 s ; 0 = sans limite) : durée de vie d'un événement dans la file d'un abonné (propriété
  `expiration`) ; un événement périmé n'est jamais livré.
- **`[amqp] events_payload`** : `full` (défaut, tâches et titres, 20 tâches au plus) ou `ids` (identifiants seulement).
- **`todo amqp publish`** : un événement `resync` par projet (`--all-projects`), avec toutes ses tâches ; `--dry-run`.
- `todo amqp watch` affiche la durée de vie et le `type` des messages ; `-e events` guide vers `amqp.events` si l'exchange
  n'existe pas.
- `docs/amqp.md` : section « Événements » (corps, durée de vie et sa subtilité en tête de file, comparaison avec MQTT).
- Tests : le faux pika fait expirer les messages ; `tests/test_amqp_evenements.py` ; durée de vie vérifiée contre un vrai broker.

### Modifié

- Un seul appel après chaque commande publie l'événement et les étapes, sur une seule connexion ; l'avertissement d'un broker
  injoignable compte tous les messages en attente.

## [4.32.0] - 2026-12-12

**RabbitMQ : `todo amqp watch`, regarder passer les messages.**

### Ajouté

- `todo amqp watch` : affiche une **copie** des messages qui passent par un exchange (`-e` : `taches` par défaut, `etapes`,
  `resultats`, `rejets`, `inconnu`, ou un nom complet), filtrés par motifs de clé de routage (`-k`, répétable : `*` un mot,
  `#` zéro ou plusieurs ; ignorés sur un exchange fanout). `consume` et les workers ne perdent rien (publish/subscribe).
  - File temporaire `todo.watch.<machine>-<pid>`, exclusive, supprimée par le broker à la déconnexion ; ou `--durable NOM` :
    file `todo.watch.NOM` gardée entre deux lancements (`x-max-length` 10 000), qui rattrape ce qui est passé pendant l'absence.
    Le nom est choisi par todo (et non `amq.gen-…`) pour rester dans les droits `^todo\..*`.
  - Affichage : heure, exchange, clé, première ligne du message (`--full` : en entier), `message_id`, `correlation_id`,
    `reply_to`, `app_id`, raison d'un rejet ; `--format json` (une ligne par message, corps JSON décodé, en-tête sur stderr) et
    `plain` ; `--count`, `--seconds` ; arrêt propre sur Ctrl+C et SIGTERM.
- `docs/amqp.md` : section « Observer : todo amqp watch » (copie contre file de travail, motifs, file temporaire ou durable).
- Tests : le faux pika supprime les files exclusives à la fermeture de la connexion ; `tests/test_amqp_watch.py`.

## [4.31.0] - 2026-12-12

**RabbitMQ : les étapes confiées à des workers ; corriger un message refusé (`rejects --id`, `--edit`).**

### Ajouté

- **Étapes pour des workers** (`[amqp] steps`, désactivé par défaut) : les étapes ouvertes d'une tâche portant le tag
  `[amqp] steps_tag` (`worker`) partent sur l'exchange topic `todo.etapes` (clé `<projet>.<catégorie>`, catégorie = premier autre
  tag ou `general`) vers la file quorum `todo.etapes.<projet>`. Envoi après la commande (création, tag ajouté, étape ajoutée ou
  cochée), verrou de la base relâché.
  - `[amqp] steps_mode` : `sequential` (défaut, une étape à la fois ; la suivante part quand la précédente est cochée, par un
    worker ou à la main) ou `parallel` (toutes d'un coup).
  - Message JSON (`projet`, `tache`, `etape` avec `rang` et `total`, `mode`), `correlation_id` = `<projet>/<tâche>/<étape>`,
    `reply_to` = `todo.resultats`, `message_id` numéroté par envoi, persistant et confirmé. Registre `amqp_etapes.json` des
    étapes parties : rien n'est renvoyé sans raison.
  - Broker injoignable : file de sortie `amqp_outbox.json`, reprise au prochain envoi ou par **`todo amqp flush`**.
- `todo amqp consume` écoute aussi `todo.resultats` (exchange fanout et file quorum) quand les étapes sont activées : `fait` →
  note éventuelle puis `todo step done` par la CLI (`via amqp`) ; `echec` → note avec la raison, étape laissée ouverte et **pas
  renvoyée d'elle-même** (bloque la suite en mode séquentiel) ; tâche ou étape disparue, déjà cochée → ignoré ; résultat mal
  formé → `todo.rejets` avec la raison. Bilan d'arrêt avec le nombre d'étapes cochées.
- **`todo amqp push-steps ID`** : (re)envoie les étapes ouvertes d'une tâche `#worker`, en oubliant les envois en cours et les
  échecs.
- **`todo amqp rejects --id MESSAGE_ID`** (début du message_id) : ne vise que ce message, seul ou avec `--requeue` / `--drop` ;
  **`--edit`** l'ouvre dans l'éditeur (`$VISUAL`, `$EDITOR`, `vi`), republie la version corrigée (même `message_id`) et retire
  l'original (inchangé : rien ; JSON invalide : refusé, le message reste). Colonne `message_id` dans la liste.
- `examples/amqp/worker.py` : worker avec pika seul (`prefetch_count = 1`, acquittement après le résultat, `--commande` avec
  l'étape dans l'environnement, `--nom`, `--count`). `docs/amqp.md` : section « Étapes confiées à des workers », compte de worker.

### Modifié

- `todo amqp rejects --requeue` republie chaque message **dans sa file d'origine** (tâches, étapes ou résultats, d'après
  `x-todo-queue` ou `x-death`), en gardant `correlation_id` et `reply_to`.
- `todo amqp setup` déclare, si `[amqp] steps` est vrai, l'exchange `todo.etapes`, l'exchange et la file `todo.resultats`, et une
  file d'étapes par projet ; `project create`, `rename` et `delete` en tiennent compte.

## [4.30.0] - 2026-12-12

**RabbitMQ : l'entrée de tâches par une file par projet (`todo amqp consume`, `send`, `rejects`).**

### Ajouté

- `todo amqp consume` : consommateur permanent des files `todo.taches.<projet>`. Chaque message devient une tâche de la boîte de
  réception (tag `inbox`), créée **par la CLI** dans un sous-processus comme pour `mqtt listen` et l'API : `todo inbox add` pour
  un texte (saisie rapide, une ligne = une tâche, ligne indentée = description, doublons de la boîte ignorés), `todo add` pour
  un objet JSON aux mêmes champs que `POST /api/v1/tasks` (`titre`, `description`, `priorite`, `date_echeance`, `date_debut`,
  `recurrence`, `tags`, `apres`, `etapes`). L'historique note `via amqp`.
  - Acquittement **après** la création ; refus définitif (JSON invalide, champ inconnu, titre vide, date illisible, message vide
    ou de plus de 10 000 octets, projet disparu) : copie dans `todo.rejets` avec la raison (en-têtes `x-todo-reason`,
    `x-todo-project`, `x-todo-queue`), confirmée par le broker, puis acquittement de l'original.
  - Échec passager (base verrouillée, délai dépassé) : message rendu au broker après 2 s ; la file quorum le met en rejet
    elle-même après `x-delivery-limit` (5) livraisons (`x-death`, `reason = delivery_limit`).
  - Un même message n'est traité qu'une fois : registre `amqp_recus.json` des `message_id` (empreinte du contenu sans
    `message_id`), gardés `[amqp] retention` jours (7).
  - `[amqp] prefetch` (10) ; avec `--count N`, jamais plus de N messages confiés, et plus aucun après le dernier.
  - Projets créés ou supprimés pris en compte toutes les `[amqp] refresh` secondes (60), sans redémarrer.
  - Reconnexion automatique (1 s, 2 s, 5 s… jusqu'à 5 min) ; arrêt propre sur Ctrl+C et SIGTERM ; `--count`, `--seconds` ;
    formats text (horodaté) et json (une ligne par événement).
- `todo amqp send` : publie une tâche (texte, ou `--json`) sur `todo.taches` avec la clé du projet (`-p`), persistante, avec un
  `message_id`, `app_id` et `user_id`, et attend la confirmation du broker (*publisher confirms*). Entrée standard sans texte.
- `todo amqp rejects` : messages de `todo.rejets` et `todo.inconnu`, avec le projet et la raison (`x-todo-reason`, ou `x-death`
  traduit), sans les retirer ; `--requeue` les republie avec leur clé d'origine, `--drop` les supprime.
- `project create`, `rename`, `delete` : déclarent la file du nouveau projet et suppriment celle de l'ancien si elle est vide
  (gardée sinon, avec un avertissement) ; jamais d'échec de la commande si le broker est injoignable.
- `examples/amqp/` : `envoyer.py` (producteur avec pika seul), `todo-amqp-consume.service` (service utilisateur systemd).
- `docs/amqp.md` : entrée de tâches (formats, acquittement, refus, limite de livraisons, idempotence, rejets), compte de
  producteur limité à certains projets par les permissions de topic. README.
- Tests : le faux pika route les messages (`fanout`, `topic`, *alternate exchange*), gère consommateurs, acquittements, refus,
  *dead-lettering* et coupures ; parcours de bout en bout contre un vrai RabbitMQ (`-m rabbitmq`).

## [4.29.0] - 2026-12-12

**RabbitMQ : le connecteur AMQP, optionnel (`todo amqp check`, `setup`, `status`).**

### Ajouté

- Connecteur **RabbitMQ** (AMQP 0-9-1) avec la bibliothèque `pika`, en dépendance optionnelle (`pip install 'todo-cli[amqp]'`),
  importée seulement par `todo_cli/amqp.py` et seulement quand une commande en a besoin. **Désactivé** par défaut
  (`[amqp] enabled`) : sans lui, rien ne change.
- Réglages `[amqp]` : `enabled`, `url` (`amqp://…` ou `amqps://…`, prioritaire), `host`, `port`, `vhost` (`todo`), `username`,
  `password`, `tls`, `ca_file`, `timeout` (3 s, un seul essai), `prefix` (`todo`) ; variables `TODO_AMQP_*`. `config show`
  masque le mot de passe, y compris dans l'URL (`amqp://todo:****@…`).
- `todo amqp check` : connexion, produit et version du broker (antérieure à 3.8 : signalée), présence de chaque exchange et file
  par déclaration passive (rien n'est créé). Erreurs expliquées : identifiants refusés (avec le cas du compte `guest`, limité au
  serveur), vhost refusé, connexion refusée, nom d'hôte inconnu, port qui ne parle pas TLS.
- `todo amqp setup` (`--dry-run`, sans pika ni broker) : déclare, de façon idempotente, l'exchange `topic` `todo.taches` (clé de
  routage = projet, *alternate exchange* `todo.inconnu`), une file **quorum** durable par projet `todo.taches.<projet>`
  (`x-delivery-limit = 5`, *dead-letter exchange* `todo.rejets`) et les files de service `todo.rejets` et `todo.inconnu`. Résultat
  élément par élément : `créé`, `existant`, `lié`, ou `refusé` avec la raison (réglages différents, droits insuffisants) ; un
  refus n'arrête pas les autres déclarations.
- `todo amqp status` : messages en attente et consommateurs, file par file (absente : signalée).
- `admin doctor` : pika absent, URL invalide, `ca_file` introuvable, si le connecteur est activé.
- `docs/amqp.md` : préparation de RabbitMQ 3.8 sous Windows (vhost, utilisateur, droits limités à `^todo\..*`, interface de
  gestion, pare-feu, *feature flag* des files quorum, cookie Erlang), configuration, topologie expliquée. README : section
  « RabbitMQ ».
- Tests : faux pika (`tests/faux_pika/`, devant le vrai par `PYTHONPATH`) qui imagine un broker dans un fichier JSON et répond
  comme RabbitMQ (404, 406, 403) ; tests contre un vrai RabbitMQ (`-m rabbitmq`, `TODO_TEST_AMQP_URL`), ignorés sinon.

## [4.28.0] - 2026-12-11

**MQTT : la boîte de capture par MQTT (`todo mqtt listen`), testament et sessions persistantes.**

### Ajouté

- `todo mqtt listen` : écouteur permanent, abonné à `<préfixe>/+/inbox`. Chaque message devient une tâche de la boîte de capture
  du projet (une par ligne, saisie rapide, ligne indentée = description), via `todo inbox add` dans un sous-processus ; le texte
  n'est qu'une donnée, l'historique note `via mqtt`. Refusés (journalisés, acquittés) : projet inconnu, message vide ou de plus de
  10 000 octets, message retenu (effacé du broker). Formats text (horodaté) et json (une ligne par événement) ; `--count`,
  `--seconds` ; arrêt propre sur Ctrl+C et SIGTERM.
- **Session persistante** : identifiant fixe (`[mqtt] listener_id`, défaut `todo-listen-<machine>`), clean start à 0, session
  expiry interval (`[mqtt] session_expiry`, 7 jours), abonnement en QoS 1 : les captures publiées pendant l'absence de
  l'écouteur arrivent à son retour. PUBACK envoyé après la création de la tâche (au moins une fois ; renvoi DUP).
- **Testament** (*Last Will*) : `offline` retenu sur `<préfixe>/listener/status`, publié par le broker si l'écouteur disparaît
  sans DISCONNECT, après `[mqtt] will_delay` secondes (5) ; `online` / `offline` publiés par l'écouteur lui-même sinon.
- **Reconnexion automatique** avec délai croissant (1 s, 2 s, 5 s… jusqu'à 5 min).
- **Comptes dédiés** pour les processus permanents : `[mqtt] watch_username` / `watch_password` et `listener_username` /
  `listener_password` (vides = `username`), mots de passe masqués par `config show`. Avec `use_username_as_clientid` côté broker,
  chaque commande todo du même compte chassait `watch` (signalé par un utilisateur) ; une déconnexion 0x8E (« session reprise »)
  explique désormais la cause et la solution.
- **Accusé de capture** (MQTT 5) : réponse JSON sur le *response topic* du message, avec sa *correlation data*.
- Client MQTT : testament dans CONNECT (propriétés, QoS, retain), sessions persistantes (*session present*), accusé différé
  (`recevoir(acquitter=False)` puis `acquitter()`), option d'abonnement *retain as published*, et mise de côté des PUBLISH reçus
  pendant l'attente d'un PUBACK ou d'un SUBACK (messages en attente livrés dès la reconnexion : ils étaient perdus).
- `examples/mqtt/` : service utilisateur systemd de l'écouteur, crontab (état après minuit, alertes du matin, file d'attente).
- `docs/mqtt.md` : la boîte de capture par MQTT, exemples d'ACL vérifiés avec Mosquitto 2.0.18 (machine de todo, écouteur,
  observateur, téléphone, bouton limité à un projet, tableau de bord, `pattern` avec `%u`) et ce que produit un refus, un compte
  par processus permanent (`use_username_as_clientid`), `persistence true`, broker dans le
  cloud (TLS, pare-feu, keepalive et NAT), CONNECT de l'écouteur octet par octet. README.
- Tests : le faux broker gère sessions persistantes, messages en vol et en attente, testament (avec délai), *retain as published*,
  prise de contrôle d'un identifiant (DISCONNECT 0x8E) et `use_username_as_clientid`.

## [4.27.0] - 2026-12-10

**MQTT 5 : événements et alertes en QoS 1, tâche en cours, file d'attente.**

### Ajouté

- **MQTT 5** dans le client écrit à la main (`todo_cli/mqtt.py`), par défaut : propriétés (encodage et décodage de tout le
  registre de la norme), codes de raison détaillés (CONNACK, PUBACK, SUBACK, DISCONNECT envoyé par le broker), capacités du
  broker lues dans CONNACK (QoS maximale, messages retenus, keepalive imposé…). Réglage `[mqtt] protocol` (`5` ou `3.1.1`) ;
  un broker sans MQTT 5 est détecté et la solution indiquée.
- **QoS 1** : PUBLISH avec identifiant de paquet, attente du PUBACK ; 0x10 (« aucun abonné ») est un succès, un code ≥ 0x80
  un refus définitif. QoS ramenée à 0 si le broker l'impose.
- **Événements** : chaque modification publie `todo/<projet>/events/<commande>` (non retenu, QoS 1, JSON : `event`, `project`,
  `count`, `ids`, `titles`, `time`), avec durée de vie (`[mqtt] expiry`, 12 h), `content_type` et propriétés utilisateur
  `source` / `version`. Réglage `[mqtt] events`.
- **Alertes** : `todo mqtt remind` (`--all-projects`, `--dry-run`) publie `alerts/en_retard` et `alerts/aujourdhui` (message
  lisible, nombre, tâches), pour cron ; rien pour un projet sans retard ni échéance du jour.
- **Tâche en cours** : `todo/<projet>/active` (retenu) donne la dernière tâche démarrée (`id`, `titre`, `depuis`), effacé quand
  il n'y en a plus ; aussi dans `etat`.
- **File d'attente** (`mqtt_queue.json`) : un événement ou une alerte non acquitté est renvoyé à la prochaine connexion, dans
  l'ordre, avec le drapeau DUP et sa durée de vie restante ; expiré, il est abandonné. `[mqtt] queue_max` (500).
  `todo mqtt queue` (`--drop`) et `todo mqtt flush`.
- `todo mqtt check` affiche le protocole et, en MQTT 5, les capacités annoncées par le broker (valeurs par défaut signalées).
- `todo mqtt watch` : propriétés des messages reçus (durée de vie restante, type de contenu, propriétés utilisateur ; `properties`
  en JSON), abonnement en QoS 1 avec PUBACK, `--new-only` (« retain handling » 2 en MQTT 5), raison d'un DISCONNECT du broker.
- `docs/mqtt.md` : événements et alertes, file d'attente, cron du matin, MQTT 5 octet par octet (propriétés, PUBACK et codes de
  raison, options d'abonnement), Mosquitto 1.6 et l'identifiant de client vide en MQTT 5. README.
- Tests : faux broker MQTT 5 (propriétés, PUBACK et codes, retain handling, DISCONNECT, broker 3.1.1 seulement).

### Modifié

- Le protocole par défaut passe de MQTT 3.1.1 à MQTT 5 (`todo config set mqtt.protocol 3.1.1` pour revenir en arrière).
- `todo mqtt watch` s'abonne en QoS 1 (au lieu de 0).

## [4.26.0] - 2026-12-09

**MQTT : `todo mqtt watch`, s'abonner et regarder passer les messages.**

### Ajouté

- `todo mqtt watch` : s'abonne au broker et affiche les messages, d'abord les **retenus** (l'état connu, drapeau RETAIN à 1), puis
  les **nouveaux**, jusqu'à Ctrl+C (déconnexion propre, code 0). Filtre par défaut `<topic_prefix>/#` ; `-t FILTRE` (répétable,
  jokers `+` et `#` vérifiés avant connexion), `--count N`, `--seconds S`. Formats text (`retenu` / `nouveau`, charge vide signalée
  comme effacement), plain (heure, retain, qos, topic, charge échappée) et json (une ligne par message) ; bilan sur stderr hors du
  format text.
- `--hex` : chaque paquet MQTT envoyé (→) et reçu (←), avec son type et ses octets en hexadécimal, sur stderr.
- Client MQTT (`todo_cli/mqtt.py`) : SUBSCRIBE et SUBACK (refus 0x80 signalé), réception et décodage de PUBLISH (accusé PUBACK si
  le broker accorde QoS 1), keepalive par PINGREQ / PINGRESP, connexion perdue détectée ; attente avec `select`, y compris en TLS.
- Réglage `[mqtt] keepalive` (60 s, 2 au moins ; `TODO_MQTT_KEEPALIVE`).
- `docs/mqtt.md` : `todo mqtt watch`, retenu ou nouveau, et paquets SUBSCRIBE, SUBACK, PINGREQ détaillés octet par octet ;
  création d'une autorité et d'un certificat de broker acceptés par la vérification stricte de Python 3.13 (`keyUsage`).
- Tests : le faux broker gère les abonnements (messages retenus puis transmis, jokers, PINGREQ, refus, coupure).

## [4.25.0] - 2026-12-09

**MQTT : l'état des projets sur un broker, par un client écrit à la main.**

### Ajouté

- Publication MQTT : après chaque commande qui modifie quelque chose, l'état du projet est publié sur le broker de `[mqtt] host`,
  un topic **retenu** par valeur : `todo/<projet>/stats/a_faire`, `en_retard`, `aujourdhui`, `en_cours`, `a_trier`, `masquees`,
  `terminees_aujourdhui`, `todo/<projet>/prochaine/id`, `titre`, `echeance` (la tâche de `todo next`) et `todo/<projet>/etat`
  (tout en JSON, avec `maj`). `task move` publie aussi le projet de destination ; `project rename` et `project delete` effacent
  les topics de l'ancien nom (charge vide retenue). Les lectures ne publient rien.
- Client MQTT 3.1.1 minimal écrit à la main, sans dépendance (`todo_cli/mqtt.py`, `socket` et `ssl`) : CONNECT avec identifiants,
  CONNACK et ses codes de refus, PUBLISH en QoS 0 avec RETAIN, DISCONNECT, TLS avec vérification du certificat. Identifiant de
  client unique par processus.
- Groupe `todo mqtt` : `publish` (maintenant ; `--all-projects`, `--dry-run` sans broker), `clear` (efface les messages retenus
  d'un projet ; `--name` pour un projet disparu), `check` (connexion au broker). Formats text, table, plain, json.
- Réglages `[mqtt]` : `host`, `port`, `username`, `password` (masqué par `config show`), `tls`, `ca_file`, `topic_prefix`,
  `payload` (`full` ou `ids` : jamais de titre), `timeout`, `enabled` ; variables `TODO_MQTT_*`.
- Jamais bloquant : broker injoignable ou connexion refusée = avertissement sur stderr et au journal, jamais un échec de la
  commande ; le verrou de la base est relâché avant l'accès au réseau.
- `docs/mqtt.md` : Mosquitto sur un Raspberry Pi (comptes, ACL, TLS), abonnements avec jokers, republication par cron après
  minuit, et paquets MQTT détaillés octet par octet. README : section « MQTT ».
- Tests : faux broker MQTT (`tests/serveur_mqtt.py`) qui décode les paquets sans importer le code du programme.

## [4.24.0] - 2026-12-08

**Tableau kanban dans l'interface web.**

### Ajouté

- Interface web : page **Tableau** (`/board`, menu) en trois colonnes, **À faire**, **En cours** (tâches démarrées, `task start`) et
  **Terminé** (terminées depuis `[web] board_done_days` jours, 7 par défaut). Cartes : titre, priorité, échéance, 🔒, étapes, récurrence, tags ;
  ordre de `next`. Boutons ▶ (`task start`), ⏸ (`task unstart`), ✓ (`done`), ↺ (`task undone`) : de simples formulaires, sans JavaScript,
  qui réutilisent les actions existantes (aucune nouvelle route d'écriture). Filtres recherche, tag, priorité ; tâches masquées absentes ;
  bandeau « modifié ailleurs » comme la liste.
- Réglage `[web] board_done_days` (`TODO_WEB_BOARD_DONE_DAYS`).

## [4.23.0] - 2026-12-08

**Rappel par courriel, sur le téléphone.**

### Ajouté

- `todo reminder check --summary` : affiche seulement le résumé d'une ligne du rappel (`⚠ 2 en retard · 1 aujourd'hui · 📥 3`),
  sans couleur, et rien s'il n'y a rien à signaler ; ne touche pas au fichier de `--write-status`. Refusé avec `--write-status`,
  `--once-a-day` et `--format json|plain|table`.
- `examples/cron/rappel-courriel.sh` : envoie le rappel par la commande `mail` (objet : le résumé ; corps : le rappel complet),
  rien quand il n'y a rien à signaler ; tous les projets par défaut, comme `reminder check` (`RAPPEL_PROJET` pour un seul) ;
  variables `RAPPEL_DEST`, `RAPPEL_SUJET`, `RAPPEL_SOON`, `RAPPEL_LIMIT`, `RAPPEL_PROJET`, `TODO_BIN`. Aucun code SMTP dans todo-cli.
- README : configuration de msmtp et de `mail` (mailutils), essai et ligne cron (« Par courriel, sur le téléphone »).

## [4.22.0] - 2026-12-07

**Date de début : masquer une tâche jusqu'au…**

### Ajouté

- `todo add … --wait DATE` et `task edit --wait DATE` (`none` pour la retirer) : date de début d'une tâche (champ `date_debut`), mêmes
  formats que `--due`. Tant qu'elle n'est pas atteinte, la tâche à faire est masquée de `list`, `next`, `reminder check` et `agenda` ; elle
  n'est jamais supprimée. Une date de début postérieure à l'échéance est refusée (`wait_after_due`, y compris par `task edit --due` et
  `task postpone`).
- `list --waiting` (seulement les tâches masquées) et `--with-waiting` (les inclure), aussi pour les actions en lot (`done --all` épargne
  les tâches masquées, `--with-waiting` les inclut). En mode texte, `list` indique combien de tâches sont masquées.
- Récurrences : l'occurrence suivante reçoit une date de début décalée du même écart avant sa nouvelle échéance (« visible 7 jours avant »).
- Colonne `wait` (`--columns`), ligne « Début » de `show`, champ `date_debut` en JSON, export et import ; `admin doctor` signale une date de
  début invalide ou postérieure à l'échéance.
- API : champ `date_debut` en lecture, en création et en modification (`null` la retire), paramètres `waiting` et `with_waiting` de
  `GET /tasks`, réponse 422 `wait_after_due` ; OpenAPI à jour.
- Interface web : champ « Masquée jusqu'au » dans les formulaires d'ajout et de modification, badge 💤, filtre « Masquées ». TUI : ligne de la
  fiche et touche `W`. Serveur MCP d'exemple : argument `wait` de `add_task` et `edit_task`.

## [4.21.0] - 2026-12-07

**Remise à zéro complète.**

### Ajouté

- `todo admin reset --full` : remet à zéro tous les projets (listes, archives, historique, journal des changements, sauvegardes, pièces jointes,
  états de synchronisation). Tout est déplacé dans `<stockage>/.reset/<date>/`, rien n'est détruit ; confirmation en tapant `RESET` (`-y` pour
  l'omettre) ; `--keep-projects` garde les projets (vidés). La configuration, `machine_id`, les rappels, les vues et la corbeille des projets sont conservés.
  Le journal des changements reçoit une entrée `resync`. `reset` sans `--full` est inchangé.

## [4.20.0] - 2026-12-07

**Serveur MCP en écriture, jeton en lecture seule.** Quatrième et dernière étape de l'étude sur l'intégration d'une IA.

### Ajouté

- `[server] read_token` (`TODO_SERVER_READ_TOKEN`) : second jeton de l'API, en lecture seule ; toute écriture est refusée (403
  `read_only_token`). Masqué par `config show` ; le serveur refuse de démarrer s'il est égal à `[server] token`.
- En-tête `X-Todo-Via` (ex. `mcp`) : le client qui écrit par l'API est noté dans l'historique des tâches (champ `via` des versions,
  `edit (via mcp)` dans `task history`) et dans le journal (`client=mcp`).
- `examples/mcp/todo_mcp.py` : outils d'écriture avec `TODO_MCP_WRITE=1` (`add_task`, `edit_task`, `add_note`, `add_steps`, `complete_task`,
  `move_task`, `revert_task`). Aperçu par défaut (`dry_run`), écriture seulement avec l'`etag` de l'aperçu (412 si la tâche a changé),
  écritures marquées `via mcp`. Sans la variable, le serveur reste en lecture seule.
- OpenAPI : réponse 403 `read_only_token` sur les écritures, champ `via` des versions.

## [4.19.0] - 2026-12-07

**Enrichissement des courriels par une IA, intégré : `inbox enrich`.** Troisième étape de l'étude sur l'intégration d'une IA.

### Ajouté

- `todo inbox enrich [ID…] [--max N] [--force] [--dry-run] [--format json]` : fait compléter par Claude les tâches reçues par courriel
  (titre, étapes, tags, échéance, priorité, résumé en note). Sans identifiant : les courriels de la boîte jamais enrichis, les plus anciens
  d'abord. Une écriture ordinaire par tâche (historique, hooks `on_edit`, webhook, une sauvegarde par passage) ; tag `ia` ; description
  intacte. L'IA n'a aucun outil : todo valide son JSON et l'applique lui-même. Échec : tag `ia-echec` et note. La base n'est pas verrouillée
  pendant les appels ; une tâche modifiée entre-temps n'est pas écrasée.
- `inbox fetch --enrich` / `--no-enrich` : enrichit les tâches relevées (les hooks `on_add` les reçoivent enrichies) ; un échec de l'IA ne
  change pas le code de sortie de la relève.
- Section `[ai]` : `enabled` (faux par défaut), `model`, `api_key` (masquée par `config show`), `api_key_file` (chmod 600), `max_per_run`,
  `max_chars`, `senders`, `timeout`, `enrich_on_fetch`, `url` ; clé aussi lue dans `ANTHROPIC_API_KEY`.
- `admin doctor` : `ai_key_in_config`, et avec `[ai] enabled` : `ai_api_key`, `ai_requests_missing`, `invalid_ai_url`.

## [4.18.0] - 2026-12-07

**Exemple : enrichissement des courriels par une IA (hook et script).** Deuxième étape de l'étude sur l'intégration d'une IA.

### Ajouté

- `examples/ia/todo_ia.py` : hook `on_add` qui fait compléter par Claude chaque tâche reçue par courriel (titre, étapes, tags, échéance,
  priorité, résumé en note). File d'attente et travailleur détaché (un seul à la fois, 10 tâches au plus par passage), commandes `worker` et
  `enrich ID… [--dry-run]`. L'IA n'a aucun outil : elle renvoie un JSON que le script valide et applique lui-même à cette seule tâche.
  Échec non bloquant (tag `ia-echec`), pas d'enrichissement en double (tag `ia`), description intacte, retour au courriel brut par `task revert`.
- Dépendance facultative `ai` (`requests`) : `pip install 'todo-cli[ai]'`.

## [4.17.0] - 2026-12-06

**Exemple : serveur MCP en lecture seule.** Première étape de l'étude sur l'intégration d'une IA.

### Ajouté

- `examples/mcp/todo_mcp.py` : serveur MCP (stdio) qui laisse Claude Desktop ou Claude Code consulter les tâches (`list_tasks`, `get_task`, `agenda`,
  `stats`, `inbox`, `task_history`, `list_projects`) par l'API REST, avec le client Python (`requests`). Lecture seule : aucune écriture possible.

## [4.16.0] - 2026-12-06

**Courriels reçus : l'origine passe dans un champ à part.**

### Modifié

- `inbox mail` et `inbox fetch` n'écrivent plus « De : … » dans la description : elle ne contient que le corps du message. L'expéditeur (nom et
  adresse), la date d'envoi et le Message-ID vont dans le nouveau champ `source`. Les tâches déjà reçues ne sont pas modifiées.

### Ajouté

- Champ facultatif `source` (`{"type": "mail", "de", "adresse", "date", "message_id"}`) : affiché par `show`, la fiche web et la TUI ; présent en JSON,
  dans l'API (schéma OpenAPI `Tache`), l'export, l'import et la synchronisation ; conservé par la modification, le retour en arrière, l'archivage et
  le déplacement. Absent des tâches sans origine.

## [4.15.0] - 2026-12-05

**Historique des tâches (étape 3 : interface web et TUI).** Dernière étape de l'historique.

### Ajouté

- Web : page `/tasks/ID/history` (versions, comparaison d'une version avec l'état actuel) et bouton « Restaurer cette version » (confirmation, ETag,
  CSRF) ; lien « 🕘 Historique » dans la fiche.
- TUI : touche `H` dans la fiche (liste des versions, comparaison avec l'état actuel, `R` restaure après confirmation) ; méthodes `historique` et
  `revenir` du client.

## [4.14.0] - 2026-12-05

**Historique des tâches (étape 2 : retour en arrière).**

### Ajouté

- `task revert ID [--to N] [--dry-run] [--format]` : revient à une version de l'historique (par défaut la dernière dont le contenu diffère de
  l'état actuel). Écriture ordinaire : nouvelle version « revert », sauvegarde (`undo`), hooks `on_revert` / `on_change`, webhook, journal.
- API : `GET /tasks/{id}/history` et `POST /tasks/{id}/revert` (OpenAPI à jour).
- Réglage `[history] attachments_days` (30 ; 0 = jusqu'à `attachment gc`) : les pièces détachées sont purgées de la corbeille après ce délai ;
  un retour en arrière les récupère tant qu'elles y sont.
- Hook `on_revert` (réglage `[hooks] on_revert`).

## [4.13.0] - 2026-12-05

**Historique des tâches (étape 1 : enregistrement et lecture).** Chaque écriture d'une tâche conserve la version précédente.

### Ajouté

- `task history ID [--version N] [--diff] [--purge] [--all] [-y]` : versions (numéro, date, machine, commande, champs modifiés), contenu d'une
  version, différences avant → après, purge d'une tâche ou de tout le projet ; tous les formats de sortie.
- Réglages `[history] enabled` (true), `max_versions` (20) et `retention_days` (90 ; 0 = sans limite de durée), avec leurs variables `TODO_HISTORY_*`.
- Base `todo_history` par projet, copiée dans les sauvegardes et restaurée avec elles (`undo`, `admin restore`) ; filet de sécurité d'une restauration compris.
- `admin doctor` : `history_invalid`, `history_orphan`, `history_archived`, `history_stale`.

### Règles

- L'historique est local (la synchronisation ne l'échange pas) ; les versions reçues par `sync` y sont enregistrées.
- Archivage : historique supprimé ; `archive restore` : version initiale. Suppression, `task move` et `admin reset` : historique supprimé.
- Import : nouvelle tâche = version initiale ; `--update` = modification ordinaire ; `--replace` = versions initiales. L'export reste inchangé.
- Aucun changement de comportement visible hors de ces commandes ; le retour en arrière (`task revert`) vient en 4.14.0.

## [4.12.0] - 2026-12-05

**Description des projets.**

### Ajouté

- `project create --description/-d` et `project describe NOM [TEXTE] [--clear]` : une ligne de 200 caractères au plus, rangée dans `projet.json` du
  dossier du projet (elle suit le renommage et la corbeille).
- La description apparaît dans `project list` / `project current` (texte, table, plain, JSON), dans `GET /projects` (schéma OpenAPI), dans l'interface
  web (création, modification, page des projets, en-tête de la liste, infobulle du sélecteur) et dans le sélecteur de projet de la TUI.

### Modifié

- `project list --format plain` : colonne `description` ajoutée en dernière position.

## [4.11.0] - 2026-12-05

Interface web : **synchronisation**.

### Ajouté

- Encart « Dernière synchronisation » au-dessus de la liste (⚠️ si plus ancienne que `[sync] stale_after`) et bouton **Synchroniser maintenant**.
- Page `/sync` (menu *Synchro*) : références liées au projet affiché, synchronisation de l'une ou de toutes ; bilan affiché (reçu, envoyé, versions remplacées).
- `rappel.synchronisation(dossier=…)` et `rappel.duree_ecoulee` publique ; `Moteur.lancer(…, delai=…)` pour les appels longs (300 s pour une synchronisation).

## [4.10.0] - 2026-12-04

Interface web : **projets**.

### Ajouté

- Page `/projects` (menu *Projets*) : projets avec compteurs et liaisons de synchronisation (adresse, projet distant, dernière synchronisation) ;
  création (avec « l'ouvrir ensuite »), ouverture, renommage (le projet affiché suit ; la liaison de synchronisation est conservée) et suppression
  confirmée par la saisie du nom (corbeille ; `default` protégé). Les erreurs de la commande (nom invalide, projet existant…) sont affichées telles quelles.
- Tests : `tests/test_web_projets.py` (21).

### Modifié

- `garde.etats(dossier=None)` accepte le dossier d'un projet (la page lit les états de chaque projet sans le sélectionner).

## [4.9.0] - 2026-12-04

Interface web : **archive**.

### Ajouté

- Page `/archive` (menu *Archive*) : liste paginée des tâches archivées du projet avec recherche, tag, ancienneté et tri ; fiche en lecture seule (`/archive/ID`) ;
  boutons *Restaurer* et *Supprimer définitivement* (confirmation ; la purge laisse une tombe pour la synchronisation et reste annulable par `undo`).
- Tests : `tests/test_web_archive.py` (13).

### Modifié

- La pagination de la page de liste est factorisée (`tranche`) pour servir aussi l'archive ; aucun changement de comportement.

## [4.8.0] - 2026-12-03

Synchronisation, étape 7 : **scénarios à deux instances** et **guide de déploiement**. Aucun changement de comportement.

### Ajouté

- `tests/test_sync_scenarios.py` (19 tests, référence réelle + machine locale en sous-processus) : partition réseau avec modifications, notes et suppressions des deux côtés ;
  longue absence (journal purgé, tombe encore valide, tombe expirée) ; panne simulée à chacun des sept premiers appels d'un échange complet, suivie d'une reprise qui converge ;
  dérive d'horloge (machine en avance, en retard, écriture après recul) ; séquence mixte (modifications, notes, suppression, archive, récurrence terminée des deux côtés).
- `docs/deploiement.md`, section 10 « Synchroniser plusieurs machines » : prérequis, première synchronisation, marche courante, absences et reprise, dépannage (pare-feu Windows, proxy, jeton, projet), limites.
- README : paragraphes « Horloges » et « Pannes en cours d'échange », « Une machine qui revient après longtemps » réécrit d'après le comportement constaté.

### Comportements constatés et documentés (inchangés)

- Après expiration d'une tombe (`[sync] tombstone_retention`), la suppression n'est plus transmise : la tâche reste chez la machine absente, sans être renvoyée tant qu'elle n'y est pas modifiée, puis revient à la référence.
- Avec une horloge en avance, la machine fautive gagne les conflits ; un `--pull --push` enchaîné annonce « gardée(s) » au pull mais ne nomme pas la version perdue à la référence (un `--push` seul la nomme).

## [4.7.0] - 2026-12-01

Synchronisation, étape 6 : **automatisation**. `todo sync --follow` garde une machine synchronisée sans intervention ; `reminder` signale une synchronisation ancienne.

### Ajouté

- **`todo sync --follow [URL]`** (`-f`) : reste actif jusqu'à Ctrl-C, SIGTERM ou `--duration SECONDES`. Synchronise au démarrage, puis dès que la référence change (flux SSE, reprise automatique après une coupure), dès que le journal local change, et toutes les `--interval` secondes par une synchronisation de contrôle. Les changements rapprochés sont groupés. `--pull` / `--push` restreignent le sens (les deux par défaut), `--create-project` vaut pour le premier envoi, `--format json` émet un objet par synchronisation utile.
- **Robustesse** : un échec au premier essai (adresse, jeton, projet) arrête tout (code 1) ; une panne ensuite est rattrapée seule (essais espacés de 5 s doublés jusqu'à 5 min, « Synchronisation rétablie ») ; un flux refusé (503) laisse les vérifications périodiques ; SIGTERM termine la synchronisation en cours (arrêt propre sous systemd).
- Réglages **`[sync] interval`** (300 s ; 0 = seulement sur événement) et **`[sync] stale_after`** (24 h ; 0 = pas d'alerte), `--interval`.
- **`reminder check`** : ligne « 🔄 Dernière synchronisation il y a … » pour les projets déjà synchronisés, en alerte (même sans autre rappel) au-delà de `stale_after` ; `--format json` : clé `synchronisation` (`liens`, `derniere`, `heures`, `ancienne`, ou `null`).
- **`examples/sync/`** : service systemd `--follow`, timer + service oneshot, crontab avec `flock`.

### Compatibilité

- Aucune rupture. `--interval` et `--duration` sans `--follow`, ou `--follow` avec `--dry-run` / `--full`, sont refusés (code 2).

## [4.6.0] - 2026-12-01

Synchronisation, étape 5b : **récurrences**, **`undo` propagé** et **garde-fou** des opérations qui vident un projet synchronisé.

### Corrigé

- **L'occurrence créée en terminant une tâche récurrente n'apparaissait pas dans le journal des changements** : un pull incrémental ne la recevait jamais (il fallait une lecture complète). `done` (et les commandes d'étapes qui terminent) ajoute maintenant une entrée `add` pour l'occurrence suivante.

- **`sync --push --create-project --dry-run` échouait** (« le projet n'existe pas ») quand le projet est absent de la référence : la simulation ne crée pas le projet, mais l'arbitrage s'exécutait quand même sur un projet inexistant. La référence répond maintenant par un bilan simulé (tout serait ajouté, `projet_a_creer: true`) et le client l'indique. Correction **côté référence** : mettez-la à jour.

### Ajouté

- **Identifiant déterministe de l'occurrence suivante** (UUID v5 dérivé de l'identifiant de la tâche terminée) : deux machines qui terminent la même tâche récurrente avant de se synchroniser créent la même occurrence, arbitrée comme une seule tâche (plus de doublon). Si l'occurrence existe déjà (reçue d'une autre machine, ou archivée), `done` la relie sans en créer une deuxième ; `undo` puis `done` recrée la même.
- **Garde-fou `reset` / `data import --replace`** sur un projet synchronisé (un état `sync_*.json` existe) : la commande annonce le nombre de suppressions qui se propageront et l'adresse concernée, puis demande de **taper le nom du projet**. Sans terminal, `import --replace -y` est refusé (code 1, `sync_guard` au journal) sauf avec la nouvelle option **`--propagate`**. `--dry-run` ne demande rien ; un projet jamais synchronisé se comporte comme avant.
- Tests : `undo` envoyé comme une modification ordinaire (modification annulée, suppression annulée à la référence).
- README : complétion sous **Git Bash** (`ARGCOMPLETE_USE_TEMPFILES=1`).

### Compatibilité

- Les occurrences déjà créées gardent leur identifiant aléatoire ; seules les suivantes sont déterministes. `admin restore` n'est pas couvert par le garde-fou.

## [4.5.0] - 2026-12-01

Synchronisation, étape 5a : **l'archive** et le **lien avec le projet distant**. Les récurrences et le garde-fou de `reset` / `import --replace` suivent (étape 5b).

### Ajouté

- **L'archive se synchronise.** L'emplacement (liste ou archive) fait partie de la version d'une tâche : archiver ou récupérer change la révision, donc la version la plus récente décide aussi de l'endroit où la tâche vit, au pull comme au push. Corrige un cas muet : une tâche terminée puis archivée avant son premier envoi restait « à faire » sur la référence. Le bilan indique `archivees`.
- API : **`GET /archive`** (`limit`, `start`, `total`) et **`Client.archive_page()`** ; `archive list --format json --with-total` ; dans le flux de changements, une tâche passée à l'archive porte `archived: true` et, avec `include_docs`, sa version archivée dans `task` ; `archivee` dans les tâches de `POST /sync/push`.
- **Le projet distant est retenu** dans l'état de synchronisation : renommer le projet local ne casse plus le lien avec la référence. Le message d'un projet introuvable suggère `--remote-project` (renommage sur la référence).

### Modifié

- `todo sync` vérifie la version de la référence (`GET /health`) : en dessous de la 4.5.0, il s'arrête avec un message (les deux machines doivent connaître l'archive).
- Le bilan ne contient plus `ignorees` (les tâches archivées n'étaient ignorées que jusqu'à cette version) ; le statut `ignoree` de `resultats` disparaît.

### Compatibilité

- Mettez la référence à jour **avant** les autres machines. Le renommage et la suppression d'un projet ne sont pas propagés (décision de conception).

## [4.4.0] - 2026-11-30

Synchronisation, étape 4 : **`todo sync --push`**. Une machine envoie à la machine de référence ce qu'elle n'a pas encore vu ; la référence arbitre. Avec `--pull`, la synchronisation devient bidirectionnelle.

### Ajouté

- **`todo sync --push [URL]`**, seul ou avec `--pull` (on tire d'abord, puis on envoie ; un bilan par sens). Options : `--create-project`, `--remote-project`, `--dry-run` (aussi côté référence : elle calcule le bilan sans rien écrire), `--format json`.
- **Un seul arbitre, dans les deux sens** : la version la plus récente gagne ; une version plus ancienne qui arrive est refusée et signalée ; une suppression plus récente que la tâche l'emporte, une modification plus récente que la tombe ressuscite la tâche.
- **Fusion des notes** : quand les deux machines ont modifié la même tâche depuis leur dernière synchronisation (divergence), la plus récente gagne mais les notes des deux versions sont réunies (sans doublon, dans l'ordre des dates) ; la fusion est une nouvelle version, plus récente que les deux.
- **Rapport des écrasements** dans les deux sens (`ecrasees` : titre, révisions, `perdante` = `locale` ou `entrante`, `cause`), y compris les suppressions qui emportent une version non échangée. Rien n'est écrasé en silence.
- **Base de synchronisation** : `sync_<empreinte>.json` retient, par tâche, la version de la référence vue en dernier, en plus de la séquence du journal. Elle distingue « pas encore envoyé » de « divergence » et permet de n'envoyer que le changé. Un état de la 4.3 (sans base) déclenche une lecture complète.
- **`--create-project`** : le projet n'est créé sur la référence que sur demande explicite ; sans l'option, l'envoi s'arrête avec un message qui la propose.
- API : **`POST /sync/push`** (corps `{"tasks": [{"task", "base"}], "tombstones": {}}`, paramètres `create_project`, `dry_run`), `Client.pousser()`, OpenAPI à jour. La route lance `todo sync --receive` (option interne), sérialisée avec les autres écritures de l'API.
- Le bilan du pull indique `fusionnees`.

### Modifié

- `todo sync` sans `--pull` ni `--push` : message d'usage (code 2).
- Envoi par lots de 200 tâches ; la base locale n'est jamais modifiée par un envoi.

### Compatibilité

- Aucune rupture : `--pull` se comporte comme en 4.3 (le premier pull après la mise à jour relit tout pour construire la base).

## [4.3.1] - 2026-11-30

### Corrigé

- **Adresse de serveur sans `http://`** (`todo sync --pull 192.168.1.5:8765`, `todo tui --url hote:8765`, `[client] url`) : l'erreur était `serveur injoignable : InvalidSchema`, sans aucune requête envoyée. Le client refuse maintenant l'adresse tout de suite, avec un message qui dit quoi faire (« elle doit commencer par http:// ou https:// »), et les erreurs d'adresse de `requests` ne passent plus pour une panne réseau.

## [4.3.0] - 2026-11-30

Synchronisation, étape 3 : **`todo sync --pull`**, premier bénéfice visible du plan. Une machine copie ce qu'une machine de référence (`todo serve`) a de plus récent ; rien n'est envoyé, donc aucun conflit possible à ses dépens.

### Ajouté

- **`todo sync --pull [URL]`** (groupe `data`, raccourci `todo sync`) : lit la référence par l'API (journal des changements, tâches, tombes) et applique, tâche par tâche, **la version la plus récente** (`rev`/`origine`/`maj`). Options : `--remote-project`, `--full`, `--dry-run`, `--format json`. Le jeton est celui du client (`TODO_CLIENT_TOKEN`).
- Point de reprise `sync_<empreinte>.json` par couple serveur/projet ; relecture complète si le journal ne le couvre plus (410), si le fichier est abîmé ou avec `--full`.
- **Rapport des écrasements** : une version écrite sur cette machine et remplacée par une version plus récente de la référence est listée (`ecrasees`, message `Version locale écrasée`), jamais en silence. Les versions locales plus récentes sont gardées (`conservees`).
- Les suppressions se propagent par les tombes (étape 2) : tombe plus récente que la tâche locale → suppression locale et tombe adoptée ; tâche plus récente que la tombe → gardée.
- API : `GET /tombstones` (tombes du projet, avec le jeton), `Client.tombes()` ; OpenAPI mise à jour.
- Le pull est sauvegardé comme une écriture (`todo undo` l'annule) et journalisé dans les changements locaux.

### Notes

- La lecture du réseau se fait avant de prendre le verrou local.
- Les tâches archivées ici ne sont pas touchées (étape 5). Les pièces jointes ne voyagent pas : seules leurs métadonnées, sans le lien local.
- Le journal des changements ne porte toujours pas `rev` : le pull compare les versions des tâches elles-mêmes (`include_docs`), ce qui n'en a pas besoin.

### Compatibilité

- Aucune rupture : nouvelle commande, nouvelle route, aucun format existant modifié.

## [4.2.0] - 2026-11-30

Synchronisation, étape 2 : la trace des suppressions. Rien ne se synchronise encore ; sans cette trace, une machine ne pourrait pas distinguer une tâche supprimée d'une tâche qu'elle n'a jamais reçue.

### Ajouté

- **Tombes** : fichier `tombstones.json` par projet, hors base et hors sauvegardes (`undo`/`restore` n'y touchent pas). Chaque suppression réelle y inscrit l'identifiant, une révision postérieure à la dernière version de la tâche et la date, sans titre ni contenu. Concernées : `task remove`, `task undone` (occurrence suivante annulée), `archive purge`, `task move` (dans le projet source), `admin reset`, `data import --replace` (tâches absentes du fichier), et `undo`/`restore` pour les tâches qui disparaissent. Archiver ou récupérer ne crée pas de tombe.
- Réglage `[sync] tombstone_retention` (`TODO_SYNC_TOMBSTONE_RETENTION`) : mois de conservation des tombes, 3 par défaut, 0 = jamais purgées. La purge se fait au fil des suppressions.
- Une tâche restaurée (`undo`, `restore`) ou réécrite après sa suppression est plus récente que sa tombe et redevient vivante.
- `admin doctor` : `tombstones_unreadable` (fichier illisible ou entrées invalides). Un fichier illisible est mis de côté en `tombstones.json.corrompu`, jamais écrasé en silence.

### Compatibilité

- Aucune rupture : le fichier est créé à la première suppression, les bases existantes se lisent telles quelles.

## [4.1.0] - 2026-11-30

Synchronisation, étape 1 : chaque tâche porte désormais une révision, et chaque machine une identité. Rien ne se synchronise encore ; c'est le socle des étapes suivantes.

### Ajouté

- **Révision par tâche** : champs `rev` (entier, +1 à chaque enregistrement), `origine` (machine qui a écrit) et `maj` (horloge hybride, ne recule jamais pour une tâche). Visibles dans `list --format json`, l'API REST et `show`, absents de l'export JSON.
- **Identité de la machine** : réglage `[sync] machine` (`TODO_SYNC_MACHINE`), sinon identifiant aléatoire conservé dans `machine_id` à la racine du stockage.
- `admin doctor` : `invalid_revision` (avertissement, réparable).

### Modifié

- Toute écriture de tâche (ajout, modification, étapes, notes, pièces jointes, archivage, déplacement, import) passe par un point d'entrée unique qui estampille la révision. Les tâches existantes sont estampillées à leur prochaine écriture.
- `undo` et `restore` donnent aux tâches restaurées une révision supérieure à celle qu'elles remplacent ; les tâches inchangées ne sont pas touchées.
- L'ETag d'une tâche change avec sa révision.

### Compatibilité

- Aucune rupture : les champs sont facultatifs à la lecture, une base de la 4.0 se lit telle quelle.

## [4.0.0] - 2026-11-30

Version jalon : elle regroupe la série 3.x (étapes, pièces jointes, capture rapide, hooks et webhook, API REST, interface web, TUI, pagination, flux de changements) et ne change aucun comportement par rapport à la 3.35.0.

### Compatibilité

- **Aucune rupture** : commandes, options, sorties `--format json`, codes de sortie, réglages, format d'export JSON et bases existantes sont inchangés. Le passage à une version majeure marque l'étape franchie ; une base de la 3.x se lit telle quelle.

### Modifié

- Numéro de version (`todo --version`) et exemples de la documentation (`@v4.0.0`).

## [3.35.0] - 2026-11-30

### Documentation

- **Guide de déploiement** (`docs/deploiement.md`) : flux de changements derrière un proxy (étape 6 de l'étude). Budget de threads gunicorn : chaque flux long polling ou SSE garde un thread, donc
  `--threads` ≥ `changes_max_feeds` + `changes_max_streams` + 4 (les exemples passent de 8 à **16** threads) ; bloc nginx dédié (`proxy_buffering off`, `proxy_read_timeout` > `changes_heartbeat`), `flush_interval -1` pour Caddy ;
  limites à connaître (un thread par flux, journal borné, 410).

### Tests

- Robustesse du journal des changements : écritures concurrentes sur plusieurs projets et commandes (ni doublon ni trou de séquence), toute tâche créée présente dans le journal, une panne du journal
  (fichier illisible, en lecture seule) ne fait pas échouer la commande, `undo` n'efface pas l'historique, projet sans journal, et **gunicorn réel** avec des flux SSE ouverts (requêtes ordinaires toujours servies,
  `: keepalive`, limite de flux et 503).

## [3.34.0] - 2026-11-30

### Ajouté

- **Flux SSE du journal des changements** (étape 5 de l'étude) : `GET /changes?feed=eventsource` (`text/event-stream`), un événement `change` par entrée, reprise par `Last-Event-ID`,
  messages de maintien `: keepalive`, événement `gone` si le journal ne couvre plus la séquence. Mêmes filtres et `include_docs` que le flux normal.
  Réglages `[server] changes_max_streams` (4 flux ouverts au plus ; au-delà 503) et `changes_heartbeat` (15 s). OpenAPI mis à jour ; `Client.suivre_changements()` (générateur, reconnexion automatique).
- **TUI** : la liste se recharge toute seule quand un autre client (web, CLI, API) modifie le projet affiché.
- **Interface web** : la page de liste affiche un bandeau « Les tâches ont été modifiées ailleurs — Actualiser » (route `GET /events`, protégée par la session, sans contenu de tâche).

## [3.33.0] - 2026-11-30

### Ajouté

- **Long polling du journal des changements** (étape 4 de l'étude) : `GET /changes?feed=longpoll&timeout=S` attend qu'un changement arrive après `since` (surveillance du fichier, deux fois par seconde)
  au lieu de répondre une liste vide ; `results` vide à l'expiration. Réglages `[server] changes_max_wait` (30 s, plafond du `timeout`) et `changes_max_feeds` (4 requêtes en attente au plus ; au-delà 503 `too_many_feeds`).
  OpenAPI mis à jour ; `Client.attendre_changements()`.
- `todo changes --follow` (`-f`) : affiche les nouveaux changements au fil de l'eau, `--duration` pour s'arrêter seul ; avec `--format json`, un objet JSON par ligne. Sans `--since`, part de maintenant.

## [3.32.0] - 2026-11-30

### Ajouté

- **Journal des changements** (étapes 1 à 3 de l'étude « flux de changements ») : chaque projet tient `changes.jsonl`, un registre ordonné et en ajout seulement des tâches modifiées
  (séquence par projet attribuée sous verrou, identifiant, type, date ; jamais le contenu des tâches). Tenu par le même point d'ancrage que les hooks, donc aussi quand aucun hook n'est configuré.
  Les suppressions, déplacements et archivages portent `deleted: true` ; `undo`, `restore`, `reset`, `import`, `archive`, `archive restore` et la boîte comparent la base avant/après pour une entrée par tâche touchée
  (une seule entrée `resync` au-delà de 1 000) ; l'archivage automatique est journalisé de même.
- `todo changes` (ou `todo data changes`) : `--since N|now`, `--limit`, `--include-docs`, `--tag`, `--status`, `--prio`, `--format json` (`{"results", "last_seq"}`).
- API : `GET /changes` (mêmes paramètres, OpenAPI mis à jour, `410` quand `since` n'est plus couvert) ; `Client.changements()`.
- Réglages `[changes] enabled` (vrai par défaut), `max_entries` (10 000 par projet) et `retention` (90 jours) : purge qui garde toujours la dernière entrée.

### Modifié

- Chaque commande qui modifie une tâche écrit une ligne de plus dans `changes.jsonl` (désactivable par `[changes] enabled = false`).

## [3.31.0] - 2026-11-29

### Ajouté

- **Pagination de l'interface web.** La liste des tâches est découpée en pages de `[web] page_size` tâches (50 par défaut, `0` = tout sur une page) avec des liens
  *Précédent* / *Suivant* sans JavaScript, qui conservent les filtres. L'en-tête indique le total et la plage affichée ; une page hors limites ramène à la dernière.
- **Chargement par blocs dans la TUI**, taille réglable par `[tui] chunk` (200 par défaut, `0` = tout d'un coup). Le bloc suivant est chargé en approchant de la fin de la liste,
  `End` charge tout le reste, l'en-tête affiche « n sur N tâches », un rechargement garde le nombre de tâches déjà chargées et un changement de filtre repart du premier bloc.
- `todo list --format json --with-total` : émet `{"total", "start", "tasks"}` ; `total` compte les tâches après filtres et avant `--start`/`--limit`.
- API : `GET /tasks` renvoie maintenant aussi `total` (OpenAPI mis à jour) ; `Client.taches_page()` rend `(tâches, total)`.

### Modifié

- Réglages `[web] page_size` et `[tui] chunk`. La liste web de plus de `page_size` tâches n'est plus affichée en une seule page.

## [3.30.0] - 2026-11-29

### Corrigé

- **Le réglage `[list] limit` ne tronque plus les listes lues par des programmes.** Il s'appliquait à `list` quel que soit le format : l'API REST, l'interface web et
  la TUI (qui lisent `list --format json`), comme les scripts (`todo list --format json | jq`), ne voyaient alors que N tâches, sans aucun avertissement.
  Le réglage est maintenant une préférence d'affichage : il ne concerne que les formats `text` et `table`. `json` et `plain` (et la sortie redirigée, dont le format
  automatique est `plain`) donnent toujours la liste complète. Un `--limit` explicite l'emporte dans tous les cas.

### Ajouté

- `todo list --limit 0` : pas de limite, pour passer outre `[list] limit` sans le modifier (jusqu'ici `--limit` refusait 0). L'aide du réglage et du README précisent sa portée.

### Modifié

- Si vous comptiez sur `[list] limit` pour raccourcir une sortie `json` ou `plain`, utilisez `--limit N` ; ces formats ne sont plus soumis au réglage.

## [3.29.0] - 2026-11-29

### Ajouté

- **Interface web : notes et pièces jointes dans les listes.** Les listes (accueil, agenda, vues) montrent `📝 2` (notes) et `📎 1` (pièces jointes) à côté du titre,
  avec le nombre de chacune, quand la tâche en a ; chaque badge renvoie vers la section correspondante de la fiche (`#notes`, `#pieces`), dont les titres affichent
  désormais le nombre. Rien ne s'affiche pour une tâche sans note ni pièce jointe.
- **TUI : mêmes indicateurs.** La liste montre `✎2` (notes) et `⧉1` (pièces jointes) après le titre (et la progression des étapes) ; la fiche affiche « Pièces jointes (N) »
  comme « Notes (N) ». Sur un écran étroit, le titre passe avant les indicateurs. L'aide (`?`) les explique.

## [3.28.0] - 2026-11-29

### Ajouté

- **Étapes : rapports.** Nouveau `todo report steps` : les tâches à faire qui ont une checklist, en trois groupes (prêtes à terminer, en cours, à commencer),
  de la plus avancée à la moins avancée, avec la prochaine étape à cocher ; formats `text`, `table`, `plain` et `json` (`progression`, `prochaine_etape`),
  utilisable comme vue enregistrée.
- Le JSON de tous les rapports (`overdue`, `stale`, `blocked`, `done`, `active`, `cycle`, `review`) donne `etapes` et `progression` pour chaque tâche, comme `list`.
- **Étapes : revue hebdomadaire.** Le bilan compte les étapes cochées pendant la période (archive comprise) et celles qui restent à cocher ; nouvelle section
  « Prêtes à terminer » (clé JSON `a_terminer`, section `a_terminer` en `plain`/`table`) pour les tâches dont toutes les étapes sont cochées et qui attendent
  d'être terminées. En `text`, elle n'apparaît que lorsqu'elle contient quelque chose : la revue d'un utilisateur sans checklist ne change pas.
- **Étapes : statistiques.** `report stats` ajoute « Étapes » (cochées / à cocher) et les clés `etapes_cochees` et `etapes_a_cocher`, seulement quand une tâche
  a des étapes ; le schéma OpenAPI `Stats` les documente.

## [3.27.0] - 2026-11-29

### Ajouté

- **Étapes : interface web.** La fiche d'une tâche affiche la checklist avec une barre de progression ; chaque étape se coche, se décoche, se
  modifie, se monte, se descend et se supprime par un formulaire (aucun JavaScript, aucun style en ligne : la politique CSP est inchangée), et une
  zone permet d'ajouter plusieurs étapes d'un coup (20 au plus). Le formulaire d'ajout d'une tâche accepte des étapes, et les listes (accueil,
  agenda, vues) montrent un badge `☑ 2/5`. Les écritures vérifient l'ETag ; `[steps] on_done` et `auto_done` sont respectés.
- **Étapes : TUI.** La liste montre `[2/5]` ; la fiche détaille les étapes, avec une étape sélectionnée (`[` `]`), `Espace` pour cocher, `+` pour
  ajouter, `E` pour modifier, `<` `>` pour réordonner, `X` pour supprimer. `d` sur une tâche aux étapes ouvertes refusée par `[steps] on_done`
  propose « Terminer quand même ? ».

### Corrigé

- Contrat OpenAPI : cocher une étape déjà cochée rend `200` avec `changees` vide (la documentation annonçait à tort `count: 0`).

## [3.26.0] - 2026-11-29

### Ajouté

- **Étapes : API REST** (suite de 3.25.0). `POST /tasks/ID/steps` ajoute une étape (`texte`) ou plusieurs (`etapes`, lot tout ou rien) ;
  `POST /tasks/ID/steps/N/done|undone|move`, `PATCH` et `DELETE /tasks/ID/steps/N` cochent, déplacent, modifient et suppriment. `N` est le
  numéro de l'étape ou son identifiant stable (`s3`). Chaque route rend la tâche (avec `etapes` et `progression`), son `ETag` et accepte
  `If-Match`. Les tâches de l'API portent `etapes` et `progression` ; `POST /tasks` accepte `etapes` ; `GET /tasks?steps=open|done|none` filtre ;
  `POST /tasks/ID/done` accepte `{"force": true}`. Erreurs : `404 invalid_step_number`, `409 open_steps` / `confirmation_required`,
  `422 empty_step` / `step_too_long` / `too_many_steps` / `invalid_step_position`.
- Contrat OpenAPI : schémas `Etape`, `Progression` et les cinq routes, couverts par les tests de cohérence.
- Client Python : `ajouter_etapes`, `cocher_etape`, `decocher_etape`, `modifier_etape`, `deplacer_etape`, `supprimer_etape` ; section « checklist » de `examples/api/client_python.py`.

### Modifié

- Les commandes `todo step add|done|undone|edit|move|remove` acceptent `--format json` avec l'enveloppe habituelle des écritures
  (`ok`, `tasks`, `errors`…), à laquelle s'ajoutent `ajoutees`, `changees`, `etape`, `supprimees`, `progression` et `terminee`.

## [3.25.0] - 2026-11-29

### Ajouté

- **Étapes : comportement** (suite de 3.24.0). Réglage `[steps] on_done` pour `todo done` sur une tâche qui a encore des étapes à cocher :
  `warn` (défaut : on termine et on prévient), `ask` (confirmation ; refus sans terminal), `complete` (coche tout) ou `refuse`
  (`open_steps` au journal) ; `done --force` passe outre. `[steps] auto_done` (désactivé par défaut) termine la tâche quand `step done`
  coche la dernière étape (`--format json` : `"terminee": true`).
- **Récurrence** : l'occurrence suivante reçoit la même checklist, décochée. Archive, `task move` et `data export` / `data import` gardent
  les étapes (champ `etapes`, facultatif ; plus de 20 étapes, ou autre chose qu'une liste d'objets : entrée refusée).
- **Hooks** : `on_step_add`, `on_step_done`, `on_step_undone` (et ces noms pour `webhook_events`).
- **`admin doctor`** : `invalid_steps` (réparable par `--fix`) et `too_many_steps` (signalé seulement).
- **Boîte de capture** : sous une tâche, une ligne à puce (`- texte`, `- [x] texte`) devient une étape, en capture directe (`inbox add`,
  `inbox file`, `POST /inbox`, web, TUI) comme dans le corps d'un courriel (`inbox mail`, `inbox fetch`). `[inbox] steps = false` ou
  `--literal` la désactivent ; au-delà de 20 puces, ou pour une puce trop longue, la ligne reste dans la description. La détection des
  doublons tient compte des étapes.
- Pas encore : l'API (routes `/steps`, OpenAPI), l'interface web et la TUI.

## [3.24.0] - 2026-11-29

### Ajouté

- **Étapes : affichage et filtre** (suite de 3.23.0). `list`, `next` et `agenda` montrent la progression à côté du titre (`Courses [2/5]`,
  en vert quand tout est coché ; rien sans étape). `show` détaille la checklist (☑ / ☐ ; en `plain`, une ligne `etape` par étape).
  `--format json` ajoute `progression` (`{"faits", "total"}`, calculée à la lecture et jamais écrite dans la base) à chaque tâche de
  `list`, `show`, `next` et `agenda`, ainsi qu'aux tâches rendues par les écritures (`--format json` / API : l'ETag reste le même en lecture et après écriture).
- Colonne `steps` pour `--columns` (`2/5`, vide sans étape ; hors des colonnes par défaut).
- Filtre `--steps open|done|none` (étapes restant à cocher, toutes cochées, aucune étape) sur `list`, `archive list` et les actions en lot
  (`done`, `undone`, `postpone`, `remove`, `edit`).
- Pas encore : réglages `[steps]`, récurrence, archive, export, `doctor`, hooks (3.25.0) ; API, web, TUI.

## [3.23.0] - 2026-11-29

### Ajouté

- **Étapes (checklist) sur les tâches** — première partie. Une tâche peut avoir des étapes à cocher, rangées dans la tâche comme les notes
  (champ `etapes` : `id`, `texte`, `fait`, `date_fait`) ; les tâches existantes n'ont rien à migrer. Nouveau groupe `step` : `add` (un texte,
  ou `--from-file` : une étape par ligne, `-` pour l'entrée standard, puces `- ` retirées, `- [x] ` crée une étape cochée), `list`, `done`,
  `undone` (un ou plusieurs numéros), `edit`, `move N --to M` et `remove`. `todo add --step TEXTE` (répétable) crée la tâche avec ses étapes,
  validées avant toute écriture.
- Limites : 20 étapes par tâche, 200 caractères par étape ; un lot qui dépasserait la limite n'ajoute rien. Une étape se désigne par son
  numéro ; son `id` interne (`s1`, `s2`…) reste stable. Chaque modification crée une sauvegarde (`undo`), est tracée au journal
  (`step_add`…, sans le texte) et déclenche `on_change` ; `--format json` donne `etapes` et `progression` (`{"faits", "total"}`).
- Pas encore : l'affichage dans `list` / `show` / `agenda`, les filtres, la récurrence, l'archive, l'export, l'API, le web et la TUI
  (versions suivantes).

## [3.22.0] - 2026-11-28

### Ajouté

- **`todo inbox triage`** : tri interactif de la boîte, la plus ancienne d'abord, une tâche à la fois (lignes de texte, utilisable en SSH). On
  prépare `d` échéance, `p` priorité, `g` tags, `e` titre, `n` note ; Entrée applique le tout en un seul `task edit` et retire la tâche de la boîte.
  `m PROJET` la déplace, `f` la termine, `x` la supprime (confirmation), `s` la laisse dans la boîte, `r` annule les changements préparés,
  `q` quitte. Chaque action est une vraie commande `todo` lancée dans un sous-processus (hooks, webhook, journal, verrous, sauvegarde et `undo` comme
  d'habitude) ; aucun verrou n'est tenu pendant la saisie. `--max N`, `-p`, `[inbox] project`.

## [3.21.0] - 2026-11-28

### Ajouté

- **Interface web : capture et page Boîte.** Un champ « 📥 Capturer… » en haut de la liste des tâches ; une page `/inbox` (menu « Boîte », avec
  le nombre de tâches à trier) avec une zone de saisie en lot (une ligne = une tâche, ligne indentée = description, case « texte tel quel »),
  la liste des captures avec leur âge et un bouton « ✓ Trié » (`ETag` vérifié).
- **TUI** : `i` capture une idée, `I` affiche la boîte (tâches à trier, âge en jours) ou revient aux tâches, `v` marque la tâche triée (liste ou fiche).
  Le client Python et l'API de 3.20.0 font tout le travail.

## [3.20.0] - 2026-11-28

### Ajouté

- **API REST : boîte de capture.** `POST /api/v1/inbox` (corps `{"texte": "…"}`, même format que `inbox add` sur l'entrée standard : une ligne =
  une tâche, une ligne indentée = description ; `saisie_rapide`, vraie par défaut, et `doublons`) crée les tâches sous un seul verrou et une seule
  sauvegarde (`201`, ou `200` avec `count: 0` si tout est doublon). `GET /api/v1/inbox` liste les tâches à trier (avec `age_jours`) et
  `POST /api/v1/inbox/{id}/clear` les marque triées (`If-Match` accepté). Hooks, webhook, limite `[inbox] max_per_run` (`422 too_many_lines`)
  et `[inbox] project` comme en ligne de commande.
- Client Python : `boite()`, `capturer(texte)`, `trier(id)`.
- Description OpenAPI : trois opérations, schémas `Capture` et `TacheABoite`, étiquette « Boîte de capture ».

## [3.19.0] - 2026-11-28

### Ajouté

- **`todo inbox fetch`** : relève une boîte IMAP (`imaplib`, aucune dépendance) ; chaque message non lu devient une tâche avec les règles de
  `inbox mail` (expéditeurs, DKIM, taille, pièces jointes, pas de doublon par `Message-ID`). Mots de passe par commande, fichier (droits
  0600 exigés) ou réglage masqué ; TLS d'emblée ou STARTTLS avec vérification du certificat (`none` réservé à localhost) ; `imap_after`
  (`seen`, `delete`, `move`) — un message refusé n'est jamais supprimé ni déplacé ; une seule sauvegarde par relève, tâches créées avant
  toute action sur le serveur ; `--max`, `--dry-run` (dossier en lecture seule), `--format json`.
- **Réglages** `[inbox] imap_host`, `imap_port`, `imap_security`, `imap_user`, `imap_password_command`, `imap_password_file`,
  `imap_password` (masqué par `config show`), `imap_folder`, `imap_after`, `imap_done_folder`, `imap_timeout`.

### Modifié

- Le traitement d'un courriel de `inbox mail` est partagé avec `inbox fetch` (comportement inchangé).

## [3.18.0] - 2026-11-28

### Ajouté

- **`todo inbox mail`** : un courriel lu sur l'entrée standard (procmail, maildrop, Sieve `pipe`, mutt) devient une tâche de la boîte. Objet →
  titre (sans « Re: » / « Fwd: »), corps texte (ou HTML converti) → description précédée de « De : … », citations et signature retirées, tags
  `inbox` et `mail`. Module `email` de la bibliothèque standard, rien n'est exécuté.
- **Réglages** `[inbox] allowed_senders` (adresses ou `@domaine`), `require_dkim` (en-tête `Authentication-Results` avec `dkim=pass`),
  `max_mail_size` (Kio) et `mail_attachments` (copie des pièces jointes comme `attachment add`).
- Pas de doublon : un message déjà reçu (même `Message-ID`) est ignoré avec le code 0 (fichier `inbox_seen`, 1000 entrées, droits 0600).
- Exemples dans `examples/mail/` (procmail, Sieve, enveloppe).

## [3.17.0] - 2026-11-28

### Ajouté

- **Capture rapide : groupe `inbox`** (`add`, `file`, `list`, `clear`). Les captures sont des tâches ordinaires avec le tag `inbox`, à trier plus
  tard. `inbox add` prend un texte (saisie rapide de `add`) ou l'entrée standard (une ligne = une tâche, une ligne indentée complète la
  précédente) ; `inbox file FICHIER` importe un fichier puis le vide (renommage atomique en `.processing`, remise en place en cas d'échec,
  `--keep`) ; `inbox list` liste les tâches à trier, la plus ancienne d'abord ; `inbox clear ID…` retire le tag.
  Un lot se fait sous un seul verrou avec une seule sauvegarde (`undo` l'annule d'un coup), un hook `on_add` et un événement de webhook par
  tâche, `before_add` pour chacune. Doublons ignorés (`--keep-duplicates`), limite par passage (`--max`, `[inbox] max_per_run`), `--dry-run`,
  `--format json`.
- **Réglages `[inbox]`** : `tag`, `project`, `warn_after`, `hide_from_next`, `max_per_run` (variables `TODO_INBOX_*`).
- **`todo next`** ne propose plus les tâches non triées (`[inbox] hide_from_next`) et indique combien sont masquées ; `next --tag inbox` les montre.
- **Revue hebdomadaire** : section « À trier » (clé JSON `a_trier`, section `a_trier` en `plain`/`table`, `bilan.a_trier`). Ces tâches ne sont
  plus comptées parmi celles qui traînent.
- **Rappel** : `todo reminder check` signale les tâches non triées depuis plus de `[inbox] warn_after` (clé JSON `inbox`, `📥 N` dans le résumé
  d'invite).

### Modifié

- `ajouter_tache` retourne l'identifiant de la tâche créée (usage interne).

## [3.16.0] - 2026-11-28

### Ajouté

- **Dossier des pièces jointes configurable** : `[attachments] dir` / `TODO_ATTACHMENTS_DIR`. Les copies sont rangées dans
  `<dir>/<projet>/<id de la tâche>/<nom>` ; `~` accepté, chemin relatif depuis le dossier de stockage. Le dossier choisi n'est jamais
  modifié, les droits 0700 ne s'appliquent qu'à `<dir>/<projet>` et dessous. Corbeille, `gc`, `check`, `task move` et
  `doctor` suivent ce dossier ; `project rename` déplace les pièces (tout ou rien) et `project delete` les met dans `<dir>/.trash/`.
  Les fichiers déjà copiés ne sont pas migrés automatiquement. Sans réglage, rien ne change.

## [3.15.0] - 2026-11-28

### Ajouté

- **`todo admin doctor`** : diagnostic de la base, du stockage et de la configuration, en lecture seule. Il lit les entrées brutes
  (entrées illisibles, statut, échéance, récurrence et dates incorrects, dépendances cassées ou circulaires, doublons liste/archive,
  pièces jointes manquantes ou orphelines, fichier des vues, file du webhook, réglages et variables `TODO_…` inconnus, commandes de
  hooks introuvables, droits du dossier de stockage, espace disque, moteur DBM, absence de sauvegarde). Constats classés en `erreur`,
  `avertissement` et `info`, avec un code stable ; formats text, table, plain et json ; `--all-projects`, `--strict`,
  `--no-attachments`. Code de sortie `1` en cas d'erreur (`--strict` : aussi pour un avertissement).
- **`todo admin doctor --fix`** : répare ce qui ne perd aucune information utile (priorité ou instant de démarrage invalides, date de
  fin d'une tâche à faire, éléments invalides de `tags` et `apres`, dépendances vers des tâches disparues), avec confirmation
  (`--yes`), simulation (`--dry-run`), verrou exclusif et sauvegarde avant et après : `todo undo` annule. Un projet à la fois.

## [3.14.0] - 2026-11-27

### Ajouté

- **Swagger UI** : page `GET /api/v1/docs` (publique) qui charge Swagger UI et pointe vers `openapi.json`. Le champ `servers` du document
  servi suit l'hôte et le schéma de la requête, de sorte que « Try it out » vise le bon serveur, y compris derrière un proxy.
- **Revue hebdomadaire** : `todo report review`, rapport en lecture seule en six sections (terminées de la semaine, en retard, en cours,
  bloquées, qui traînent, semaine à venir) avec bilan chiffré. Formats text, table, plain et json ; options `--days`, `--older-than`,
  `--limit` ; réglages `[review] days`, `stale`, `limit` ; utilisable comme vue enregistrée.
- **Rappel de revue** : `[review] day` (`mon` … `sun`, `TODO_REVIEW_DAY`) fait signaler le jour de la revue par `todo reminder check`
  (texte, `--once-a-day`, résumé `--write-status`, clé `revue` du JSON).
- `examples/cron/revue-hebdomadaire.sh` : envoie le rapport par courriel (ou l'écrit sur la sortie, pour `MAILTO`), avec un exemple
  de crontab.

## [3.13.0] - 2026-11-26

### Ajouté

- **OpenAPI 3.0** : `todo_cli/openapi.json` décrit toute l'API (routes, paramètres, corps, schémas, erreurs, sécurité) et est servi
  sans jeton sur `GET /api/v1/openapi.json`. Utilisable avec Swagger UI, Redoc, Postman, Insomnia ou `openapi-generator`. Les tests
  vérifient qu'il décrit exactement les routes du serveur et que les réponses réelles respectent ses schémas.
- **Déploiement** : guide `docs/deploiement.md` (gunicorn, service systemd durci, Caddy et nginx, tunnel SSH, sauvegardes, mise à
  jour) ; extra `deploy` (`pip install 'todo-cli[deploy]'` : Flask + gunicorn).
- Réglage `[server] proxy` (`TODO_SERVER_PROXY`) : derrière un proxy HTTPS de confiance, lit `X-Forwarded-For/Proto/Host` et marque le
  cookie de session « Secure ».
- `todo serve` rappelle qu'il s'agit du serveur de développement.

## [3.12.0] - 2026-11-26

### Ajouté

- **TUI** : `todo tui` ouvre une interface texte (curses) qui est un **client de l'API REST** (`todo serve`) : elle fonctionne en
  SSH, depuis une autre machine que le serveur. Liste filtrable (statut, priorité, tag, recherche, tri), fiche d'une tâche
  (modifier titre, description, échéance, tags, priorité ; notes), terminer, démarrer, reporter, déplacer, supprimer, ajout en
  saisie rapide, changement de projet, agenda, statistiques, aide (`?`). Les appels réseau tournent dans un fil : l'écran reste
  vivant pendant l'attente. Les modifications d'une fiche utilisent `If-Match` : une tâche modifiée ailleurs est relue au lieu
  d'être écrasée.
  - Dépendance optionnelle : `requests` (`pip install requests` ou `pip install 'todo-cli[tui]'`).
  - Réglages `[client]` : `url` (défaut `http://127.0.0.1:8765`), `token` (à défaut `[server] token` / `TODO_SERVER_TOKEN` ; de
    préférence `TODO_CLIENT_TOKEN`, jamais en argument de ligne de commande), `timeout`. `config show` masque le jeton.
  - Module `client.py` : client Python de l'API (`Client`, `ErreurClient`), utilisable seul.
- **Tests** : sous-ensemble de non-régression rapide (`pytest -m smoke`) et exécution parallèle (`pytest -n auto`, extra `dev`) ;
  voir la section « Tests » du README.

## [3.11.0] - 2026-11-26

### Ajouté

- **Interface web** : `todo serve` sert aussi, à la racine (`/`), une interface en pages Jinja et Bootstrap 5 (Flask, comme
  l'API). Liste filtrable (recherche, tag, statut, priorité, tri), ajout (avec saisie rapide en option), fiche d'une tâche
  (modification, notes, reporter, déplacer, démarrer, terminer, supprimer), agenda, statistiques, vues enregistrées et
  changement de projet. Thème clair/sombre selon le système, adaptée au téléphone.
  - Comme l'API, elle lance le CLI : verrous, hooks (un hook « avant » qui refuse s'affiche comme erreur), journal et `undo`
    sont ceux de la ligne de commande.
  - Connexion par le jeton du serveur, cookie de session signé (HttpOnly, SameSite=Lax, 12 h), jeton CSRF sur chaque
    formulaire, échappement automatique, en-têtes CSP (aucun script ni style en ligne), `X-Frame-Options`, `no-store`.
  - Une fiche modifiée ailleurs entre l'ouverture du formulaire et l'enregistrement n'est pas écrasée (même empreinte que
    l'`ETag` de l'API).
  - Bootstrap est chargé depuis jsDelivr (version fixée, empreintes SRI) : il faut un accès Internet côté navigateur.
  - Réglage `[server] web` (défaut `true`) ; `false` = API seule.
- Les pages et fichiers statiques sont inclus dans le paquet (`package-data`).

## [3.10.0] - 2026-11-25

### Ajouté

- **API REST** : `todo serve` lance un serveur HTTP (Flask, dépendance **optionnelle** : `pip install flask` ou
  `pip install 'todo-cli[server]'`) pour gérer les tâches à distance. Le serveur ne touche pas à la base : chaque requête lance
  le CLI avec `--format json` dans un sous-processus, si bien que les verrous, les hooks (y compris « avant »), le journal,
  l'archivage automatique, `undo` et les sauvegardes se comportent comme en ligne de commande.
  - Routes sous `/api/v1` : `health`, `projects`, `tasks` (liste filtrée, ajout), `tasks/ID` (lecture, `PATCH`, `DELETE`),
    `tasks/ID/done|undone|start|unstart|postpone|move`, `views`, `views/NOM`, `next`, `agenda`, `stats` ; `?project=NOM`
    choisit le projet.
  - **Jeton obligatoire** (`Authorization: Bearer …`, réglage `[server] token` ou `TODO_SERVER_TOKEN`) : le serveur refuse de
    démarrer sans jeton ; seul `GET /health` est public. Écoute sur `127.0.0.1` par défaut.
  - **`ETag` / `If-Match`** : une tâche porte une empreinte ; une écriture qui présente une empreinte périmée reçoit `412`.
  - Les erreurs sont du JSON `{"error": {"code", "message"}}` avec un statut HTTP adapté (404, 409, 412, 422, 503…).
  - Réglages `[server]` : `host`, `port`, `token`, `timeout`, `max_body`.
- Groupe `server` (raccourci `todo serve`), extra `server` du paquet.

## [3.9.0] - 2026-11-23

### Ajouté

- **Hooks « avant »** : `[hooks] before_add` et `before_done` (variables `TODO_HOOKS_BEFORE_ADD`, `TODO_HOOKS_BEFORE_DONE`) sont
  lancés avant que la commande ne modifie quoi que ce soit ; un code de sortie non nul **refuse l'action** (code 1, message du
  hook sur stderr, aucune écriture, aucun hook « après » ni webhook). L'entrée standard reçoit la tâche en JSON (à créer pour
  `add`, telle qu'elle est avant pour `done`), l'environnement les variables habituelles plus `TODO_PHASE=before`. `done` sur un lot :
  un appel par tâche, refus partiel. Un hook introuvable, mal écrit ou trop lent refuse par précaution ;
  `TODO_HOOKS_ENABLED=0` permet de passer outre. Les tâches créées autrement (occurrence suivante, import, `admin seed`) et
  `--dry-run` ne déclenchent rien.

### Corrigé

- Un hook « après » (`on_*`) qui lançait `todo` attendait pendant tout le délai `timeout` (10 s) puis échouait : la commande
  d'origine gardait le verrou de la base jusqu'à la fin des hooks. Le verrou est maintenant relâché avant le lancement des hooks.
  (Un hook « avant » tient forcément le verrou : il ne doit pas appeler `todo`, voir le README.)

## [3.8.0] - 2026-11-23

### Ajouté

- **Webhook : file d'attente et nouvelles tentatives.** Un envoi qui échoue pour une raison passagère (réseau, délai, HTTP 5xx,
  408, 425, 429, 401, 403, 404) n'est plus perdu : l'événement est mis dans `webhook_queue.json` (par projet, hors sauvegardes) et
  renvoyé dans l'ordre à la prochaine modification (attente croissante de 30 s à 1 h, 50 événements au plus par commande) ou par
  `todo hooks flush`. Les refus définitifs (400, 413, 422…) sont abandonnés avec un avertissement. Réglages `webhook_retry`
  (défaut : vrai), `webhook_queue_max` (500) et `webhook_retention` (7 jours).
- **Commandes `todo hooks queue|flush|clear`** : afficher la file (`--format text|table|plain|json`), la renvoyer tout de suite
  (code 1 s'il en reste), la vider.
- **Signature HMAC** : `[hooks] webhook_secret` ajoute `X-Todo-Signature: sha256=<HMAC-SHA256 du corps>`.
- **Identifiant de livraison** : `delivery` (corps) et `X-Todo-Delivery` / `X-Todo-Attempt` (en-têtes), identiques à chaque essai,
  pour que le récepteur ignore les doublons. L'exemple Flask vérifie la signature et les doublons.

## [3.7.0] - 2026-11-23

### Ajouté

- **Sortie JSON des commandes d'écriture** : `add`, `task edit`, `done`, `task undone`, `task start`, `task unstart`,
  `task postpone`, `task move` et `task remove` acceptent `--format json`. Les messages habituels partent sur stderr et stdout
  ne reçoit qu'un objet `{"ok", "action", "project", "count", "failed", "tasks", "errors"}` : `tasks` contient les tâches
  touchées, relues après la commande (identifiant complet, comme `show --format json`), `{"id", "titre"}` pour une tâche
  supprimée ou déplacée. Seul `--format json` explicite active cette sortie (pas `TODO_FORMAT` ni `[general] format`) ; avec
  `--dry-run`, `--format` règle toujours l'aperçu. Première étape d'une API REST (la CLI sert de moteur).

## [3.6.0] - 2026-11-22

### Ajouté

- **Webhook HTTP intégré** : `[hooks] webhook_url` (`http://hôte:port/chemin`), `webhook_events` (liste, vide = tous) et
  `webhook_token` (`Authorization: Bearer`) ; variables `TODO_HOOKS_WEBHOOK_*`. Après chaque commande qui modifie quelque chose,
  un POST JSON (`event`, `project`, `count`, `ids`, `version`, `time`, `tasks`) part en une requête par commande. Refus de
  connexion, réponse HTTP ≥ 400 ou délai dépassé : simple avertissement, jamais d'effet sur le code de sortie.
- **Exemple Redis** : `examples/hooks/redis_hook.py` (sans dépendance) tient à jour un stream `todo:events` et un hash
  `todo:tasks:<projet>` ; variantes `redis-cli` dans le README.
- Les identifiants fournis aux hooks (`TODO_ID`, `TODO_IDS`) sont désormais complets, y compris pour une tâche supprimée.

### Corrigé

- Un hook (`on_remove`, `on_move` ou `on_change`) lancé après la suppression ou le déplacement d'une tâche faisait afficher
  « Aucun identifiant ne correspond… » sur la sortie standard et notait un échec dans le journal ; la recherche de la tâche
  dans la base est maintenant silencieuse.

## [3.5.0] - 2026-11-22

### Ajouté

- **Vues enregistrées** : groupe `view` (`save`, `run`, `list`, `show`, `rename`, `remove`). `todo view save retards --overdue
  --prio high` mémorise une commande de lecture (`list`, `next`, `agenda`, `stats`, `report …`) sous un nom ; `todo view run
  retards` la rejoue, avec des options supplémentaires si besoin (`--format json`, `-p PROJET`…). Les vues sont propres à chaque
  projet : `views.json` dans son dossier (0600, écriture atomique), hors sauvegardes, `undo` et export. Les arguments sont validés
  à l'enregistrement puis rejoués par le même analyseur que la commande d'origine. Complétion des noms de vues.

## [3.4.0] - 2026-11-22

### Ajouté

- **Hooks** : section `[hooks]` (`on_add`, `on_done`, `on_undone`, `on_start`, `on_unstart`, `on_edit`, `on_postpone`,
  `on_remove`, `on_move`, `on_change`, `timeout`, `enabled`) ; variables `TODO_HOOKS_*`. La commande est lancée sans shell après
  toute commande qui a modifié des tâches, une fois par tâche (une seule au-delà de 20). Les données passent par
  l'environnement (`TODO_EVENT`, `TODO_ID`, `TODO_TITLE`, `TODO_PROJECT`, `TODO_COUNT`, `TODO_IDS`) et par l'entrée standard
  (la tâche en JSON). Un hook n'influe jamais sur le code de sortie ; ses échecs sont signalés sur stderr et journalisés.

## [3.3.0] - 2026-11-22

### Ajouté

- **`attachment add --link`** : référence un fichier sans le copier. La pièce mémorise le chemin absolu (`lien`), la taille et
  l'empreinte SHA-256 ; pas de limite de taille ; `open` et `save` travaillent sur le fichier d'origine, que `attachment remove`
  et `task remove` ne touchent jamais.
- **`attachment check [ID]`** : vérifie les pièces (copies et liens, tâches archivées comprises) : manquantes, modifiées (taille ou
  SHA-256), en corbeille, et fichiers orphelins du dossier `attachments/`. Code de sortie 1 s'il y a une pièce manquante ou
  modifiée ; formats text, table, plain et json.

### Modifié

- `attachment list --format plain` gagne une dernière colonne : `lien` (vide pour une copie). `show` et `list --format json` portent `lien`.

## [3.2.0] - 2026-11-22

### Ajouté

- **Suivi du temps** : champ `demarree` (instant de démarrage, `AAAA-MM-JJ HH:MM`) à côté de la date de complétion.
  `task start ID… [--at HEURE]` (une ou plusieurs tâches, ou par filtre comme `done`) et `task unstart` ; plusieurs tâches
  peuvent être en cours en même temps. `--at` rattrape un oubli (`14:30`, `hier 9:15`, `2026-11-20 16:00`), jamais dans le futur.
- Pas de nouveau statut : « en cours » = démarrée et pas terminée. `task undone` efface le démarrage ; l'occurrence suivante
  d'une tâche récurrente repart sans démarrage ; démarrer une tâche bloquée donne un avertissement.
- Filtres `--started` / `--not-started`, colonne `started`, marque `▶ durée` dans `list`, date de démarrage, temps écoulé et délai
  dans `show` ; `demarree` dans les sorties JSON, `show --format plain`, l'export et l'import.
- Rapports **`report active`** (tâches en cours et temps écoulé) et **`report cycle`** (délai démarrage → fin : nombre, moyenne,
  médiane, min, max, par tag ou par priorité, sur une période) en text, table, plain et json.
- Les notes peuvent porter l'action `start` / `unstart` (`-m`).

### Limite assumée

- Les délais sont **calendaires**, pas un temps de travail effectif.

## [3.1.0] - 2026-11-22

### Ajouté

- **Pièces jointes** : groupe `attachment` (`add`, `list`, `open`, `save`, `remove`, `gc`). Les fichiers sont copiés
  dans `<dossier du projet>/attachments/<id>/` (droits 0600/0700) ; la tâche garde leurs métadonnées (nom, date,
  taille, SHA-256, commentaire) dans `pieces_jointes`.
- `show` liste les pièces ; `list` marque les tâches `📎N`, gagne la colonne `files` et les filtres `--has-files` /
  `--no-files` ; le JSON de `show`, `list` et `attachment list` les contient.
- Réglages `[attachments] max_size` (10 Mo, 0 = illimité) et `opener` ; variables `TODO_ATTACHMENTS_MAX_SIZE` et
  `TODO_ATTACHMENTS_OPENER`.
- **Corbeille** `attachments/.trash/` : `attachment remove`, `task remove` et `archive purge` n'effacent jamais un fichier ;
  `undo` redevient complet (le fichier absent est remis en place à l'accès). `attachment gc [--older-than DURÉE]` la vide.
- `task move` emmène les fichiers dans le projet cible.

### Modifié

- `data import --update` conserve les pièces jointes de la tâche remplacée (l'export ne contient que leurs
  métadonnées, pas les fichiers, qui ne font pas partie des sauvegardes de la base).

## [3.0.0] - 2026-11-21

Version majeure : seule la suppression de la syntaxe 1.x, annoncée depuis la 2.0, est incompatible. Les projets
(2.18 à 2.20), les actions en lot (2.16) et les rapports (2.17) sont arrivés en 2.x ; les données, les sorties
(`--format json`, `plain`), les codes de sortie, les réglages et le vocabulaire du journal ne changent pas.

### Supprimé

- **Syntaxe 1.x** : les commandes plates `edit`, `undone`, `remove`, `postpone`, `note ID…`, `archive` (avec ou sans
  options), `unarchive`, `remind`, `stats`, `reset`, `restore`, `seed`, `export` et `import` ne s'exécutent plus. Elles
  s'arrêtent avec le code 2 et un message qui indique la commande actuelle, sans rien modifier ni lire.
- Variable `TODO_NO_DEPRECATION` : il n'y a plus d'avertissement de dépréciation à masquer (elle est ignorée).

### Migration depuis la 2.x

| Supprimé en 3.0 | À utiliser |
|---|---|
| `todo edit`, `undone`, `remove`, `postpone` | `todo task edit`, `task undone`, `task remove`, `task postpone` |
| `todo note ID texte` / `todo note ID` | `todo note add ID texte` / `todo note list ID` |
| `todo note ID --edit N texte` / `--delete N` | `todo note edit ID N texte` / `todo note delete ID N` |
| `todo archive` / `archive --list` / `archive --search X` | `todo archive add` / `archive list` / `archive list --search X` |
| `todo archive --purge` | `todo archive purge` |
| `todo unarchive` | `todo archive restore` |
| `todo remind` | `todo reminder check` |
| `todo remind --enable` / `--disable` / `--status` | `todo reminder enable` / `disable` / `status` |
| `todo stats` | `todo report stats` |
| `todo reset`, `restore`, `seed` | `todo admin reset`, `admin restore`, `admin seed` |
| `todo export`, `import` | `todo data export`, `data import` |

Inchangés : `add`, `list`, `show`, `done`, `next`, `agenda`, `undo` (raccourcis) et `config`. À vérifier dans vos
crontabs, `~/.bashrc`, alias et scripts, par exemple : `grep -nE 'todo +(edit|undone|remove|postpone|stats|reset|restore|seed|export|import|unarchive|remind|archive|note)' ~/.bashrc ~/bin/*`.

### Modifié

- Retrait du parseur de la syntaxe 1.x et de ses avertissements (code plus simple, `todo --help` et la complétion
  ne décrivent plus que les groupes).

## [2.20.0] - 2026-11-21

### Ajouté

- **`task move`** : déplace une ou plusieurs tâches vers un autre projet (`todo task move ID… --to travail`), par
  identifiants ou par filtre (`--tag`, `--overdue`, `--all`…, avec `--dry-run`, confirmation dès 5 tâches, `-y`).
  La tâche garde son identifiant et tous ses champs. Les deux projets sont verrouillés ; la cible est écrite avant la
  source. Les dépendances ne traversent pas les projets (liens supprimés avec avertissement ; des tâches déplacées
  ensemble gardent les leurs). Limite assumée : `undo` agit sur un projet à la fois, ce que la commande rappelle.

## [2.19.0] - 2026-11-21

### Ajouté

- **Vues sur tous les projets** : `--all-projects` sur `list`, `next`, `agenda`, `report tags|blocked|overdue|stale|done`
  et `stats` (lecture seule, incompatible avec `--project`). Chaque tâche indique son projet : colonne `project`
  (après l'`id`) en `table` et `plain`, champ `projet` en JSON, marque `[projet]` en `text`. Sans l'option, les
  sorties sont inchangées. Un verrou partagé est pris sur chaque projet.
- Colonne `project` disponible dans `--columns` et `[general] columns`.

### Modifié

- **Rappel** : `reminder check` (texte, `plain`, `table`, JSON, `--once-a-day`, `--write-status`) couvre désormais
  tous les projets par défaut ; `--project` le restreint à un projet. Avec un seul projet, la sortie est identique
  à celle d'avant ; avec plusieurs, les tâches portent la marque du projet (JSON : champ `projet`).

## [2.18.0] - 2026-11-21

### Ajouté

- **Projets** : plusieurs listes de tâches indépendantes (perso, travail…), chacune avec sa base, son archive, ses
  sauvegardes, son `undo` et son verrou. Le projet `default` reste à la racine du stockage (aucune migration) ; les
  autres sont dans `<stockage>/projects/<nom>/`. La configuration, le journal et l'état du rappel restent communs.
  - Option globale `--project/-p` (toutes les commandes), variable `TODO_PROJECT`, réglage `[general] project`.
  - Groupe `project` : `current` (nom et origine), `list` (compteurs), `create`, `use` (écrit `[general] project`),
    `rename`, `delete` (déplace le projet dans `<stockage>/.trash/`, refuse le projet courant et un projet non vide
    sans `--force`).
  - Un projet inexistant est refusé avec une suggestion, jamais créé implicitement. Complétion des noms de projet.
  - Le journal ajoute `project=NOM` quand le projet n'est pas `default`.

## [2.17.0] - 2026-11-21

### Ajouté

- **Nouveaux rapports** (groupe `report`, lecture seule, formats `text`, `table`, `plain`, `json`, `--pager`) :
  - `report tags` : tags utilisés avec le nombre de tâches à faire, terminées et le total (`--sort count|alpha`,
    `--with-archive`) ;
  - `report blocked` : tâches qui attendent une dépendance, avec les tâches attendues ;
  - `report overdue` : tâches en retard, les plus en retard d'abord, avec les jours de retard ;
  - `report stale` : tâches à faire sans échéance créées il y a au moins `--older-than` (30d par défaut) ;
  - `report done` : bilan des tâches terminées sur une période (`--since` 7d par défaut, `--until`,
    `--with-archive`), regroupé par jour.
  Les colonnes `plain` et les objets `json` de chaque rapport sont décrits dans le README.

## [2.16.0] - 2026-11-21

### Ajouté

- **Actions en lot par filtre** : `done`, `undone`, `postpone`, `remove` et `edit` acceptent les filtres de `list`
  à la place des identifiants (`todo postpone --overdue --to demain`, `todo done --tag courses`). `--all` vise toutes
  les tâches concernées ; `--dry-run` montre la sélection sans rien modifier (formats `text`, `table`, `plain`,
  `json`, `--columns`) ; une confirmation est demandée à partir de `[general] batch_confirm` tâches (5 par défaut,
  0 = jamais ; `TODO_BATCH_CONFIRM`), `-y` la passe et elle est obligatoire sans terminal. La sélection est figée
  avant toute modification, avec une seule sauvegarde (un seul `undo`).
- `edit` : `--add-tag` et `--remove-tag` ajoutent ou retirent des tags sans remplacer la liste.
- `undone` et `edit` acceptent plusieurs identifiants (bilan, une seule sauvegarde, code de sortie `1` en cas d'échec).

### Modifié

- Sans identifiant ni filtre, `done`, `undone`, `postpone` et `remove` s'arrêtent avec une erreur d'usage (code 2).
- `edit` : `--title` est refusé quand plusieurs tâches sont visées.

## [2.15.0] - 2026-11-20

### Modifié

- **Emplacement du stockage résolu à l'exécution** (aucun changement visible) : la base, l'archive, les
  sauvegardes, les fichiers d'état du rappel et le verrou ne sont plus des constantes calculées à l'import,
  mais des chemins déduits à la demande du dossier de stockage courant (`TODO_DB_DIR`, `--config`, fichier
  de configuration). Les dossiers sont créés au démarrage de la commande, après lecture de `--config`.
  C'est le préalable aux projets (plusieurs listes de tâches) prévus ensuite.

## [2.14.0] - 2026-11-19

### Ajouté

- **`archive add --tag TAGS`** : archive toutes les tâches terminées portant ce tag (répétable ou séparé par
  des virgules : tous les tags), avec `--older-than` en option. Les tâches à faire qui le portent restent en
  place, et leur nombre est indiqué.
- **Archivage automatique** : réglage `[archive] auto_days` (`TODO_ARCHIVE_AUTO_DAYS`, 0 = désactivé, défaut).
  Archive les tâches terminées depuis au moins N jours, une fois par jour, à la première commande qui
  modifie la base ; bilan sur stderr, sauvegarde (donc `undo`), état dans `archive_auto`.

## [2.13.0] - 2026-11-19

### Ajouté

- **Dépendances entre tâches** : `--after IDS` sur `add` et `edit` (`none` pour supprimer). Une tâche à faire
  est bloquée tant qu'une de ses dépendances est à faire ; `next` ne la propose pas, `list` la marque
  `🔒`, `done` avertit mais aboutit. Une dépendance terminée, archivée ou supprimée ne bloque plus ;
  les dépendances circulaires sont refusées.
- **`list --blocked` / `--ready`**, colonnes `after` et `blocked` pour `--columns`.
- Champ `apres` (ids) dans les tâches, `show` et l'export/import JSON (les anciens fichiers restent
  lisibles) ; `bloquee_par` dans `list --format json` et `next --format json`.

## [2.12.0] - 2026-11-19

### Ajouté

- **Filtres de sélection** pour `list` et `archive list` : `--tag` répétable ou séparé par des virgules
  (tous les tags), `--any-tag` (au moins un), `--no-tag`, `--not-tag`, `--prio` multiple (`high,medium`),
  `--not-prio`, `--recurring` / `--no-recurring`, `--created-after` / `--created-before` (mêmes formats que
  `--done-after`) et `--id` (début d'identifiant). Ils se combinent entre eux (ET) et avec les filtres existants.

### Modifié

- `--tag` et `--prio` de `list` / `archive list` acceptent plusieurs valeurs ; l'usage à une seule valeur
  est inchangé. `next` garde ses options `--tag` / `--prio` à valeur unique.

## [2.11.0] - 2026-11-19

### Ajouté

- **Réglage `[general] columns`** (variable `TODO_COLUMNS`) : colonnes par défaut des formats `table` et
  `plain` pour `list`, `next` et `archive list`, quand `--columns` n'est pas donné. Validé et normalisé
  par `config set` (l'id est ajouté en tête s'il manque). Il ne change pas le format choisi.

### Modifié

- Les colonnes par défaut redeviennent `id,status,prio,due,tags,title,notes` : la date de création
  (introduite en 2.10.0 dans le défaut) s'obtient avec `--columns …,created` ou en l'ajoutant au réglage.

## [2.10.0] - 2026-11-19

### Ajouté

- **`--columns COLONNES`** (`list`, `next`, `archive list`) : choix et ordre des colonnes des formats
  `table` et `plain` parmi `id`, `status`, `prio`, `due`, `tags`, `title`, `notes`, `created`, `done`,
  `archived`, `recurrence`, `description`. L'id est obligatoire (placé en tête s'il manque). Sans
  `--format`, un terminal donne un tableau ; `text` et `json` refusent l'option.
- **Colonne de création** (`creee` / `CRÉÉE`, date `AAAA-MM-JJ`) dans les colonnes par défaut de `table` et `plain`.

### Modifié

- Les sorties `plain` de `list`, `next` et `archive list` ont une 8ᵉ colonne par défaut (la date de
  création, ajoutée à la fin : les positions 1 à 7 sont inchangées).

## [2.9.0] - 2026-11-18

### Ajouté

- **`list`** : `--no-due` (tâches sans échéance), `--has-notes` / `--no-notes`, `--done-after` /
  `--done-before` (date de fin ; `AAAA-MM-JJ`, `aujourd'hui`, `hier` ou durée écoulée `7d`, `2w`, `1m`, `1y`).
- **`archive list`** (et `archive --list`) : `--tag`, `--prio`, `--has-notes` / `--no-notes`,
  `--done-after` / `--done-before`, `--archived-after` / `--archived-before`, `--older-than`,
  `--sort done|archived|alpha|priority` et `--limit` / `--start`. Un filtre sans `--list` suffit avec
  l'ancienne syntaxe.

### Modifié

- `archive --list --older-than DUREE` n'est plus refusé : l'option filtre alors la liste. Il reste
  incompatible avec des identifiants. `archive --purge` refuse les nouveaux filtres.

## [2.8.0] - 2026-11-18

### Ajouté

- **Verrou de la base** (`flock` sur `todo.lock`, dans le dossier de stockage) : les commandes de lecture
  prennent un verrou partagé, les autres un verrou exclusif. Deux instances lancées en même temps ne
  s'écrasent plus. Libéré par le système à la fin du processus (jamais de verrou périmé).
- **Réglage `[general] lock_timeout`** (10 s par défaut, `TODO_LOCK_TIMEOUT`) : durée maximale d'attente ;
  ensuite la commande échoue avec le code 1 et un message. `0` échoue immédiatement.
- Les commandes `config` ne prennent aucun verrou ; la complétion non plus.

## [2.7.0] - 2026-11-18

### Ajouté

- **Réglage `[add] date_prefix`** (`optional` par défaut, `required`) : avec `required`, la saisie rapide
  ne reconnaît une date que précédée de `@` (`@demain`, `@+3d`, `@2026-12-25`) ; `demain` reste alors
  dans le titre. Variable `TODO_ADD_DATE_PREFIX`. Le comportement par défaut est inchangé.

## [2.6.0] - 2026-11-18

### Ajouté

- **`--search-in CHAMPS`** (`list`, `archive list`) : limite `--search` à certains champs parmi `title`,
  `description`, `tags`, `notes` (séparés par des virgules ; `all` par défaut). `--search-in notes` ne
  cherche que dans les notes. Sans `--search`, l'option est refusée.

### Modifié

- **La recherche ignore les accents et la casse** : `--search reunion` trouve « Réunion » et
  `--search ÉTÉ` trouve « ete ». S'applique à `list --search` et `archive --search`.

## [2.5.0] - 2026-11-18

### Ajouté

- **Complétion du shell** des clés de réglage (`config get|set|unset`) et des valeurs possibles d'un réglage
  (choix, `true`/`false`, fichiers pour un chemin) ; `config unset` propose les clés écrites dans le fichier ;
  `--config` est pris en compte pendant la complétion.

### Corrigé

- **Appuyer sur Tab ne produit plus ni erreur ni entrée dans le journal** : une exception pendant la
  complétion (par exemple un `argcomplete` incompatible) était écrite sur le terminal et journalisée en
  CRITICAL. Désormais la complétion est silencieuse (rien dans les logs, aucun dossier créé, pas
  d'avertissement de configuration) ; `_ARC_DEBUG=1` affiche la trace.
- Les messages d'aide ne citent plus les anciennes commandes : `todo reminder enable` (au lieu de `todo remind
  --enable`), `todo archive restore`, `todo admin restore`, `todo note add`.

## [2.4.0] - 2026-11-18

### Ajouté

- **`config get CLE`** : valeur effective d'un réglage (`section.clé`), seule sur une ligne ; `--format json`
  donne aussi l'origine ; `--file` donne la valeur écrite dans le fichier.
- **`config set CLE VALEUR`** : valide la valeur et l'écrit dans le fichier de configuration (créé au besoin
  à partir du modèle commenté), en ne touchant qu'à la ligne du réglage. Avertit si une variable
  d'environnement l'emporte.
- **`config unset CLE`** : retire le réglage du fichier.
- **Option générale `--config FICHIER`** : utilise un autre fichier de configuration (prioritaire sur
  `TODO_CONFIG`), y compris pour trouver le stockage. Un fichier introuvable désigné ainsi est une erreur.
- `config show` indique l'origine du chemin du fichier (`fichier_origine` en JSON).

## [2.3.0] - 2026-11-17

### Ajouté

- **`pyproject.toml`** : `todo` s'installe comme un paquet (`pipx install git+https://github.com/lanig35/todo-cli`)
  et fournit la commande `todo`. Extras facultatifs : `seed` (faker), `completion` (argcomplete) et `dev`
  (pytest, faker). Python 3.11 ou plus. Le lanceur `todo.py` reste utilisable depuis un clone.

### Changé

- `requirements-dev.txt` et `pytest.ini` sont remplacés par `pyproject.toml` (`pip install -e ".[dev]"`) ; la
  CI s'y conforme et vérifie que la commande installée répond.

### Corrigé

- Python 3.11 : l'ancienne syntaxe `note ID --edit N texte` (dépréciée) était refusée par `argparse`.

## [2.2.0] - 2026-11-17

### Ajouté

- `--format table` et `--format plain` pour `config show` (réglage, valeur, origine) et pour `reminder`
  (`check` : une ligne par tâche, sans limite ; `status`, `enable`, `disable` : l'état des rappels).
- Colonne `notes` (nombre de notes), ajoutée à la fin, dans les formats `table` et `plain` de `list`, `next`
  et `archive list`.

### Changé

- `config show` en `auto` donne `plain` dans un pipe (comme `list`). Les rappels restent en `text` sans
  demande explicite, pour garder des e-mails de cron lisibles.

### Corrigé

- `todo ... | head` (lecteur du tube fermé) ne provoque plus de trace d'erreur.

## [2.1.0] - 2026-11-17

### Ajouté

- **Formats de sortie** : `--format auto|text|table|plain|json` pour `list`, `show`, `next`, `agenda`,
  `archive list`, `note list` et `report stats` (qui gagne aussi `json`).
  - `table` : vrai tableau aligné, sans couleur.
  - `plain` : une ligne par enregistrement, champs séparés par des tabulations, colonnes stables, pour
    `grep`, `cut`, `awk` et `xargs`.
- **Choix automatique** : sans `--format`, `text` dans un terminal et `plain` dans un pipe ou une redirection.
  Réglage `[general] format` et variable `TODO_FORMAT`.

### Changé

- L'affichage décoré s'appelle désormais `text` ; `--format table` désigne le nouveau tableau.
- **Dans un pipe ou une redirection**, la sortie par défaut de ces commandes est maintenant `plain` : un
  script qui lisait l'ancien affichage décoré doit ajouter `--format text` (ou définir `TODO_FORMAT=text`).

## [2.0.0] - 2026-11-16

### Changé

- **Commandes en groupes** (`todo GROUPE ACTION`) : `task`, `note`, `archive`, `reminder`, `report`, `config`,
  `admin`, `data`. Raccourcis de premier niveau : `add`, `list`, `show`, `done`, `next`, `agenda`, `undo`.
- Nouvelles actions : `note add|list|edit|delete`, `archive add|list|purge|restore`,
  `reminder check|enable|disable|status`, `config list` (synonyme de `show`).

### Déprécié

- Les commandes 1.x (`edit`, `undone`, `remove`, `postpone`, `note ID`, `archive` avec options, `unarchive`,
  `remind`, `stats`, `reset`, `restore`, `seed`, `export`, `import`) restent acceptées avec un avertissement
  sur la sortie d'erreur ; suppression prévue en 3.0. `TODO_NO_DEPRECATION=1` masque l'avertissement.

### Inchangé

- Sorties `--format json`, codes de sortie, réglages, format d'export et vocabulaire du journal.

## [1.0.0] - 2026-11-16

Première version stable. Les commandes, les sorties `--format json`, les codes de sortie et le format de
l'export décrits dans le README sont désormais couverts par la compatibilité (voir « Versions et
compatibilité »).

### Fonctionnalités

- **Tâches** : titre, description, priorité (`low`, `medium`, `high`), échéance et tags ; dates relatives
  (`demain`, `+3d`, `vendredi`…) ; **saisie rapide** (`todo add "Appeler Paul demain !high #pro ~weekly"`) ;
  tâches **récurrentes** (quotidiennes, hebdomadaires, mensuelles, annuelles).
- **Actions** : `add`, `edit`, `done`, `undone`, `remove`, `postpone` (une ou plusieurs tâches à la fois).
- **Notes datées** : `note`, `-m` sur `done`, `undone`, `postpone`, `edit` et `remove` (le motif d'une
  suppression va au journal) ; notes numérotées, modifiables (`--edit N`) et supprimables (`--delete N`).
- **Consultation** : `list` (filtres, recherche, tris, dates, pagination, pager, retards en premier),
  `show`, `agenda`, `next`, `stats`.
- **Rappels** : `remind` (terminal, `cron` avec `--once-a-day` et `--write-status`, invite du shell),
  désactivable.
- **Archive** : `archive`, `unarchive`, `archive --list`, `--search`, et `archive --purge` pour supprimer
  définitivement (par identifiant, par ancienneté ou en bloc).
- **Sauvegardes** : une sauvegarde après chaque modification (5 conservées), `restore`, `undo` (un second
  `undo` rétablit), `reset` (`--include-archive` pour vider aussi l'archive).
- **Échange** : `export` et `import` JSON, indépendants du format de la base (modes par défaut, `--update`,
  `--replace`, `--dry-run`).
- **Sorties JSON** (`--format json`, compatibles `jq`) : `list`, `next`, `show`, `remind`, `note`,
  `config`, `import`, `archive --list`.
- **Configuration** : fichier INI (`~/.config/todo/config.ini`), variables d'environnement et options,
  dans cet ordre de priorité (`todo config show | path | init`).
- **Journal** : actions et erreurs écrites pour `journalctl -t todo` (ou dans un fichier).
- **Qualité** : suite de tests `pytest` en boîte noire, intégration continue GitHub Actions, aucune
  dépendance obligatoire.

### Par rapport aux versions de développement

Pour qui utilisait le dépôt avant la 1.0 :

- **`clear-done` est supprimée.** Archivez les tâches terminées (`todo archive`), puis purgez l'archive
  (`todo archive --purge --older-than 90d`) ; `todo remove` supprime des tâches précises.
- **`show`, `edit` et `undone` renvoient `1` en cas d'erreur** (identifiant introuvable ou ambigu, liste
  vide, entrée corrompue…), comme les autres commandes, au lieu de `0`.
- **Récurrences mensuelles corrigées** : « tous les mois à partir du 31 janvier » donne 28 février,
  31 mars, 30 avril… au lieu de rester sur le 28. Les séries déjà commencées repartent de leur
  échéance actuelle.
- Les tâches portent désormais les champs `notes` et `ancre` ; les anciennes bases restent lisibles
  sans migration.

[3.9.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.9.0
[3.10.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.10.0
[3.11.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.11.0
[3.12.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.12.0
[4.66.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.66.0
[4.67.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.67.0
[4.68.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.68.0
[4.69.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.69.0
[4.88.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.88.0
[4.87.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.87.0
[4.86.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.86.0
[4.85.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.85.0
[4.84.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.84.0
[4.83.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.83.0
[4.82.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.82.0
[4.81.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.81.0
[4.80.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.80.0
[4.79.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.79.0
[4.78.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.78.0
[4.77.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.77.0
[4.76.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.76.0
[4.75.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.75.0
[4.74.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.74.0
[4.73.1]: https://github.com/lanig35/todo-cli/releases/tag/v4.73.1
[4.73.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.73.0
[4.72.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.72.0
[4.71.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.71.0
[4.70.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.70.0
[4.65.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.65.0
[4.64.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.64.0
[4.63.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.63.0
[4.62.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.62.0
[4.61.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.61.0
[4.60.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.60.0
[4.59.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.59.0
[4.58.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.58.0
[4.57.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.57.0
[4.56.1]: https://github.com/lanig35/todo-cli/releases/tag/v4.56.1
[4.56.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.56.0
[4.55.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.55.0
[4.54.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.54.0
[4.53.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.53.0
[4.52.1]: https://github.com/lanig35/todo-cli/releases/tag/v4.52.1
[4.52.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.52.0
[4.51.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.51.0
[4.50.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.50.0
[4.49.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.49.0
[4.48.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.48.0
[4.47.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.47.0
[4.46.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.46.0
[4.45.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.45.0
[4.44.1]: https://github.com/lanig35/todo-cli/releases/tag/v4.44.1
[4.44.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.44.0
[4.43.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.43.0
[4.42.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.42.0
[4.41.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.41.0
[4.40.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.40.0
[4.39.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.39.0
[4.38.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.38.0
[4.37.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.37.0
[4.36.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.36.0
[4.35.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.35.0
[4.34.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.34.0
[4.33.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.33.0
[4.32.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.32.0
[4.31.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.31.0
[4.30.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.30.0
[4.29.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.29.0
[4.28.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.28.0
[4.27.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.27.0
[4.26.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.26.0
[4.25.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.25.0
[4.24.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.24.0
[4.23.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.23.0
[4.22.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.22.0
[4.21.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.21.0
[4.20.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.20.0
[4.19.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.19.0
[4.18.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.18.0
[4.17.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.17.0
[4.16.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.16.0
[4.15.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.15.0
[4.14.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.14.0
[4.13.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.13.0
[4.12.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.12.0
[4.11.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.11.0
[4.10.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.10.0
[4.9.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.9.0
[4.8.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.8.0
[4.7.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.7.0
[4.6.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.6.0
[4.5.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.5.0
[4.4.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.4.0
[4.3.1]: https://github.com/lanig35/todo-cli/releases/tag/v4.3.1
[4.3.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.3.0
[4.2.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.2.0
[4.1.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.1.0
[4.0.0]: https://github.com/lanig35/todo-cli/releases/tag/v4.0.0
[3.35.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.35.0
[3.34.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.34.0
[3.33.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.33.0
[3.32.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.32.0
[3.31.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.31.0
[3.30.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.30.0
[3.29.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.29.0
[3.28.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.28.0
[3.27.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.27.0
[3.26.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.26.0
[3.25.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.25.0
[3.24.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.24.0
[3.23.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.23.0
[3.22.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.22.0
[3.21.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.21.0
[3.20.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.20.0
[3.19.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.19.0
[3.18.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.18.0
[3.17.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.17.0
[3.16.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.16.0
[3.15.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.15.0
[3.14.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.14.0
[3.13.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.13.0
[3.8.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.8.0
[3.7.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.7.0
[3.6.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.6.0
[3.5.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.5.0
[3.4.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.4.0
[3.3.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.3.0
[3.2.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.2.0
[3.1.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.1.0
[3.0.0]: https://github.com/lanig35/todo-cli/releases/tag/v3.0.0
[2.20.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.20.0
[2.19.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.19.0
[2.18.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.18.0
[2.17.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.17.0
[2.16.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.16.0
[2.15.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.15.0
[2.14.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.14.0
[2.13.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.13.0
[2.12.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.12.0
[2.11.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.11.0
[2.10.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.10.0
[2.9.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.9.0
[2.8.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.8.0
[2.7.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.7.0
[2.6.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.6.0
[2.5.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.5.0
[2.4.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.4.0
[2.3.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.3.0
[2.2.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.2.0
[2.1.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.1.0
[2.0.0]: https://github.com/lanig35/todo-cli/releases/tag/v2.0.0
[1.0.0]: https://github.com/lanig35/todo-cli/releases/tag/v1.0.0
