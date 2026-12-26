"""Client Python de l'API REST de todo-cli (`todo serve`), au-dessus de `requests` (dépendance optionnelle : extra `tui`).

Utilisé par la TUI (`todo tui`) ; utilisable seul :

    from todo_cli.client import Client
    c = Client("http://127.0.0.1:8765", jeton)
    tache, etag = c.ajouter({"titre": "Appeler Paul", "priorite": "high"})
    c.action(tache["id"], "done", etag=etag)
"""
import json
import re
import os

PREFIXE = "/api/v1"


class ErreurClient(Exception):
    """Échec d'un appel : `statut` HTTP (0 = serveur injoignable), `code` de l'API, `message` lisible, `etag` courant (412)."""

    def __init__(self, statut, code, message, etag=None):
        super().__init__(message)
        self.statut, self.code, self.message, self.etag = statut, code, message, etag

    @property
    def conflit(self):
        return self.statut == 412


def importer_requests():
    try:
        import requests
    except ImportError:
        raise RuntimeError("le module « requests » est requis : pip install requests (ou pip install 'todo-cli[tui]')") from None
    return requests


class Client:
    def __init__(self, url, jeton, delai=15, session=None):
        if not jeton:
            raise ValueError("jeton manquant")
        if not re.match(r"^https?://[^/\s]+", url or ""):
            raise ValueError(f"adresse du serveur invalide : {url!r} (elle doit commencer par http:// ou https://, "
                             f"par exemple http://192.168.1.5:8765)")
        self.requests = importer_requests()
        self.base = url.rstrip("/") + PREFIXE
        self.delai = delai
        self.session = session or self.requests.Session()
        self.session.headers["Authorization"] = f"Bearer {jeton}"
        self.session.headers["Accept"] = "application/json"
        self.acces = None                                    # « full » ou « read » : niveau du jeton, d'après X-Todo-Access (4.84.0)

    # ------------------------------------------------------------------ bas niveau
    def _appel(self, methode, chemin, projet=None, params=None, corps=None, etag=None, delai=None):
        """Retourne (JSON, en-têtes) ou lève ErreurClient."""
        parametres = dict(params or {})
        if projet:
            parametres["project"] = projet
        entetes = {"If-Match": etag} if etag else {}
        try:
            r = self.session.request(methode, self.base + chemin, params=parametres, json=corps, headers=entetes,
                                     timeout=delai or self.delai)
        except self.requests.exceptions.Timeout:
            raise ErreurClient(0, "timeout", "le serveur ne répond pas (délai dépassé)") from None
        except (self.requests.exceptions.InvalidURL, self.requests.exceptions.InvalidSchema, self.requests.exceptions.MissingSchema) as e:
            raise ErreurClient(0, "invalid_url", f"adresse du serveur invalide ({type(e).__name__}) : elle doit commencer par http:// ou https://") from None
        except self.requests.exceptions.RequestException as e:
            raise ErreurClient(0, "unreachable", f"serveur injoignable : {type(e).__name__}") from None
        try:
            donnees = r.json()
        except ValueError:
            donnees = None
        if r.status_code >= 400:
            erreur = (donnees or {}).get("error", {}) if isinstance(donnees, dict) else {}
            raise ErreurClient(r.status_code, erreur.get("code", "http_error"),
                               erreur.get("message") or f"erreur HTTP {r.status_code}", r.headers.get("ETag"))
        self.acces = r.headers.get("X-Todo-Access") or self.acces
        return donnees, r.headers

    @property
    def lecture_seule(self):
        """Vrai si le serveur a dit que ce jeton ne permet que la lecture (inconnu tant qu'aucune lecture n'a réussi)."""
        return self.acces == "read"

    # ------------------------------------------------------------------ lecture
    def sante(self):
        return self._appel("GET", "/health")[0]

    def projets(self):
        return self._appel("GET", "/projects")[0]

    def taches(self, projet=None, **filtres):
        return self._appel("GET", "/tasks", projet, {k: v for k, v in filtres.items() if v not in (None, "")})[0]["tasks"]

    def taches_page(self, projet=None, **filtres):
        """(tâches de la tranche demandée, total des tâches correspondant aux filtres)."""
        d = self._appel("GET", "/tasks", projet, {k: v for k, v in filtres.items() if v not in (None, "")})[0]
        return d["tasks"], d.get("total", len(d["tasks"]))

    def archive_page(self, projet=None, **filtres):
        """(tâches archivées de la tranche demandée, total) : `limit` et `start`."""
        d = self._appel("GET", "/archive", projet, {k: v for k, v in filtres.items() if v not in (None, "")})[0]
        return d["tasks"], d.get("total", len(d["tasks"]))

    def changements(self, depuis=0, projet=None, **options):
        """Journal des changements : `{"results": [...], "last_seq": N}` (options : limit, include_docs, tag, status, prio).

        Lève ErreurClient (statut 410) si `depuis` n'est plus couvert par le journal : relire alors toutes les tâches.
        """
        return self._appel("GET", "/changes", projet, {"since": depuis, **{k: v for k, v in options.items() if v not in (None, "")}})[0]

    def tombes(self, projet=None):
        """Tombes des tâches supprimées : `{identifiant: {rev, origine, maj, supprimee}}` (synchronisation)."""
        return self._appel("GET", "/tombstones", projet)[0]["tombstones"]

    def pousser(self, projet, corps, creer_projet=False, simulation=False):
        """Envoie à la référence des tâches et des tombes (`{"tasks": [{"task", "base"}], "tombstones": {}}`) ; elle arbitre et
        répond par un bilan (`resultats` par identifiant). `creer_projet` : crée le projet s'il n'existe pas."""
        params = {k: "true" for k, v in (("create_project", creer_projet), ("dry_run", simulation)) if v}
        return self._appel("POST", "/sync/push", projet, params, corps=corps, delai=max(self.delai, 60))[0]

    def attendre_changements(self, depuis, projet=None, timeout=25, **options):
        """Long polling : attend jusqu'à `timeout` secondes un changement après `depuis` (liste vide à l'expiration).

        Même résultat que `changements` ; rappeler avec `last_seq` pour continuer. Une erreur 503 (`too_many_feeds`) invite à réessayer plus tard.
        """
        params = {"since": depuis, "feed": "longpoll", "timeout": timeout, **{k: v for k, v in options.items() if v not in (None, "")}}
        return self._appel("GET", "/changes", projet, params, delai=timeout + max(self.delai, 10))[0]

    def suivre_changements(self, depuis="now", projet=None, silence=45, arret=None, **options):
        """Générateur : une entrée du journal par changement, en continu (flux SSE `GET /changes?feed=eventsource`).

        Se reconnecte seul après une coupure en reprenant à la dernière séquence reçue (`Last-Event-ID`). `depuis` : numéro ou
        `now`. `silence` : secondes sans aucun message (même de maintien) avant de considérer la connexion morte.
        `arret` : un threading.Event ; une fois levé, le générateur se termine au prochain message reçu (au plus un message de maintien plus tard).
        Lève ErreurClient si le serveur refuse (401, 410 journal trop ancien, 503 trop de flux…) ; fermer le générateur coupe la connexion.
        """
        import time
        derniere = self.changements("now", projet)["last_seq"] if depuis == "now" else depuis      # numéro fixe : rien de perdu à la reconnexion
        while arret is None or not arret.is_set():
            params = {"since": derniere, "feed": "eventsource", **{k: v for k, v in options.items() if v not in (None, "")}}
            if projet:
                params["project"] = projet
            try:
                r = self.session.get(self.base + "/changes", params=params, stream=True, timeout=(self.delai, silence),
                                     headers={"Accept": "text/event-stream"})
            except self.requests.exceptions.RequestException:
                time.sleep(3)
                continue
            try:
                if r.status_code >= 400:
                    try:
                        erreur = r.json().get("error", {})
                    except ValueError:
                        erreur = {}
                    raise ErreurClient(r.status_code, erreur.get("code", "http_error"), erreur.get("message") or f"erreur HTTP {r.status_code}")
                evenement, donnees = "message", []
                try:
                    for ligne in r.iter_lines(decode_unicode=True):
                        if arret is not None and arret.is_set():
                            return
                        if ligne is None:
                            continue
                        if ligne == "":
                            if donnees:
                                charge = json.loads("\n".join(donnees))
                                if evenement == "change":
                                    derniere = charge["seq"]
                                    yield charge
                                elif evenement in ("gone", "error"):
                                    raise ErreurClient(410 if evenement == "gone" else 500, charge.get("code", evenement), charge.get("message", evenement))
                            evenement, donnees = "message", []
                        elif ligne.startswith("event:"):
                            evenement = ligne[6:].strip()
                        elif ligne.startswith("data:"):
                            donnees.append(ligne[5:].lstrip())
                except self.requests.exceptions.RequestException:
                    pass                                      # coupure ou silence trop long : on se reconnecte
            finally:
                r.close()
            time.sleep(1)

    def tache(self, id_, projet=None):
        """(tâche, etag)."""
        donnees, h = self._appel("GET", f"/tasks/{id_}", projet)
        return donnees, h.get("ETag")

    def historique(self, id_, projet=None, version=None):
        """Versions d'une tâche (`{"id", "versions": [...]}`) ou, avec `version`, le contenu de celle-ci (`{"n", "date", "tache", ...}`)."""
        return self._appel("GET", f"/tasks/{id_}/history", projet, {"version": version} if version else None)[0]

    def agenda(self, projet=None, jours=7):
        return self._appel("GET", "/agenda", projet, {"days": jours})[0]

    def stats(self, projet=None):
        return self._appel("GET", "/stats", projet)[0]

    def vues(self, projet=None):
        return self._appel("GET", "/views", projet)[0].get("vues", [])

    def vue(self, nom, projet=None):
        return self._appel("GET", f"/views/{nom}", projet)[0]["result"]

    def boite(self, projet=None):
        """Tâches à trier (boîte `inbox`), la plus ancienne d'abord."""
        return self._appel("GET", "/inbox", projet)[0]["tasks"]

    # ------------------------------------------------------------------ écriture : (tâche | None, etag | None)
    @staticmethod
    def _tache_ecrite(donnees, h):
        taches = (donnees or {}).get("tasks") or []
        return (taches[0] if taches else None), h.get("ETag")

    def ajouter(self, champs, projet=None):
        return self._tache_ecrite(*self._appel("POST", "/tasks", projet, corps=champs))

    def capturer(self, texte, projet=None, saisie_rapide=True, doublons=False):
        """Capture : une ligne = une tâche (ligne indentée = description). Retourne la liste des tâches créées (vide si doublons)."""
        corps = {"texte": texte, "saisie_rapide": saisie_rapide, "doublons": doublons}
        return (self._appel("POST", "/inbox", projet, corps=corps)[0] or {}).get("tasks") or []

    def trier(self, id_, projet=None, etag=None):
        """« C'est trié » : retire le tag de la boîte. Retourne (tâche | None, etag | None)."""
        return self._tache_ecrite(*self._appel("POST", f"/inbox/{id_}/clear", projet, corps={}, etag=etag))

    def modifier(self, id_, champs, projet=None, etag=None):
        return self._tache_ecrite(*self._appel("PATCH", f"/tasks/{id_}", projet, corps=champs, etag=etag))

    def supprimer(self, id_, projet=None, etag=None):
        return self._tache_ecrite(*self._appel("DELETE", f"/tasks/{id_}", projet, etag=etag))

    def action(self, id_, action, corps=None, projet=None, etag=None):
        """done, undone, start, unstart, pause, resume, cancel, postpone, move (`corps` : note, at, to ; pour `done` : `{"force": True}`
        termine malgré des étapes ouvertes ; pour `cancel`, la note sert de motif)."""
        return self._tache_ecrite(*self._appel("POST", f"/tasks/{id_}/{action}", projet, corps=corps or {}, etag=etag))

    def revenir(self, id_, vers, projet=None, etag=None):
        """Restaure la version `vers` de la tâche (écriture ordinaire, annulable par `undo`)."""
        return self._tache_ecrite(*self._appel("POST", f"/tasks/{id_}/revert", projet, corps={"to": vers}, etag=etag))

    # ------------------------------------------------------------------ temps de travail (4.62.0) : durées en minutes (int) ou "1h30"
    def journal_temps(self, id_, projet=None):
        """Estimation, reste à faire, temps passé, journal (`temps`) et historique du reste d'une tâche."""
        return self._appel("GET", f"/tasks/{id_}/time", projet)[0]

    def noter_temps(self, id_, duree, date=None, note=None, reste=None, projet=None, etag=None):
        """Ajoute du temps passé (`duree` : minutes ou "1h30" ; `date` : "hier", "2026-12-18"…) ; `reste` saisit aussi le reste à faire."""
        corps = {"minutes": duree} if isinstance(duree, int) else {"duree": duree}
        corps.update({k: v for k, v in (("date", date), ("note", note), ("reste", reste)) if v is not None})
        return self._tache_ecrite(*self._appel("POST", f"/tasks/{id_}/time", projet, corps=corps, etag=etag))

    def supprimer_temps(self, id_, numero, projet=None, etag=None):
        return self._tache_ecrite(*self._appel("DELETE", f"/tasks/{id_}/time/{numero}", projet, etag=etag))

    def saisir_reste(self, id_, reste, projet=None, etag=None):
        """Reste à faire (minutes ou "1h" ; 0 quand il ne reste rien), gardé dans l'historique (burn-down)."""
        return self._tache_ecrite(*self._appel("PUT", f"/tasks/{id_}/remaining", projet, corps={"reste": reste}, etag=etag))

    # ------------------------------------------------------------------ annuler (4.84.0)
    def derniere_modification(self, projet=None):
        """(last_seq, dernière entrée du journal des changements) du projet, ou (0, None) si le journal est vide."""
        n = self.changements("now", projet)["last_seq"]
        if not n:
            return 0, None
        entrees = self.changements(n - 1, projet, limit=1)["results"]
        return n, (entrees[0] if entrees else None)

    def annuler(self, last_seq, projet=None):
        """`todo undo` : annule la dernière modification du projet si le journal n'a pas avancé depuis `last_seq` (sinon 412)."""
        return self._appel("POST", "/undo", projet, corps={"last_seq": last_seq})[0]

    def lot(self, action, ids, projet=None, **champs):
        """`POST /tasks/bulk` (4.86.0) : une action sur plusieurs tâches, en une commande du CLI (un seul `todo undo`)."""
        return self._appel("POST", "/tasks/bulk", projet, corps={"action": action, "ids": list(ids), **champs})[0]

    # ------------------------------------------------------------------ notes et pièces jointes : `numero` = 1 pour la première (4.83.0)
    def modifier_note(self, id_, numero, texte, projet=None, etag=None):
        """Corrige le texte de la note n° `numero` (sa date est gardée) ; 500 caractères au plus, retours à la ligne réduits."""
        return self._tache_ecrite(*self._appel("PATCH", f"/tasks/{id_}/notes/{numero}", projet, corps={"texte": texte}, etag=etag))

    def supprimer_note(self, id_, numero, projet=None, etag=None):
        return self._tache_ecrite(*self._appel("DELETE", f"/tasks/{id_}/notes/{numero}", projet, etag=etag))

    def joindre(self, id_, chemin, commentaire="", projet=None, etag=None):
        """Téléverse le fichier local `chemin` (multipart). Retourne (réponse, etag) : la réponse décrit la pièce, pas la tâche."""
        entetes = {"If-Match": etag} if etag else {}
        params = {"project": projet} if projet else {}
        try:
            with open(chemin, "rb") as f:
                r = self.session.request("POST", f"{self.base}/tasks/{id_}/attachments", params=params, headers=entetes,
                                         files={"fichier": (os.path.basename(chemin), f)},
                                         data={"commentaire": commentaire} if commentaire else {}, timeout=self.delai)
        except OSError as e:
            raise ErreurClient(0, "local_file", f"fichier illisible : {e.strerror or e}") from None
        except self.requests.exceptions.RequestException as e:
            raise ErreurClient(0, "unreachable", f"serveur injoignable : {type(e).__name__}") from None
        return self._reponse(r)

    def telecharger_piece(self, id_, numero, projet=None):
        """Contenu (octets) de la pièce jointe n° `numero`."""
        try:
            r = self.session.request("GET", f"{self.base}/tasks/{id_}/attachments/{numero}", params={"project": projet} if projet else {},
                                     timeout=self.delai)
        except self.requests.exceptions.RequestException as e:
            raise ErreurClient(0, "unreachable", f"serveur injoignable : {type(e).__name__}") from None
        if r.status_code >= 400:
            self._reponse(r)
        return r.content

    def detacher(self, id_, numero, projet=None, etag=None):
        """Détache la pièce n° `numero`. Retourne (réponse, etag)."""
        donnees, h = self._appel("DELETE", f"/tasks/{id_}/attachments/{numero}", projet, etag=etag)
        return donnees, h.get("ETag")

    def _reponse(self, r):
        """(JSON, etag) d'une réponse faite hors de `_appel`, ou ErreurClient comme `_appel`."""
        try:
            donnees = r.json()
        except ValueError:
            donnees = None
        if r.status_code >= 400:
            erreur = (donnees or {}).get("error", {}) if isinstance(donnees, dict) else {}
            raise ErreurClient(r.status_code, erreur.get("code", "http_error"), erreur.get("message") or f"erreur HTTP {r.status_code}",
                               r.headers.get("ETag"))
        self.acces = r.headers.get("X-Todo-Access") or self.acces
        return donnees, r.headers.get("ETag")

    # ------------------------------------------------------------------ étapes (checklist) : `etape` = numéro (1…) ou identifiant (`s3`)
    def ajouter_etapes(self, id_, etapes, projet=None, etag=None):
        """Ajoute une étape (`str`) ou plusieurs (liste de `str`, ordre conservé). Retourne (tâche, etag)."""
        corps = {"texte": etapes} if isinstance(etapes, str) else {"etapes": list(etapes)}
        return self._tache_ecrite(*self._appel("POST", f"/tasks/{id_}/steps", projet, corps=corps, etag=etag))

    def cocher_etape(self, id_, etape, projet=None, etag=None):
        return self._tache_ecrite(*self._appel("POST", f"/tasks/{id_}/steps/{etape}/done", projet, corps={}, etag=etag))

    def decocher_etape(self, id_, etape, projet=None, etag=None):
        return self._tache_ecrite(*self._appel("POST", f"/tasks/{id_}/steps/{etape}/undone", projet, corps={}, etag=etag))

    def modifier_etape(self, id_, etape, texte, projet=None, etag=None):
        return self._tache_ecrite(*self._appel("PATCH", f"/tasks/{id_}/steps/{etape}", projet, corps={"texte": texte}, etag=etag))

    def deplacer_etape(self, id_, etape, vers, projet=None, etag=None):
        """`vers` : nouvelle position (1 = en tête)."""
        return self._tache_ecrite(*self._appel("POST", f"/tasks/{id_}/steps/{etape}/move", projet, corps={"to": vers}, etag=etag))

    def supprimer_etape(self, id_, etape, projet=None, etag=None):
        return self._tache_ecrite(*self._appel("DELETE", f"/tasks/{id_}/steps/{etape}", projet, etag=etag))


def depuis_reglages(url=None):
    """Client configuré par `[client] url`, `[client] token` (à défaut `[server] token`) et `[client] timeout`."""
    from . import reglages
    url = url or reglages.obtenir("client", "url")
    jeton = reglages.obtenir("client", "token") or reglages.obtenir("server", "token") or os.environ.get("TODO_SERVER_TOKEN", "")
    if not jeton:
        raise RuntimeError("aucun jeton : définir TODO_CLIENT_TOKEN (ou TODO_SERVER_TOKEN, ou [client] token)")
    return Client(url, jeton, reglages.obtenir("client", "timeout"))
