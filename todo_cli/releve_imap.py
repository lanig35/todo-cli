"""Relève d'une boîte IMAP pour `todo inbox fetch` (module `imaplib` de la bibliothèque standard, aucune dépendance).

Rien n'est jamais exécuté : les messages sont lus (`BODY.PEEK`, qui ne change aucun indicateur) puis, une fois les tâches créées
et sauvegardées, marqués lus, supprimés ou rangés selon `[inbox] imap_after`. Aucun mot de passe n'est jamais écrit dans le journal
ni dans un message d'erreur.
"""
import base64
import imaplib
import ipaddress
import os
import re
import shlex
import ssl
import subprocess

from . import reglages


class ErreurImap(Exception):
    """Échec de la relève (connexion, authentification, dossier…) ; le message est sans secret."""


# --------------------------------------------------------------------------- mot de passe
def mot_de_passe():
    """Mot de passe IMAP : commande, sinon fichier, sinon réglage / variable TODO_INBOX_IMAP_PASSWORD. ErreurImap s'il manque."""
    commande = reglages.obtenir("inbox", "imap_password_command").strip()
    if commande:
        try:
            args = shlex.split(commande)
            res = subprocess.run(args, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            raise ErreurImap(f"[inbox] imap_password_command : {type(e).__name__} (la commande est lancée sans shell).") from None
        if res.returncode != 0:
            raise ErreurImap(f"[inbox] imap_password_command a échoué (code {res.returncode}).")
        lignes = res.stdout.splitlines()
        if not lignes or not lignes[0]:
            raise ErreurImap("[inbox] imap_password_command n'a rien affiché.")
        return lignes[0]
    fichier = reglages.obtenir("inbox", "imap_password_file").strip()
    if fichier:
        chemin = os.path.abspath(os.path.expanduser(fichier))
        try:
            if os.stat(chemin).st_mode & 0o077:
                raise ErreurImap(f"{chemin} est lisible par d'autres utilisateurs : chmod 600 (ou utilisez imap_password_command).")
            with open(chemin, encoding="utf-8") as f:
                ligne = f.readline().rstrip("\r\n")
        except OSError as e:
            raise ErreurImap(f"[inbox] imap_password_file illisible : {e.strerror or type(e).__name__}.") from None
        if not ligne:
            raise ErreurImap(f"{chemin} est vide.")
        return ligne
    direct = reglages.obtenir("inbox", "imap_password")
    if direct:
        return direct
    raise ErreurImap("aucun mot de passe : réglez [inbox] imap_password_command, imap_password_file ou TODO_INBOX_IMAP_PASSWORD.")


# --------------------------------------------------------------------------- noms de dossiers
def _utf7(nom):
    """Nom de dossier en UTF-7 modifié (RFC 3501 §5.1.3), entre guillemets."""
    sortie, bloc = [], []

    def vider():
        if bloc:
            b64 = base64.b64encode("".join(bloc).encode("utf-16-be")).decode().rstrip("=")
            sortie.append("&" + b64.replace("/", ",") + "-")
            bloc.clear()
    for c in nom:
        if 0x20 <= ord(c) <= 0x7e:
            vider()
            sortie.append("&-" if c == "&" else c)
        else:
            bloc.append(c)
    vider()
    texte = "".join(sortie).replace("\\", "\\\\").replace('"', '\\"')
    return '"' + texte + '"'


def _boucle_locale(hote):
    if hote.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hote).is_loopback
    except ValueError:
        return False


# --------------------------------------------------------------------------- session
class Releve:
    """Une session IMAP : `with Releve(...) as r:`. Toute erreur du protocole devient ErreurImap."""

    def __init__(self, lecture_seule=False):
        self.lecture_seule = lecture_seule
        self.m = None
        self.capacites = set()

    def __enter__(self):
        self._ouvrir()
        return self

    def __exit__(self, *_):
        self.fermer()
        return False

    # -- connexion
    def _ouvrir(self):
        hote = reglages.obtenir("inbox", "imap_host").strip()
        utilisateur = reglages.obtenir("inbox", "imap_user")
        if not hote:
            raise ErreurImap("aucun serveur : réglez [inbox] imap_host (ex. imap.ionos.fr).")
        if not utilisateur:
            raise ErreurImap("aucun identifiant : réglez [inbox] imap_user.")
        securite = reglages.obtenir("inbox", "imap_security")
        if securite == "none" and not _boucle_locale(hote):
            raise ErreurImap("imap_security = none (en clair) n'est accepté que vers localhost : utilisez ssl ou starttls.")
        port = reglages.obtenir("inbox", "imap_port") or (993 if securite == "ssl" else 143)
        delai = reglages.obtenir("inbox", "imap_timeout")
        secret = mot_de_passe()
        try:
            contexte = ssl.create_default_context()
            if securite == "ssl":
                self.m = imaplib.IMAP4_SSL(hote, port, ssl_context=contexte, timeout=delai)
            else:
                self.m = imaplib.IMAP4(hote, port, timeout=delai)
                if securite == "starttls":
                    self.m.starttls(ssl_context=contexte)
            self.m.login(utilisateur, secret)
            self.capacites = {c.upper() for c in self.m.capabilities}
        except imaplib.IMAP4.error as e:
            self.fermer()
            raise ErreurImap("connexion refusée par le serveur : " + _sans_secret(str(e), secret)) from None
        except ssl.SSLError as e:
            self.fermer()
            raise ErreurImap(f"échec TLS avec {hote}:{port} ({e.reason or type(e).__name__}).") from None
        except (TimeoutError, OSError) as e:
            self.fermer()
            raise ErreurImap(f"{hote}:{port} injoignable ({e.strerror or type(e).__name__}).") from None
        finally:
            secret = None

    def fermer(self):
        m, self.m = self.m, None
        if m is None:
            return
        try:
            m.logout()
        except Exception:
            pass

    # -- commandes
    def _ok(self, reponse, quoi):
        etat, donnees = reponse
        if etat != "OK":
            raise ErreurImap(f"{quoi} : réponse du serveur « {_texte(donnees)} ».")
        return donnees

    def _appel(self, quoi, fonction, *args):
        try:
            return self._ok(fonction(*args), quoi)
        except imaplib.IMAP4.error as e:
            raise ErreurImap(f"{quoi} : {e}") from None
        except (TimeoutError, OSError) as e:
            raise ErreurImap(f"{quoi} : connexion perdue ({e.strerror or type(e).__name__}).") from None

    def selectionner(self, dossier):
        self._appel(f"dossier {dossier}", self.m.select, _utf7(dossier), self.lecture_seule)

    def non_lus(self):
        """UID des messages non lus, du plus ancien au plus récent."""
        donnees = self._appel("recherche des messages non lus", self.m.uid, "SEARCH", None, "UNSEEN")
        return [int(u) for u in (donnees[0] or b"").split()]

    def tailles(self, uids):
        """{uid: taille en octets}."""
        if not uids:
            return {}
        donnees = self._appel("lecture des tailles", self.m.uid, "FETCH", ",".join(map(str, uids)), "(RFC822.SIZE)")
        res = {}
        for element in donnees:
            ligne = element if isinstance(element, bytes) else (element[0] if element else b"")
            u, t = re.search(rb"UID (\d+)", ligne), re.search(rb"RFC822\.SIZE (\d+)", ligne)
            if u and t:
                res[int(u.group(1))] = int(t.group(1))
        return res

    def lire(self, uid):
        """Octets du message, sans changer ses indicateurs (BODY.PEEK)."""
        donnees = self._appel(f"lecture du message {uid}", self.m.uid, "FETCH", str(uid), "(BODY.PEEK[])")
        for element in donnees:
            if isinstance(element, tuple) and len(element) >= 2 and isinstance(element[1], bytes):
                return element[1]
        raise ErreurImap(f"message {uid} introuvable sur le serveur.")

    def marquer_lu(self, uids):
        if uids:
            self._appel("marquage « lu »", self.m.uid, "STORE", _liste(uids), "+FLAGS.SILENT", r"(\Seen)")

    def supprimer(self, uids):
        """Marque supprimé puis expurge ces messages seulement (UIDPLUS) ; sans UIDPLUS, ils restent marqués (rien d'autre n'est expurgé)."""
        if not uids:
            return True
        self._appel("marquage « supprimé »", self.m.uid, "STORE", _liste(uids), "+FLAGS.SILENT", r"(\Deleted)")
        if "UIDPLUS" in self.capacites:
            self._appel("suppression", self.m.uid, "EXPUNGE", _liste(uids))
            return True
        return False

    def deplacer(self, uids, dossier):
        if not uids:
            return True
        if "MOVE" in self.capacites:
            self._appel(f"déplacement vers {dossier}", self.m.uid, "MOVE", _liste(uids), _utf7(dossier))
            return True
        self._appel(f"copie vers {dossier}", self.m.uid, "COPY", _liste(uids), _utf7(dossier))
        return self.supprimer(uids)

    def creer_dossier(self, dossier):
        """Crée le dossier s'il manque (une erreur « existe déjà » est sans conséquence)."""
        try:
            self.m.create(_utf7(dossier))
        except (imaplib.IMAP4.error, OSError):
            pass


def _liste(uids):
    return ",".join(str(u) for u in uids)


def _texte(donnees):
    return " ".join(d.decode("utf-8", "replace") if isinstance(d, bytes) else str(d) for d in (donnees or []))[:200]


def _sans_secret(texte, secret):
    return texte.replace(secret, "********") if secret else texte
