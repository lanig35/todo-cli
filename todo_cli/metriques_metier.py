"""Métriques métier (4.77.0) : `todo report metrics`, et leur place dans GET /api/v1/metrics.

Ce que `todo serve` ne voit pas en mémoire : le contenu des projets (tâches par état, en retard, dans la boîte, temps estimé,
reste à faire, temps passé), le stockage (place libre, taille des projets, sauvegardes), les files d'envoi (webhook, MQTT),
CouchDB (dernier envoi complet, entrées en attente) et l'usage de l'IA (`compteurs/ia.json`). Tout est lu sur le disque,
sans réseau, chaque projet sous un verrou partagé rendu aussitôt (comme `couchdb push`).

`todo report metrics` écrit ces chiffres en texte, en JSON ou au format de Prometheus (`--format prometheus`, pour un
*textfile collector*). `todo serve` lance `todo report metrics --format json` dans un sous-processus au plus une fois toutes
les 30 s et ajoute les séries à /api/v1/metrics ; `todo_business_metrics_up` dit si la dernière lecture a réussi.

Étiquettes bornées : `project` (noms des projets), `state` (les 5 états), `location` (list, archive), `queue`, `model`,
`via`, `command`, `type`, `reason`. Jamais un titre, un tag ou un identifiant de tâche. Durées en secondes (convention de
Prometheus), dates en secondes depuis l'époque Unix.
"""
import shutil
import time
from datetime import date, datetime

from . import config, couleurs, etats, ia_usage, reglages, temps
from .metriques import rendre_familles

FAMILLES = (
    ("todo_project_tasks", "gauge", "Tâches par état, dans la liste ou l'archive", ("project", "state", "location")),
    ("todo_project_tasks_overdue", "gauge", "Tâches ouvertes dont l'échéance est dépassée", ("project",)),
    ("todo_project_tasks_inbox", "gauge", "Tâches ouvertes dans la boîte de réception ([inbox] tag)", ("project",)),
    ("todo_project_estimate_seconds", "gauge", "Temps estimé des tâches ouvertes", ("project",)),
    ("todo_project_remaining_seconds", "gauge", "Reste à faire saisi des tâches ouvertes", ("project",)),
    ("todo_project_tasks_without_remaining", "gauge", "Tâches ouvertes estimées dont le reste à faire n'a jamais été saisi",
     ("project",)),
    ("todo_project_time_spent_seconds", "gauge", "Temps passé saisi (task log), liste et archive", ("project",)),
    ("todo_project_size_bytes", "gauge", "Place occupée par le projet sur le disque", ("project",)),
    ("todo_project_last_change_sequence", "gauge", "Dernier numéro du journal des changements", ("project",)),
    ("todo_project_backups", "gauge", "Sauvegardes automatiques gardées", ("project",)),
    ("todo_project_last_backup_time_seconds", "gauge", "Dernière sauvegarde automatique (secondes depuis l'époque Unix)",
     ("project",)),
    ("todo_project_read_ok", "gauge", "Projet lu (1) ou illisible / verrouillé trop longtemps (0)", ("project",)),
    ("todo_storage_free_bytes", "gauge", "Place libre sur le disque du stockage", ()),
    ("todo_storage_size_bytes", "gauge", "Taille du disque du stockage", ()),
    ("todo_queue_pending", "gauge", "Événements en attente de renvoi, par file et par projet", ("queue", "project")),
    ("todo_couchdb_last_push_time_seconds", "gauge", "Dernier envoi complet vers CouchDB (secondes depuis l'époque Unix)",
     ("project",)),
    ("todo_couchdb_pending_changes", "gauge", "Entrées du journal pas encore envoyées à CouchDB", ("project",)),
    ("todo_ai_requests_total", "counter", "Appels à l'API de Claude", ("model", "via", "command", "result")),
    ("todo_ai_tokens_total", "counter", "Jetons consommés", ("model", "via", "type")),
    ("todo_ai_request_duration_seconds_total", "counter", "Durée cumulée des appels à l'API de Claude", ("model", "via")),
    ("todo_ai_retries_total", "counter", "Nouvelles tentatives des appels à l'API de Claude", ("model", "via")),
    ("todo_ai_failures_total", "counter", "Échecs de l'enrichissement par l'IA, par raison", ("reason",)),
    ("todo_ai_last_call_time_seconds", "gauge", "Dernier appel à l'API de Claude (secondes depuis l'époque Unix)", ("via",)),
    ("todo_ai_month_tokens", "gauge", "Jetons consommés depuis le début du mois", ()),
    ("todo_ai_monthly_token_budget", "gauge", "Budget mensuel de jetons ([ai] monthly_token_budget ; 0 = aucun)", ()),
)
TYPES_JETONS = {"entree": "input", "sortie": "output", "cache_ecriture": "cache_creation", "cache_lecture": "cache_read"}
FILES = (("webhook", "WEBHOOK_QUEUE"), ("mqtt", "MQTT_QUEUE"))


def _horodatage(texte):
    """Secondes depuis l'époque Unix d'une date ISO locale, ou None."""
    try:
        return datetime.fromisoformat(texte).timestamp() if texte else None
    except (TypeError, ValueError):
        return None


def _taches(liste, archive, aujourdhui, tag_boite):
    par_etat = {e: {"list": 0, "archive": 0} for e in etats.ETATS}
    r = {"etats": par_etat, "en_retard": 0, "boite": 0, "estimation": 0, "reste": 0, "sans_reste": 0, "passe": 0}
    for lieu, taches in (("list", liste), ("archive", archive)):
        for t in taches:
            etat = t.get("etat") if t.get("etat") in par_etat else etats.deduire(t)
            par_etat[etat][lieu] += 1
            r["passe"] += temps.passe(t)
            if lieu != "list" or etat not in etats.OUVERTS:
                continue
            echeance = (t.get("date_echeance") or "")[:10]
            if echeance and echeance < aujourdhui.isoformat():
                r["en_retard"] += 1
            if tag_boite in (t.get("tags") or []):
                r["boite"] += 1
            r["estimation"] += t.get("estimation") or 0
            if t.get("reste") is not None:
                r["reste"] += t["reste"]
            elif t.get("estimation"):
                r["sans_reste"] += 1
    return r


def _projet(nom, aujourdhui, tag_boite):
    """Un projet lu sous un verrou partagé rendu aussitôt ; `lu` faux s'il est illisible (rien d'autre n'en dépend)."""
    from . import changements, stockage, verrou
    from .etat_systeme import _file, _taille_projet
    from .sauvegardes import _noms_sauvegardes
    dossier = config.dossier_du_projet(nom)
    ligne = {"projet": nom, "lu": True, "taille": _taille_projet(nom, dossier)}
    precedent = config.projet()
    config.definir_projet(nom, "option")
    try:
        try:
            verrou.prendre_projets([nom], verrou.PARTAGE, reglages.obtenir("general", "lock_timeout"))
            try:
                ligne["taches"] = _taches(stockage._lire_taches(), stockage._lire_archive(), aujourdhui, tag_boite)
                ligne["derniere_sequence"] = changements.derniere_sequence(dossier)
            finally:
                verrou.liberer()
        except (SystemExit, Exception):                 # verrou pas obtenu à temps (exit 1), base abîmée : le projet seul
            ligne["lu"] = False
        sauvegardes = _noms_sauvegardes()
        ligne["sauvegardes"] = len(sauvegardes)
        derniere = sauvegardes[-1][:15] if sauvegardes else None
        try:
            ligne["derniere_sauvegarde"] = datetime.strptime(derniere, "%Y%m%d_%H%M%S").timestamp() if derniere else None
        except ValueError:
            ligne["derniere_sauvegarde"] = None
        ligne["files"] = {q: _file(getattr(config, attribut))["en_attente"] for q, attribut in FILES}
    finally:
        config.definir_projet(precedent, "option")
    return ligne


def _couchdb():
    """Par projet retenu : dernier envoi complet et entrées en attente (sans réseau), ou {} si CouchDB n'est pas activé."""
    from . import couchdb_todo
    if not couchdb_todo.actif():
        return {}
    resultat = {}
    for p in couchdb_todo.projets_retenus():
        attente, quand = couchdb_todo.retard(p)
        resultat[p] = {"dernier_envoi": _horodatage(quand), "en_attente": attente}
    return resultat


def _ia(aujourdhui):
    donnees = ia_usage.lire()
    budget = reglages.obtenir("ai", "monthly_token_budget")
    return {"totaux": donnees["totaux"], "echecs": donnees["echecs"],
            "dernier_appel": {v: _horodatage(q) for v, q in donnees["dernier_appel"].items()},
            "jetons_du_mois": ia_usage.jetons_du_mois(donnees, aujourdhui), "budget": budget or 0}


def collecter(aujourdhui=None):
    """Tous les chiffres (dictionnaire sérialisable en JSON) ; c'est ce que `--format json` écrit et ce que lit le serveur."""
    debut = time.perf_counter()
    aujourdhui = aujourdhui or date.today()
    from .boite import tag
    tag_boite = tag()
    try:
        disque = shutil.disk_usage(config.dossier())
        stockage = {"libre": disque.free, "total": disque.total}
    except OSError:
        stockage = {"libre": None, "total": None}
    projets = [_projet(nom, aujourdhui, tag_boite) for nom in config.projets()]
    try:
        couchdb = _couchdb()
    except Exception:                                   # réglages CouchDB incomplets : le reste passe quand même
        couchdb = {}
    return {"version": 1, "date": datetime.now().isoformat(timespec="seconds"), "stockage": stockage, "projets": projets,
            "couchdb": couchdb, "ia": _ia(aujourdhui), "duree": round(time.perf_counter() - debut, 3)}


def series(donnees):
    """Les séries Prometheus des chiffres de `collecter()` : {nom de métrique: [(valeurs d'étiquettes, valeur), …]}."""
    s = {nom: [] for nom, *_ in FAMILLES}
    for p in donnees.get("projets") or []:
        n = p["projet"]
        s["todo_project_read_ok"].append(((n,), int(bool(p.get("lu")))))
        s["todo_project_size_bytes"].append(((n,), p.get("taille") or 0))
        s["todo_project_backups"].append(((n,), p.get("sauvegardes") or 0))
        if p.get("derniere_sauvegarde"):
            s["todo_project_last_backup_time_seconds"].append(((n,), p["derniere_sauvegarde"]))
        for q, attente in sorted((p.get("files") or {}).items()):
            if attente is not None:
                s["todo_queue_pending"].append(((q, n), attente))
        if not p.get("lu"):
            continue
        t = p["taches"]
        for etat in etats.ETATS:
            for lieu in ("list", "archive"):
                s["todo_project_tasks"].append(((n, etat, lieu), t["etats"][etat][lieu]))
        s["todo_project_tasks_overdue"].append(((n,), t["en_retard"]))
        s["todo_project_tasks_inbox"].append(((n,), t["boite"]))
        s["todo_project_estimate_seconds"].append(((n,), t["estimation"] * 60))
        s["todo_project_remaining_seconds"].append(((n,), t["reste"] * 60))
        s["todo_project_tasks_without_remaining"].append(((n,), t["sans_reste"]))
        s["todo_project_time_spent_seconds"].append(((n,), t["passe"] * 60))
        s["todo_project_last_change_sequence"].append(((n,), p.get("derniere_sequence") or 0))
    stockage = donnees.get("stockage") or {}
    if stockage.get("libre") is not None:
        s["todo_storage_free_bytes"].append(((), stockage["libre"]))
        s["todo_storage_size_bytes"].append(((), stockage["total"]))
    for n, c in sorted((donnees.get("couchdb") or {}).items()):
        if c.get("dernier_envoi") is not None:
            s["todo_couchdb_last_push_time_seconds"].append(((n,), c["dernier_envoi"]))
        if c.get("en_attente") is not None:
            s["todo_couchdb_pending_changes"].append(((n,), c["en_attente"]))
    ia = donnees.get("ia") or {}
    for cle, u in sorted((ia.get("totaux") or {}).items()):
        modele, _, reste = cle.partition("|")
        voie, _, commande = reste.partition("|")
        s["todo_ai_requests_total"].append(((modele, voie, commande, "ok"), u.get("appels_ok", 0)))
        s["todo_ai_requests_total"].append(((modele, voie, commande, "error"), u.get("appels_echec", 0)))
        for champ, genre in TYPES_JETONS.items():
            s["todo_ai_tokens_total"].append(((modele, voie, genre), u.get(champ, 0)))
        s["todo_ai_request_duration_seconds_total"].append(((modele, voie), u.get("duree", 0)))
        s["todo_ai_retries_total"].append(((modele, voie), u.get("essais", 0)))
    for raison, n in sorted((ia.get("echecs") or {}).items()):
        s["todo_ai_failures_total"].append(((raison,), n))
    for voie, quand in sorted((ia.get("dernier_appel") or {}).items()):
        if quand is not None:
            s["todo_ai_last_call_time_seconds"].append(((voie,), quand))
    s["todo_ai_month_tokens"].append(((), ia.get("jetons_du_mois") or 0))
    s["todo_ai_monthly_token_budget"].append(((), ia.get("budget") or 0))
    return {nom: _additionner(nom, valeurs) for nom, valeurs in s.items()}


def _additionner(nom, valeurs):
    """Une série par jeu d'étiquettes : plusieurs commandes d'un même modèle et d'une même voie sont additionnées (jetons,
    durées, tentatives n'ont pas d'étiquette `command`)."""
    total = {}
    for cle, v in valeurs:
        total[cle] = total.get(cle, 0) + v
    return list(total.items())


class Cache:
    """Les lignes des métriques métier pour /api/v1/metrics : `lire()` (le sous-processus `todo report metrics`) au plus une
    fois toutes les `duree` secondes, sous un verrou (deux lectures simultanées n'en lancent qu'un). Une lecture en échec
    ne rend que `todo_business_metrics_up 0` : des chiffres périmés passeraient pour frais."""

    def __init__(self, lire, duree=30, horloge=time.monotonic):
        import threading
        self.lire, self.duree, self.horloge = lire, duree, horloge
        self._verrou = threading.Lock()
        self._quand, self._lignes, self._ok, self._mesure = None, [], 0, 0.0

    def __call__(self):
        with self._verrou:
            maintenant = self.horloge()
            if self._quand is None or maintenant - self._quand >= self.duree:
                debut = time.perf_counter()
                try:
                    self._lignes, self._ok = rendre_familles(FAMILLES, series(self.lire())), 1
                except Exception:
                    self._lignes, self._ok = [], 0
                self._mesure, self._quand = time.perf_counter() - debut, maintenant
            etat = rendre_familles(
                (("todo_business_metrics_up", "gauge", "Dernière lecture des métriques métier réussie (1) ou non (0)", ()),
                 ("todo_business_metrics_duration_seconds", "gauge", "Durée de la dernière lecture des métriques métier", ())),
                {"todo_business_metrics_up": [((), self._ok)],
                 "todo_business_metrics_duration_seconds": [((), round(self._mesure, 4))]})
            return [*self._lignes, *etat]


def texte_prometheus(donnees):
    lignes = rendre_familles(FAMILLES, series(donnees))
    return "\n".join(lignes) + "\n" if lignes else ""


# ---------------------------------------------------------------------------------------------- todo report metrics
def _heures(minutes):
    return temps.lisible(minutes) if minutes else "—"


def rapport(fmt="text", pager=True):
    from .rapports import _en_json, _pied, _sortie, _titre
    donnees = collecter()
    if fmt == "json":
        _en_json(donnees)
        return
    if fmt == "prometheus":
        print(texte_prometheus(donnees), end="")
        return
    from .etat_systeme import octets
    pale, raz = couleurs.CLR_DIM, couleurs.CLR_RESET
    entetes = ("PROJET", "À_FAIRE", "EN_COURS", "SUSPENDUES", "TERMINÉES", "ANNULÉES", "EN_RETARD", "BOÎTE", "ESTIMÉ_MIN",
               "RESTE_MIN", "PASSÉ_MIN")
    rangees, texte = [], [_titre("📈 MÉTRIQUES (ce que Prometheus collecte)")]
    texte.append(f"  {pale}{'Projet':<16}{'À faire':>8}{'Cours':>7}{'Susp.':>7}{'Term.':>7}{'Ann.':>6}{'Retard':>8}"
                 f"{'Boîte':>7}{'Estimé':>9}{'Reste':>9}{'Passé':>9}{raz}")
    for p in donnees["projets"]:
        if not p["lu"]:
            texte.append(f"  {p['projet']:<16}{couleurs.CLR_DEL}illisible ou verrouillé{raz}")
            continue
        t = p["taches"]
        n = {e: t["etats"][e]["list"] + t["etats"][e]["archive"] for e in etats.ETATS}
        texte.append(f"  {p['projet'][:15]:<16}{n['todo']:>8}{n['doing']:>7}{n['paused']:>7}{n['done']:>7}{n['cancelled']:>6}"
                     f"{t['en_retard']:>8}{t['boite']:>7}{_heures(t['estimation']):>9}{_heures(t['reste']):>9}"
                     f"{_heures(t['passe']):>9}")
        rangees.append([p["projet"], *(str(n[e]) for e in etats.ETATS), str(t["en_retard"]), str(t["boite"]),
                        str(t["estimation"]), str(t["reste"]), str(t["passe"])])
    ia = donnees["ia"]
    budget = f" / {ia['budget']:,}".replace(",", " ") if ia["budget"] else ""
    s = donnees["stockage"]
    texte += _pied(f"place libre : {octets(s['libre'])}" if s["libre"] is not None else "place libre inconnue",
                   f"CouchDB : {len(donnees['couchdb'])} projet(s) suivi(s)" if donnees["couchdb"] else "CouchDB non activé",
                   f"IA ce mois : {ia['jetons_du_mois']:,}{budget} jetons".replace(",", " "),
                   f"lu en {donnees['duree']} s")
    _sortie(fmt, entetes, rangees, "Aucun projet.", texte, pager)
