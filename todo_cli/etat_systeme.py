"""Commande `admin status` : état du système en un coup d'œil (4.44.0).

Rassemble ce qui est dispersé entre plusieurs commandes : version, stockage et espace libre, fichier de configuration,
projets (tâches, archive, taille), sauvegardes du projet, journal des changements, files d'attente du webhook et de MQTT,
connecteurs (MQTT, RabbitMQ, IA, relève IMAP), points de reprise de la synchronisation, rappels.

**Lecture seule, sans effet de bord** : les files d'attente sont lues directement (les fonctions de `webhook` et
`mqtt_etat` mettent de côté un fichier illisible ; ici, il est seulement signalé), aucun secret n'est affiché (adresses
sans mot de passe, hôte seul pour le webhook dont le chemin porte souvent un jeton). Sert `GET /api/v1/system` et la
page « Système » de l'interface web, qui passent par `todo admin status --format json` comme le reste du serveur.
"""
import dbm
import json
import os
import platform
import shutil
import urllib.parse
from datetime import datetime

from . import __version__, changements, config, couleurs, reglages, revision
from .sauvegardes import _infos_sauvegarde, _noms_sauvegardes

DERNIERS_CHANGEMENTS = 10


def masquer_url(url):
    """Adresse affichable : sans mot de passe (amqp://todo:****@serveur/v)."""
    if not url:
        return ""
    try:
        a = urllib.parse.urlsplit(url)
        if a.password is None:
            return url
        return urllib.parse.urlunsplit(a._replace(netloc=f"{a.username or ''}:****@{a.netloc.rsplit('@', 1)[1]}"))
    except ValueError:
        return "(adresse invalide)"


def hote_seul(url):
    """Schéma et hôte d'une adresse (https://exemple.org/…) : le chemin et la requête portent souvent un jeton."""
    if not url:
        return ""
    try:
        a = urllib.parse.urlsplit(url)
        hote = a.hostname or ""
        if a.port:
            hote += f":{a.port}"
        reste = "/…" if (a.path not in ("", "/") or a.query) else ""
        return f"{a.scheme}://{hote}{reste}" if a.scheme and hote else "(adresse invalide)"
    except ValueError:
        return "(adresse invalide)"


def _taille(chemin):
    """Taille d'un fichier, ou totale d'un dossier (octets) ; 0 s'il manque."""
    if os.path.isfile(chemin):
        return os.path.getsize(chemin)
    total = 0
    for racine, _dossiers, fichiers in os.walk(chemin):
        for f in fichiers:
            try:
                total += os.path.getsize(os.path.join(racine, f))
            except OSError:
                pass
    return total


def _compter(base):
    """Nombre d'entrées d'une base DBM (None si elle manque ou est illisible)."""
    try:
        with dbm.open(base, "r") as db:
            return len(db)
    except (*dbm.error, OSError):
        return None


def _instant(horodatage):
    return datetime.fromtimestamp(horodatage).strftime("%Y-%m-%dT%H:%M:%S") if horodatage else None


def _json(chemin):
    """Contenu JSON d'un fichier ; None s'il manque, "illisible" s'il est abîmé (jamais déplacé ni réécrit)."""
    try:
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return "illisible"


def _file(chemin):
    """État d'une file d'attente (webhook ou MQTT) : {"en_attente", "echecs", "prochain_essai", "illisible"}."""
    brut = _json(chemin)
    if brut == "illisible" or (brut is not None and not isinstance(brut, dict)):
        return {"en_attente": None, "echecs": None, "prochain_essai": None, "illisible": True}
    brut = brut or {}
    entrees = brut.get("entries") if isinstance(brut.get("entries"), list) else []
    prochain = brut.get("next_retry")
    echecs = brut.get("fails") or 0
    return {"en_attente": len(entrees), "echecs": echecs if isinstance(echecs, int) else None,
            "prochain_essai": _instant(prochain) if isinstance(prochain, (int, float)) and prochain > 0 else None,
            "illisible": False}


def _taille_projet(nom, dossier):
    """Place occupée par un projet ; pour `default` (la racine du stockage), sans les autres projets ni la corbeille."""
    if nom != config.PROJET_DEFAUT:
        return _taille(dossier)
    if not os.path.isdir(dossier):
        return 0
    return sum(_taille(os.path.join(dossier, f)) for f in os.listdir(dossier) if f not in (config._SOUS_DOSSIER, config._CORBEILLE))


def _projets(courant):
    lignes = []
    for nom in config.projets():
        dossier = config.dossier_du_projet(nom)
        lignes.append({
            "projet": nom, "courant": nom == courant,
            "taches": _compter(os.path.join(dossier, config._FICHIERS["DB_NAME"])),
            "archive": _compter(os.path.join(dossier, config._FICHIERS["ARCHIVE_NAME"])) or 0,
            "taille": _taille_projet(nom, dossier),
            "derniere_sequence": changements.derniere_sequence(dossier),
        })
    return lignes


def _sauvegardes():
    noms = _noms_sauvegardes()[::-1]
    lignes = []
    for i, nom in enumerate(noms, start=1):
        _date, nb = _infos_sauvegarde(nom)
        try:
            quand = datetime.strptime(nom[:15], "%Y%m%d_%H%M%S").strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            quand = None
        lignes.append({"numero": i, "nom": nom, "date": quand, "taches": nb})
    return {"gardees": config.NB_BACKUPS_MAX, "liste": lignes}


def _journal():
    fichier = changements.chemin()
    derniers = changements.lire(max(0, changements.derniere_sequence() - DERNIERS_CHANGEMENTS)) if os.path.exists(fichier) else []
    return {
        "actif": reglages.obtenir("changes", "enabled"),
        "premiere_sequence": changements.premiere_sequence(),
        "derniere_sequence": changements.derniere_sequence(),
        "taille": _taille(fichier),
        "max_entrees": reglages.obtenir("changes", "max_entries"),
        "derniers": [{**{k: e.get(k) for k in ("seq", "time", "id", "type")}, "supprimee": bool(e.get("deleted"))} for e in derniers][-DERNIERS_CHANGEMENTS:][::-1],
    }


def _synchro():
    """Points de reprise de `todo sync` du projet courant (un par machine de référence et projet distant)."""
    lignes = []
    dossier = config.DB_DIR
    for nom in sorted(os.listdir(dossier)) if os.path.isdir(dossier) else []:
        if not (nom.startswith("sync_") and nom.endswith(".json")):
            continue
        brut = _json(os.path.join(dossier, nom))
        if not isinstance(brut, dict):
            lignes.append({"url": None, "projet_distant": None, "derniere_sequence": None, "derniere": None, "illisible": True})
            continue
        lignes.append({"url": masquer_url(str(brut.get("url") or "")), "projet_distant": brut.get("projet"),
                       "derniere_sequence": brut.get("last_seq"),
                       "derniere": brut.get("derniere") or _instant(os.path.getmtime(os.path.join(dossier, nom))),
                       "illisible": False})
    return lignes


def _hote_port(hote, port):
    if not hote:
        return ""
    return f"{hote}:{port}" if port else f"{hote} (port par défaut)"


def _redis():
    """Redis (4.52.0) : sans se connecter (la page Système ne doit pas attendre le serveur) ; `todo redis status` le fait."""
    if not reglages.obtenir("redis", "enabled"):
        return {"actif": False, "serveur": ""}
    from .redis_todo import description
    return {"actif": True, "serveur": description()}


def _couchdb():
    """CouchDB (4.71.0) : sans se connecter ; `todo couchdb status` le fait."""
    if not reglages.obtenir("couchdb", "enabled"):
        return {"actif": False, "serveur": "", "machine_reference": None, "projets": [], "dernier_envoi": None,
                "heures": None, "ancien": False}
    from .couchdb_todo import resume_etat
    return resume_etat()


def _connecteurs():
    r = reglages.obtenir
    webhook = r("hooks", "webhook_url")
    mqtt_hote = r("mqtt", "host")
    amqp_url = r("amqp", "url")
    amqp_hote = r("amqp", "host")
    return {
        "webhook": {"configure": bool(webhook), "adresse": hote_seul(webhook), "hooks_actifs": r("hooks", "enabled"),
                    "file": _file(config.WEBHOOK_QUEUE)},
        "mqtt": {"configure": bool(mqtt_hote), "actif": bool(mqtt_hote) and r("mqtt", "enabled"),
                 "serveur": _hote_port(mqtt_hote, r("mqtt", "port")), "file": _file(config.MQTT_QUEUE)},
        "amqp": {"actif": r("amqp", "enabled"),
                 "serveur": masquer_url(amqp_url) if amqp_url else _hote_port(amqp_hote, r("amqp", "port"))},
        "redis": _redis(),
        "couchdb": _couchdb(),
        "ia": {"actif": r("ai", "enabled"), "modele": r("ai", "model"), "voie": r("ai", "via")},
        "imap": {"configure": bool(r("inbox", "imap_host")), "serveur": r("inbox", "imap_host")},
    }


def collecter():
    """L'état complet (dictionnaire sérialisable en JSON)."""
    racine = config.dossier()
    try:
        disque = shutil.disk_usage(racine)
        espace = {"libre": disque.free, "total": disque.total}
    except OSError:
        espace = {"libre": None, "total": None}
    from .reglages import chemin_config, origine_chemin_config
    fichier = chemin_config()
    courant = config.projet()
    return {
        "date": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "version": __version__,
        "python": platform.python_version(),
        "plateforme": platform.platform(terse=True),
        "machine": revision.machine(),
        "stockage": {"dossier": racine, **espace},
        "configuration": {"fichier": fichier, "existe": os.path.isfile(fichier), "origine": origine_chemin_config()},
        "projet": courant,
        "projets": _projets(courant),
        "sauvegardes": _sauvegardes(),
        "journal": _journal(),
        "connecteurs": _connecteurs(),
        "synchro": _synchro(),
        "rappels": {"desactives": os.path.exists(config.REMIND_OFF)},
    }


def octets(n):
    if n is None:
        return "?"
    for unite in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024 or unite == "To":
            return (f"{n:.0f} {unite}" if unite == "o" else f"{n:.1f} {unite}").replace(".", ",")
        n /= 1024


def commande_etat(fmt="text"):
    etat = collecter()
    if fmt == "json":
        print(json.dumps(etat, ensure_ascii=False, indent=2))
        return True
    c = couleurs
    titre = lambda t: print(f"\n {c.CLR_CYAN}─── {t} ───{c.CLR_RESET}")  # noqa: E731
    ligne = lambda k, v: print(f"  {k:<22} {v}")  # noqa: E731
    titre("SYSTÈME")
    ligne("todo-cli", f"{etat['version']} (Python {etat['python']}, {etat['plateforme']})")
    ligne("Machine", etat["machine"])
    s = etat["stockage"]
    ligne("Stockage", f"{s['dossier']} — {octets(s['libre'])} libres sur {octets(s['total'])}")
    cf = etat["configuration"]
    ligne("Configuration", f"{cf['fichier']}{'' if cf['existe'] else ' (absent : valeurs par défaut)'}")
    titre("PROJETS")
    for p in etat["projets"]:
        marque = "▸" if p["courant"] else " "
        print(f"  {marque} {p['projet']:<20} {p['taches'] if p['taches'] is not None else '?':>5} tâche(s), "
              f"{p['archive']} archivée(s), {octets(p['taille'])}")
    sv = etat["sauvegardes"]
    titre(f"SAUVEGARDES ({etat['projet']}, {len(sv['liste'])} sur {sv['gardees']} gardées)")
    for b in sv["liste"][:3]:
        print(f"  {b['numero']}. {(b['date'] or b['nom']).replace('T', ' ')}  ({b['taches'] if b['taches'] is not None else 'illisible'} tâche(s))")
    j = etat["journal"]
    titre("JOURNAL DES CHANGEMENTS")
    ligne("État", "actif" if j["actif"] else "coupé ([changes] enabled = false)")
    ligne("Séquences", f"{j['premiere_sequence']} à {j['derniere_sequence']} ({octets(j['taille'])}, {j['max_entrees']} au plus)")
    titre("CONNECTEURS")
    k = etat["connecteurs"]
    w = k["webhook"]
    ligne("Webhook", (f"{w['adresse']}, {w['file']['en_attente']} en attente" if w["configure"] else "non configuré")
          + (" — file illisible" if w["file"]["illisible"] else ""))
    m = k["mqtt"]
    ligne("MQTT", (f"{m['serveur']}{'' if m['actif'] else ' (coupé)'}, {m['file']['en_attente']} en attente" if m["configure"] else "non configuré"))
    ligne("RabbitMQ", f"actif, {k['amqp']['serveur']}" if k["amqp"]["actif"] else "inactif")
    ligne("Redis", f"actif, {k['redis']['serveur']}" if k["redis"]["actif"] else "inactif")
    cd = k["couchdb"]
    if cd["actif"] and cd["projets"]:
        envoi = (f", dernier envoi complet le {cd['dernier_envoi'].replace('T', ' ')}" if cd["dernier_envoi"]
                 else ", jamais envoyé") + (" (ancien : todo couchdb push)" if cd["ancien"] else "")
    else:
        envoi = ""
    ligne("CouchDB", (f"actif, {cd['serveur']}, {len(cd['projets'])} projet(s) retenu(s){envoi}"
                      + ("" if cd["machine_reference"] else " — pas la machine de référence ([couchdb] machine)"))
          if cd["actif"] else "inactif")
    ligne("IA", f"active ({k['ia']['modele']}, {k['ia']['voie']})" if k["ia"]["actif"] else "inactive")
    ligne("Relève IMAP", k["imap"]["serveur"] or "non configurée")
    if etat["synchro"]:
        titre("SYNCHRONISATION")
        for x in etat["synchro"]:
            ligne(x["url"] or "(illisible)", f"projet {x['projet_distant']}, séquence {x['derniere_sequence']}, le {str(x['derniere']).replace('T', ' ')}")
    print(f"\n  Rappels : {'désactivés' if etat['rappels']['desactives'] else 'actifs'}"
          f"  {c.CLR_DIM}(diagnostic détaillé : todo admin doctor){c.CLR_RESET}\n")
    return True

