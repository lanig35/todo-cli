"""Réglages : valeurs par défaut, fichier de configuration INI, variables d'environnement.

Priorité (de la plus forte à la plus faible) :
    1. option de la ligne de commande
    2. variable d'environnement
    3. fichier de configuration
    4. valeur par défaut du programme

Fichier : option --config, sinon $TODO_CONFIG, sinon $XDG_CONFIG_HOME/todo/config.ini, sinon
~/.config/todo/config.ini.
Un fichier absent n'est pas une erreur. Une clé inconnue ou une valeur invalide (fichier ou variable
d'environnement) est signalée sur stderr, avec son origine, puis ignorée : une faute de frappe ne
doit pas empêcher d'utiliser le programme.

Ce module ne dépend d'aucun autre module du paquet : `config.py` l'utilise dès l'import pour
déterminer l'emplacement du stockage.
"""
import configparser
import difflib
import os
import re
import sys
from typing import NamedTuple

from .formats import CHAMPS_TACHES, COLONNES_DEFAUT, colonnes_tache


COMPLETION = bool(os.environ.get("_ARGCOMPLETE"))   # le shell complète une ligne : rien ne doit s'afficher


class Reglage(NamedTuple):
    section: str
    cle: str
    type: str                 # "bool", "int", "choix", "chemin", "texte", "colonnes" ou "projet"
    defaut: object
    aide: str
    choix: tuple | None = None
    minimum: int | None = None
    maximum: int | None = None


REGLAGES = (
    Reglage("general", "db_dir", "chemin", "~/.local/share/todo",
            "Dossier de stockage : base, archive, sauvegardes et état du rappel."),
    Reglage("general", "project", "projet", "default",
            "Projet courant (liste de tâches) : default, ou un projet créé avec `todo project create`. "
            "`todo project use NOM` l'écrit ici."),
    Reglage("general", "color", "choix", "auto",
            "Couleurs : auto (seulement dans un terminal, sauf NO_COLOR), always ou never.",
            choix=("auto", "always", "never")),
    Reglage("general", "format", "choix", "auto",
            "Format de sortie par défaut : auto (text dans un terminal, plain dans un pipe), text, table ou plain.",
            choix=("auto", "text", "table", "plain")),
    Reglage("general", "columns", "colonnes", ",".join(COLONNES_DEFAUT),
            "Colonnes par défaut des formats table et plain (list, next, archive list), séparées par des virgules : "
            + ", ".join(CHAMPS_TACHES) + ". L'id est toujours présent."),
    Reglage("general", "pager", "bool", True,
            "Utiliser un pager (less, ou $PAGER) quand un affichage dépasse l'écran."),
    Reglage("general", "keep_backups", "int", 5,
            "Nombre de sauvegardes conservées (au moins 2, pour que undo reste possible).", minimum=2),
    Reglage("general", "lock_timeout", "int", 10,
            "Secondes d'attente du verrou de la base si une autre instance de todo l'utilise ; 0 = échouer tout de suite.",
            minimum=0),
    Reglage("general", "batch_confirm", "int", 5,
            "Actions en lot par filtre (done --tag x…) : confirmation demandée à partir de ce nombre de tâches ; 0 = jamais (-y la passe).",
            minimum=0),
    Reglage("list", "limit", "int", 0,
            "Nombre maximal de tâches affichées par list dans le terminal (formats text et table) ; 0 = pas de limite. "
            "Sans effet sur json et plain (scripts, API, web, TUI) ; --limit l'emporte, --limit 0 l'annule.", minimum=0),
    Reglage("list", "overdue_first", "bool", True,
            "Placer les tâches en retard en tête de list."),
    Reglage("add", "priority", "choix", "medium",
            "Priorité des nouvelles tâches quand elle n'est précisée ni par --prio ni dans le titre.",
            choix=("low", "medium", "high")),
    Reglage("add", "date_prefix", "choix", "optional",
            "Saisie rapide : optional (`demain` et `@demain` sont des dates) ou required (seule `@demain` en est une ; `demain` reste dans le titre).",
            choix=("optional", "required")),
    Reglage("archive", "auto_days", "int", 0,
            "Archivage automatique : archive les tâches terminées depuis au moins N jours, une fois par jour, à la première "
            "commande de modification ; 0 = désactivé.", minimum=0),
    Reglage("agenda", "days", "int", 7,
            "Nombre de jours affichés par agenda.", minimum=1, maximum=366),
    Reglage("next", "count", "int", 1,
            "Nombre de tâches affichées par next.", minimum=1),
    Reglage("remind", "enabled", "bool", True,
            "Activer les rappels (remind). Désactivés aussi par `todo reminder disable` ou TODO_NO_REMIND."),
    Reglage("remind", "limit", "int", 5,
            "Nombre maximal de tâches listées par remind.", minimum=1),
    Reglage("remind", "soon", "int", 0,
            "Signaler aussi les échéances des N prochains jours ; 0 = retards et aujourd'hui seulement.", minimum=0),
    Reglage("review", "days", "int", 7,
            "Durée de la revue hebdomadaire (report review), en jours : semaine écoulée et semaine à venir.", minimum=1, maximum=90),
    Reglage("review", "stale", "texte", "30d",
            "Âge à partir duquel une tâche sans échéance « traîne » dans la revue (ex. 30d, 6w, 2025-01-01)."),
    Reglage("review", "limit", "int", 10,
            "Nombre maximal de tâches par section de la revue (texte seulement).", minimum=1),
    Reglage("review", "day", "choix", "",
            "Jour de la revue (mon … sun) : `todo reminder check` le signale ce jour-là ; vide = pas de rappel de revue.",
            choix=("", "mon", "tue", "wed", "thu", "fri", "sat", "sun")),
    Reglage("inbox", "tag", "texte", "inbox",
            "Tag posé sur les tâches capturées par `todo inbox` (à trier) ; `inbox clear` le retire."),
    Reglage("inbox", "project", "texte", "",
            "Projet où `todo inbox` range les captures (-p le remplace) ; vide = le projet courant. Le projet doit exister."),
    Reglage("inbox", "warn_after", "texte", "3d",
            "Âge à partir duquel une tâche non triée est signalée par `todo reminder check` (ex. 3d, 1w)."),
    Reglage("inbox", "hide_from_next", "bool", True,
            "`todo next` ne propose pas les tâches non triées (tag de la boîte), sauf avec --tag."),
    Reglage("inbox", "max_per_run", "int", 100,
            "Nombre maximal de tâches créées par une capture (`inbox add`, `inbox file`) ; au-delà, rien n'est créé.", minimum=1),
    Reglage("inbox", "allowed_senders", "texte", "",
            "`inbox mail` : expéditeurs acceptés, séparés par des virgules (adresse, `@domaine` ou `*@domaine`) ; vide = tous. "
            "L'en-tête From se falsifie : de préférence avec une boîte dédiée ou `require_dkim`."),
    Reglage("inbox", "require_dkim", "bool", False,
            "`inbox mail` : exige un en-tête Authentication-Results avec dkim=pass (posé par VOTRE serveur de réception)."),
    Reglage("inbox", "max_mail_size", "int", 256,
            "`inbox mail` : taille maximale d'un message, en Kio ; au-delà, il est refusé.", minimum=1),
    Reglage("inbox", "mail_attachments", "bool", False,
            "`inbox mail` : joint les pièces du courriel à la tâche (limite : [attachments] max_size). Désactivé par défaut."),
    Reglage("inbox", "imap_host", "texte", "",
            "`inbox fetch` : serveur IMAP (ex. imap.ionos.fr) ; obligatoire pour relever une boîte."),
    Reglage("inbox", "imap_port", "int", 0,
            "`inbox fetch` : port IMAP ; 0 = celui du mode de connexion (993 en ssl, 143 sinon).", minimum=0, maximum=65535),
    Reglage("inbox", "imap_security", "choix", "ssl",
            "`inbox fetch` : ssl (TLS d'emblée, port 993), starttls (143) ou none (en clair, refusé sauf vers localhost).",
            choix=("ssl", "starttls", "none")),
    Reglage("inbox", "imap_user", "texte", "",
            "`inbox fetch` : identifiant IMAP (chez IONOS, l'adresse complète)."),
    Reglage("inbox", "imap_password_command", "texte", "",
            "`inbox fetch` : commande qui affiche le mot de passe (ex. `pass show mail/todo`) ; sans shell, la première ligne est lue. "
            "Prioritaire sur imap_password_file et imap_password."),
    Reglage("inbox", "imap_password_file", "texte", "",
            "`inbox fetch` : fichier contenant le mot de passe (première ligne) ; refusé s'il est lisible par d'autres que vous (chmod 600)."),
    Reglage("inbox", "imap_password", "texte", "",
            "`inbox fetch` : mot de passe en clair (déconseillé dans le fichier de configuration : préférez la variable TODO_INBOX_IMAP_PASSWORD)."),
    Reglage("inbox", "imap_folder", "texte", "INBOX",
            "`inbox fetch` : dossier relevé (messages non lus)."),
    Reglage("inbox", "imap_after", "choix", "seen",
            "`inbox fetch` : que faire d'un message traité : seen (le marquer lu), delete (le supprimer) ou move (le ranger dans imap_done_folder). "
            "Un message refusé n'est jamais supprimé ni déplacé.",
            choix=("seen", "delete", "move")),
    Reglage("inbox", "imap_done_folder", "texte", "Todo",
            "`inbox fetch` : dossier des messages traités avec imap_after = move (créé s'il n'existe pas)."),
    Reglage("inbox", "imap_timeout", "int", 30,
            "`inbox fetch` : délai maximal, en secondes, d'une réponse du serveur.", minimum=1, maximum=600),
    Reglage("ai", "enabled", "bool", False,
            "Enrichissement des courriels par une IA (`inbox enrich`, `inbox fetch --enrich`) : le texte des courriels est envoyé à l'API "
            "d'Anthropic. Désactivé par défaut."),
    Reglage("ai", "model", "texte", "claude-haiku-5-5",
            "Modèle appelé (un modèle léger suffit et coûte peu)."),
    Reglage("ai", "api_key", "texte", "",
            "Clé d'API Anthropic (déconseillé dans le fichier de configuration : préférez TODO_AI_API_KEY, ANTHROPIC_API_KEY ou api_key_file)."),
    Reglage("ai", "api_key_file", "texte", "~/.config/todo/anthropic.key",
            "Fichier contenant la clé d'API (première ligne), lu à défaut de api_key et de ANTHROPIC_API_KEY ; refusé s'il est lisible "
            "par d'autres que vous (chmod 600)."),
    Reglage("ai", "max_per_run", "int", 10,
            "Nombre maximal de tâches enrichies par passage (`inbox enrich`, `inbox fetch --enrich`) ; les autres attendent le suivant.",
            minimum=1),
    Reglage("ai", "max_chars", "int", 8000,
            "Nombre maximal de caractères du courriel envoyés à l'IA (la suite est coupée).", minimum=500),
    Reglage("ai", "senders", "texte", "",
            "Expéditeurs dont le courriel peut être envoyé à l'IA, séparés par des virgules (adresse, `@domaine` ou `*@domaine`) ; vide = tous."),
    Reglage("ai", "timeout", "int", 30,
            "Délai maximal d'un appel à l'API, en secondes (une seule nouvelle tentative en cas d'échec passager).", minimum=1, maximum=300),
    Reglage("ai", "enrich_on_fetch", "bool", False,
            "`inbox fetch` enrichit les tâches créées comme avec --enrich (il faut aussi enabled = true)."),
    Reglage("ai", "via", "choix", "direct",
            "direct : `inbox enrich` appelle l'IA lui-même ; amqp : il confie les demandes à des workers RabbitMQ "
            "(`todo amqp ai-worker`, qui ont la clé d'API), et `todo amqp consume` applique leurs propositions. Ignoré si le "
            "connecteur RabbitMQ est désactivé ([amqp] enabled) : l'IA est alors appelée d'ici.",
            choix=("direct", "amqp")),
    Reglage("ai", "amqp_ttl", "int", 3600,
            "via amqp : secondes au bout desquelles une demande non prise par un worker est abandonnée (propriété expiration) "
            "et peut être confiée de nouveau.", minimum=60),
    Reglage("ai", "monthly_token_budget", "int", 0,
            "Budget mensuel de jetons (tous types : entrée, sortie, cache) ; au-delà de 80 % puis de 100 %, un avertissement "
            "(rien n'est bloqué). 0 = aucun budget. Consommation : `todo report ai`.", minimum=0),
    Reglage("ai", "url", "texte", "https://api.anthropic.com/v1/messages",
            "Point d'accès de l'API Messages (à changer seulement pour un proxy ou un service compatible)."),
    Reglage("attachments", "max_size", "int", 10,
            "Taille maximale d'une pièce jointe, en Mo (todo attachment add) ; 0 = pas de limite.", minimum=0),
    Reglage("attachments", "dir", "texte", "",
            "Dossier des pièces jointes (copies) ; vide = `attachments/` dans le dossier de chaque projet. Sinon `<dir>/<projet>/<id de la tâche>/<nom>` "
            "(~ accepté ; un chemin relatif part du dossier de stockage). Les fichiers déjà copiés ne sont pas déplacés (voir le README)."),
    Reglage("attachments", "opener", "texte", "",
            "Commande qui ouvre une pièce jointe (`todo attachment open`), par exemple `less` ou `evince` ; vide = xdg-open dans une "
            "session graphique, sinon le chemin du fichier est seulement affiché."),
    Reglage("client", "url", "texte", "http://127.0.0.1:8765", "Adresse du serveur `todo serve` pour la TUI (`todo tui`)."),
    Reglage("client", "token", "texte", "",
            "Jeton de l'API pour `todo tui` (à défaut : [server] token / TODO_SERVER_TOKEN) ; de préférence via TODO_CLIENT_TOKEN."),
    Reglage("client", "timeout", "int", 15, "Secondes d'attente d'une réponse du serveur.", minimum=1),
    Reglage("web", "page_size", "int", 50,
            "Interface web : nombre de tâches par page dans la liste ; 0 = tout sur une seule page.", minimum=0),
    Reglage("web", "board_done_days", "int", 7,
            "Interface web, tableau (kanban) : la colonne « Terminé » montre les tâches terminées depuis ce nombre de jours.", minimum=1),
    Reglage("web", "theme", "choix", "auto",
            "Interface web : thème clair (light), sombre (dark), ou celui du système (auto).", choix=("auto", "light", "dark")),
    Reglage("web", "density", "choix", "compact",
            "Interface web : compact (plus de tâches à l'écran) ou comfortable (texte et boutons plus grands, plus d'espace).",
            choix=("compact", "comfortable")),
    Reglage("tui", "hyperlinks", "choix", "auto",
            "TUI : liens cliquables dans la fiche (séquence OSC 8 du terminal) ; auto = oui, sauf console Linux, terminal "
            "« dumb » ou vt100 et GNU screen hors tmux ; off si le terminal affiche des caractères parasites.",
            choix=("auto", "on", "off")),
    Reglage("tui", "chunk", "int", 200,
            "TUI : nombre de tâches chargées par bloc (la suite est chargée en descendant dans la liste) ; 0 = tout charger d'un coup.", minimum=0),
    Reglage("server", "host", "texte", "127.0.0.1",
            "Adresse d'écoute de `todo serve` (API REST) ; 127.0.0.1 = cette machine seulement."),
    Reglage("server", "port", "int", 8765, "Port d'écoute de `todo serve`.", minimum=1, maximum=65535),
    Reglage("server", "token", "texte", "",
            "Jeton obligatoire de l'API (en-tête `Authorization: Bearer …`) ; de préférence via TODO_SERVER_TOKEN "
            "plutôt que dans le fichier de configuration."),
    Reglage("server", "read_token", "texte", "",
            "Second jeton, en LECTURE SEULE : il donne accès aux requêtes GET de l'API, toute écriture est refusée (403). Pour un client "
            "qui ne doit rien modifier (serveur MCP, tableau de bord) ; vide = pas de second jeton. De préférence via TODO_SERVER_READ_TOKEN."),
    Reglage("server", "web", "bool", True, "Sert aussi l'interface web (connexion par le jeton) ; false = API seule."),
    Reglage("server", "proxy", "bool", False,
            "Derrière un proxy HTTPS de confiance (nginx, Caddy…) : lit X-Forwarded-For/Proto/Host et marque le cookie de session « Secure »."),
    Reglage("server", "timeout", "int", 30, "Secondes accordées à une requête avant de l'interrompre (erreur 504).", minimum=1),
    Reglage("server", "changes_max_wait", "int", 30,
            "Long polling de `GET /changes` : durée maximale d'une attente, en secondes (le paramètre `timeout` ne peut pas la dépasser). "
            "À garder sous le délai du proxy ou de gunicorn (--timeout).", minimum=1),
    Reglage("server", "changes_max_feeds", "int", 4,
            "Nombre maximal de requêtes `GET /changes?feed=longpoll` en attente en même temps (chacune occupe un thread) ; au-delà : 503.",
            minimum=1),
    Reglage("server", "changes_max_streams", "int", 4,
            "Flux SSE de `GET /changes?feed=eventsource` ouverts en même temps (chacun occupe un thread tant qu'il reste connecté, sans limite de durée) ; "
            "au-delà : 503. Compter un par TUI ou onglet web ouvert.", minimum=1),
    Reglage("server", "changes_heartbeat", "int", 15,
            "Flux SSE : secondes entre deux messages de maintien (`: keepalive`), pour que les proxys ne coupent pas une connexion silencieuse ; "
            "doit rester sous leur délai de lecture.", minimum=1),
    Reglage("server", "max_body", "int", 65536, "Taille maximale du corps d'une requête, en octets.", minimum=1024),
    Reglage("server", "timing", "bool", True,
            "En-tête `Server-Timing` sur les réponses authentifiées : durée de chaque appel au CLI (nom de la commande seulement) "
            "et durée totale, visibles dans l'onglet Réseau du navigateur ; false = pas d'en-tête."),
    Reglage("metrics", "enabled", "bool", True,
            "`GET /api/v1/metrics` de `todo serve` : métriques au format Prometheus (requêtes, durées, appels au CLI, verrou, "
            "authentification), avec le jeton de lecture ou le jeton complet ; false = 404. Lu au démarrage du serveur."),
    Reglage("metrics", "business", "bool", True,
            "Ajoute à `GET /api/v1/metrics` les métriques métier de `todo report metrics` (tâches par projet et par état, "
            "retards, temps, stockage, CouchDB, IA), relues au plus toutes les 30 s par un sous-processus. Lu au démarrage."),
    Reglage("steps", "on_done", "choix", "warn",
            "Terminer (`done`) une tâche qui a encore des étapes à cocher : warn (on la termine et on prévient), ask (confirmation ; "
            "refus sans terminal), complete (coche toutes les étapes) ou refuse. `done --force` passe outre.",
            choix=("warn", "ask", "complete", "refuse")),
    Reglage("steps", "auto_done", "bool", False,
            "Terminer automatiquement la tâche quand `step done` coche sa dernière étape (cocher n'est pas toujours terminer : désactivé par défaut)."),
    Reglage("inbox", "steps", "bool", True,
            "Captures et courriels : une ligne à puce (`- texte`, `- [x] texte`) sous une tâche devient une de ses étapes ; "
            "false = la ligne reste dans la description."),
    Reglage("hooks", "enabled", "bool", True,
            "Activer les hooks (commandes lancées après une modification) ; désactive tout sans effacer les réglages."),
    Reglage("hooks", "timeout", "int", 10,
            "Secondes accordées à un hook avant de l'interrompre (avertissement, la commande todo n'est pas affectée).", minimum=1),
    *(Reglage("hooks", f"on_{evt}", "texte", "",
              f"Commande lancée pour chaque tâche touchée par `{cmd}` (voir README : variables TODO_* et JSON sur l'entrée "
              "standard ; pas de shell, utiliser `sh -c '…'` pour des variables ou des pipes).")
      for evt, cmd in (("add", "add"), ("done", "done"), ("undone", "task undone"), ("start", "task start"),
                       ("unstart", "task unstart"), ("pause", "task pause"), ("resume", "task resume"), ("cancel", "task cancel"), ("log", "task log"), ("remaining", "task remaining"), ("edit", "task edit"), ("postpone", "postpone"), ("revert", "task revert"),
                       ("remove", "task remove"), ("move", "task move"), ("step_add", "step add"),
                       ("step_done", "step done"), ("step_undone", "step undone"))),
    Reglage("hooks", "before_add", "texte", "",
            "Commande lancée AVANT `add` : un code de sortie non nul refuse l'ajout (la tâche à créer est sur l'entrée standard)."),
    Reglage("hooks", "before_done", "texte", "",
            "Commande lancée AVANT `done`, pour chaque tâche : un code de sortie non nul refuse de la terminer."),
    Reglage("hooks", "on_change", "texte", "",
            "Commande lancée après toute commande qui modifie quelque chose (en plus du hook propre à la commande) ; "
            "une seule fois si la commande ne vise aucune tâche (import, undo, archive…)."),
    Reglage("hooks", "webhook_url", "texte", "",
            "Adresse http(s) qui reçoit un POST JSON après chaque modification (ex. http://localhost:8080/todo) ; vide = désactivé."),
    Reglage("hooks", "webhook_events", "texte", "",
            "Événements envoyés au webhook, séparés par des virgules (add, done, undone, start, unstart, edit, postpone, remove, "
            "move, step_add, step_done, step_undone ; `change` = tout) ; vide = tout."),
    Reglage("hooks", "webhook_token", "texte", "",
            "Jeton envoyé dans l'en-tête `Authorization: Bearer …` du webhook ; vide = aucun en-tête."),
    Reglage("hooks", "webhook_secret", "texte", "",
            "Secret de signature du webhook : en-tête `X-Todo-Signature: sha256=<HMAC-SHA256 du corps>` ; vide = non signé."),
    Reglage("hooks", "webhook_retry", "bool", True,
            "Garder dans une file (webhook_queue.json) les événements dont l'envoi échoue, et les renvoyer plus tard."),
    Reglage("hooks", "webhook_queue_max", "int", 500,
            "Nombre maximal d'événements gardés dans la file du webhook (les plus anciens sont abandonnés).", minimum=1),
    Reglage("hooks", "webhook_retention", "int", 7,
            "Jours pendant lesquels un événement reste dans la file du webhook avant d'être abandonné.", minimum=1),
    Reglage("mqtt", "host", "texte", "",
            "Broker MQTT (ex. raspberrypi.local) qui reçoit l'état de chaque projet en messages retenus après chaque "
            "modification ; vide = désactivé."),
    Reglage("mqtt", "port", "int", 0,
            "Port du broker ; 0 = le port standard (1883, ou 8883 avec tls).", minimum=0, maximum=65535),
    Reglage("mqtt", "username", "texte", "",
            "Nom d'utilisateur MQTT ; vide = connexion anonyme."),
    Reglage("mqtt", "password", "texte", "",
            "Mot de passe MQTT (avec username)."),
    Reglage("mqtt", "tls", "bool", False,
            "Connexion chiffrée (TLS), avec vérification du certificat du broker."),
    Reglage("mqtt", "ca_file", "texte", "",
            "Certificat de l'autorité qui a signé celui du broker (fichier PEM), pour un broker à certificat auto-signé ; "
            "vide = autorités du système."),
    Reglage("mqtt", "topic_prefix", "texte", "todo",
            "Début des topics publiés : <préfixe>/<projet>/stats/a_faire…"),
    Reglage("mqtt", "payload", "choix", "full",
            "full : publier aussi le titre de la prochaine tâche ; ids : seulement des compteurs et des identifiants.",
            choix=("full", "ids")),
    Reglage("mqtt", "timeout", "int", 3,
            "Secondes d'attente au plus pour joindre le broker (une commande n'est jamais bloquée plus longtemps).", minimum=1),
    Reglage("mqtt", "protocol", "choix", "5",
            "Version du protocole : 5 (propriétés, durée de vie des messages, codes de raison détaillés) ou 3.1.1 "
            "(pour un broker qui ne connaît pas MQTT 5).", choix=("5", "3.1.1")),
    Reglage("mqtt", "events", "bool", True,
            "Publier aussi chaque modification comme un événement (non retenu, QoS 1) sur <préfixe>/<projet>/events/<commande>."),
    Reglage("mqtt", "expiry", "int", 43200,
            "Durée de vie (s) des événements et des alertes (MQTT 5 : le broker ne les remet plus ensuite ; aussi dans la file "
            "d'attente) ; 0 = sans limite.", minimum=0),
    Reglage("mqtt", "queue_max", "int", 500,
            "Messages QoS 1 non acquittés gardés au plus dans la file d'attente (mqtt_queue.json) ; les plus anciens sautent.",
            minimum=1),
    Reglage("mqtt", "watch_username", "texte", "",
            "Compte MQTT de `todo mqtt watch` (avec watch_password) ; vide = username. Indispensable si le broker a "
            "use_username_as_clientid : chaque commande todo chasserait sinon `watch`, connecté avec le même compte."),
    Reglage("mqtt", "watch_password", "texte", "",
            "Mot de passe du compte watch_username."),
    Reglage("mqtt", "listener_username", "texte", "",
            "Compte MQTT de `todo mqtt listen` (avec listener_password) ; vide = username. Même raison que watch_username."),
    Reglage("mqtt", "listener_password", "texte", "",
            "Mot de passe du compte listener_username."),
    Reglage("mqtt", "listener_id", "texte", "",
            "Identifiant de client fixe de `todo mqtt listen` (session persistante) ; vide = todo-listen-<nom de la machine>."),
    Reglage("mqtt", "session_expiry", "int", 604800,
            "MQTT 5 : durée (s) pendant laquelle le broker garde la session de l'écouteur absent, et les captures reçues entre-temps "
            "(7 jours) ; 0 = jusqu'à la déconnexion.", minimum=0),
    Reglage("mqtt", "will_delay", "int", 5,
            "MQTT 5 : secondes avant que le broker publie « offline » pour un écouteur disparu (une micro-coupure ne déclenche rien).",
            minimum=0),
    Reglage("mqtt", "keepalive", "int", 60,
            "Keepalive annoncé au broker, en secondes : `mqtt watch` envoie un PINGREQ quand il n'a rien envoyé depuis la moitié "
            "de ce délai ; le broker coupe un client muet pendant 1,5 fois ce délai.", minimum=2, maximum=65535),
    Reglage("mqtt", "enabled", "bool", True,
            "Interrupteur général de la publication MQTT (TODO_MQTT_ENABLED=0 la coupe sans toucher au fichier)."),
    Reglage("amqp", "enabled", "bool", False,
            "Connecteur RabbitMQ (AMQP 0-9-1, `todo amqp …`) : désactivé par défaut ; demande pika (pip install 'todo-cli[amqp]')."),
    Reglage("amqp", "url", "texte", "",
            "Adresse du broker : amqp://utilisateur:mot_de_passe@hote:5672/vhost, ou amqps://… en TLS ; prioritaire sur host, port, "
            "vhost, username, password et tls. `config show` masque le mot de passe."),
    Reglage("amqp", "host", "texte", "",
            "Broker RabbitMQ (ex. serveur.local), si amqp.url est vide."),
    Reglage("amqp", "port", "int", 0,
            "Port du broker ; 0 = le port standard (5672, ou 5671 avec tls).", minimum=0, maximum=65535),
    Reglage("amqp", "vhost", "texte", "todo",
            "Virtual host RabbitMQ où todo déclare ses exchanges et ses files."),
    Reglage("amqp", "username", "texte", "",
            "Utilisateur RabbitMQ ; vide = guest, que RabbitMQ n'accepte que depuis le serveur lui-même."),
    Reglage("amqp", "password", "texte", "",
            "Mot de passe RabbitMQ (avec username)."),
    Reglage("amqp", "tls", "bool", False,
            "Connexion chiffrée (AMQPS), avec vérification du certificat du broker."),
    Reglage("amqp", "ca_file", "texte", "",
            "Certificat de l'autorité qui a signé celui du broker (fichier PEM) ; vide = autorités du système."),
    Reglage("amqp", "timeout", "int", 3,
            "Secondes d'attente au plus pour joindre le broker.", minimum=1),
    Reglage("amqp", "prefix", "texte", "todo",
            "Début des noms d'exchanges et de files : <préfixe>.taches, <préfixe>.taches.<projet>, <préfixe>.rejets…"),
    Reglage("amqp", "prefetch", "int", 10,
            "`todo amqp consume` : messages confiés à la fois par le broker, avant acquittement (basic.qos).", minimum=1, maximum=1000),
    Reglage("amqp", "refresh", "int", 60,
            "`todo amqp consume` : secondes entre deux relectures de la liste des projets (file d'un projet créé, abandon d'un "
            "projet supprimé).", minimum=5),
    Reglage("amqp", "steps", "bool", False,
            "Étapes confiées à des workers : les étapes des tâches portant le tag amqp.steps_tag partent dans la file "
            "<préfixe>.etapes.<projet> ; le résultat d'un worker (file <préfixe>.resultats) coche l'étape."),
    Reglage("amqp", "steps_tag", "texte", "worker",
            "Tag qui désigne les tâches dont les étapes partent aux workers (sans #)."),
    Reglage("amqp", "steps_mode", "choix", "sequential",
            "sequential : une étape à la fois, la suivante quand la précédente est cochée ; parallel : toutes les étapes "
            "ouvertes d'un coup.", choix=("sequential", "parallel")),
    Reglage("amqp", "events", "bool", False,
            "Publier chaque modification comme un événement sur l'exchange topic <préfixe>.events (clé <projet>.<commande>), "
            "pour autant d'abonnés que l'on veut (todo amqp watch -e events)."),
    Reglage("amqp", "events_ttl", "int", 43200,
            "Durée de vie (s) d'un événement dans la file d'un abonné (propriété expiration) ; 0 = sans limite.", minimum=0),
    Reglage("amqp", "events_payload", "choix", "full",
            "full : l'événement porte les tâches (20 au plus), comme le webhook ; ids : seulement les identifiants, ni titres ni "
            "contenu.", choix=("full", "ids")),
    Reglage("amqp", "retention", "int", 7,
            "Jours pendant lesquels `todo amqp consume` se souvient d'un message traité (message_id), pour ignorer un renvoi.",
            minimum=1),
    Reglage("redis", "enabled", "bool", False,
            "Connecteur Redis (`todo redis …`) : désactivé par défaut ; demande redis-py (pip install 'todo-cli[redis]')."),
    Reglage("redis", "url", "texte", "",
            "Adresse du serveur : redis://utilisateur:mot_de_passe@hote:6379/0, ou rediss://… en TLS ; prioritaire sur host et "
            "port. `config show` masque le mot de passe."),
    Reglage("redis", "host", "texte", "localhost",
            "Serveur Redis, si redis.url est vide."),
    Reglage("redis", "port", "int", 6379,
            "Port du serveur Redis, si redis.url est vide.", minimum=1, maximum=65535),
    Reglage("redis", "username", "texte", "",
            "Utilisateur ACL de Redis ; vide = celui de l'URL, sinon default. Prioritaire sur celui de l'URL."),
    Reglage("redis", "password", "texte", "",
            "Mot de passe de l'utilisateur ACL (ou TODO_REDIS_PASSWORD) ; prioritaire sur celui de l'URL."),
    Reglage("redis", "timeout", "int", 3,
            "Secondes d'attente au plus pour se connecter, puis pour chaque commande (aucun nouvel essai).", minimum=1),
    Reglage("redis", "prefix", "texte", "todo:",
            "Début de toutes les clés : <préfixe>inbox:<projet>, <préfixe>rejets… ; pour partager un Redis sans collision."),
    Reglage("redis", "listener_username", "texte", "",
            "Compte ACL de `todo redis listen` (avec listener_password) ; vide = username. Un compte à part, limité aux streams "
            "d'entrée, aux rejets et à la présence (règle donnée par `todo redis setup`)."),
    Reglage("redis", "listener_password", "texte", "",
            "Mot de passe du compte de `todo redis listen` (ou TODO_REDIS_LISTENER_PASSWORD) ; vide = password."),
    Reglage("redis", "login_limit", "int", 10,
            "`todo serve` : échecs d'authentification permis par adresse IP (/login et jeton de l'API) avant un refus 429 ; "
            "0 = pas de limitation. Demande [redis] enabled.", minimum=0, maximum=10000),
    Reglage("redis", "login_window", "int", 900,
            "Secondes de la fenêtre de comptage, à partir du premier échec ; c'est aussi la durée du blocage.", minimum=10),
    Reglage("redis", "stats", "bool", False,
            "Tenir les compteurs de chaque projet dans <préfixe>stats:<projet> (hash : a_faire, en_retard…, comme l'état "
            "MQTT) après chaque modification ; `todo redis listen` les recalcule aussi toutes les 30 s."),
    Reglage("redis", "max_deliveries", "int", 5,
            "`todo redis listen` : au-delà de ce nombre de livraisons sans succès (base verrouillée…), un message part dans "
            "<préfixe>rejets.", minimum=1, maximum=100),
    Reglage("couchdb", "enabled", "bool", False,
            "Connecteur CouchDB (`todo couchdb …`) : copie à sens unique des tâches des projets retenus vers CouchDB, depuis la "
            "seule machine de référence ; désactivé par défaut ; demande requests (pip install 'todo-cli[couchdb]')."),
    Reglage("couchdb", "url", "texte", "",
            "Adresse du serveur, sans identifiants : https://serveur:6984 (TLS conseillé hors de la machine), ou http://…:5984."),
    Reglage("couchdb", "username", "texte", "todo",
            "Compte CouchDB de todo (base _users, rôle todo), créé par `todo couchdb init` ; seul autorisé à écrire dans les bases."),
    Reglage("couchdb", "password", "texte", "",
            "Mot de passe du compte de todo (de préférence TODO_COUCHDB_PASSWORD, ou password_file)."),
    Reglage("couchdb", "password_file", "texte", "",
            "Fichier contenant le mot de passe du compte de todo (lisible par vous seul), si couchdb.password est vide."),
    Reglage("couchdb", "admin_username", "texte", "admin",
            "Administrateur du serveur CouchDB (section [admins] de CouchDB), pour `init` et `drop` seulement ; son mot de passe "
            "est demandé à chaque fois (ou TODO_COUCHDB_ADMIN_PASSWORD) et n'est jamais enregistré."),
    Reglage("couchdb", "reader_username", "texte", "todo-lecteur",
            "Compte en lecture seule (rôle todo_lecteur) créé par `todo couchdb init` ; mot de passe demandé à la création "
            "(ou TODO_COUCHDB_READER_PASSWORD)."),
    Reglage("couchdb", "ca_file", "texte", "",
            "Certificat (PEM) de l'autorité qui a signé celui du serveur, pour un certificat auto-signé ; vide = autorités du système."),
    Reglage("couchdb", "timeout", "int", 10,
            "Secondes d'attente au plus pour chaque requête vers CouchDB.", minimum=1),
    Reglage("couchdb", "batch", "int", 200,
            "Documents envoyés par requête par `todo couchdb push` (_bulk_docs).", minimum=1, maximum=5000),
    Reglage("couchdb", "stale_after", "int", 24,
            "Heures après lesquelles `todo reminder` et `admin status` signalent que le dernier envoi complet vers CouchDB est ancien "
            "(sur la machine de référence, projets retenus) ; 0 = pas d'alerte.", minimum=0),
    Reglage("couchdb", "db_prefix", "texte", "todo-",
            "Début du nom des bases : une base <préfixe><projet> par projet retenu (une minuscule d'abord, puis minuscules, "
            "chiffres, - et _)."),
    Reglage("couchdb", "machine", "texte", "",
            "Identifiant de la machine de référence (celle de `todo serve` ; voir `todo admin status`, ligne Machine) : les "
            "commandes qui écrivent dans CouchDB refusent de s'exécuter ailleurs."),
    Reglage("couchdb", "include", "texte", "",
            "Projets copiés vers CouchDB : noms ou motifs (travail-*) séparés par des virgules ; vide = aucun ; * = tous."),
    Reglage("couchdb", "exclude", "texte", "",
            "Projets jamais copiés, même s'ils sont dans include (noms ou motifs séparés par des virgules)."),
    Reglage("inbound", "sources", "texte", "",
            "Webhook entrant `POST /api/v1/hooks/<source>` : sources acceptées et projet de chacune, « source=projet » séparés "
            "par des virgules (ex. github=todo-dev) ; vide = désactivé. Voir docs/hooks-entrants.md."),
    Reglage("inbound", "secret", "texte", "",
            "Secret commun du webhook entrant (signature `X-Todo-Signature: sha256=<HMAC-SHA256 du corps>`) ; "
            "TODO_INBOUND_SECRET_<SOURCE> (ex. TODO_INBOUND_SECRET_GITHUB) donne un secret propre à une source, prioritaire. "
            "Sans secret, la source est refusée."),
    Reglage("changes", "enabled", "bool", True,
            "Tient à jour le journal des changements (changes.jsonl, un par projet) : séquence ordonnée des tâches modifiées, "
            "sans leur contenu. Base du flux `todo changes` et de `GET /changes`."),
    Reglage("changes", "max_entries", "int", 10000,
            "Nombre maximal d'entrées gardées par projet (les plus anciennes sont purgées ; la séquence continue).", minimum=10),
    Reglage("changes", "retention", "int", 90,
            "Jours pendant lesquels une entrée du journal des changements est gardée ; 0 = pas de limite d'âge.", minimum=0),
    Reglage("sync", "machine", "texte", "",
            "Identifiant de cette machine, inscrit dans les tâches qu'elle modifie (synchronisation entre machines) ; minuscules, chiffres, - et _, "
            "32 caractères au plus. Vide : identifiant tiré au hasard à la première écriture et gardé dans le fichier machine_id du stockage."),
    Reglage("sync", "tombstone_retention", "int", 3,
            "Mois pendant lesquels la trace d'une tâche supprimée (sa tombe) est gardée pour la synchronisation ; passé ce délai, "
            "une machine restée hors ligne plus longtemps pourrait ressusciter la tâche. 0 = ne jamais purger.", minimum=0),
    Reglage("sync", "interval", "int", 300,
            "`todo sync --follow` : secondes entre deux synchronisations de contrôle, faites même sans événement (elles rattrapent un événement "
            "manqué après une coupure). 0 = seulement sur événement (flux de la référence ou modification locale).", minimum=0),
    Reglage("history", "enabled", "bool", True,
            "Conserve les versions successives de chaque tâche (`task history`), pour revenir en arrière ; false = n'enregistre plus rien."),
    Reglage("history", "max_versions", "int", 20,
            "Versions conservées par tâche (la plus récente est toujours gardée).", minimum=1),
    Reglage("history", "retention_days", "int", 90,
            "Jours pendant lesquels une version est conservée ; 0 = pas de limite de durée.", minimum=0),
    Reglage("history", "attachments_days", "int", 30,
            "Jours pendant lesquels le fichier d'une pièce jointe supprimée ou retirée reste dans la corbeille (`task revert` peut alors le remettre) ; 0 = jamais purgé tout seul.",
            minimum=0),
    Reglage("sync", "stale_after", "int", 24,
            "Heures après lesquelles `reminder` signale que la dernière synchronisation est ancienne (projets déjà synchronisés) ; 0 = pas d'alerte.",
            minimum=0),
    Reglage("log", "level", "choix", "info",
            "Niveau du journal : off, error, warning, info (actions et erreurs) ou debug (ajoute les lectures).",
            choix=("off", "error", "warning", "info", "debug")),
    Reglage("log", "target", "choix", "auto",
            "Destination : auto (journald/syslog si disponible, sinon fichier), journal, file ou off.",
            choix=("auto", "journal", "file", "off")),
    Reglage("log", "file", "chemin", lambda: os.path.join(os.environ.get("XDG_STATE_HOME") or "~/.local/state", "todo", "todo.log"),
            "Fichier de log (destination file, ou repli quand il n'y a pas de journal système)."),
    Reglage("log", "format", "choix", "text",
            "Format du fichier de log : text (une ligne lisible) ou json (une ligne JSON par message, pour Grafana Alloy / "
            "Loki). Sans effet sur journald, qui a déjà ses champs structurés.",
            choix=("text", "json")),
    Reglage("log", "socket", "chemin", "/dev/log",
            "Socket syslog utilisé pour atteindre journald (rarement à changer)."),
    Reglage("log", "titles", "bool", False,
            "Inclure les titres des tâches dans le journal (par défaut : identifiants seulement, par discrétion)."),
)
_PAR_CLE = {(r.section, r.cle): r for r in REGLAGES}
SECTIONS = tuple(dict.fromkeys(r.section for r in REGLAGES))

_VRAI = {"1", "true", "yes", "on", "oui", "vrai"}
_FAUX = {"0", "false", "no", "off", "non", "faux"}


def nom_variable(section, cle):
    """Nom de la variable d'environnement d'un réglage : TODO_DB_DIR (section general), TODO_LIST_LIMIT…"""
    return "TODO_" + (cle if section == "general" else f"{section}_{cle}").upper()


def _option_config(argv):
    """Valeur de `--config` dans la ligne de commande (`--config F` ou `--config=F`), ou None.

    Lue ici, à l'import, parce que le stockage (`config.py`) interroge les réglages dès qu'il est importé,
    donc avant l'analyse des arguments : l'option doit déjà être connue à ce moment-là.
    """
    for i, a in enumerate(argv):
        if a == "--":
            break
        if a == "--config" and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--config="):
            return a[len("--config="):]
    return None


def _arguments():
    """Arguments de la commande ; pendant une complétion du shell, ceux de la ligne en cours de saisie."""
    if COMPLETION:
        try:
            import shlex
            return shlex.split(os.environ.get("COMP_LINE", ""))[1:]
        except ValueError:
            return []
    return sys.argv[1:]


FICHIER_OPTION = _option_config(_arguments())    # fichier imposé par --config (prioritaire sur TODO_CONFIG)


def definir_fichier(chemin):
    """Impose le fichier de configuration (option --config) et oublie ce qui avait été lu."""
    global FICHIER_OPTION, _cache
    FICHIER_OPTION, _cache = chemin, None


def origine_chemin_config():
    """D'où vient le chemin du fichier : 'option --config', 'variable TODO_CONFIG' ou 'défaut'."""
    if FICHIER_OPTION:
        return "option --config"
    return "variable TODO_CONFIG" if os.environ.get("TODO_CONFIG") else "défaut"


def chemin_config():
    """Chemin du fichier de configuration (qu'il existe ou non)."""
    explicite = FICHIER_OPTION or os.environ.get("TODO_CONFIG")
    if explicite:
        return os.path.abspath(os.path.expanduser(explicite))
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "todo", "config.ini")


AVERTISSEMENTS = []   # messages déjà affichés, relus par `journal` une fois le journal initialisé


def _avertir(message):
    AVERTISSEMENTS.append(message)
    if not COMPLETION:
        print(f" ⚠️  {message}", file=sys.stderr)


def convertir(reglage, texte):
    """Convertit un texte en valeur du type du réglage ; lève ValueError (message lisible) sinon."""
    brut = texte.strip()
    if reglage.type == "bool":
        if brut.lower() in _VRAI:
            return True
        if brut.lower() in _FAUX:
            return False
        raise ValueError(f"'{brut}' n'est pas un booléen (true/false, yes/no, on/off, 1/0)")
    if reglage.type == "int":
        try:
            n = int(brut)
        except ValueError:
            raise ValueError(f"'{brut}' n'est pas un entier") from None
        if reglage.minimum is not None and n < reglage.minimum:
            raise ValueError(f"{n} est inférieur au minimum ({reglage.minimum})")
        if reglage.maximum is not None and n > reglage.maximum:
            raise ValueError(f"{n} est supérieur au maximum ({reglage.maximum})")
        return n
    if reglage.type == "choix":
        if brut.lower() not in reglage.choix:
            raise ValueError(f"'{brut}' n'est pas dans : {', '.join(reglage.choix)}")
        return brut.lower()
    if reglage.type == "colonnes":
        return ",".join(colonnes_tache(brut))      # forme normalisée : id en tête s'il manquait, sans doublon
    if reglage.type == "projet":
        from .config import valider_nom
        return valider_nom(brut)
    if reglage.type == "texte":
        return brut
    if not brut:
        raise ValueError("valeur vide")
    return os.path.abspath(os.path.expanduser(brut))  # chemin


# --------------------------------------------------------------------------- fichier
_cache = None
_empreinte = None     # (date, taille) du fichier lu, pour relire_si_change()


def relire_si_change():
    """Oublie le fichier déjà lu si sa date ou sa taille ont changé depuis.

    Pour les processus qui durent (`todo serve`) : un réglage changé par `todo config set` pendant qu'ils tournent est
    pris en compte sans les redémarrer. Appelé là où c'est utile (webhook entrant), pas à chaque lecture d'un réglage."""
    global _cache, _empreinte
    try:
        etat = os.stat(chemin_config())
        empreinte = (etat.st_mtime_ns, etat.st_size)
    except OSError:
        empreinte = None
    if empreinte != _empreinte:
        _cache, _empreinte = None, empreinte


def _charger_fichier():
    """Lit le fichier une seule fois : {(section, cle): valeur convertie}. Signale les problèmes sur stderr."""
    global _cache
    if _cache is not None:
        return _cache
    lu = _lire_fichier()           # dictionnaire complet d'un coup : un autre fil ne voit jamais une lecture à moitié faite
    _cache = lu
    return lu


def _lire_fichier():
    lu = {}
    chemin = chemin_config()
    if not os.path.isfile(chemin):
        return lu
    lecteur = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"), strict=False)
    try:
        with open(chemin, encoding="utf-8") as f:
            lecteur.read_file(f)
    except (configparser.Error, OSError, UnicodeDecodeError) as e:
        _avertir(f"Configuration {chemin} ignorée : {' '.join(str(e).split())}")
        return lu

    for section in lecteur.sections():
        nom_section = section.strip().lower()
        if nom_section not in SECTIONS:
            proche = difflib.get_close_matches(nom_section, SECTIONS, n=1)
            _avertir(f"Configuration {chemin} : section inconnue [{section}] ignorée"
                     + (f" (vouliez-vous dire [{proche[0]}] ?)" if proche else "") + ".")
            continue
        for cle, valeur in lecteur.items(section):
            reglage = _PAR_CLE.get((nom_section, cle))
            if reglage is None:
                proches = difflib.get_close_matches(cle, [r.cle for r in REGLAGES if r.section == nom_section], n=1)
                _avertir(f"Configuration {chemin} : clé inconnue '{cle}' dans [{section}] ignorée"
                         + (f" (vouliez-vous dire '{proches[0]}' ?)" if proches else "") + ".")
                continue
            try:
                lu[(nom_section, cle)] = convertir(reglage, valeur)
            except ValueError as e:
                _avertir(f"Configuration {chemin} : [{section}] {cle} ignorée : {e}.")
    return lu


# --------------------------------------------------------------------------- résolution
def obtenir_avec_origine(section, cle, cli=None) -> tuple[object, str]:
    """Valeur effective d'un réglage et son origine : 'option', 'variable X', 'fichier' ou 'défaut'.

    `cli` est la valeur de l'option de la ligne de commande, ou None si elle n'a pas été donnée.
    Cas particuliers : color tient compte de NO_COLOR (entre TODO_COLOR et le fichier) ;
    remind.enabled est coupé par TODO_NO_REMIND, quoi qu'il arrive.
    """
    reglage = _PAR_CLE[(section, cle)]
    if cli is not None:
        return cli, "option"

    if (section, cle) == ("remind", "enabled") and os.environ.get("TODO_NO_REMIND"):
        return False, "variable TODO_NO_REMIND"

    variable = nom_variable(section, cle)
    texte = os.environ.get(variable)
    if texte:
        try:
            return convertir(reglage, texte), f"variable {variable}"
        except ValueError as e:
            _avertir(f"Variable {variable} ignorée : {e}.")

    if (section, cle) == ("general", "color") and os.environ.get("NO_COLOR"):
        return "never", "variable NO_COLOR"

    fichier = _charger_fichier()
    if (section, cle) in fichier:
        return fichier[(section, cle)], "fichier"
    defaut = reglage.defaut() if callable(reglage.defaut) else reglage.defaut
    return (convertir(reglage, defaut) if reglage.type == "chemin" else defaut), "défaut"


def obtenir(section, cle, cli=None):
    """Valeur effective d'un réglage (voir `obtenir_avec_origine`)."""
    return obtenir_avec_origine(section, cle, cli)[0]


def modele_fichier():
    """Contenu d'un fichier de configuration modèle : toutes les valeurs par défaut, en commentaire."""
    lignes = ["# Configuration de todo-cli (format INI).",
              "#",
              "# Priorité : option de la ligne de commande > variable d'environnement > ce fichier > défaut.",
              "# Les lignes ci-dessous sont en commentaire et montrent les valeurs par défaut :",
              "# décommentez-en une et changez sa valeur pour l'appliquer.",
              "# Booléens : true/false, yes/no, on/off, 1/0.", ""]
    for section in SECTIONS:
        lignes.append(f"[{section}]")
        for r in (r for r in REGLAGES if r.section == section):
            lignes.append(f"# {r.aide}")
            lignes.append(f"# Variable d'environnement : {nom_variable(r.section, r.cle)}")
            defaut = r.defaut() if callable(r.defaut) else r.defaut
            defaut = str(defaut).lower() if r.type == "bool" else defaut
            lignes.append(f"# {r.cle} = {defaut}")
            lignes.append("")
    return "\n".join(lignes)


# --------------------------------------------------------------------------- lecture et écriture d'un réglage
def cles():
    """Les clés « section.clé » de tous les réglages."""
    return [f"{r.section}.{r.cle}" for r in REGLAGES]


def trouver(cle):
    """Le réglage de la clé « section.clé » ; ValueError (avec suggestion) si elle est inconnue."""
    section, _, nom = cle.strip().lower().partition(".")
    reglage = _PAR_CLE.get((section, nom))
    if reglage is None:
        proche = difflib.get_close_matches(cle.strip().lower(), cles(), n=1)
        raise ValueError(f"réglage inconnu '{cle}'" + (f" (vouliez-vous dire '{proche[0]}' ?)" if proche else "")
                         + " ; `todo config show` les liste")
    return reglage


def valeur_du_fichier(reglage):
    """La valeur du réglage dans le fichier de configuration, ou None s'il n'y figure pas."""
    return _charger_fichier().get((reglage.section, reglage.cle))


def texte_a_ecrire(reglage, texte):
    """Valide `texte` et renvoie sa forme écrite dans le fichier ; ValueError si la valeur est invalide."""
    valeur = convertir(reglage, texte)
    if reglage.type == "bool":
        return "true" if valeur else "false"
    return texte.strip() if reglage.type == "chemin" else str(valeur)


_SECTION = re.compile(r"^\s*\[(?P<nom>[^\]]+)\]")


def _reperer(lignes, section, cle):
    """(début de la section ou None, fin de la section, lignes actives de la clé, ligne du modèle commenté ou None).

    Les lignes de continuation d'une valeur (indentées) sont rattachées à la ligne de la clé.
    """
    debut, fin, actives, commentee = None, len(lignes), [], None
    ligne_cle = re.compile(rf"^{re.escape(cle)}\s*[=:]", re.IGNORECASE)
    ligne_modele = re.compile(rf"^\s*[#;]\s*{re.escape(cle)}\s*[=:]", re.IGNORECASE)
    for i, ligne in enumerate(lignes):
        m = _SECTION.match(ligne)
        if m:
            if debut is not None:
                fin = i
                break
            if m.group("nom").strip().lower() == section:
                debut = i
            continue
        if debut is None:
            continue
        if ligne_cle.match(ligne):
            actives.append([i, i])
        elif actives and ligne[:1] in (" ", "\t") and ligne.strip() and not ligne.lstrip().startswith(("#", ";")) \
                and actives[-1][1] == i - 1:
            actives[-1][1] = i
        elif ligne_modele.match(ligne):
            commentee = i
    return debut, fin, actives, commentee


def modifier_texte(contenu, section, cle, valeur):
    """Contenu du fichier avec le réglage fixé à `valeur` (ou supprimé si `valeur` est None).

    Seules les lignes du réglage sont touchées : commentaires, ordre et autres clés restent tels quels.
    Retourne (nouveau contenu, ancien texte de la valeur ou None).
    """
    lignes = contenu.split("\n")
    debut, fin, actives, commentee = _reperer(lignes, section, cle)
    ancien = None
    if actives:
        premiere = lignes[actives[-1][0]]
        sep = min((premiere.find(c) for c in "=:" if c in premiere), default=-1)
        ancien = premiere[sep + 1:].strip() if sep >= 0 else None
    if valeur is None:
        for debut_a, fin_a in reversed(actives):
            del lignes[debut_a:fin_a + 1]
        return "\n".join(lignes), ancien
    nouvelle = f"{cle} = {valeur}"
    if actives:
        (premier, _), *reste = actives
        for debut_a, fin_a in reversed(reste):         # doublons : la dernière occurrence l'emportait déjà
            del lignes[debut_a:fin_a + 1]
        fin_p = actives[0][1]
        lignes[premier:fin_p + 1] = [nouvelle]
    elif debut is not None:
        if commentee is not None:                      # juste sous la valeur par défaut commentée du modèle
            lignes.insert(commentee + 1, nouvelle)
        else:                                          # sinon à la fin de la section, avant les lignes vides finales
            pos = fin
            while pos - 1 > debut and not lignes[pos - 1].strip():
                pos -= 1
            lignes.insert(pos, nouvelle)
    else:
        while lignes and not lignes[-1].strip():
            lignes.pop()
        lignes += ([""] if lignes else []) + [f"[{section}]", nouvelle, ""]
    return "\n".join(lignes), ancien
