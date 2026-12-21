"""Journal des actions et des erreurs, lisible avec `journalctl -t todo`.

Destinations (réglage [log] target) :
  journal   journald : champs structurés si le module `systemd` (paquet python3-systemd) est présent,
            sinon via le socket syslog (/dev/log), que journald écoute
  file      fichier tournant (~/.local/state/todo/todo.log)
  auto      journal si disponible, sinon fichier (défaut) ; off : rien

Format du fichier (réglage [log] format, 4.78.0) : `text` (défaut, une ligne lisible) ou `json` (une ligne JSON par
message, pour Grafana Alloy / Loki : `loki.source.file` puis `stage.json`). Clés : `ts` (ISO 8601 avec fuseau, en
millisecondes), `level`, `pid`, `command`, `event`, puis les champs du message avec leur type (nombres, listes
d'identifiants) et `trace` pour une exception. journald a déjà ses champs structurés (TODO_COMMAND, TODO_EVENT…) : le
réglage n'y change rien.

Principes :
  - jamais bloquant : si le journal est injoignable, la commande se déroule normalement ;
  - discret : par défaut, ni titres ni descriptions, seulement des identifiants ;
  - les lectures (list, show, stats…) ne sont tracées qu'au niveau debug ; remind, lancée à chaque
    ouverture du terminal, ne produit donc rien en usage normal ;
  - le logger n'est construit qu'à la première émission : une commande qui n'écrit rien ne paie rien.

Une commande produit au plus : un message par refus ou erreur (WARNING, `echec`), un message de
synthèse quand elle a modifié quelque chose (INFO), un message si elle sort en erreur (WARNING).
"""
import json
import os
import re
import stat
import sys
import traceback
from . import reglages

_NIVEAUX = {"debug": 10, "info": 20, "warning": 30, "error": 40, "critical": 50}
_MAX_IDS = 20   # au-delà, on indique seulement le nombre (seed, archive de masse…)

_etat = {}


def _remettre_a_zero():
    _etat.clear()
    _etat.update(commande=None, ids=[], ids_complets=[], titres=[], raisons=[], champs={}, modifie=False, echecs=0,
                 niveau=None, titres_actifs=False, logger=None, avertissements_emis=False, projet=None)


_remettre_a_zero()


# --------------------------------------------------------------------------- configuration
def initialiser():
    """Lit les réglages [log] (sans rien ouvrir) ; l'option --log-level s'ajoute ensuite avec `regler_niveau`."""
    _etat["niveau"] = reglages.obtenir("log", "level")
    _etat["titres_actifs"] = reglages.obtenir("log", "titles")


def desactiver():
    """Coupe tout le journal (complétion du shell : appuyer sur Tab ne doit rien écrire dans les logs)."""
    _etat["niveau"] = "off"
    _etat["avertissements_emis"] = True


def regler_niveau(niveau_cli):
    """Applique --log-level (priorité sur la variable d'environnement et le fichier)."""
    if niveau_cli is not None:
        _etat["niveau"] = niveau_cli


def definir_commande(nom):
    _etat["commande"] = nom


def _numerique(niveau):
    return {"off": 100}.get(niveau, _NIVEAUX.get(niveau, 20))


# --------------------------------------------------------------------------- destinations
def _handler_journald():
    """Handler journald : python-systemd (champs structurés) sinon socket syslog ; None si indisponible."""
    try:
        from systemd.journal import JournalHandler   # paquet python3-systemd, facultatif
        return JournalHandler(SYSLOG_IDENTIFIER="todo")
    except Exception:
        pass
    import logging
    import logging.handlers
    socket_syslog = reglages.obtenir("log", "socket")
    try:
        if not stat.S_ISSOCK(os.stat(socket_syslog).st_mode):
            return None
        h = logging.handlers.SysLogHandler(address=socket_syslog, facility=logging.handlers.SysLogHandler.LOG_USER)
    except OSError:
        return None
    h.ident = f"todo[{os.getpid()}]: "     # journald en tire SYSLOG_IDENTIFIER=todo et _PID
    h.setFormatter(logging.Formatter("%(message)s"))
    return h


def _handler_fichier():
    import logging
    import logging.handlers
    chemin = reglages.obtenir("log", "file")
    try:
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        h = logging.handlers.RotatingFileHandler(chemin, maxBytes=512 * 1024, backupCount=3, encoding="utf-8")
    except OSError:
        return None
    if reglages.obtenir("log", "format") == "json":
        h.setFormatter(_format_json(logging))
    else:
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s todo[%(process)d]: %(message)s", "%Y-%m-%d %H:%M:%S"))
    return h


def _format_json(logging):
    """Une ligne JSON par message, sur une seule ligne (une trace garde ses sauts de ligne échappés)."""
    from datetime import datetime

    class FormatJSON(logging.Formatter):
        def format(self, record):
            ligne = {"ts": datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds"),
                     "level": record.levelname.lower(), "pid": record.process}
            ligne.update(getattr(record, "todo_json", None) or {"msg": record.getMessage()})
            return json.dumps(ligne, ensure_ascii=False, default=str)
    return FormatJSON()


def _logger():
    """Construit le logger à la première utilisation ; None si aucune destination n'est utilisable."""
    if _etat["logger"] is not None:
        return _etat["logger"] or None
    _etat["logger"] = False
    cible = reglages.obtenir("log", "target")
    if cible == "off":
        return None
    import logging
    logging.raiseExceptions = False          # un journal en panne ne doit jamais salir la sortie
    handler = None
    if cible in ("auto", "journal"):
        handler = _handler_journald()
        if handler is None and cible == "journal":
            print(" ⚠️  Journal système introuvable : repli sur le fichier de log.", file=sys.stderr)
    if handler is None:
        handler = _handler_fichier()
    if handler is None:
        return None
    logger = logging.Logger("todo", level=logging.DEBUG)   # filtré par nous, selon [log] level
    logger.addHandler(handler)
    _etat["logger"] = logger
    return logger


# --------------------------------------------------------------------------- émission
class _Brut(str):
    """Texte déjà formaté (JSON), à écrire tel quel, sans guillemets supplémentaires."""


def _texte(valeur):
    if isinstance(valeur, _Brut):
        return str(valeur)
    if isinstance(valeur, (list, tuple)):
        return ",".join(str(v) for v in valeur)
    texte = str(valeur)
    return json.dumps(texte, ensure_ascii=False) if (not texte or any(c in texte for c in ' "=\n')) else texte


def _valeur_json(valeur):
    """La valeur d'un champ pour le format JSON : son type gardé (nombre, liste), un texte déjà en JSON relu."""
    if isinstance(valeur, _Brut):
        try:
            return json.loads(valeur)
        except ValueError:
            return str(valeur)
    if isinstance(valeur, tuple):
        return list(valeur)
    if valeur is None or isinstance(valeur, (bool, int, float, str, list)):
        return valeur
    return str(valeur)


def _emettre(niveau, evenement, champs, trace=None):
    """Écrit un message si le niveau est retenu. N'échoue jamais."""
    try:
        if _numerique(niveau) < _numerique(_etat["niveau"] or "info"):
            return
        logger = _logger()
        if logger is None:
            return
        commande = _etat["commande"] or "todo"
        if _etat.get("projet"):
            champs = {**champs, "project": _etat["projet"]}
        morceaux = [commande] + ([evenement] if evenement else [])
        morceaux += [f"{k}={_texte(v)}" for k, v in champs.items() if v not in (None, "", [], ())]
        message = " ".join(morceaux) + (f"\n{trace}" if trace else "")
        retenus = {k: v for k, v in champs.items() if v not in (None, "", [], ())}
        extra = {"TODO_COMMAND": commande, "TODO_EVENT": evenement or "action"}
        extra.update({f"TODO_{k.upper()}": _texte(v) for k, v in retenus.items()})
        en_json = {"command": commande, "event": evenement or "action"}
        en_json.update({k: _valeur_json(v) for k, v in retenus.items() if k not in ("ts", "level", "pid")})
        if trace:
            en_json["trace"] = trace
        extra["todo_json"] = en_json
        logger.log(_NIVEAUX[niveau], message, extra=extra)
    except Exception:
        pass


def _emettre_avertissements_de_configuration():
    if _etat["avertissements_emis"]:
        return
    _etat["avertissements_emis"] = True
    for texte in reglages.AVERTISSEMENTS:
        _emettre("warning", "config", {"detail": texte})


def id_court(cle):
    """Identifiant abrégé (8 caractères) depuis une clé DBM (bytes) ou une chaîne."""
    if isinstance(cle, (bytes, bytearray)):
        cle = cle.decode("utf-8", "replace")
    return str(cle)[:8]


# --------------------------------------------------------------------------- API
def noter(ids=None, titres=None, modifie=False, **champs):
    """Retient des informations sur l'action en cours ; elles sont écrites par `terminer`.

    `modifie=True` signale qu'une modification a eu lieu : `terminer` écrira alors un message INFO.
    Les identifiants et titres s'accumulent ; les autres champs remplacent leur valeur précédente.
    """
    if ids:
        _etat["ids"].extend(id_court(i) for i in ids)
        _etat["ids_complets"].extend(i.decode("utf-8", "replace") if isinstance(i, (bytes, bytearray)) else str(i) for i in ids)
    if titres:
        _etat["titres"].extend(titres)
    if modifie:
        _etat["modifie"] = True
    _etat["champs"].update({k: v for k, v in champs.items() if v is not None})


def bilan():
    """Ce que la commande en cours a noté : commande, identifiants (abrégés), titres, modification faite ? (pour les hooks)."""
    return {"commande": _etat["commande"], "ids": list(_etat["ids"]), "ids_complets": list(_etat["ids_complets"]), "raisons": list(_etat["raisons"]), "echecs": _etat["echecs"], "champs": dict(_etat["champs"]), "titres": list(_etat["titres"]), "modifie": _etat["modifie"]}


def deboguer(evenement, **champs):
    """Évènement de mise au point (DEBUG) : écrit seulement avec `[log] level = debug` (durées des requêtes de `todo serve`)."""
    _emettre("debug", evenement, champs)


def informer(evenement, **champs):
    """Évènement d'information (INFO) hors bilan de commande."""
    _emettre("info", evenement, champs)


def avertir(evenement, **champs):
    """Avertissement hors refus d'utilisation (WARNING) : un hook qui échoue, par exemple."""
    _emettre("warning", evenement, champs)


def definir_projet(nom):
    """Projet visé par la commande : ajouté à chaque message du journal, sauf pour `default` (comme avant les projets)."""
    _etat["projet"] = nom if nom and nom != "default" else None


def titres_actifs():
    return _etat["titres_actifs"]


def activer_titres():
    """Fait figurer les titres dans le message de synthèse de cette commande (ex. `remove -m`)."""
    _etat["titres_actifs"] = True


def echec(raison, **champs):
    """Refus ou erreur d'utilisation (WARNING), au moment où le message d'erreur est affiché."""
    _etat["echecs"] += 1
    _etat["raisons"].append(raison)
    _emettre("warning", "refus", {"reason": raison, **champs})


def terminer(code=0):
    """Écrit le message de synthèse de la commande ; à appeler une fois, à la sortie."""
    try:
        _emettre_avertissements_de_configuration()
        if _etat["modifie"]:
            champs = {}
            ids = _etat["ids"]
            if len(ids) > _MAX_IDS:
                champs["ids"], champs["count"] = ids[:_MAX_IDS], len(ids)
            else:
                champs["ids"] = ids
            if _etat["titres_actifs"] and _etat["titres"]:
                champs["titres"] = _Brut(json.dumps(_etat["titres"][:_MAX_IDS], ensure_ascii=False))
            champs.update(_etat["champs"])
            client = os.environ.get("TODO_VIA", "").strip().lower()
            if client and re.match(r"^[a-z][a-z0-9_-]{0,19}$", client):
                champs["client"] = client                # écriture demandée par l'API pour ce client (X-Todo-Via, ex. mcp)
            champs["exit"] = code
            _emettre("info" if code == 0 else "warning", "", champs)
        elif code == 0:
            _emettre("debug", "", {"exit": code})
        if code != 0 and not _etat["echecs"] and not _etat["modifie"]:
            _emettre("warning", "sortie", {"exit": code})     # sortie en erreur sans refus détaillé avant
    except Exception:
        pass


def critique():
    """Exception inattendue (CRITICAL) avec sa trace complète ; à appeler dans un `except Exception`."""
    _emettre("critical", "exception",
             {"type": sys.exc_info()[0].__name__ if sys.exc_info()[0] else None},
             trace=traceback.format_exc().rstrip())
