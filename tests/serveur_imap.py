"""Faux serveur IMAP (un thread, sans TLS, sur 127.0.0.1) pour tester `todo inbox fetch` de l'extérieur, comme un utilisateur.

Il comprend juste ce dont la relève a besoin : CAPABILITY, LOGIN, SELECT/EXAMINE, CREATE, LOGOUT et, en UID : SEARCH UNSEEN,
FETCH (RFC822.SIZE, BODY.PEEK[]), STORE, EXPUNGE, COPY, MOVE. `journal` garde chaque commande reçue (mot de passe masqué).
"""
import re
import socketserver
import threading


class Boite:
    def __init__(self):
        self.dossiers = {"INBOX": {}}                # nom -> {uid: {"brut": bytes, "flags": set}}
        self.suivant = 1
        self.journal = []
        self.utilisateur, self.mot_de_passe = "moi@example.org", "s3cret"
        self.capacites = "IMAP4rev1 UIDPLUS MOVE"
        self.lecture_seule_vue = []                  # dossiers ouverts avec EXAMINE
        self.panne_apres = None                      # coupe la connexion à la N-ième commande FETCH

    def ajouter(self, brut, dossier="INBOX", lu=False):
        if isinstance(brut, str):
            brut = brut.replace("\n", "\r\n").encode("utf-8")
        uid = self.suivant
        self.suivant += 1
        self.dossiers.setdefault(dossier, {})[uid] = {"brut": brut, "flags": {"\\Seen"} if lu else set()}
        return uid

    def uids(self, dossier="INBOX"):
        return sorted(self.dossiers.get(dossier, {}))

    def non_lus(self, dossier="INBOX"):
        return [u for u, m in sorted(self.dossiers.get(dossier, {}).items()) if "\\Seen" not in m["flags"]]

    def commandes(self):
        return [c.split(" ", 1)[0].upper() if not c.upper().startswith("UID ") else " ".join(c.split(" ")[:2]).upper() for c in self.journal]


def _ensemble(texte):
    res = []
    for morceau in texte.split(","):
        if ":" in morceau:
            a, b = morceau.split(":")
            res.extend(range(int(a), int(b) + 1))
        else:
            res.append(int(morceau))
    return res


class _Gestionnaire(socketserver.StreamRequestHandler):
    def envoyer(self, *lignes):
        for ligne in lignes:
            self.wfile.write(ligne if isinstance(ligne, bytes) else ligne.encode("utf-8"))
            self.wfile.write(b"\r\n")
        self.wfile.flush()

    def handle(self):
        b = self.server.boite
        self.envoyer(f"* OK [CAPABILITY {b.capacites}] fake IMAP ready")
        dossier, authentifie, fetchs = None, False, 0
        while True:
            ligne = self.rfile.readline()
            if not ligne:
                return
            texte = ligne.decode("utf-8").rstrip("\r\n")
            etiquette, _, commande = texte.partition(" ")
            mot = commande.split(" ", 1)[0].upper()
            b.journal.append(re.sub(r'(?i)^(login\s+(?:"[^"]*"|\S+)\s+).*$', r"\1********", commande))
            if mot == "CAPABILITY":
                self.envoyer(f"* CAPABILITY {b.capacites}", f"{etiquette} OK done")
            elif mot == "LOGIN":
                args = re.findall(r'"((?:[^"\\]|\\.)*)"|(\S+)', commande.split(" ", 1)[1])
                utilisateur, secret = [a or c for a, c in args][:2]
                if (utilisateur, secret) == (b.utilisateur, b.mot_de_passe):
                    authentifie = True
                    self.envoyer(f"{etiquette} OK [CAPABILITY {b.capacites}] logged in")
                else:
                    self.envoyer(f"{etiquette} NO [AUTHENTICATIONFAILED] Invalid credentials")
            elif mot in ("SELECT", "EXAMINE"):
                nom = commande.split(" ", 1)[1].strip().strip('"')
                if nom not in b.dossiers:
                    self.envoyer(f"{etiquette} NO no such mailbox")
                    continue
                dossier = nom
                if mot == "EXAMINE":
                    b.lecture_seule_vue.append(nom)
                self.envoyer(f"* {len(b.dossiers[nom])} EXISTS", f"{etiquette} OK [{'READ-ONLY' if mot == 'EXAMINE' else 'READ-WRITE'}] done")
            elif mot == "CREATE":
                nom = commande.split(" ", 1)[1].strip().strip('"')
                if nom in b.dossiers:
                    self.envoyer(f"{etiquette} NO [ALREADYEXISTS] exists")
                else:
                    b.dossiers[nom] = {}
                    self.envoyer(f"{etiquette} OK created")
            elif mot == "LOGOUT":
                self.envoyer("* BYE", f"{etiquette} OK bye")
                return
            elif mot == "UID" and authentifie and dossier:
                fetchs = self.uid(b, etiquette, commande, dossier, fetchs)
                if fetchs is None:
                    return
            else:
                self.envoyer(f"{etiquette} BAD unsupported")

    def uid(self, b, etiquette, commande, dossier, fetchs):
        _, sous, reste = (commande.split(" ", 2) + [""])[:3]
        sous = sous.upper()
        msgs = b.dossiers[dossier]
        if sous == "SEARCH":
            self.envoyer("* SEARCH " + " ".join(str(u) for u in b.non_lus(dossier)), f"{etiquette} OK done")
        elif sous == "FETCH":
            ens, _, quoi = reste.partition(" ")
            for u in _ensemble(ens):
                if u not in msgs:
                    continue
                if "SIZE" in quoi.upper():
                    self.envoyer(f"* {u} FETCH (UID {u} RFC822.SIZE {len(msgs[u]['brut'])})")
                else:
                    fetchs += 1
                    if b.panne_apres is not None and fetchs > b.panne_apres:
                        return None              # connexion coupée
                    brut = msgs[u]["brut"]
                    self.wfile.write(f"* {u} FETCH (UID {u} BODY[] {{{len(brut)}}}\r\n".encode() + brut + b")\r\n")
                    self.wfile.flush()
            self.envoyer(f"{etiquette} OK done")
        elif sous == "STORE":
            ens, _, reste2 = reste.partition(" ")
            drapeau = "\\Seen" if "Seen" in reste2 else "\\Deleted"
            for u in _ensemble(ens):
                if u in msgs:
                    msgs[u]["flags"].add(drapeau)
            self.envoyer(f"{etiquette} OK done")
        elif sous == "EXPUNGE":
            for u in _ensemble(reste):
                if u in msgs and "\\Deleted" in msgs[u]["flags"]:
                    del msgs[u]
            self.envoyer(f"{etiquette} OK done")
        elif sous in ("COPY", "MOVE"):
            ens, _, cible = reste.partition(" ")
            cible = cible.strip().strip('"')
            if cible not in b.dossiers:
                self.envoyer(f"{etiquette} NO [TRYCREATE] no such mailbox")
                return fetchs
            for u in _ensemble(ens):
                if u in msgs:
                    b.ajouter(msgs[u]["brut"], cible, lu=True)
                    if sous == "MOVE":
                        del msgs[u]
            self.envoyer(f"{etiquette} OK done")
        else:
            self.envoyer(f"{etiquette} BAD unsupported")
        return fetchs


class _Serveur(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def demarrer():
    """(boîte, serveur, port) : à arrêter avec serveur.shutdown(); serveur.server_close()."""
    boite = Boite()
    serveur = _Serveur(("127.0.0.1", 0), _Gestionnaire)
    serveur.boite = boite
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    return boite, serveur, serveur.server_address[1]
