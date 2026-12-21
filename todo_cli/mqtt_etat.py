"""MQTT : état des projets (messages retenus), événements et alertes (QoS 1), et groupe de commandes `todo mqtt`.

**L'état** : après chaque commande qui modifie quelque chose, l'état du projet est publié sur le broker de `[mqtt] host`, un
topic par valeur, chacun **retenu** et en QoS 0 : un abonné qui arrive plus tard reçoit aussitôt la dernière valeur.

    todo/<projet>/stats/a_faire              12      tâches à faire visibles (hors tâches masquées par une date de début)
    todo/<projet>/stats/en_retard            3       dont l'échéance est passée
    todo/<projet>/stats/aujourdhui           1       dont l'échéance est aujourd'hui
    todo/<projet>/stats/en_cours             1       en cours (`task start`), ni suspendues ni terminées
    todo/<projet>/stats/a_trier              2       dans la boîte de capture (tag `inbox`)
    todo/<projet>/stats/masquees             4       masquées jusqu'à leur date de début (`--wait`)
    todo/<projet>/stats/terminees_aujourdhui 5       terminées aujourd'hui
    todo/<projet>/prochaine/id               3f9a…   la tâche que `todo next` propose ; vide s'il n'y en a pas
    todo/<projet>/prochaine/titre            Appeler Paul   (absent avec `[mqtt] payload = ids`)
    todo/<projet>/prochaine/echeance         2026-12-10     vide sans échéance
    todo/<projet>/active                     {"id": …, "titre": …, "depuis": …}   la dernière tâche démarrée ; vide sinon
    todo/<projet>/etat                       {"a_faire": 12, …, "maj": "2026-12-09T20:31:02+0100"}   tout, en JSON

**Les événements** (`[mqtt] events`) : chaque commande qui modifie quelque chose publie aussi un message **non retenu**, en
**QoS 1**, sur `todo/<projet>/events/<commande>` (`events/add`, `events/done`…). Un événement est un fait ponctuel, pas un état :
un abonné qui arrive plus tard n'a pas à le recevoir. **Les alertes** (`todo mqtt remind`, par cron) suivent le même principe sur
`todo/<projet>/alerts/en_retard` et `alerts/aujourdhui`.

En MQTT 5, événements et alertes portent une **durée de vie** (`[mqtt] expiry`, propriété « message expiry interval ») : le
broker ne remet pas à un abonné qui se reconnecte le soir une alerte du matin. Tous les messages portent leur type de contenu
(`application/json` ou texte UTF-8) ; les événements portent aussi des propriétés « utilisateur » (`source`, `version`).

**La file d'attente** : un événement ou une alerte que le broker n'a pas acquitté (PUBACK) est gardé dans `mqtt_queue.json`
et renvoyé, dans l'ordre et avec le drapeau DUP, à la prochaine connexion ; la durée de vie restante est recalculée, et un
message expiré est abandonné. L'état n'y va pas : il est recalculé et republié à chaque fois.

Le préfixe `todo` se règle par `[mqtt] topic_prefix`. Une valeur vide publiée avec RETAIN **efface** le message retenu : c'est
ainsi que `todo mqtt clear` retire un projet du broker, et que la suppression ou le renommage d'un projet nettoie ses topics.

Publier ne doit jamais faire échouer une commande : un broker injoignable ou un refus donne un avertissement (stderr et journal).
"""
import contextlib
import json
import os
import sys
import time
from datetime import datetime
from typing import NamedTuple

try:
    import fcntl
except ImportError:                      # plateforme sans fcntl : pas de verrou de file
    fcntl = None

from . import __version__, boite, compteurs, config, couleurs, journal, mqtt, reglages, verrou
from .config import STATUT_A_FAIRE, STATUT_TERMINE
from .dates import en_attente, _jours_restants

COMPTEURS = ("a_faire", "en_retard", "aujourdhui", "en_cours", "a_trier", "masquees", "terminees_aujourdhui")
PROCHAINE = ("id", "titre", "echeance")
JSON = "application/json"
TEXTE = {"payload_format_indicator": 1}                 # MQTT 5 : la charge est du texte UTF-8
MAX_TITRES = 5                                          # titres cités dans le message lisible d'une alerte


class Publication(NamedTuple):
    """Un message à publier. État : retenu, QoS 0. Événement ou alerte : non retenu, QoS 1, avec une durée de vie."""
    topic: str
    charge: str
    retain: bool = True
    qos: int = 0
    proprietes: dict = None


def avertir(message):
    rouge, raz = couleurs._couleurs_erreur()
    print(f" {rouge}⚠️{raz} MQTT : {message}", file=sys.stderr)
    journal.avertir("mqtt", detail=message)


# ---------------------------------------------------------------------------------------------- réglages
def hote():
    return reglages.obtenir("mqtt", "host").strip()


def actif():
    """Vrai si une publication est configurée : un hôte, et `[mqtt] enabled` (TODO_MQTT_ENABLED=0 coupe tout)."""
    return bool(hote()) and reglages.obtenir("mqtt", "enabled")


def prefixe():
    """Préfixe des topics, sans `/` au début ni à la fin ; `todo` s'il est vide ou invalide (jokers)."""
    valeur = reglages.obtenir("mqtt", "topic_prefix").strip().strip("/")
    if not valeur or "+" in valeur or "#" in valeur:
        if valeur:
            avertir(f"topic_prefix « {valeur} » invalide (les jokers + et # sont interdits) ; « todo » est utilisé")
        return "todo"
    return valeur


def avec_titres():
    return reglages.obtenir("mqtt", "payload") == "full"


def protocole():
    return mqtt.MQTT5 if reglages.obtenir("mqtt", "protocol") == "5" else mqtt.MQTT311


def identifiants(role=None):
    """(utilisateur, mot de passe) : ceux du rôle (`watch`, `listener`) s'ils sont réglés, sinon ceux de [mqtt] username.

    Un processus permanent (watch, listen) gagne à avoir son propre compte : un broker réglé avec `use_username_as_clientid`
    remplace l'identifiant de client par le nom d'utilisateur, et chaque commande todo lancée avec le même compte prendrait
    alors la place du processus permanent (le broker le déconnecte : 0x8E, « session reprise par une autre connexion »)."""
    if role and reglages.obtenir("mqtt", f"{role}_username"):
        return reglages.obtenir("mqtt", f"{role}_username"), reglages.obtenir("mqtt", f"{role}_password")
    return reglages.obtenir("mqtt", "username"), reglages.obtenir("mqtt", "password")


CONSEIL_IDENTIFIANT = ("un autre client a pris le même identifiant ; si le broker a `use_username_as_clientid`, donnez à {commande} "
                       "son propre compte : réglages mqtt.{role}_username et mqtt.{role}_password")


def _conseil(erreur, role):
    """Explication ajoutée à une déconnexion « session reprise » (0x8e) d'un processus permanent."""
    if "(0x8e)" in erreur:
        commande = "`todo mqtt watch`" if role == "watch" else "`todo mqtt listen`"
        return f"{erreur} — {CONSEIL_IDENTIFIANT.format(commande=commande, role=role)}"
    return erreur


def client(role=None, **options):
    """Client MQTT construit depuis la section [mqtt] (sans connexion) ; `role` : `watch` ou `listener` (compte dédié) ;
    `options` : client_id, session_propre, testament…"""
    ca = reglages.obtenir("mqtt", "ca_file").strip()
    utilisateur, mot_de_passe = identifiants(role)
    return mqtt.Client(hote(), port=reglages.obtenir("mqtt", "port") or None, utilisateur=utilisateur,
                       mot_de_passe=mot_de_passe, tls=reglages.obtenir("mqtt", "tls"),
                       ca=os.path.expanduser(ca) if ca else None, delai=reglages.obtenir("mqtt", "timeout"),
                       keepalive=reglages.obtenir("mqtt", "keepalive"), protocole=protocole(), **options)


def _proprietes_evenement(contenu=JSON):
    """Propriétés MQTT 5 d'un événement ou d'une alerte : durée de vie, type de contenu, propriétés utilisateur."""
    duree = reglages.obtenir("mqtt", "expiry")
    return {**TEXTE, "message_expiry_interval": duree or None, "content_type": contenu,
            "user_property": [("source", "todo-cli"), ("version", __version__)]}


# ---------------------------------------------------------------------------------------------- état d'un projet
def _taches(projet):
    """Tâches de la liste d'un projet, en lecture seule (liste vide si la base n'existe pas)."""
    import dbm
    import glob
    from .stockage import _charger_taches
    chemin = os.path.join(config.dossier_du_projet(projet), config._FICHIERS["DB_NAME"])
    if not glob.glob(f"{chemin}*"):
        return []
    with dbm.open(chemin, "r") as db:
        return _charger_taches(db)


def _visibles(taches, aujourdhui):
    """Tâches à faire visibles (pas masquées par une date de début)."""
    return [t for t in taches if t["statut"] == STATUT_A_FAIRE and not en_attente(t, aujourdhui)]


def calculer_etat(taches, maintenant=None):
    """Compteurs, prochaine tâche et tâche en cours d'une liste de tâches (dictionnaire prêt à publier)."""
    from .prochaine import choisir_prochaines
    maintenant = maintenant or datetime.now().astimezone()
    aujourdhui = maintenant.date()
    jour = aujourdhui.isoformat()
    etat = dict.fromkeys(COMPTEURS, 0)
    for t in taches:
        if t["statut"] == STATUT_TERMINE:
            if (t.get("date_terminee") or "").startswith(jour):
                etat["terminees_aujourdhui"] += 1
            continue
        if t["statut"] != STATUT_A_FAIRE:
            continue
        if en_attente(t, aujourdhui):
            etat["masquees"] += 1
            continue
        etat["a_faire"] += 1
        jours = _jours_restants(t, aujourdhui)
        if jours is not None and jours < 0:
            etat["en_retard"] += 1
        elif jours == 0:
            etat["aujourdhui"] += 1
        if t.get("demarree") and t.get("etat", "doing") == "doing":     # une tâche suspendue (4.60.0) n'est pas en cours
            etat["en_cours"] += 1
    visibles = _visibles(taches, aujourdhui)
    etat["a_trier"] = len(boite.a_trier(visibles))
    # La prochaine tâche, comme `todo next` : la boîte non triée n'est pas proposée si [inbox] hide_from_next
    masque = boite.tag() if reglages.obtenir("inbox", "hide_from_next") else None
    choisies, _ = choisir_prochaines(taches, 1, aujourdhui, exclure=masque)
    p = choisies[0] if choisies else None
    etat["prochaine"] = {"id": p["id"] if p else "", "titre": p["titre"] if p else "", "echeance": (p["date_echeance"] or "") if p else ""}
    demarrees = sorted((t for t in visibles if t.get("demarree") and t.get("etat", "doing") == "doing"), key=lambda t: t["demarree"])
    a = demarrees[-1] if demarrees else None
    etat["active"] = {"id": a["id"], "titre": a["titre"], "depuis": a["demarree"]} if a else None
    etat["maj"] = maintenant.strftime("%Y-%m-%dT%H:%M:%S%z")
    return etat


def messages_etat(projet, etat, titres=True):
    """Publications (retenues, QoS 0) de l'état d'un projet."""
    base = f"{prefixe()}/{projet}"
    messages = [Publication(f"{base}/stats/{cle}", str(etat[cle]), proprietes=TEXTE) for cle in COMPTEURS]
    prochaine = dict(etat["prochaine"])
    if not titres:
        prochaine["titre"] = ""               # charge vide : efface un titre retenu par une publication précédente
    messages += [Publication(f"{base}/prochaine/{cle}", prochaine[cle], proprietes=TEXTE) for cle in PROCHAINE]
    active = etat.get("active")
    if active and not titres:
        active = {k: v for k, v in active.items() if k != "titre"}
    messages.append(Publication(f"{base}/active", json.dumps(active, ensure_ascii=False) if active else "",
                                proprietes={**TEXTE, "content_type": JSON}))
    document = {**{cle: etat[cle] for cle in COMPTEURS}, "prochaine": {k: v for k, v in prochaine.items() if titres or k != "titre"},
                "active": active, "projet": projet, "maj": etat["maj"]}
    messages.append(Publication(f"{base}/etat", json.dumps(document, ensure_ascii=False), proprietes={**TEXTE, "content_type": JSON}))
    return messages


def messages_effacement(projet):
    """Publications vides retenues : effacent chaque topic d'état d'un projet chez le broker."""
    base = f"{prefixe()}/{projet}"
    topics = ([f"{base}/stats/{cle}" for cle in COMPTEURS] + [f"{base}/prochaine/{cle}" for cle in PROCHAINE]
              + [f"{base}/active", f"{base}/etat"])
    return [Publication(t, "") for t in topics]


def message_evenement(bilan, projet, titres=True):
    """Publication (non retenue, QoS 1) d'une commande qui a modifié quelque chose : `events/<commande>`."""
    ids = bilan["ids_complets"] if len(bilan.get("ids_complets") or []) == len(bilan.get("ids") or []) else bilan.get("ids") or []
    corps = {"event": bilan["commande"], "project": projet, "count": len(ids), "ids": ids,
             "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    if titres and len(bilan.get("titres") or []) == len(ids):
        corps["titles"] = bilan["titres"]
    return Publication(f"{prefixe()}/{projet}/events/{bilan['commande']}", json.dumps(corps, ensure_ascii=False),
                       retain=False, qos=1, proprietes=_proprietes_evenement())


def _titres(liste):
    noms = [t["titre"] for t in liste[:MAX_TITRES]]
    return ", ".join(noms) + (" …" if len(liste) > MAX_TITRES else "")


def messages_alertes(projet, taches, titres=True, maintenant=None):
    """Publications (non retenues, QoS 1) des alertes d'un projet : tâches en retard, tâches du jour. Aucune s'il n'y a rien."""
    aujourdhui = (maintenant or datetime.now().astimezone()).date()
    groupes = {"en_retard": [], "aujourdhui": []}
    for t in _visibles(taches, aujourdhui):
        jours = _jours_restants(t, aujourdhui)
        if jours is not None and jours < 0:
            groupes["en_retard"].append(t)
        elif jours == 0:
            groupes["aujourdhui"].append(t)
    libelles = {"en_retard": "en retard", "aujourdhui": "à faire aujourd'hui"}
    messages = []
    for cle, liste in groupes.items():
        if not liste:
            continue
        liste.sort(key=lambda t: (t["date_echeance"] or "", t["titre"]))
        message = f"{len(liste)} tâche{'s' if len(liste) > 1 else ''} {libelles[cle]}" + (f" : {_titres(liste)}" if titres else "")
        corps = {"message": message, "project": projet, "count": len(liste),
                 "tasks": [{"id": t["id"], **({"titre": t["titre"]} if titres else {}), "echeance": t["date_echeance"]} for t in liste]}
        messages.append(Publication(f"{prefixe()}/{projet}/alerts/{cle}", json.dumps(corps, ensure_ascii=False), retain=False,
                                    qos=1, proprietes=_proprietes_evenement()))
    return messages


# ---------------------------------------------------------------------------------------------- file d'attente
@contextlib.contextmanager
def _verrou_file():
    """Verrou exclusif sur la file du projet ; None si on ne l'obtient pas en 5 s (la file n'est alors ni lue ni écrite)."""
    if fcntl is None:
        yield True
        return
    os.makedirs(os.path.dirname(config.MQTT_QUEUE), exist_ok=True)
    try:
        fd = os.open(config.MQTT_QUEUE + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        yield None
        return
    limite, obtenu = time.monotonic() + 5, False
    while not obtenu:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            obtenu = True
        except BlockingIOError:
            if time.monotonic() >= limite:
                break
            time.sleep(0.05)
    try:
        yield True if obtenu else None
    finally:
        os.close(fd)


def charger_file():
    """Entrées de la file : [{"topic", "payload", "qos", "properties", "created", "attempts", "last_error"}]."""
    try:
        with open(config.MQTT_QUEUE, encoding="utf-8") as f:
            entrees = json.load(f)["entries"]
        return [e for e in entrees if isinstance(e, dict) and e.get("topic") and "payload" in e]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError):
        try:
            os.replace(config.MQTT_QUEUE, config.MQTT_QUEUE + ".corrompu")
        except OSError:
            pass
        avertir(f"file d'attente illisible, mise de côté dans {config.MQTT_QUEUE}.corrompu")
        return []


def ecrire_file(entrees):
    """Atomique, 0600 ; fichier supprimé quand la file est vide."""
    if not entrees:
        try:
            os.remove(config.MQTT_QUEUE)
        except FileNotFoundError:
            pass
        return
    os.makedirs(os.path.dirname(config.MQTT_QUEUE), exist_ok=True)
    tmp = f"{config.MQTT_QUEUE}.{os.getpid()}.tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump({"version": 1, "entries": entrees}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, config.MQTT_QUEUE)


def _entree(p, erreur=""):
    return {"topic": p.topic, "payload": p.charge, "qos": p.qos, "properties": {k: v for k, v in (p.proprietes or {}).items() if v is not None},
            "created": time.time(), "attempts": 1, "last_error": erreur}


def _vie_restante(e, maintenant):
    """Durée de vie restante (s) d'une entrée de la file ; None sans durée de vie ; ≤ 0 : expirée."""
    duree = e.get("properties", {}).get("message_expiry_interval")
    return None if not duree else int(duree - (maintenant - e.get("created", maintenant)))


def _purger(entrees, maintenant):
    """Retire les entrées expirées et celles au-delà de `[mqtt] queue_max` (les plus anciennes). Retourne (entrées, expirées, en trop)."""
    vivantes = [e for e in entrees if (vie := _vie_restante(e, maintenant)) is None or vie > 0]
    expirees = len(entrees) - len(vivantes)
    maxi = reglages.obtenir("mqtt", "queue_max")
    trop = max(0, len(vivantes) - maxi)
    return vivantes[trop:], expirees, trop


class Bilan(NamedTuple):
    erreur: str = None          # None : connexion et publications réussies
    envoyes: int = 0            # événements et alertes acquittés (dont ceux de la file)
    en_file: int = 0            # restés ou mis en file d'attente
    expires: int = 0            # abandonnés : durée de vie écoulée, ou au-delà de queue_max
    refuses: int = 0            # abandonnés : refusés par le broker (PUBACK ≥ 0x80)


def livrer(publications, renvoyer_file=True):
    """Publie en une connexion : d'abord la file d'attente (si `renvoyer_file`), puis l'état (QoS 0, retenu), puis les
    événements et alertes (QoS 1). Un message QoS 1 non acquitté va (ou reste) en file d'attente. Retourne un Bilan."""
    etat = [p for p in publications if not p.qos]
    evenements = [p for p in publications if p.qos]
    with _verrou_file() as verrouille:
        maintenant = time.time()
        file = charger_file() if verrouille else []
        file, expires, trop = _purger(file, maintenant)
        expires += trop
        envoyes = refuses = 0
        erreur = None
        c = client()
        try:
            c.connecter()
        except mqtt.ErreurMQTT as e:
            erreur = str(e)
        if erreur is None:
            try:
                for i, e in enumerate(file if renvoyer_file else []):
                    vie = _vie_restante(e, time.time())
                    if vie is not None and vie <= 0:
                        expires += 1
                        continue
                    proprietes = {k: (v if k != "user_property" else [tuple(x) for x in v]) for k, v in e.get("properties", {}).items()}
                    if vie is not None:
                        proprietes["message_expiry_interval"] = vie      # durée de vie restante, pas la durée initiale
                    try:
                        c.publier(e["topic"], e["payload"], qos=e.get("qos", 1), proprietes=proprietes, dup=True)
                        envoyes += 1
                    except mqtt.RefusMQTT as r:
                        refuses += 1
                        avertir(f"{r} : message de la file pour {e['topic']} abandonné")
                    except mqtt.ErreurMQTT as err:
                        e["attempts"] = e.get("attempts", 0) + 1
                        e["last_error"] = str(err)
                        file = file[i:]                    # celle-ci et les suivantes restent en file, dans l'ordre
                        raise
                if renvoyer_file:
                    file = []
                for p in etat:
                    c.publier(p.topic, p.charge, retain=p.retain, qos=0, proprietes=p.proprietes)
                for n, p in enumerate(evenements):
                    try:
                        c.publier(p.topic, p.charge, retain=p.retain, qos=p.qos, proprietes=p.proprietes)
                        envoyes += 1
                    except mqtt.RefusMQTT as r:
                        refuses += 1
                        avertir(f"{r} : message pour {p.topic} abandonné")
                    except mqtt.ErreurMQTT:
                        evenements = evenements[n:]
                        raise
                evenements = []
                c.deconnecter()
            except mqtt.RefusMQTT as e:                    # état refusé (ex. messages retenus non pris en charge)
                erreur = str(e)
                c.fermer()
            except (mqtt.ErreurMQTT, ValueError) as e:
                erreur = str(e)
                c.fermer()
        file += [_entree(p, erreur or "") for p in evenements]
        trop = max(0, len(file) - reglages.obtenir("mqtt", "queue_max"))
        if trop:                                           # les plus anciens sautent
            file = file[trop:]
            expires += trop
            avertir(f"{trop} message(s) abandonné(s) : file d'attente pleine (queue_max = {reglages.obtenir('mqtt', 'queue_max')})")
        if verrouille:
            ecrire_file(file)
        if expires:
            journal.avertir("mqtt_queue_expired", count=expires)
        return Bilan(erreur, envoyes, len(file), expires, refuses)


# ---------------------------------------------------------------------------------------------- après une modification
def apres_modification(bilan):
    """Publie l'état du projet modifié (et du projet de destination d'un `task move`), puis l'événement. Ne lève jamais.

    Appelé par `hooks.declencher` à la fin d'une commande qui a modifié quelque chose, que des hooks soient définis ou non.
    L'état est lu tant que le verrou de la base est tenu, puis le verrou est relâché avant d'aller sur le réseau.
    """
    try:
        if not (bilan.get("modifie") and bilan.get("commande")) or not actif():
            return
        if bilan["commande"].startswith("view_"):          # les vues ne changent pas les tâches
            return
        if bilan["commande"] in ("project_delete", "project_rename"):
            return                                         # déjà traités par `apres_projet` (effacement de l'ancien nom)
        courant = config.projet()
        projets = [courant]
        destination = (bilan.get("champs") or {}).get("to")
        if destination and destination != courant:
            projets.append(destination)
        projets = [p for p in projets if config.existe(p)]
        titres = avec_titres()
        messages = [m for p in projets for m in messages_etat(p, calculer_etat(_taches(p)), titres)]
        if reglages.obtenir("mqtt", "events") and courant in projets:
            messages.append(message_evenement(bilan, courant, titres))
        verrou.liberer()
        resultat = livrer(messages)
        if resultat.erreur:
            suite = f" ; {resultat.en_file} événement(s) en file d'attente" if resultat.en_file else ""
            avertir(f"{resultat.erreur} ; état non publié{suite} (`todo mqtt publish` ou `todo mqtt flush` pour réessayer)")
        else:
            journal.informer("mqtt_publish", projects=",".join(projets), messages=len(messages), acked=resultat.envoyes)
    except Exception as e:                                 # un bug ici ne doit jamais faire échouer la commande
        avertir(f"erreur interne ({e})")


def apres_projet(ancien, nouveau=None):
    """Projet supprimé (`nouveau` None) ou renommé : efface ses topics, et publie ceux du nouveau nom. Ne lève jamais."""
    try:
        if not actif():
            return
        messages = messages_effacement(ancien)
        if nouveau:
            messages += messages_etat(nouveau, calculer_etat(_taches(nouveau)), avec_titres())
        resultat = livrer(messages, renvoyer_file=False)
        if resultat.erreur:
            avertir(f"{resultat.erreur} ; les topics du projet '{ancien}' restent sur le broker (`todo mqtt clear --name {ancien}`)")
    except Exception as e:
        avertir(f"erreur interne ({e})")


# ---------------------------------------------------------------------------------------------- commandes `todo mqtt …`
def _non_configure():
    journal.echec("mqtt_not_configured")
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} aucun broker configuré (réglage mqtt.host ou TODO_MQTT_HOST).",
          file=sys.stderr)
    return False


def _erreur(texte, code="mqtt_unreachable"):
    journal.echec(code, detail=texte)
    print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} MQTT : {texte}", file=sys.stderr)
    return False


def _description(p):
    """« retenu » / « QoS 1, expire dans 12 h » : comment un message part, pour l'affichage."""
    if p.qos:
        duree = (p.proprietes or {}).get("message_expiry_interval")
        return f"QoS {p.qos}" + (f", expire dans {_duree(duree)}" if duree else "")
    return "retenu" if p.retain else "QoS 0"


def _duree(secondes):
    """43 199 → « 11 h 59 min » ; 90 → « 1 min 30 s » ; 3600 → « 1 h »."""
    secondes = int(secondes)
    h, reste = divmod(secondes, 3600)
    m, s = divmod(reste, 60)
    if h:
        return f"{h} h" + (f" {m} min" if m else "")
    if m:
        return f"{m} min" + (f" {s} s" if s else "")
    return f"{s} s"


def _json_publication(p):
    proprietes = {k: v for k, v in (p.proprietes or {}).items() if v is not None}
    if protocole() != mqtt.MQTT5:
        proprietes = {}
    return {"topic": p.topic, "payload": p.charge, "retain": p.retain, "qos": p.qos, "properties": proprietes}


def _afficher(messages, fmt, envoye, titre, resultat=None):
    """Messages publiés (ou qui le seraient, avec --dry-run) : topic, charge, façon de les envoyer."""
    from .formats import imprimer_plain, tableau
    if fmt == "json":
        donnees = {"sent": envoye, "broker": hote() or None, "protocol": "5" if protocole() == mqtt.MQTT5 else "3.1.1",
                   "messages": [_json_publication(p) for p in messages]}
        if resultat:
            donnees.update({"acked": resultat.envoyes, "queued": resultat.en_file, "expired": resultat.expires,
                            "refused": resultat.refuses})
        print(json.dumps(donnees, indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain([(p.topic, p.charge) for p in messages])
    elif fmt == "table":
        print(tableau(("TOPIC", "CHARGE", "ENVOI"), [(p.topic, p.charge if p.charge else "(vide)", _description(p)) for p in messages]))
    else:
        print(f"\n {couleurs.CLR_CYAN}─── 📡 {titre} ───{couleurs.CLR_RESET}")
        if not messages:
            print(f"  {couleurs.CLR_DIM}Rien à publier.{couleurs.CLR_RESET}\n")
            return
        largeur = max(len(p.topic) for p in messages)
        for p in messages:
            valeur = p.charge if p.charge else couleurs.CLR_DIM + "(vide : efface le message retenu)"
            print(f"  {p.topic:<{largeur}}  {couleurs.CLR_BOLD}{valeur}{couleurs.CLR_RESET}"
                  + ("" if p.retain and not p.qos else f"  {couleurs.CLR_DIM}({_description(p)}){couleurs.CLR_RESET}"))
        if envoye:
            suite = f", {resultat.envoyes} acquitté(s) par le broker (PUBACK)" if resultat and resultat.envoyes else ""
            print(f"\n  ✅ {len(messages)} message(s) publié(s) sur {hote()} (MQTT {client().version}){suite}.\n")
        else:
            print(f"\n  {couleurs.CLR_DIM}Simulation (--dry-run) : rien n'a été envoyé.{couleurs.CLR_RESET}\n")


def _publier(messages, simulation, fmt, titre, evenement, projets, renvoyer_file=True):
    if simulation:
        _afficher(messages, fmt, False, titre)
        return True
    verrou.liberer()                                       # pas de verrou de la base pendant l'accès au réseau
    resultat = livrer(messages, renvoyer_file)
    if resultat.erreur:
        suite = f" ({resultat.en_file} message(s) en file d'attente)" if resultat.en_file else ""
        return _erreur(resultat.erreur + suite)
    journal.informer(evenement, projects=",".join(projets), messages=len(messages), acked=resultat.envoyes)
    _afficher(messages, fmt, True, titre, resultat)
    return True


def commande_publier(tous_projets=False, simulation=False, fmt="text"):
    """`mqtt publish` : publie maintenant l'état du projet courant (ou de tous), par exemple depuis cron après minuit."""
    if not simulation and not hote():
        return _non_configure()
    projets = config.projets() if tous_projets else [config.projet()]
    titres = avec_titres()
    messages = [m for p in projets for m in messages_etat(p, calculer_etat(_taches(p)), titres)]
    return _publier(messages, simulation, fmt, f"ÉTAT · {', '.join(projets)}", "mqtt_publish", projets)


def commande_rappeler(tous_projets=False, simulation=False, fmt="text"):
    """`mqtt remind` : publie les alertes (tâches en retard, tâches du jour) en QoS 1, non retenues, avec une durée de vie.
    Prévu pour cron, par exemple chaque matin. Rien n'est publié pour un projet sans retard ni échéance du jour."""
    if not simulation and not hote():
        return _non_configure()
    projets = config.projets() if tous_projets else [config.projet()]
    titres = avec_titres()
    messages = [m for p in projets for m in messages_alertes(p, _taches(p), titres)]
    if not messages and not simulation:
        journal.informer("mqtt_remind", projects=",".join(projets), messages=0)
        _afficher([], fmt, True, f"ALERTES · {', '.join(projets)}")
        return True
    return _publier(messages, simulation, fmt, f"ALERTES · {', '.join(projets)}", "mqtt_remind", projets)


def commande_effacer(nom=None, simulation=False, fmt="text"):
    """`mqtt clear` : efface du broker les messages retenus d'un projet (le courant, ou `--name` : un projet déjà supprimé)."""
    if nom is not None:
        try:
            config.valider_nom(nom)
        except ValueError as e:
            journal.echec("invalid_project_name", projet=nom)
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {e}", file=sys.stderr)
            return False
    if not simulation and not hote():
        return _non_configure()
    projet = nom or config.projet()
    return _publier(messages_effacement(projet), simulation, fmt, f"EFFACEMENT · {projet}", "mqtt_clear", [projet],
                    renvoyer_file=False)


def commande_file(vider_locale=False, fmt="text"):
    """`mqtt queue` : messages QoS 1 en attente de renvoi pour le projet (`--drop` : les abandonner)."""
    from .formats import imprimer_plain, tableau
    with _verrou_file() as verrouille:
        if not verrouille:
            return _erreur("file d'attente verrouillée par une autre commande, réessayer", "mqtt_queue_locked")
        entrees = charger_file()
        if vider_locale:
            ecrire_file([])
            journal.informer("mqtt_queue_drop", count=len(entrees))
            if fmt == "json":
                print(json.dumps({"dropped": len(entrees)}, indent=2))
            elif fmt == "plain":
                print(len(entrees))
            else:
                print(f" 🗑️  {len(entrees)} message(s) retiré(s) de la file d'attente.")
            return True
    maintenant = time.time()
    lignes = []
    for e in entrees:
        vie = _vie_restante(e, maintenant)
        lignes.append({"topic": e["topic"], "payload": e["payload"], "age": int(maintenant - e.get("created", maintenant)),
                       "attempts": e.get("attempts", 0), "expires_in": None if vie is None else max(0, vie),
                       "last_error": e.get("last_error", "")})
    if fmt == "json":
        print(json.dumps({"project": config.projet(), "count": len(lignes), "entries": lignes}, indent=2, ensure_ascii=False))
    elif fmt == "plain":
        imprimer_plain([(l["topic"], l["age"], l["attempts"], "" if l["expires_in"] is None else l["expires_in"]) for l in lignes])
    elif fmt == "table":
        print(tableau(("TOPIC", "ÂGE", "ESSAIS", "EXPIRE DANS"),
                      [(l["topic"], _duree(l["age"]), l["attempts"], "—" if l["expires_in"] is None else _duree(l["expires_in"]))
                       for l in lignes]))
    else:
        print(f"\n {couleurs.CLR_CYAN}─── 📬 FILE MQTT · {config.projet()} ───{couleurs.CLR_RESET}")
        if not lignes:
            print(f"  {couleurs.CLR_DIM}Vide : tous les événements ont été acquittés.{couleurs.CLR_RESET}\n")
            return True
        for l in lignes:
            expire = "sans limite" if l["expires_in"] is None else (
                "expiré" if l["expires_in"] <= 0 else f"expire dans {_duree(l['expires_in'])}")
            print(f"  {l['topic']}  {couleurs.CLR_DIM}il y a {_duree(l['age'])}, {l['attempts']} essai(s), {expire}{couleurs.CLR_RESET}")
        dernier = lignes[-1]["last_error"]
        if dernier:
            print(f"\n  {couleurs.CLR_DIM}Dernière erreur : {dernier}{couleurs.CLR_RESET}")
        print(f"\n  {len(lignes)} message(s) ; `todo mqtt flush` pour les renvoyer.\n")
    return True


def commande_vider(fmt="text"):
    """`mqtt flush` : renvoie maintenant la file d'attente (QoS 1, drapeau DUP)."""
    if not hote():
        return _non_configure()
    verrou.liberer()
    avant = len(charger_file())
    resultat = livrer([])
    if resultat.erreur:
        return _erreur(f"{resultat.erreur} ({resultat.en_file} message(s) toujours en file d'attente)")
    journal.informer("mqtt_flush", acked=resultat.envoyes, expired=resultat.expires, refused=resultat.refuses)
    if fmt == "json":
        print(json.dumps({"before": avant, "acked": resultat.envoyes, "expired": resultat.expires, "refused": resultat.refuses,
                          "queued": resultat.en_file}, indent=2))
    elif fmt == "plain":
        print(f"{resultat.envoyes}\t{resultat.expires}\t{resultat.refuses}\t{resultat.en_file}")
    else:
        print(f" ✅ File renvoyée : {resultat.envoyes} message(s) acquitté(s), {resultat.expires} expiré(s), "
              f"{resultat.refuses} refusé(s), {resultat.en_file} restant(s).")
    return True


# ---------------------------------------------------------------------------------------------- `todo mqtt check`
CAPACITES = (   # propriété du CONNACK, libellé, valeur par défaut quand le broker ne l'annonce pas (MQTT 5, § 3.2.2.3)
    ("maximum_qos", "QoS maximale", 2),
    ("retain_available", "messages retenus", 1),
    ("receive_maximum", "messages QoS 1/2 en vol au plus", 65535),
    ("maximum_packet_size", "taille maximale d'un paquet (octets)", None),
    ("topic_alias_maximum", "alias de topic", 0),
    ("wildcard_subscription_available", "abonnements avec jokers", 1),
    ("subscription_identifier_available", "identifiants d'abonnement", 1),
    ("shared_subscription_available", "abonnements partagés ($share/…)", 1),
    ("server_keep_alive", "keepalive imposé par le broker (s)", None),
    ("assigned_client_identifier", "identifiant attribué par le broker", None),
)
OUI_NON = {"retain_available", "wildcard_subscription_available", "subscription_identifier_available", "shared_subscription_available"}


def commande_verifier(fmt="text"):
    """`mqtt check` : se connecte au broker et se déconnecte aussitôt, pour vérifier hôte, port, TLS et identifiants ;
    en MQTT 5, montre les capacités que le broker annonce dans CONNACK."""
    if not hote():
        return _non_configure()
    c = client()
    try:
        c.connecter()
        c.deconnecter()
        erreur = None
    except mqtt.ErreurMQTT as e:
        erreur = str(e)
    cible = f"{c.hote}:{c.port}"
    if erreur:
        journal.echec("mqtt_unreachable", detail=erreur)
    else:
        journal.informer("mqtt_check", broker=cible, protocol=c.version)
    if fmt == "json":
        print(json.dumps({"ok": not erreur, "broker": cible, "protocol": c.version, "tls": c.tls, "username": c.utilisateur or None,
                          "server": c.serveur, "error": erreur}, indent=2, ensure_ascii=False))
    elif erreur:
        print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} MQTT : {erreur}", file=sys.stderr)
    elif fmt == "plain":
        print(f"ok\t{cible}\t{c.version}")
    else:
        print(f" ✅ Connexion acceptée par {cible}" + (" (TLS)" if c.tls else "")
              + (f", utilisateur « {c.utilisateur} »" if c.utilisateur else "") + f", MQTT {c.version}.")
        if c.protocole == mqtt.MQTT5:
            print(f"\n  {couleurs.CLR_DIM}Capacités annoncées dans CONNACK (« défaut » : non annoncée, valeur de la norme) :{couleurs.CLR_RESET}")
            for cle, libelle, defaut in CAPACITES:
                annoncee = cle in c.serveur
                valeur = c.serveur.get(cle, defaut)
                if valeur is None:
                    continue
                if cle in OUI_NON:
                    valeur = "oui" if valeur else "non"
                print(f"    {libelle:<40} {couleurs.CLR_BOLD}{valeur}{couleurs.CLR_RESET}"
                      + ("" if annoncee else f"  {couleurs.CLR_DIM}(défaut){couleurs.CLR_RESET}"))
            if c.serveur.get("reason_string"):
                print(f"    {'message du broker':<40} {c.serveur['reason_string']}")
            print()
    return not erreur


# ---------------------------------------------------------------------------------------------- `todo mqtt watch`
def _hexa(octets, maxi=48):
    texte = " ".join(f"{o:02x}" for o in octets[:maxi])
    return texte + (f" … ({len(octets)} octets)" if len(octets) > maxi else "")


def _tracer(sens, octets):
    """`--hex` : chaque paquet envoyé (→) ou reçu (←), son type et ses premiers octets, sur stderr."""
    nom = mqtt.NOMS.get(octets[0] >> 4, f"type {octets[0] >> 4}")
    print(f" {couleurs.CLR_DIM}{sens} {nom:<10} {_hexa(octets)}{couleurs.CLR_RESET}", file=sys.stderr, flush=True)


def _info(texte, fmt):
    """Messages d'état : sur stdout en texte, sur stderr sinon (stdout ne garde que les messages reçus, pour un pipe)."""
    print(texte, file=sys.stdout if fmt == "text" else sys.stderr, flush=True)


def _proprietes_json(proprietes):
    sortie = {}
    for cle, valeur in proprietes.items():
        if cle == "user_property":
            sortie[cle] = [list(p) for p in valeur]
        elif isinstance(valeur, bytes):
            sortie[cle] = valeur.hex()
        else:
            sortie[cle] = valeur
    return sortie


def _proprietes_texte(proprietes):
    """Propriétés MQTT 5 d'un message reçu, en abrégé : durée de vie restante, type de contenu, propriétés utilisateur."""
    morceaux = []
    if "message_expiry_interval" in proprietes:
        morceaux.append(f"expire dans {_duree(proprietes['message_expiry_interval'])}")
    if "content_type" in proprietes:
        morceaux.append(proprietes["content_type"])
    for cle, valeur in proprietes.get("user_property", []):
        morceaux.append(f"{cle}={valeur}")
    return " · ".join(morceaux)


def _afficher_message(m, fmt):
    heure = datetime.now().strftime("%H:%M:%S")
    charge = m.texte()
    if fmt == "json":
        print(json.dumps({"time": datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"), "topic": m.topic, "payload": charge,
                          "retain": m.retain, "qos": m.qos, "properties": _proprietes_json(m.proprietes)}, ensure_ascii=False),
              flush=True)
    elif fmt == "plain":
        print("\t".join((heure, "1" if m.retain else "0", str(m.qos), m.topic,
                         charge.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n"))), flush=True)
    else:
        marque = f"{couleurs.CLR_DIM}retenu {couleurs.CLR_RESET}" if m.retain else f"{couleurs.CLR_CYAN}nouveau{couleurs.CLR_RESET}"
        valeur = charge if charge else f"{couleurs.CLR_DIM}(vide : message retenu effacé){couleurs.CLR_RESET}"
        details = _proprietes_texte(m.proprietes)
        print(f"  {couleurs.CLR_DIM}{heure}{couleurs.CLR_RESET}  {marque}  {m.topic}  {couleurs.CLR_BOLD}{valeur}{couleurs.CLR_RESET}"
              + (f"  {couleurs.CLR_DIM}[QoS {m.qos}{' · ' + details if details else ''}]{couleurs.CLR_RESET}" if m.qos or details else ""),
              flush=True)


def commande_observer(filtres=None, nombre=None, secondes=None, hexa=False, fmt="text", nouveaux=False):
    """`mqtt watch` : s'abonne et affiche les messages qui arrivent, d'abord les retenus, puis les nouveaux, jusqu'à Ctrl+C
    (ou `--count` messages, ou `--seconds` secondes). `--new-only` : sans les messages retenus (MQTT 5 : « retain handling » 2,
    le broker ne les envoie pas ; 3.1.1 : ils sont reçus mais pas affichés)."""
    if not hote():
        return _non_configure()
    fmt = "text" if fmt == "table" else fmt
    filtres = filtres or [f"{prefixe()}/#"]
    for f in filtres:
        try:
            mqtt.valider_filtre(f)
        except ValueError as e:
            journal.echec("invalid_topic_filter", filtre=f)
            print(f" {couleurs.CLR_DEL}❌ Erreur :{couleurs.CLR_RESET} {e}", file=sys.stderr)
            return False
    c = client("watch")
    if hexa:
        c.trace = _tracer
    recus = retenus = 0
    fin = None if secondes is None else datetime.now().timestamp() + secondes
    try:
        c.connecter()
        c.abonner(filtres, qos=1, retain_handling=2 if nouveaux else 0)
        explication = ("Seulement les nouveaux messages." if nouveaux
                       else "Les messages retenus arrivent d'abord, puis les nouveaux.")
        _info(f"\n {couleurs.CLR_CYAN}─── 👀 {', '.join(filtres)} · {c.hote}:{c.port} · MQTT {c.version} ───{couleurs.CLR_RESET}"
              f"\n  {couleurs.CLR_DIM}{explication} Ctrl+C pour arrêter.{couleurs.CLR_RESET}", fmt)
        while nombre is None or recus < nombre:
            attente = None if fin is None else fin - datetime.now().timestamp()
            if attente is not None and attente <= 0:
                break
            m = c.recevoir(attente)
            if m is None:
                break                                      # --seconds écoulées
            if nouveaux and m.retain:
                continue                                   # MQTT 3.1.1 : pas de « retain handling », tri côté client
            recus += 1
            retenus += m.retain
            _afficher_message(m, fmt)
        c.deconnecter()
    except KeyboardInterrupt:
        c.deconnecter()
        if fmt == "text":
            print()
    except mqtt.ErreurMQTT as e:
        c.fermer()
        return _erreur(_conseil(str(e), "watch"))
    journal.informer("mqtt_watch", filters=",".join(filtres), received=recus, retained=retenus)
    _info(f"\n  {recus} message(s) reçu(s), dont {retenus} retenu(s).\n" if fmt == "text"
          else f"{recus} message(s) reçu(s), dont {retenus} retenu(s).", fmt)
    return True


# ---------------------------------------------------------------------------------------------- `todo mqtt listen`
# L'écouteur est un processus permanent (service systemd) : abonné à <préfixe>/+/inbox, il transforme chaque message en tâche
# de la boîte de capture, en appelant `todo inbox add` dans un sous-processus. Le texte reçu n'est qu'une donnée : il devient
# le titre (saisie rapide de `add` : dates, !priorité, #tags) ; une ligne par tâche, une ligne indentée = description.
CAPTURE_MAX_OCTETS = 10_000
CAPTURE_MAX_TACHES = 20
ATTENTES = (1, 2, 5, 10, 30, 60, 120, 300)        # délais successifs avant de se reconnecter (secondes), puis 300 s


class _Arret(Exception):
    """SIGTERM reçu (arrêt du service) : on sort proprement, comme avec Ctrl+C."""


def identifiant_ecouteur():
    """Identifiant fixe (session persistante) : `[mqtt] listener_id`, sinon todo-listen-<nom de la machine> (23 caractères)."""
    import re
    import socket
    valeur = reglages.obtenir("mqtt", "listener_id").strip()
    if not valeur:
        valeur = "todo-listen-" + re.sub(r"[^A-Za-z0-9-]", "", socket.gethostname())
    return valeur[:23]


def topic_statut():
    return f"{prefixe()}/listener/status"


def _programme_cli():
    racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return f"import sys; sys.path.insert(0, {racine!r}); sys.argv[0] = 'todo'; from todo_cli.cli import executer; executer()"


def capturer(projet, texte):
    """Crée les tâches de `texte` (une par ligne) dans la boîte de `projet` via `todo inbox add -`. Retourne (tâches, erreur)."""
    import subprocess
    env = {k: v for k, v in os.environ.items() if k not in ("TODO_FORMAT", "TODO_PROJECT", "TODO_IN_HOOK")}
    env.update(NO_COLOR="1", TODO_VIA="mqtt")               # l'historique et le journal notent l'origine : via mqtt
    argv = ["inbox", "add", "-", "--format=json", "--color=never", f"--project={projet}", "--max", str(CAPTURE_MAX_TACHES)]
    try:
        r = subprocess.run([sys.executable, "-c", _programme_cli(), *argv], input=texte, capture_output=True, text=True,
                           timeout=60, env=env)
    except subprocess.TimeoutExpired:
        return [], "la capture a dépassé 60 s"
    try:
        resultat = json.loads(r.stdout)
    except ValueError:
        resultat = None
    if r.returncode != 0 or not isinstance(resultat, dict):
        message = (r.stderr or r.stdout).strip().splitlines()
        return [], (message[-1] if message else f"code {r.returncode}")
    return [{"id": t["id"], "titre": t["titre"]} for t in resultat.get("tasks", [])], None


def _projet_du_topic(topic):
    """todo/perso/inbox → perso ; None si le topic n'a pas cette forme."""
    debut, fin = prefixe() + "/", "/inbox"
    if not (topic.startswith(debut) and topic.endswith(fin)):
        return None
    projet = topic[len(debut):-len(fin)]
    return projet if projet and "/" not in projet else None


class _Journal:
    """Lignes de l'écouteur : texte horodaté (journalctl les garde), ou une ligne JSON par événement (`--format json`)."""

    def __init__(self, fmt):
        self.fmt = "json" if fmt == "json" else "text"

    def __call__(self, evenement, texte, **champs):
        if self.fmt == "json":
            ligne = json.dumps({"time": datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z"), "event": evenement, **champs},
                               ensure_ascii=False)
        else:
            ligne = f"{couleurs.CLR_DIM}{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}{couleurs.CLR_RESET}  {texte}"
        # Une seule écriture, saut de ligne compris : un SIGTERM (arrêt du service) ne peut pas couper une ligne en deux
        # (print() écrit le texte puis le saut de ligne : un signal entre les deux collerait la ligne suivante à celle-ci).
        sys.stdout.write(ligne + "\n")
        sys.stdout.flush()


def _traiter(c, m, noter):
    """Un message reçu → tâches créées (ou refus motivé) ; réponse sur le response topic s'il y en a un. Retourne le nombre de
    tâches créées. Le PUBACK est envoyé par l'appelant, après ce traitement."""
    projet = _projet_du_topic(m.topic)
    titres_visibles = avec_titres()
    taches, erreur = [], None
    if m.retain and not m.charge:
        return 0                                        # effacement d'un message retenu (le nôtre, voir plus bas) : rien à faire
    if m.retain:
        erreur = "message retenu refusé (il recréerait la tâche à chaque reconnexion : publier sans -r) ; effacé du broker"
        c.publier(m.topic, "", retain=True)             # charge vide retenue : le broker l'oublie
    elif projet is None or not config.existe(projet):
        erreur = f"projet inconnu : « {projet or m.topic} »"
    elif len(m.charge) > CAPTURE_MAX_OCTETS:
        erreur = f"message trop long ({len(m.charge)} octets ; {CAPTURE_MAX_OCTETS} au plus)"
    elif not m.texte().strip():
        erreur = "message vide"
    else:
        taches, erreur = capturer(projet, m.texte())
    if taches:
        noms = ", ".join(f"« {t['titre']} » ({t['id'][:8]})" if titres_visibles else t["id"][:8] for t in taches)
        noter("capture", f"📥 {projet} : {noms}" + (" — renvoi (DUP)" if m.dup else ""), project=projet,
              tasks=[t if titres_visibles else {"id": t["id"]} for t in taches], dup=m.dup)
        journal.informer("mqtt_capture", project=projet, count=len(taches))
    elif erreur:
        noter("rejected", f"⚠️  {m.topic} : {erreur}", topic=m.topic, error=erreur)
        journal.avertir("mqtt_capture_rejected", topic=m.topic, detail=erreur)
    else:
        noter("duplicate", f"·  {projet} : déjà dans la boîte (doublon ignoré)", project=projet)
    reponse = m.proprietes.get("response_topic")
    if reponse:                                         # MQTT 5 : le demandeur attend un accusé de capture
        corps = {"ok": bool(taches) or not erreur, "project": projet, "count": len(taches),
                 "tasks": [t if titres_visibles else {"id": t["id"]} for t in taches], "error": erreur}
        try:
            c.publier(reponse, json.dumps(corps, ensure_ascii=False), proprietes={
                **TEXTE, "content_type": JSON, "correlation_data": m.proprietes.get("correlation_data")})
        except ValueError as e:                         # response topic invalide (joker…) : pas de réponse possible
            noter("rejected", f"⚠️  réponse impossible sur « {reponse} » : {e}", topic=reponse, error=str(e))
    return len(taches)


def commande_ecouter(nombre=None, secondes=None, fmt="text"):
    """`mqtt listen` : écouteur permanent de la boîte de capture (voir plus haut). S'arrête avec Ctrl+C ou SIGTERM ; `--count`
    et `--seconds` pour un essai. Code 0 à l'arrêt ; le broker injoignable n'arrête pas l'écouteur, il réessaie."""
    import signal
    if not hote():
        return _non_configure()
    noter = compteurs.Suivi("mqtt_listen", _Journal(fmt))
    filtre = f"{prefixe()}/+/inbox"
    statut = topic_statut()
    testament = mqtt.Testament(statut, "offline", retain=True, qos=1, delai=reglages.obtenir("mqtt", "will_delay"))
    expiration = reglages.obtenir("mqtt", "session_expiry")

    def arreter(*_):
        raise _Arret()
    precedent = signal.signal(signal.SIGTERM, arreter)
    fin = None if secondes is None else time.monotonic() + secondes
    captures, essai, c = 0, 0, None
    noter("start", f"👂 Écoute de {filtre} sur {hote()} (identifiant {identifiant_ecouteur()}, statut sur {statut})",
          filter=filtre, broker=hote(), client_id=identifiant_ecouteur())
    try:
        while (nombre is None or captures < nombre) and (fin is None or time.monotonic() < fin):
            c = client("listener", client_id=identifiant_ecouteur(), session_propre=False, expiration_session=expiration,
                       testament=testament)
            try:
                c.connecter()
                c.publier(statut, "online", retain=True, qos=1, proprietes=TEXTE)
                c.abonner([filtre], qos=1, retain_as_published=True)   # MQTT 5 : voir le drapeau RETAIN des messages transmis
                essai = 0
                reprise = "session reprise : les messages arrivés en votre absence suivent" if c.session_presente else "nouvelle session"
                noter("connected", f"✅ Connecté à {c.hote}:{c.port} (MQTT {c.version}, {reprise})",
                      broker=f"{c.hote}:{c.port}", protocol=c.version, session_present=c.session_presente)
                journal.informer("mqtt_listen_connected", broker=f"{c.hote}:{c.port}", session_present=c.session_presente)
                while nombre is None or captures < nombre:
                    attente = compteurs.BATTEMENT if fin is None else min(compteurs.BATTEMENT, fin - time.monotonic())
                    if attente <= 0:
                        break
                    m = c.recevoir(attente, acquitter=False)
                    compteurs.battre(noter)
                    if m is None:
                        continue                        # rien pendant 30 s (signe de vie écrit) ; la fin demandée est revue en haut
                    captures += _traiter(c, m, noter)
                    c.acquitter(m)                      # PUBACK après la capture : un plantage avant = renvoi par le broker
                c.publier(statut, "offline", retain=True, qos=1, proprietes=TEXTE)
                c.deconnecter()                         # déconnexion normale : le broker oublie le testament
                c = None
            except mqtt.ErreurMQTT as e:
                c.fermer()
                c = None
                attente = ATTENTES[min(essai, len(ATTENTES) - 1)]
                essai += 1
                erreur = _conseil(str(e), "listener")
                noter("disconnected", f"❌ {erreur} ; nouvelle tentative dans {attente} s", error=erreur, retry_in=attente)
                journal.avertir("mqtt_listen_disconnected", detail=str(e))
                if fin is not None:
                    attente = min(attente, max(0, fin - time.monotonic()))
                compteurs.dormir(noter, attente)
    except (KeyboardInterrupt, _Arret):
        if c is not None:
            try:
                c.publier(statut, "offline", retain=True, qos=1, proprietes=TEXTE)
            except mqtt.ErreurMQTT:
                pass
            c.deconnecter()
        if fmt != "json":
            print()
    finally:
        signal.signal(signal.SIGTERM, precedent)
    noter("stop", f"👋 Arrêt de l'écoute : {captures} tâche(s) capturée(s).", captured=captures)
    journal.informer("mqtt_listen_stop", captured=captures)
    return True
