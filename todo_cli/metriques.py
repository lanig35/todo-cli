"""Métriques au format d'exposition texte de Prometheus (4.75.0) : `GET /api/v1/metrics` de `todo serve`.

Écrit à la main, sans bibliothèque (choix du 2026-12-21, comme le client MQTT) : trois sortes de métriques suffisent.

  - Compteur  : ne fait que croître (requêtes, échecs) ; repart de zéro au redémarrage du serveur, ce que `rate()` et
                `increase()` de Prometheus savent gérer ;
  - Jauge     : une valeur qui monte et descend (requêtes en cours, flux ouverts), ou calculée à la lecture ;
  - Histogramme : des durées rangées dans des seaux cumulés (`_bucket{le="…"}`, `+Inf`), avec `_sum` et `_count`.

Format (version 0.0.4) : pour chaque métrique, `# HELP nom texte` et `# TYPE nom genre`, puis une ligne par série
`nom{etiquette="valeur",…} nombre`. Dans les valeurs d'étiquettes, `\\`, `"` et le saut de ligne sont échappés ; dans
l'aide, `\\` et le saut de ligne. Les étiquettes sont TOUJOURS en nombre borné (méthode, modèle de route, code HTTP,
raison) : jamais un identifiant de tâche, un titre ni une adresse.

Tout est sûr entre fils (un verrou par métrique) : gunicorn tourne avec un seul processus et plusieurs fils
(`docs/deploiement.md`), donc des compteurs en mémoire suffisent.
"""
import math
import platform
import threading
import time

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
SEUILS_HTTP = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
SEUILS_CLI = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)
SEUILS_VERROU = (0.001, 0.01, 0.05, 0.1, 0.5, 1.0, 5.0, 30.0)


def _nombre(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if math.isinf(v):
        return "+Inf" if v > 0 else "-Inf"
    if math.isnan(v):
        return "NaN"
    return repr(float(v))


def echapper_etiquette(valeur):
    return str(valeur).replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n")


def echapper_aide(texte):
    return str(texte).replace("\\", "\\\\").replace("\n", "\\n")


def _etiquettes(noms, valeurs, extra=()):
    paires = [*zip(noms, valeurs, strict=True), *extra]
    if not paires:
        return ""
    return "{" + ",".join(f'{n}="{echapper_etiquette(v)}"' for n, v in paires) + "}"


class _Metrique:
    genre = "untyped"

    def __init__(self, nom, aide, etiquettes=()):
        self.nom, self.aide, self.etiquettes = nom, aide, tuple(etiquettes)
        self._verrou = threading.Lock()
        self._series = {}

    def _cle(self, valeurs):
        if len(valeurs) != len(self.etiquettes):
            raise ValueError(f"{self.nom} : {len(self.etiquettes)} étiquette(s) attendue(s), {len(valeurs)} reçue(s)")
        return tuple(str(v) for v in valeurs)

    def entete(self):
        return [f"# HELP {self.nom} {echapper_aide(self.aide)}", f"# TYPE {self.nom} {self.genre}"]


class Compteur(_Metrique):
    genre = "counter"

    def inc(self, *valeurs, n=1):
        if n < 0:
            raise ValueError("un compteur ne diminue jamais")
        cle = self._cle(valeurs)
        with self._verrou:
            self._series[cle] = self._series.get(cle, 0) + n

    def valeur(self, *valeurs):
        return self._series.get(self._cle(valeurs), 0)

    def lignes(self):
        with self._verrou:
            series = sorted(self._series.items())
        return [*self.entete(), *(f"{self.nom}{_etiquettes(self.etiquettes, cle)} {_nombre(v)}" for cle, v in series)]


class Jauge(_Metrique):
    genre = "gauge"

    def __init__(self, nom, aide, etiquettes=(), fonction=None):
        super().__init__(nom, aide, etiquettes)
        self.fonction = fonction                      # sans étiquette : valeur calculée à chaque lecture

    def set(self, valeur, *valeurs):
        with self._verrou:
            self._series[self._cle(valeurs)] = valeur

    def inc(self, *valeurs, n=1):
        cle = self._cle(valeurs)
        with self._verrou:
            self._series[cle] = self._series.get(cle, 0) + n

    def dec(self, *valeurs, n=1):
        self.inc(*valeurs, n=-n)

    def valeur(self, *valeurs):
        return self._series.get(self._cle(valeurs), 0)

    def lignes(self):
        if self.fonction is not None:
            try:
                valeur = self.fonction()
            except Exception:                         # une jauge calculée en panne ne doit pas casser toute la page
                return []
            return [] if valeur is None else [*self.entete(), f"{self.nom} {_nombre(valeur)}"]
        with self._verrou:
            series = sorted(self._series.items())
        return [*self.entete(), *(f"{self.nom}{_etiquettes(self.etiquettes, cle)} {_nombre(v)}" for cle, v in series)]


class Histogramme(_Metrique):
    genre = "histogram"

    def __init__(self, nom, aide, etiquettes=(), seuils=SEUILS_HTTP):
        if "le" in etiquettes:
            raise ValueError("l'étiquette « le » est réservée aux seaux")
        super().__init__(nom, aide, etiquettes)
        self.seuils = tuple(sorted(float(s) for s in seuils))

    def observe(self, valeur, *valeurs):
        cle = self._cle(valeurs)
        with self._verrou:
            serie = self._series.setdefault(cle, {"seaux": [0] * len(self.seuils), "somme": 0.0, "nombre": 0})
            for i, seuil in enumerate(self.seuils):
                if valeur <= seuil:
                    serie["seaux"][i] += 1                # rangée dans son seau ; le cumul est fait à l'affichage
                    break
            serie["somme"] += valeur
            serie["nombre"] += 1

    def lignes(self):
        with self._verrou:
            series = sorted((cle, {"seaux": list(s["seaux"]), "somme": s["somme"], "nombre": s["nombre"]})
                            for cle, s in self._series.items())
        lignes = self.entete()
        for cle, s in series:
            cumul = 0
            for seuil, n in zip(self.seuils, s["seaux"], strict=True):
                cumul += n
                lignes.append(f"{self.nom}_bucket{_etiquettes(self.etiquettes, cle, [('le', _nombre(seuil))])} {cumul}")
            lignes.append(f"{self.nom}_bucket{_etiquettes(self.etiquettes, cle, [('le', '+Inf')])} {s['nombre']}")
            lignes.append(f"{self.nom}_sum{_etiquettes(self.etiquettes, cle)} {_nombre(s['somme'])}")
            lignes.append(f"{self.nom}_count{_etiquettes(self.etiquettes, cle)} {s['nombre']}")
        return lignes


class Registre:
    """Les métriques d'un processus, rendues dans l'ordre de leur création."""

    def __init__(self):
        self._metriques = {}

    def _ajouter(self, m):
        if m.nom in self._metriques:
            raise ValueError(f"métrique déjà déclarée : {m.nom}")
        self._metriques[m.nom] = m
        return m

    def compteur(self, nom, aide, etiquettes=()):
        return self._ajouter(Compteur(nom, aide, etiquettes))

    def jauge(self, nom, aide, etiquettes=(), fonction=None):
        return self._ajouter(Jauge(nom, aide, etiquettes, fonction))

    def histogramme(self, nom, aide, etiquettes=(), seuils=SEUILS_HTTP):
        return self._ajouter(Histogramme(nom, aide, etiquettes, seuils))

    def __getitem__(self, nom):
        return self._metriques[nom]

    def rendre(self):
        lignes = []
        for m in self._metriques.values():
            lignes += m.lignes()
        return "\n".join(lignes) + "\n"


def rendre_familles(familles, series):
    """Familles calculées à la lecture : `familles` = [(nom, genre, aide, étiquettes)], `series` = {nom: [(valeurs, v)]}.
    Une famille sans série n'est pas écrite."""
    lignes = []
    for nom, genre, aide, etiquettes in familles:
        valeurs = series.get(nom) or []
        if not valeurs:
            continue
        lignes += [f"# HELP {nom} {echapper_aide(aide)}", f"# TYPE {nom} {genre}"]
        lignes += [f"{nom}{_etiquettes(etiquettes, cle)} {_nombre(v)}" for cle, v in valeurs]
    return lignes


FAMILLES_CONNECTEURS = (
    ("todo_connector_enabled", "gauge", "Écouteur attendu par les réglages (1) ou non (0)", ("connector",)),
    ("todo_connector_up", "gauge", "Écouteur en marche (1) ou arrêté proprement (0)", ("connector",)),
    ("todo_connector_connected", "gauge", "Écouteur connecté à son broker (1) ou non (0)", ("connector",)),
    ("todo_connector_start_time_seconds", "gauge", "Dernier démarrage de l'écouteur (secondes depuis l'époque Unix)", ("connector",)),
    ("todo_connector_heartbeat_time_seconds", "gauge", "Dernier signe de vie de l'écouteur (secondes depuis l'époque Unix)",
     ("connector",)),
    ("todo_connector_stop_time_seconds", "gauge", "Dernier arrêt propre de l'écouteur (secondes depuis l'époque Unix)",
     ("connector",)),
    ("todo_connector_events_total", "counter", "Événements des écouteurs (ceux de leur journal --format json)",
     ("connector", "event")),
)


# ---------------------------------------------------------------------------------------------- métriques de `todo serve`
class MetriquesServeur:
    """Les métriques que `todo serve` tient en mémoire (HTTP, appels au CLI, verrou, authentification, flux, webhook entrant).

    Les écouteurs (todo_connector_*) sont lus dans leurs fichiers de compteurs à chaque lecture (voir compteurs.py) ; les
    métriques métier (projets, stockage, CouchDB, IA) viennent de `todo report metrics` (voir metriques_metier.py)."""

    def __init__(self, version, demarrage=None, adresses_bloquees=None, connecteurs=None, metier=None):
        self.connecteurs = connecteurs                # fonction → séries todo_connector_* (fichiers des écouteurs)
        self.metier = metier                          # fonction → lignes des métriques métier (todo report metrics, en cache)
        r = self.registre = Registre()
        info = r.jauge("todo_build_info", "Version de todo-cli et de Python (valeur toujours 1)", ("version", "python"))
        info.set(1, version, platform.python_version())
        demarrage = demarrage or time.time()
        r.jauge("todo_process_start_time_seconds", "Démarrage du serveur (secondes depuis l'époque Unix)",
                fonction=lambda: demarrage)
        self.requetes = r.compteur("todo_http_requests_total", "Requêtes HTTP traitées", ("method", "route", "status"))
        self.durees = r.histogramme("todo_http_request_duration_seconds", "Durée des requêtes HTTP", ("method", "route"), SEUILS_HTTP)
        self.en_cours = r.jauge("todo_http_requests_in_flight", "Requêtes HTTP en cours de traitement")
        self.en_cours.set(0)
        self.refus = r.compteur("todo_auth_failures_total", "Authentifications refusées",
                                ("reason",))                 # unauthorized, read_only_token, too_many_attempts, web_login
        self.blocages = r.compteur("todo_login_blocked_total", "Adresses qui ont atteint [redis] login_limit")
        self.blocages.inc(n=0)
        if adresses_bloquees is not None:
            r.jauge("todo_login_blocked_addresses", "Adresses bloquées en ce moment (todo:login:* dans Redis)",
                    fonction=adresses_bloquees)
        self.flux = r.jauge("todo_changes_feeds_open", "Flux de changements ouverts", ("kind",))
        self.flux_refuses = r.compteur("todo_changes_feeds_rejected_total", "Flux de changements refusés (503 too_many_feeds)", ("kind",))
        for genre in ("longpoll", "eventsource"):
            self.flux.set(0, genre)
        self.appels = r.histogramme("todo_cli_duration_seconds", "Durée des appels au CLI (sous-processus)", ("command", "mode"),
                                    SEUILS_CLI)
        self.echecs = r.compteur("todo_cli_failures_total", "Appels au CLI en échec, par raison (codes de l'API)", ("reason",))
        self.attente = r.histogramme("todo_write_lock_wait_seconds", "Attente du verrou d'écriture du serveur", (), SEUILS_VERROU)
        self.webhooks = r.compteur("todo_webhook_in_total", "Éléments reçus par le webhook entrant", ("source", "result"))

    def rendre(self):
        texte = self.registre.rendre()
        if self.connecteurs is not None:
            try:
                lignes = rendre_familles(FAMILLES_CONNECTEURS, self.connecteurs())
            except Exception:                         # fichiers ou réglages illisibles : le reste de la page passe quand même
                lignes = []
            if lignes:
                texte += "\n".join(lignes) + "\n"
        if self.metier is not None:
            lignes = self.metier()
            if lignes:
                texte += "\n".join(lignes) + "\n"
        return texte


class VerrouEcriture:
    """Le verrou d'écriture du serveur (`with moteur.ecriture:`), qui mesure l'attente et marque le fil « en écriture »
    (les appels au CLI faits sous ce verrou sont comptés en `mode="write"`)."""

    def __init__(self, contexte, attente=None):
        self._verrou = threading.Lock()
        self._contexte = contexte
        self.attente = attente                            # fonction(secondes), ou None

    def __enter__(self):
        debut = time.perf_counter()
        self._verrou.acquire()
        if self.attente is not None:
            self.attente(time.perf_counter() - debut)
        self._contexte.en_ecriture = True
        return self

    def __exit__(self, *exc):
        self._contexte.en_ecriture = False
        self._verrou.release()
        return False

    def acquire(self, *args, **kwargs):
        return self._verrou.acquire(*args, **kwargs)

    def release(self):
        self._verrou.release()

    def locked(self):
        return self._verrou.locked()
