"""Compteurs et signes de vie des écouteurs (`amqp consume`, `amqp ai-worker`, `redis listen`, `mqtt listen`).

Chaque écouteur tient un fichier <stockage>/compteurs/<connecteur>.json, sans aucun texte de tâche ni de message :

    {"version": 1, "connecteur": "amqp_consume",
     "evenements": {"created": 12, "rejected": 1, "disconnected": 2, …},   # ne font que croître (compteurs Prometheus)
     "demarrage": 1766330000.0, "battement": 1766330420.5, "arret": null,  # secondes depuis l'époque Unix
     "actif": true, "connecte": true, "pid": 4242, "machine": "pi4"}

- `evenements` compte les événements du journal de l'écouteur (ceux de `--format json`) ; les totaux restent d'un lancement
  à l'autre, Prometheus sait calculer des débits sur des compteurs qui ne repartent pas de zéro.
- `battement` est mis à jour au moins toutes les 30 s tant que la boucle de l'écouteur tourne : un écouteur planté ou figé
  arrête de battre, et l'alerte « écouteur silencieux » part quand son ancienneté dépasse 2 minutes.
- À l'arrêt propre (Ctrl+C, SIGTERM, `--count`, `--seconds`), `actif` passe à false et `arret` reçoit l'heure d'arrêt :
  le tableau de bord distingue « arrêté » de « planté ».

Le fichier est écrit sous verrou (fcntl), au plus toutes les 10 s quand des événements arrivent, toutes les 30 s sinon, et à
l'arrêt ; les événements en attente sont ajoutés à ceux du fichier (deux écouteurs du même genre sur une machine cumulent).
Une erreur d'écriture ne gêne jamais l'écouteur. `todo serve` lit ces fichiers pour GET /api/v1/metrics (métriques
todo_connector_*), avec `todo_connector_enabled` tiré des réglages : un connecteur activé dont l'écouteur n'a jamais été lancé
se voit aussi.
"""
import json
import os
import time

from . import config, journal, reglages

DOSSIER = "compteurs"
ECRITURE = 10                       # secondes entre deux écritures quand des événements arrivent
BATTEMENT = 30                      # secondes entre deux signes de vie sans événement
CONNECTEURS = ("amqp_consume", "amqp_ai_worker", "redis_listen", "mqtt_listen")


def chemin(connecteur):
    return os.path.join(config.dossier(), DOSSIER, f"{connecteur}.json")


def vide(connecteur):
    return {"version": 1, "connecteur": connecteur, "evenements": {}, "demarrage": None, "battement": None, "arret": None,
            "actif": False, "connecte": False, "pid": None, "machine": None}


def _nombre(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def lire(connecteur):
    """Le contenu du fichier d'un connecteur, None s'il n'existe pas ; les champs invalides sont remplacés par leur défaut."""
    try:
        with open(chemin(connecteur), encoding="utf-8") as f:
            brut = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        brut = {}
    donnees = vide(connecteur)
    if not isinstance(brut, dict):
        return donnees
    evenements = brut.get("evenements")
    if isinstance(evenements, dict):
        donnees["evenements"] = {str(k): v for k, v in evenements.items()
                                 if isinstance(v, int) and not isinstance(v, bool) and v >= 0}
    for cle in ("demarrage", "battement", "arret"):
        donnees[cle] = _nombre(brut.get(cle))
    for cle in ("actif", "connecte"):
        donnees[cle] = brut.get(cle) is True
    donnees["pid"] = brut.get("pid") if isinstance(brut.get("pid"), int) else None
    donnees["machine"] = brut.get("machine") if isinstance(brut.get("machine"), str) else None
    return donnees


class Suivi:
    """S'utilise à la place de la fonction `noter` d'un écouteur : chaque appel écrit la ligne de journal (si `noter` est
    donné), puis compte l'événement. La boucle appelle `battre()` à chaque tour (au moins toutes les quelques secondes),
    et `arreter()` à l'arrêt propre."""

    def __init__(self, connecteur, noter=None, horloge=time.time, monotone=time.monotonic):
        self.connecteur, self.noter = connecteur, noter
        self.horloge, self.monotone = horloge, monotone
        self.demarrage = horloge()
        self.connecte = False
        self._en_attente = {}
        self._ecrit = None                          # monotone de la dernière écriture (None : jamais écrit)
        self.arrete = False

    def __call__(self, evenement, texte, **champs):
        if self.noter is not None:
            self.noter(evenement, texte, **champs)
        self.compter(evenement)

    def compter(self, evenement, n=1):
        self._en_attente[evenement] = self._en_attente.get(evenement, 0) + n
        if evenement == "connected":
            self.connecte = True
        elif evenement == "disconnected":
            self.connecte = False
        if evenement == "stop":
            self.arreter()
        else:
            self.battre()

    def battre(self):
        """Écrit si c'est le moment : jamais encore écrit, événements en attente depuis 10 s, ou 30 s sans écriture."""
        if self.arrete:
            return
        maintenant = self.monotone()
        if self._ecrit is None or maintenant - self._ecrit >= BATTEMENT or (self._en_attente and maintenant - self._ecrit >= ECRITURE):
            self._ecrire(actif=True)

    def arreter(self):
        """Arrêt propre : écrit les derniers événements, actif = false et l'heure d'arrêt. Sans effet la deuxième fois."""
        if not self.arrete:
            self.arrete = True
            self.connecte = False
            self._ecrire(actif=False)

    def _ecrire(self, actif):
        import fcntl
        import socket
        self._ecrit = self.monotone()
        fichier = chemin(self.connecteur)
        maintenant = self.horloge()
        try:
            os.makedirs(os.path.dirname(fichier), exist_ok=True)
            with open(fichier + ".lock", "a") as verrou:
                fcntl.flock(verrou, fcntl.LOCK_EX)
                donnees = lire(self.connecteur) or vide(self.connecteur)
                for evenement, n in self._en_attente.items():
                    donnees["evenements"][evenement] = donnees["evenements"].get(evenement, 0) + n
                donnees.update(demarrage=self.demarrage, battement=maintenant, arret=None if actif else maintenant,
                               actif=actif, connecte=self.connecte and actif, pid=os.getpid(),
                               machine=socket.gethostname().split(".")[0])
                temporaire = fichier + ".tmp"
                with open(temporaire, "w", encoding="utf-8") as f:
                    json.dump(donnees, f, ensure_ascii=False, indent=1, sort_keys=True)
                os.replace(temporaire, fichier)
            self._en_attente = {}
        except OSError as e:                        # les événements restent en attente : ils partiront à l'écriture suivante
            journal.avertir("connector_counters", detail=f"{self.connecteur} : {e}")


def battre(noter):
    """Signe de vie depuis une boucle d'écouteur ; sans effet si `noter` n'est pas un Suivi (tests, autres appelants)."""
    f = getattr(noter, "battre", None)
    if f is not None:
        f()


def dormir(noter, secondes):
    """time.sleep(secondes) par tranches de 5 s, avec un signe de vie entre deux : un écouteur qui attend de se reconnecter
    (jusqu'à 300 s) reste vivant, et `todo_connector_connected` à 0 dit qu'il n'est pas connecté."""
    reste = max(0.0, float(secondes))
    while reste > 0:
        tranche = min(reste, 5.0)
        time.sleep(tranche)
        reste -= tranche
        battre(noter)


# ------------------------------------------------------------------------------------------------ lecture pour /metrics
def actives():
    """Les écouteurs que les réglages attendent : {connecteur: 0 ou 1}. `amqp_ai_worker` n'y figure pas : il tourne souvent
    sur une autre machine, son absence se voit au nombre de consommateurs de la file <préfixe>.ia (côté RabbitMQ)."""
    r = reglages.obtenir
    return {"amqp_consume": int(bool(r("amqp", "enabled"))),
            "redis_listen": int(bool(r("redis", "enabled"))),
            "mqtt_listen": int(bool(r("mqtt", "host")) and bool(r("mqtt", "enabled")))}


def presents():
    """Les fichiers de compteurs présents : {connecteur: données}."""
    resultat = {}
    for connecteur in CONNECTEURS:
        donnees = lire(connecteur)
        if donnees is not None:
            resultat[connecteur] = donnees
    return resultat


def series():
    """Les séries Prometheus des écouteurs : {nom de métrique: [(valeurs d'étiquettes, valeur), …]}."""
    s = {"todo_connector_enabled": [((c,), v) for c, v in sorted(actives().items())],
         "todo_connector_up": [], "todo_connector_connected": [], "todo_connector_start_time_seconds": [],
         "todo_connector_heartbeat_time_seconds": [], "todo_connector_stop_time_seconds": [], "todo_connector_events_total": []}
    for c, d in sorted(presents().items()):
        s["todo_connector_up"].append(((c,), int(d["actif"])))
        s["todo_connector_connected"].append(((c,), int(d["connecte"])))
        for cle, nom in (("demarrage", "todo_connector_start_time_seconds"), ("battement", "todo_connector_heartbeat_time_seconds"),
                         ("arret", "todo_connector_stop_time_seconds")):
            if d[cle] is not None:
                s[nom].append(((c,), d[cle]))
        for evenement, n in sorted(d["evenements"].items()):
            s["todo_connector_events_total"].append(((c, evenement), n))
    return s
