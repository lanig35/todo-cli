# CouchDB : copie des tâches vers CouchDB

Depuis la 4.71.0, todo peut **copier** les tâches des projets choisis vers un serveur CouchDB (3.2 ou plus récent). La copie est à
sens unique : CouchDB est un **miroir**, todo n'y relit jamais rien. Si la base CouchDB est perdue, `todo couchdb init` puis
`todo couchdb push --full` la reconstruisent entièrement.

Sommaire :

1. [Principe](#1-principe)
2. [Préparer le serveur CouchDB](#2-préparer-le-serveur-couchdb)
3. [Configurer todo](#3-configurer-todo)
4. [Comptes et sécurité](#4-comptes-et-sécurité)
5. [Envoyer les tâches](#5-envoyer-les-tâches)
6. [Envoi automatique et surveillance](#6-envoi-automatique-et-surveillance)
7. [Lire les données : documents, vues, Fauxton](#7-lire-les-données--documents-vues-fauxton)
8. [Dépannage](#8-dépannage)
9. [Migrer CouchDB 3.2 vers 3.5](#9-migrer-couchdb-32-vers-35)
10. [Activer HTTPS pas à pas](#10-activer-https-pas-à-pas)

## 1. Principe

```
 portable ──todo sync --push──┐
                              ▼
 PC ──────todo sync --push──► Pi (todo serve) ──todo couchdb push──► CouchDB ──► Fauxton, lecteurs, réplication
                              machine de référence                    (serveur Windows)
```

- **Une seule machine écrit dans CouchDB** : la machine de référence, celle qui exécute `todo serve` et vers laquelle les autres
  envoient leurs tâches par `todo sync --push`. Elle seule voit toutes les tâches, et un seul écrivain évite les conflits.
  `[couchdb] machine` contient son identifiant ; `init`, `push` et `drop` refusent de s'exécuter ailleurs.
- **Une base par projet retenu** : `todo-<projet>` (préfixe `[couchdb] db_prefix`). On choisit les projets avec
  `[couchdb] include` / `exclude` ; **aucun projet n'est copié par défaut**.
- **Un document par tâche**, mis à jour à chaque envoi qui la concerne ; une tâche supprimée est supprimée de CouchDB.
- **Envoi incrémental** : `todo couchdb push` suit le journal des changements de chaque projet (`changes.jsonl`) et n'envoie que
  ce qui a changé depuis le dernier envoi.
- Le connecteur est **optionnel** (`[couchdb] enabled = false` par défaut) et demande `requests`
  (`pip install 'todo-cli[couchdb]'`), chargé seulement par les commandes `todo couchdb …`.

## 2. Préparer le serveur CouchDB

todo ne modifie pas la configuration du serveur. À vérifier une fois, dans `local.ini` (sous Windows, par défaut
`C:\CouchDB\etc\local.ini`, et les fichiers de `etc\local.d\`) ou dans Fauxton (Configuration) :

- **Configuration « nœud unique » faite** (Fauxton → Setup → *Configure a Single Node*) : elle crée les bases système, dont
  `_users`. Sans `_users`, `todo couchdb init` s'arrête avec un message clair.
- **Un administrateur du serveur** (section `[admins]`) : CouchDB 3 refuse de démarrer sans. todo s'en sert seulement pour
  `init` et `drop`, et ne garde jamais son mot de passe.
- **Authentification obligatoire** :

  ```ini
  [chttpd]
  require_valid_user = true
  ```

- **HTTPS conseillé** : le Pi s'authentifie à chaque requête (authentification Basic) ; sans TLS, le mot de passe du compte
  `todo` circule en clair sur le réseau local. Procédure complète, avec une petite autorité de certification à vous :
  [section 10](#10-activer-https-pas-à-pas).
- Pare-feu du serveur : n'ouvrir le port (5984 ou 6984) qu'au Pi et aux postes qui consultent Fauxton.

## 3. Configurer todo

Sur la machine de référence :

```sh
pip install 'todo-cli[couchdb]'                  # ou : sudo apt install python3-requests
todo admin status                                # ligne « Machine » : l'identifiant de cette machine
todo config set couchdb.enabled true
todo config set couchdb.url http://192.168.1.16:5984
todo config set couchdb.machine <identifiant>
todo config set couchdb.include "perso, travail-*"
install -m 600 /dev/null ~/.config/todo/couchdb.mdp && nano ~/.config/todo/couchdb.mdp   # mot de passe à donner au compte todo
todo config set couchdb.password_file ~/.config/todo/couchdb.mdp
```

L'identifiant de machine vient de la synchronisation : `[sync] machine` s'il est réglé, sinon 12 caractères tirés au hasard à la
première écriture et gardés dans le fichier `machine_id` du stockage (il suit donc la base si on la déplace). On peut choisir un
nom lisible (`todo config set sync.machine pi4`, puis `couchdb.machine pi4`), à condition qu'il soit propre à cette machine.

| Réglage `[couchdb]` | Défaut | Rôle |
|---|---|---|
| `enabled` | `false` | active le connecteur |
| `url` | (vide) | adresse du serveur, sans identifiants |
| `username` | `todo` | compte de todo dans `_users` |
| `password` / `password_file` | (vide) | son mot de passe (ou `TODO_COUCHDB_PASSWORD`) |
| `admin_username` | `admin` | administrateur du serveur, pour `init` et `drop` (mot de passe demandé, ou `TODO_COUCHDB_ADMIN_PASSWORD`) |
| `reader_username` | `todo-lecteur` | compte en lecture seule créé par `init` (mot de passe demandé à la création, ou `TODO_COUCHDB_READER_PASSWORD`) |
| `ca_file` | (vide) | certificat de l'autorité, pour un certificat auto-signé |
| `timeout` | 10 | secondes d'attente par requête |
| `batch` | 200 | documents par requête d'envoi |
| `db_prefix` | `todo-` | début du nom des bases |
| `machine` | (vide) | identifiant de la machine de référence |
| `include` / `exclude` | (vide) | projets copiés : noms ou motifs (`travail-*`) ; `*` = tous ; `exclude` l'emporte |
| `stale_after` | 24 | heures après lesquelles un envoi est signalé comme ancien ; 0 = jamais |

`todo admin doctor` signale une configuration incomplète (sans se connecter) ; `todo couchdb status` se connecte et vérifie tout.

## 4. Comptes et sécurité

Dans CouchDB, un utilisateur de la base `_users` ne peut ni créer ni supprimer une base : seul un administrateur du serveur le
peut. D'où trois comptes :

| Compte | Où | Sert à |
|---|---|---|
| administrateur du serveur | `[admins]` de CouchDB | `todo couchdb init` et `drop` seulement ; mot de passe saisi à chaque fois, jamais enregistré |
| `todo` (rôle `todo`) | `_users` | tout le reste (`status`, `push`) ; administrateur de chaque base, seul à y écrire |
| `todo-lecteur` (rôle `todo_lecteur`) | `_users` | lecture seule : Fauxton, réplication vers un autre CouchDB, une application |

```sh
todo couchdb init --dry-run          # ce qui serait créé, sans serveur
todo couchdb init                    # mot de passe de l'administrateur, puis celui à donner au lecteur
todo couchdb init --reader fauxton   # un autre nom pour le compte lecteur
```

`init` crée ou complète, sans rien casser (on peut le relancer) :

- les comptes `todo` et lecteur dans `_users` (le mot de passe de `todo` est celui de `[couchdb] password_file` ; il n'est
  changé que s'il ne fonctionne plus) ;
- une base par projet retenu, avec sa sécurité :

  ```json
  {"admins": {"names": ["todo"], "roles": []}, "members": {"names": ["todo"], "roles": ["todo_lecteur"]}}
  ```

  Les noms ou rôles ajoutés à la main sont gardés ;
- son document `_design/todo` : des vues, et une fonction `validate_doc_update` qui refuse toute écriture ne venant pas du compte
  `todo` ou d'un administrateur du serveur (dans CouchDB, un membre peut sinon écrire).

Ajouter un projet à `include` demande de relancer `init` : `push` ne crée jamais de base, il signale celle qui manque.
`init` signale aussi les bases du préfixe qui ne correspondent plus à un projet retenu (projet retiré ou renommé) ;
`todo couchdb drop PROJET` en supprime une, une fois le projet retiré d'`include`.

## 5. Envoyer les tâches

```sh
todo couchdb push --dry-run          # ce qui serait envoyé ou supprimé, sans rien écrire
todo couchdb push                    # tous les projets retenus
todo couchdb push perso              # un seul (il doit être retenu)
todo couchdb push --full             # comparer à ce que CouchDB contient vraiment
todo couchdb status                  # dernier envoi et entrées en attente, projet par projet
```

- **Incrémental** : seules les tâches dont la version ou l'emplacement (liste / archive) a changé partent.
- **Relecture de tout le projet**, automatique, au premier envoi, après une commande qui modifie la base en bloc (import,
  restore…), si le journal des changements a été purgé ou désactivé, ou après un envoi interrompu.
- **`--full`** compare en plus aux documents présents dans CouchDB : il recrée ce qui a été effacé à la main et supprime les
  documents de tâche qui n'existent plus ici. Utile après une restauration du serveur ; une fois par semaine par cron ne coûte
  presque rien.
- **Erreurs** : le point de reprise de chaque projet (`couchdb_<empreinte>.json`, dans le dossier du projet, sans contenu de
  tâche) n'avance qu'une fois tout le projet envoyé ; l'envoi suivant reprend au même point. Une base absente n'empêche pas les
  autres projets de partir ; le code de sortie vaut alors 1.
- Chaque projet est lu sous un verrou partagé rendu avant d'aller sur le réseau : un serveur lent ne bloque jamais les
  écritures (web, TUI, synchronisation).

## 6. Envoi automatique et surveillance

Voir [`examples/couchdb/`](../examples/couchdb/) : un timer systemd (toutes les 15 minutes) ou une ligne crontab avec `flock`,
plus un `--full` hebdomadaire.

```sh
mkdir -p ~/.config/systemd/user
cp examples/couchdb/todo-couchdb-push.service examples/couchdb/todo-couchdb-push.timer ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now todo-couchdb-push.timer
sudo loginctl enable-linger $USER    # pour qu'il tourne sans session ouverte
journalctl --user -u todo-couchdb-push.service
```

Pour savoir si l'automatisation tourne :

- `todo reminder check` (et donc le rappel de l'invite du shell) affiche une alerte quand le dernier envoi complet du projet
  courant date de plus de `[couchdb] stale_after` heures ; le JSON du rappel a une clé `couchdb` ;
- `todo admin status`, la page Système et `GET /api/v1/system` montrent le plus ancien des derniers envois des projets
  retenus (`dernier_envoi`, `heures`, `ancien`), sans se connecter au serveur ;
- `todo couchdb status` détaille projet par projet (dernier envoi, entrées du journal en attente).

## 7. Lire les données : documents, vues, Fauxton

Un document par tâche, d'identifiant celui de la tâche :

```json
{
  "_id": "1e0d661d-f9a6-4d1c-bb5b-dca85c3eca07", "_rev": "3-…",
  "type": "task", "project": "perso", "location": "list",
  "task": {"titre": "Acheter du pain", "statut": "A FAIRE", "etat": "todo", "priorite": "medium", "tags": ["courses"],
           "date_echeance": "2026-12-24", "…": "tous les champs de la tâche"},
  "todo": {"rev": 4, "origine": "pi4", "maj": "001797782071335.0000"},
  "exported_at": "2026-12-20T17:02:11", "exported_by": "pi4"
}
```

Vues de `_design/todo` : `par_statut`, `par_etat`, `par_echeance`, `par_tag`, `par_emplacement`. Exemple avec le compte
lecteur :

```sh
curl -u todo-lecteur 'http://192.168.1.16:5984/todo-perso/_design/todo/_view/par_tag?key="courses"&include_docs=true'
curl -u todo-lecteur 'http://192.168.1.16:5984/todo-perso/_design/todo/_view/par_echeance?startkey="2026-12-20"&endkey="2026-12-31"'
```

**Fauxton** (`http://serveur:5984/_utils/`) : avec `todo` ou `todo-lecteur`, la connexion réussit mais la page d'accueil
reste vide, car elle demande la liste des bases (`/_all_dbs`), réservée aux administrateurs depuis CouchDB 3.0. Deux solutions :

- ouvrir directement une base : `http://serveur:5984/_utils/#database/todo-perso/_all_docs` (un marque-page par projet) ;
- ou, dans `local.ini`, `[chttpd] admin_only_all_dbs = false` puis redémarrer le service : tout compte connecté voit alors le
  **nom** de toutes les bases (pas leur contenu, toujours protégé par leur sécurité).

## 8. Dépannage

| Message | Cause probable |
|---|---|
| `le connecteur est désactivé` | `todo config set couchdb.enabled true` |
| `cette machine (« … ») n'est pas la machine de référence` | lancer depuis la machine de `todo serve`, ou corriger `[couchdb] machine` |
| `serveur injoignable … connexion refusée` | service CouchDB arrêté, mauvais port, pare-feu |
| `certificat du serveur refusé` | certificat signé par votre autorité : `[couchdb] ca_file` (section 10) |
| `le certificat du serveur ne couvre pas cette adresse` | l'adresse de `[couchdb] url` n'est pas dans le `subjectAltName` du certificat : le refaire (section 10, étape 1) |
| `le certificat du serveur a expiré` | renouveler le certificat du serveur (section 10, fin) |
| `identifiants refusés … « todo »` | mot de passe de `password_file` différent de celui du compte : relancer `todo couchdb init` (il le remet) |
| `droits insuffisants` (403) juste après des échecs | CouchDB 3.4+ bloque un couple compte + adresse après 5 échecs de connexion (`[chttpd_auth_lockout]`) ; corriger le mot de passe et attendre la fin du blocage |
| `la base todo-x n'existe pas : lancez todo couchdb init` | projet ajouté à `include` après `init`, ou base supprimée |
| `la base _users n'existe pas` | configuration « nœud unique » de CouchDB pas faite |
| sécurité « à revoir », vues « anciennes » dans `status` | modifiées à la main, ou nouvelle version de todo : `todo couchdb init` |

Tests contre un vrai serveur (bases `todotest-*`, comptes `todotest*`, tout est supprimé à la fin) :

```sh
TODO_TEST_COUCHDB_URL=http://192.168.1.16:5984 TODO_TEST_COUCHDB_ADMIN='admin:…' pytest -m couchdb tests/test_couchdb_serveur.py
```

## 9. Migrer CouchDB 3.2 vers 3.5

La ligne 3.2 ne reçoit plus de correctifs de sécurité depuis septembre 2024 ; CouchDB ne maintient que ses deux dernières
lignes (3.4 et 3.5). La migration n'a **aucun effet sur le code de todo** : tout ce qu'il utilise existe de la 3.2 à la 3.5.

### Ce qui rend la migration peu risquée ici

Les bases `todo-*` sont un miroir : en cas de problème, une installation neuve suivie de `todo couchdb init` et
`todo couchdb push --full` les reconstruit entièrement. Ce qui ne se reconstruit pas tout seul : la configuration du serveur
(`local.ini`, `local.d\`), l'administrateur, et d'éventuelles autres bases que les vôtres.

### Ce qui change entre 3.2 et 3.5 (et vous concerne)

- **Retour arrière impossible une fois en 3.5.** La 3.5 active par défaut la mise à jour des empreintes de mots de passe à la
  connexion (`[chttpd_auth] upgrade_hash_on_auth`, vers PBKDF2-SHA256) et un nouvel algorithme de hachage interne. Une fois en
  3.5, revenir en 3.2 n'est plus possible sans restaurer la sauvegarde. Si vous voulez pouvoir revenir en arrière, passez
  d'abord par la dernière 3.4 (qui laisse cette option désactivée par défaut), vérifiez, puis montez en 3.5.
- **Blocage après des échecs de connexion** (3.4+) : 5 échecs pour un même compte et une même adresse bloquent les essais
  suivants pendant un moment (403). Un mot de passe faux dans le cron peut donc bloquer le Pi : surveillez le premier envoi.
- **`_dbs_info`** rejoint `_all_dbs` parmi les routes réservées aux administrateurs (3.3) : rien ne change pour Fauxton par
  rapport à la section 7.
- **`_replicate`** demande désormais une authentification (3.4) : à savoir si le compte lecteur sert à répliquer.
- **Moteur JavaScript** : QuickJS existe à côté de SpiderMonkey depuis la 3.4. Les vues et la fonction de validation de todo
  n'utilisent que du JavaScript simple (ES5) et fonctionnent avec les deux.
- Les paquets officiels embarquent Erlang 26 (3.5) : rien à installer à part.

### Procédure sur le serveur Windows

La documentation de CouchDB conseille, sous Windows, de **désinstaller l'ancienne version avant d'installer la nouvelle** (les
bibliothèques Erlang de versions différentes peuvent entrer en conflit), après avoir sauvegardé `local.ini` et les fichiers de
données.

1. **Préparer, sur le Pi** : `todo couchdb status` (tout doit être « à jour ») ; arrêter les envois automatiques
   (`systemctl --user stop todo-couchdb-push.timer`, ou commenter la ligne crontab).
2. **Noter la configuration** : dans Fauxton (en administrateur) → Configuration, ou en copiant `C:\CouchDB\etc\local.ini` et
   le dossier `C:\CouchDB\etc\local.d\`. Noter aussi l'emplacement des données (`[couchdb] database_dir` et `view_index_dir` ;
   par défaut le dossier `data` de l'installation).
3. **Arrêter le service** « Apache CouchDB » (`services.msc`, ou `net stop "Apache CouchDB"` dans une invite administrateur).
4. **Sauvegarder** : copier le dossier de données en entier et les fichiers de configuration notés, ailleurs que dans
   `C:\CouchDB`.
5. **Désinstaller** CouchDB 3.2.2 (Paramètres → Applications). Vérifier ensuite que le dossier de données est toujours là ;
   sinon, le recopier depuis la sauvegarde après l'étape suivante.
6. **Installer** la dernière 3.5.x (ou d'abord la dernière 3.4.x, voir plus haut) depuis le site de CouchDB, **dans le même
   dossier** (un chemin sans espace, comme `C:\CouchDB`), en service. L'installeur demande un administrateur : reprendre le
   même nom.
7. **Remettre la configuration** : comparer le nouveau `local.ini` avec la sauvegarde et y recopier vos réglages
   (`[admins]`, `[chttpd] require_valid_user`, `bind_address`, `[ssl]`, `admin_only_all_dbs`…) ; recopier les fichiers de
   `local.d\` s'ils ont disparu. Ne pas recopier l'ancien `local.ini` tel quel par-dessus le nouveau : il peut contenir des
   réglages déplacés ou renommés depuis la 3.2.
8. **Démarrer le service**, puis vérifier : `http://serveur:5984/` (la version affichée), Fauxton en administrateur (les bases
   `todo-*` et `_users` sont là).
9. **Vérifier depuis le Pi** :

   ```sh
   todo couchdb status                  # version 3.5.x, bases présentes, sécurité conforme, vues à jour
   todo couchdb init                    # ne doit rien changer (« inchangé », « conforme », « à jour »)
   todo couchdb push --full             # ne doit rien envoyer si rien n'a bougé
   pytest -m couchdb tests/test_couchdb_serveur.py
   ```

   Le premier accès de chaque compte (`todo`, `todo-lecteur`, administrateur) met à jour l'empreinte de son mot de passe :
   c'est normal, et c'est ce qui interdit ensuite le retour en 3.2.
10. **Relancer les envois automatiques** : `systemctl --user start todo-couchdb-push.timer`.

En cas d'échec à l'étape 8 ou 9 : arrêter le service, désinstaller, réinstaller la 3.2.2, remettre le dossier de données et la
configuration sauvegardés. Ou, plus simplement, garder la 3.5 vide et reconstruire : `todo couchdb init` puis
`todo couchdb push --full`.

C'est aussi un bon moment pour **activer HTTPS** (section `[ssl]`, port 6984) : `[couchdb] url = https://…:6984` et, pour un
certificat auto-signé, `[couchdb] ca_file`.

## 10. Activer HTTPS pas à pas

**HTTPS**, c'est le même HTTP, mais transporté dans **TLS** : la connexion est chiffrée (le mot de passe du compte `todo` et
les tâches ne passent plus en clair) et le Pi vérifie qu'il parle bien au vrai serveur, grâce à un **certificat**.

Un certificat n'est cru que s'il est signé par une **autorité** à laquelle le client fait confiance. Les autorités publiques
(Let's Encrypt…) ne signent que pour des noms de domaine publics, pas pour `192.168.1.16`. On crée donc **sa propre petite
autorité** : un certificat « racine » (`ca.crt`) et sa clé (`ca.key`), qui signent le certificat du serveur. Le Pi reçoit
seulement `ca.crt` (réglage `[couchdb] ca_file`) et fait confiance à tout ce qu'elle a signé.

| Fichier | Rôle | Où il va |
|---|---|---|
| `ca.key` | clé de l'autorité : qui l'a peut fabriquer des certificats crus par le Pi | reste dans `~/couchdb-tls` sur le Pi (ou sur une clé USB rangée), jamais ailleurs |
| `ca.crt` | certificat de l'autorité (public) | sur le Pi (`[couchdb] ca_file`), et sur les postes qui ouvrent Fauxton |
| `couchdb.key` | clé du serveur | sur le serveur Windows seulement |
| `couchdb.crt` | certificat du serveur, signé par l'autorité | sur le serveur Windows |

Les commandes ci-dessous ont été essayées avec OpenSSL 3 (celui de Raspberry Pi OS), un serveur TLS de test, `curl` et
`todo couchdb status`. Remplacez `192.168.1.16` par l'adresse du serveur si elle diffère.

### Étape 1 : créer l'autorité et le certificat du serveur (sur le Pi)

```sh
mkdir -p ~/couchdb-tls && chmod 700 ~/couchdb-tls && cd ~/couchdb-tls

# L'autorité, valable 10 ans
openssl req -x509 -newkey rsa:3072 -nodes -days 3650 -keyout ca.key -out ca.crt \
  -subj "/CN=Autorite maison todo" \
  -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"

# La clé et la demande de certificat du serveur
openssl req -newkey rsa:2048 -nodes -keyout couchdb.key -out couchdb.csr -subj "/CN=192.168.1.16"

# Ce que le certificat autorise : être un serveur, à l'adresse 192.168.1.16
cat > couchdb.ext <<'FIN'
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=IP:192.168.1.16
FIN

# La signature par l'autorité : certificat valable 825 jours (environ 2 ans et 3 mois)
openssl x509 -req -in couchdb.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 825 -sha256 \
  -extfile couchdb.ext -out couchdb.crt

chmod 600 *.key
openssl verify -CAfile ca.crt couchdb.crt                      # doit afficher : couchdb.crt: OK
```

L'adresse écrite dans `subjectAltName` est celle que le Pi vérifie : elle doit être exactement celle de `[couchdb] url`. Si
vous joignez le serveur par un nom (par exemple `serveur.local`), ajoutez-le :
`subjectAltName=IP:192.168.1.16,DNS:serveur.local`.

### Étape 2 : installer le certificat sur le serveur Windows

1. Copier `couchdb.crt` et `couchdb.key` (et eux seuls) dans `C:\CouchDB\etc\cert\` : par une clé USB, ou depuis le Pi
   avec `scp` si le serveur a OpenSSH. Limiter l'accès au dossier : clic droit → Propriétés → Sécurité, ne garder que les
   administrateurs et le compte du service CouchDB.
2. Dans `C:\CouchDB\etc\local.ini`, ajouter (barres obliques `/` dans les chemins) :

   ```ini
   [ssl]
   enable = true
   cert_file = C:/CouchDB/etc/cert/couchdb.crt
   key_file = C:/CouchDB/etc/cert/couchdb.key
   ```

3. Redémarrer le service (invite de commandes en administrateur) :
   `net stop "Apache CouchDB"` puis `net start "Apache CouchDB"`.
4. Ouvrir le port 6984 au Pi seulement, dans le pare-feu (PowerShell en administrateur ; mettre l'adresse du Pi) :

   ```powershell
   New-NetFirewallRule -DisplayName "CouchDB HTTPS (Pi todo)" -Direction Inbound -Protocol TCP -LocalPort 6984 -RemoteAddress 192.168.1.XX -Action Allow
   ```

   Pour consulter Fauxton depuis un autre poste, ajoutez son adresse à `-RemoteAddress` (liste séparée par des virgules).

CouchDB continue d'écouter aussi en HTTP sur 5984 : on le fermera à l'étape 5, une fois HTTPS vérifié.

### Étape 3 : vérifier depuis le Pi

```sh
curl --cacert ~/couchdb-tls/ca.crt https://192.168.1.16:6984/
# attendu : {"couchdb":"Welcome","version":"3.2.2",…}

openssl s_client -connect 192.168.1.16:6984 -CAfile ~/couchdb-tls/ca.crt </dev/null 2>/dev/null | grep "Verify return code"
# attendu : Verify return code: 0 (ok)
```

| Ce que vous voyez | Cause probable |
|---|---|
| `Connection refused` | service pas redémarré, `[ssl] enable` absent, ou pare-feu |
| `certificate verify failed` / code ≠ 0 | mauvais `ca.crt`, ou adresse absente de `subjectAltName` (refaire l'étape 1) |
| `wrong version number` | le port parle HTTP, pas TLS (5984 au lieu de 6984) |
| rien ne répond, puis délai dépassé | règle de pare-feu : adresse du Pi ou port |

### Étape 4 : passer todo en HTTPS (sur le Pi)

```sh
install -m 644 ~/couchdb-tls/ca.crt ~/.config/todo/couchdb-ca.pem
todo config set couchdb.ca_file ~/.config/todo/couchdb-ca.pem
todo config set couchdb.url https://192.168.1.16:6984
todo couchdb status                  # « CouchDB 3.x répond : https://192.168.1.16:6984 »
todo couchdb push --dry-run
```

Tests contre le serveur : ajoutez `TODO_TEST_COUCHDB_URL=https://192.168.1.16:6984` et
`TODO_TEST_COUCHDB_CA=$HOME/.config/todo/couchdb-ca.pem` à la commande de la section 8.

Avant la 4.73.1, `[couchdb] ca_file` était ignoré si la variable d'environnement `REQUESTS_CA_BUNDLE` ou `CURL_CA_BUNDLE`
était définie (comportement de `requests`) ; c'est corrigé.

### Étape 5 : fermer le HTTP non chiffré

Une fois `todo couchdb push` passé en HTTPS, plus rien ne doit arriver sur le port 5984 depuis le réseau. Dans le pare-feu
Windows (« Pare-feu Windows Defender avec fonctions avancées de sécurité » → Règles de trafic entrant), désactivez la règle
qui ouvrait le port 5984, ou bloquez-le :

```powershell
New-NetFirewallRule -DisplayName "CouchDB HTTP bloqué" -Direction Inbound -Protocol TCP -LocalPort 5984 -Action Block
```

Sur le serveur lui-même, `http://127.0.0.1:5984/_utils/` reste utilisable.

### Fauxton en HTTPS depuis un poste

`https://192.168.1.16:6984/_utils/` fonctionne tout de suite, mais le navigateur avertit que l'autorité est inconnue. Pour
qu'il lui fasse confiance, importez `ca.crt` sur ce poste : sous Windows, double-clic sur le fichier → Installer le certificat
→ Utilisateur actuel → « Autorités de certification racines de confiance » (Firefox a son propre magasin : Paramètres →
Vie privée et sécurité → Certificats → Afficher les certificats → Autorités → Importer). N'importez que votre `ca.crt`, jamais
une clé.

### Renouveler le certificat du serveur

Le certificat du serveur expire au bout de 825 jours :

```sh
openssl x509 -in ~/couchdb-tls/couchdb.crt -noout -enddate
```

Pour le renouveler, refaites la fin de l'étape 1 (la clé et la demande du serveur, puis la signature, avec la **même**
autorité), puis l'étape 2 (copie et redémarrage du service). Rien ne change sur le Pi : `ca.crt` reste valable 10 ans.

