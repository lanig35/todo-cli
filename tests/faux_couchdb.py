"""Faux serveur CouchDB pour les tests : HTTP sur 127.0.0.1, dans un fil du processus de test, état en mémoire.

Il imite ce dont `todo couchdb …` se sert, avec les règles de CouchDB 3.x (documentation officielle) :

- authentification Basic obligatoire (`require_valid_user`) ; administrateurs du serveur à part (section [admins]), utilisateurs
  dans la base `_users` (`org.couchdb.user:<nom>`, mot de passe jamais renvoyé : CouchDB rend `derived_key`, `salt`…) ;
- seuls les administrateurs du serveur créent ou suppriment une base, lisent `/_all_dbs` (401 « You are not a server admin. ») ;
- une nouvelle base est réservée aux administrateurs (`default_security = admin_only`) jusqu'à ce que `_security` soit écrite ;
  ensuite, un membre lit et écrit les documents ordinaires, seul un administrateur de la base écrit `_security` et les
  documents de conception ; refus : 403 `forbidden` ;
- `validate_doc_update` : le faux serveur ne fait pas tourner de JavaScript ; il applique la règle des documents de todo (le nom
  du compte écrit dans la fonction, ou un administrateur du serveur), ce qui suffit à vérifier qu'elle est en place ;
- révisions : `PUT` d'un document existant sans le bon `_rev` → 409 `conflict` ; un document supprimé (`_deleted`) garde sa
  révision : il n'apparaît plus dans `_all_docs` sauf demandé par `keys` (`value.deleted`), et se recrée sans `_rev` ;
- `POST /{db}/_all_docs` (`keys`), `GET /{db}/_all_docs?include_docs=true`, `POST /{db}/_bulk_docs` (réponse par document :
  `ok`/`rev`, ou `error` `conflict` / `forbidden`).

`refuser_ecriture` (ensemble d'identifiants) fait échouer ces documents dans `_bulk_docs` (`forbidden`), pour les tests d'erreur.

Chaque requête est notée dans `requetes` (méthode, chemin, compte) pour les assertions.
"""
import base64
import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

PREFIXE_USERS = "org.couchdb.user:"


class FauxCouchDB:
    def __init__(self, version="3.2.2", admins=None, tls=False):
        self.version = version
        self.admins = dict(admins or {"admin": "admin-secret"})
        self.bases = {"_users": {"docs": {}, "securite": None}}
        self.requetes = []
        self.refuser_ecriture = set()
        self.verrou = threading.Lock()
        serveur = self

        class Gestionnaire(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _repondre(self, statut, corps):
                donnees = json.dumps(corps).encode("utf-8")
                self.send_response(statut)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(donnees)))
                self.end_headers()
                self.wfile.write(donnees)

            def _traiter(self, methode):
                longueur = int(self.headers.get("Content-Length") or 0)
                brut = self.rfile.read(longueur) if longueur else b""
                try:
                    corps = json.loads(brut) if brut else None
                except ValueError:
                    return self._repondre(400, {"error": "bad_request", "reason": "invalid UTF-8 JSON"})
                with serveur.verrou:
                    statut, reponse = serveur.traiter(methode, self.path, self.headers.get("Authorization"), corps)
                self._repondre(statut, reponse)

            def do_GET(self):
                self._traiter("GET")

            def do_PUT(self):
                self._traiter("PUT")

            def do_DELETE(self):
                self._traiter("DELETE")

            def do_POST(self):
                self._traiter("POST")

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Gestionnaire)
        if tls:                             # HTTPS avec le certificat de test de tests/certs/ (autorité : ca.pem)
            import ssl
            from pathlib import Path
            certs = Path(__file__).parent / "certs"
            contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            contexte.load_cert_chain(certs / "serveur.pem", certs / "serveur.key")
            self.http.socket = contexte.wrap_socket(self.http.socket, server_side=True)
        self.url = f"{'https' if tls else 'http'}://127.0.0.1:{self.http.server_address[1]}"
        self.fil = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.fil.start()

    def arreter(self):
        self.http.shutdown()
        self.http.server_close()

    # ------------------------------------------------------------------ outils pour les tests
    def utilisateur(self, nom):
        return self.bases["_users"]["docs"].get(PREFIXE_USERS + nom)

    def creer_utilisateur(self, nom, mot_de_passe, roles=()):
        self.bases["_users"]["docs"][PREFIXE_USERS + nom] = {"_id": PREFIXE_USERS + nom, "_rev": "1-a", "name": nom, "type": "user",
                                                             "roles": list(roles), "password": mot_de_passe}

    def creer_base(self, nom, securite=None):
        self.bases[nom] = {"docs": {}, "securite": securite}

    def methodes(self, compte=None):
        return [(m, c) for m, c, qui in self.requetes if compte is None or qui == compte]

    # ------------------------------------------------------------------ règles
    def _compte(self, entete):
        """`(nom, rôles)` du compte authentifié, None si pas d'identifiants, False s'ils sont faux."""
        if not entete or not entete.startswith("Basic "):
            return None
        try:
            nom, _, mdp = base64.b64decode(entete[6:]).decode("utf-8").partition(":")
        except ValueError:
            return False
        if nom in self.admins:
            return (nom, ["_admin"]) if self.admins[nom] == mdp else False
        doc = self.utilisateur(nom)
        if doc and doc.get("password") == mdp:
            return nom, list(doc.get("roles") or [])
        return False

    @staticmethod
    def _admin_serveur(compte):
        return "_admin" in compte[1]

    def _droits(self, base, compte):
        """« admin », « membre » ou None pour une base existante."""
        if self._admin_serveur(compte):
            return "admin"
        sec = self.bases[base]["securite"]
        if sec is None:                                        # admin_only : rien pour les autres
            return None
        nom, roles = compte

        def dans(partie):
            p = sec.get(partie) or {}
            return nom in (p.get("names") or []) or bool(set(roles) & set(p.get("roles") or []))
        if dans("admins"):
            return "admin"
        membres = sec.get("members") or {}
        if not (membres.get("names") or membres.get("roles")) or dans("members"):
            return "membre"
        return None

    def _valider(self, base, compte, doc):
        """`validate_doc_update` de `_design/todo`, s'il existe (règle des documents de todo, sans JavaScript)."""
        conception = self.bases[base]["docs"].get("_design/todo")
        if not conception or not conception.get("validate_doc_update") or self._admin_serveur(compte):
            return None
        m = re.search(r'utilisateur\.name === "([^"]+)"', conception["validate_doc_update"])
        if m and compte[0] == m.group(1):
            return None
        return {"error": "forbidden", "reason": "lecture seule : seul le compte de todo écrit dans cette base"}

    @staticmethod
    def _sans_mdp(doc):
        if doc.get("password") is not None:
            doc = {k: v for k, v in doc.items() if k != "password"}
            doc.update(password_scheme="pbkdf2", iterations=10, derived_key="d3r1v3d", salt="5a17")
        return doc

    def traiter(self, methode, chemin_brut, entete, corps):
        compte = self._compte(entete)
        morceaux_url = urlsplit(chemin_brut)
        chemin, requete = morceaux_url.path, morceaux_url.query
        self.requetes.append((methode, unquote(chemin), compte[0] if compte else None))
        if compte is False:
            return 401, {"error": "unauthorized", "reason": "Name or password is incorrect."}
        if compte is None:
            return 401, {"error": "unauthorized", "reason": "Authentication required."}
        morceaux = [unquote(m) for m in chemin.strip("/").split("/") if m] if chemin != "/" else []
        if not morceaux:
            return 200, {"couchdb": "Welcome", "version": self.version, "vendor": {"name": "The Apache Software Foundation"}}
        if morceaux == ["_session"]:
            return 200, {"ok": True, "userCtx": {"name": compte[0], "roles": compte[1]}}
        if morceaux == ["_all_dbs"]:
            if not self._admin_serveur(compte):
                return 401, {"error": "unauthorized", "reason": "You are not a server admin."}
            return 200, sorted(self.bases)
        base = morceaux[0]
        if len(morceaux) == 1:
            return self._base(methode, base, compte)
        if base not in self.bases:
            return 404, {"error": "not_found", "reason": "Database does not exist."}
        reste = "/".join(morceaux[1:])
        if reste == "_security":
            return self._securite(methode, base, compte, corps)
        if reste in ("_all_docs", "_bulk_docs"):
            if self._droits(base, compte) is None:
                return 403, {"error": "forbidden", "reason": "You are not allowed to access this db."}
            if reste == "_all_docs":
                return self._tous_docs(base, corps, "include_docs=true" in requete)
            if methode != "POST":
                return 405, {"error": "method_not_allowed", "reason": "Only POST allowed"}
            return self._lot(base, compte, (corps or {}).get("docs") or [])
        return self._document(methode, base, reste, compte, corps)

    def _vivants(self, base):
        return {i: d for i, d in self.bases[base]["docs"].items() if not d.get("_deleted")}

    def _tous_docs(self, base, corps, avec_docs):
        docs = self.bases[base]["docs"]
        if corps and "keys" in corps:
            lignes = []
            for k in corps["keys"]:
                d = docs.get(k)
                if d is None:
                    lignes.append({"key": k, "error": "not_found"})
                elif d.get("_deleted"):
                    lignes.append({"id": k, "key": k, "value": {"rev": d["_rev"], "deleted": True}, "doc": None})
                else:
                    ligne = {"id": k, "key": k, "value": {"rev": d["_rev"]}}
                    if avec_docs:
                        ligne["doc"] = dict(d)
                    lignes.append(ligne)
            return 200, {"total_rows": len(self._vivants(base)), "offset": 0, "rows": lignes}
        lignes = []
        for i, d in sorted(self._vivants(base).items()):
            ligne = {"id": i, "key": i, "value": {"rev": d["_rev"]}}
            if avec_docs:
                ligne["doc"] = dict(d)
            lignes.append(ligne)
        return 200, {"total_rows": len(lignes), "offset": 0, "rows": lignes}

    def _ecrire(self, base, ident, corps):
        """Écrit un document (règles de révision) : (statut, réponse)."""
        docs = self.bases[base]["docs"]
        actuel = docs.get(ident)
        vivant = actuel is not None and not actuel.get("_deleted")
        if vivant and (corps or {}).get("_rev") != actuel["_rev"]:
            return 409, {"error": "conflict", "reason": "Document update conflict."}
        if not vivant and (corps or {}).get("_rev") and (actuel is None or corps["_rev"] != actuel["_rev"]):
            return 409, {"error": "conflict", "reason": "Document update conflict."}
        numero = int(actuel["_rev"].split("-")[0]) + 1 if actuel else 1
        nouveau = dict(corps or {})
        nouveau.update(_id=ident, _rev=f"{numero}-{uuid.uuid4().hex[:8]}")
        if nouveau.get("_deleted"):
            nouveau = {"_id": ident, "_rev": nouveau["_rev"], "_deleted": True}
        docs[ident] = nouveau
        return 201, {"ok": True, "id": ident, "rev": nouveau["_rev"]}

    def _lot(self, base, compte, docs):
        reponses = []
        for doc in docs:
            ident = doc.get("_id") or uuid.uuid4().hex
            if ident in self.refuser_ecriture:
                reponses.append({"id": ident, "error": "forbidden", "reason": "refusé pour le test"})
                continue
            if ident.startswith("_design/") and self._droits(base, compte) != "admin":
                reponses.append({"id": ident, "error": "forbidden", "reason": "You are not a db or server admin."})
                continue
            refus = None if ident.startswith("_design/") else self._valider(base, compte, doc)
            if refus:
                reponses.append({"id": ident, **refus})
                continue
            statut, rep = self._ecrire(base, ident, doc)
            reponses.append(rep if statut == 201 else {"id": ident, **rep})
        return 201, reponses

    def _base(self, methode, base, compte):
        if methode == "PUT":
            if not self._admin_serveur(compte):
                return 401, {"error": "unauthorized", "reason": "You are not a server admin."}
            if base in self.bases:
                return 412, {"error": "file_exists", "reason": "The database could not be created, the file already exists."}
            self.bases[base] = {"docs": {}, "securite": None}
            return 201, {"ok": True}
        if methode == "DELETE":
            if not self._admin_serveur(compte):
                return 401, {"error": "unauthorized", "reason": "You are not a server admin."}
            if base not in self.bases:
                return 404, {"error": "not_found", "reason": "Database does not exist."}
            del self.bases[base]
            return 200, {"ok": True}
        if base not in self.bases:
            return 404, {"error": "not_found", "reason": "Database does not exist."}
        if self._droits(base, compte) is None:
            return 403, {"error": "forbidden", "reason": "You are not allowed to access this db."}
        return 200, {"db_name": base, "doc_count": len(self._vivants(base)),
                     "doc_del_count": sum(1 for d in self.bases[base]["docs"].values() if d.get("_deleted"))}

    def _securite(self, methode, base, compte, corps):
        droits = self._droits(base, compte)
        if methode == "GET":
            if droits is None:
                return 403, {"error": "forbidden", "reason": "You are not allowed to access this db."}
            sec = self.bases[base]["securite"]
            return 200, sec if sec is not None else {"members": {"roles": ["_admin"]}, "admins": {"roles": ["_admin"]}}
        if droits != "admin":
            return 403, {"error": "forbidden", "reason": "You are not a db or server admin."}
        self.bases[base]["securite"] = corps
        return 200, {"ok": True}

    def _document(self, methode, base, ident, compte, corps):
        docs = self.bases[base]["docs"]
        if base == "_users":
            soi = ident == PREFIXE_USERS + compte[0]
            if not (self._admin_serveur(compte) or soi):
                return (404, {"error": "not_found", "reason": "missing"}) if methode == "GET" else \
                    (403, {"error": "forbidden", "reason": "Only _admin may edit others' user documents."})
            droits = "admin"
        else:
            droits = self._droits(base, compte)
            if droits is None:
                return 403, {"error": "forbidden", "reason": "You are not allowed to access this db."}
        if methode == "GET":
            doc = docs.get(ident)
            if doc is None or doc.get("_deleted"):
                return 404, {"error": "not_found", "reason": "deleted" if doc else "missing"}
            return 200, self._sans_mdp(dict(doc)) if base == "_users" else dict(doc)
        if methode == "PUT":
            if ident.startswith("_design/") and droits != "admin":
                return 403, {"error": "forbidden", "reason": "You are not a db or server admin."}
            if base != "_users" and not ident.startswith("_design/"):
                refus = self._valider(base, compte, corps)
                if refus:
                    return 403, refus
            actuel = docs.get(ident)
            if actuel is not None and (corps or {}).get("_rev") != actuel["_rev"]:
                return 409, {"error": "conflict", "reason": "Document update conflict."}
            if actuel is None and (corps or {}).get("_rev"):
                return 409, {"error": "conflict", "reason": "Document update conflict."}
            numero = int(actuel["_rev"].split("-")[0]) + 1 if actuel else 1
            nouveau = dict(corps or {})
            if base == "_users" and actuel is not None and "password" not in nouveau:
                nouveau["password"] = actuel.get("password")         # garder l'ancien mot de passe (champs dérivés renvoyés)
            for cle in ("password_scheme", "iterations", "derived_key", "salt"):
                nouveau.pop(cle, None)
            nouveau.update(_id=ident, _rev=f"{numero}-{uuid.uuid4().hex[:8]}")
            docs[ident] = nouveau
            return 201, {"ok": True, "id": ident, "rev": nouveau["_rev"]}
        return 405, {"error": "method_not_allowed", "reason": "Only GET,PUT allowed"}
