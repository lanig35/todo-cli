"""Lecture d'un courriel pour `todo inbox mail` (module `email` de la bibliothèque standard, aucune dépendance).

Rien n'est jamais exécuté : le contenu n'est que du texte. Aucun lien n'est suivi ; une pièce jointe n'est jamais ouverte, seulement
copiée (si `[inbox] mail_attachments` est vrai) comme n'importe quelle pièce jointe de tâche.
"""
import email
import hashlib
import os
import re
from email import policy
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

from . import config

MAX_DESCRIPTION = 4000
MAX_VUS = 1000                                # identifiants de messages retenus (borne du fichier d'état)
FICHIER_VUS = "inbox_seen"
_PREFIXES = re.compile(r"^\s*(?:(?:re|fwd?|tr|aw)\s*:\s*)+", re.IGNORECASE)
_CONTROLES = re.compile(r"[\x00-\x1f\x7f]")


def lire_message(octets):
    """Message analysé (EmailMessage) ; ValueError si ce n'est manifestement pas un courriel (aucun en-tête)."""
    message = email.message_from_bytes(octets, policy=policy.default)
    if not message.keys():
        raise ValueError("aucun en-tête : ce n'est pas un courriel (RFC 5322)")
    return message


def expediteur(message):
    """Adresse de l'expéditeur (en-tête From), en minuscules ; '' si absente."""
    try:
        return parseaddr(str(message.get("From", "")))[1].strip().lower()
    except Exception:
        return ""


def nom_affiche(message):
    try:
        nom, adresse = parseaddr(str(message.get("From", "")))
    except Exception:
        return ""
    return (nom.strip() + " <" + adresse + ">") if nom.strip() and adresse else (adresse or nom).strip()


def source(message):
    """Origine du message, pour le champ `source` de la tâche : nom et adresse de l'expéditeur, date d'envoi, Message-ID."""
    try:
        nom, adresse = parseaddr(str(message.get("From", "")))
    except Exception:
        nom, adresse = "", ""
    date = ""
    try:
        envoi = parsedate_to_datetime(str(message.get("Date", "")))
        date = (envoi.astimezone() if envoi.tzinfo else envoi).strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass                                           # pas de date, ou illisible : on s'en passe
    return {"type": "mail", "de": _CONTROLES.sub(" ", nom), "adresse": _CONTROLES.sub(" ", adresse), "date": date,
            "message_id": _CONTROLES.sub(" ", str(message.get("Message-ID", "")))}


def autorise(adresse, motifs):
    """Vrai si `adresse` correspond à un motif : `moi@example.org`, `@example.org` ou `*@example.org` (domaine entier).
    Sans motif (liste vide), tout le monde est accepté."""
    motifs = [m.strip().lower() for m in (motifs or "").replace(";", ",").split(",") if m.strip()]
    if not motifs:
        return True
    for m in motifs:
        if m.startswith("*@"):
            m = m[1:]
        if m.startswith("@"):
            if adresse.endswith(m):
                return True
        elif adresse == m:
            return True
    return False


def authentifie(message):
    """Vrai si le serveur de réception a ajouté un en-tête Authentication-Results avec `dkim=pass`.

    Limite : cet en-tête n'a de valeur que s'il a été posé par VOTRE serveur de réception (un expéditeur peut en écrire un faux
    si le serveur ne retire pas ceux qui arrivent de l'extérieur).
    """
    return any(re.search(r"\bdkim\s*=\s*pass\b", str(v), re.IGNORECASE) for v in message.get_all("Authentication-Results", []))


# --------------------------------------------------------------------------- contenu
class _TexteHtml(HTMLParser):
    """HTML → texte brut : retire les balises, `script` et `style`, garde les sauts de ligne des blocs."""
    BLOCS = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.morceaux, self._ignore = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._ignore += 1
        elif tag in self.BLOCS:
            self.morceaux.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._ignore = max(0, self._ignore - 1)
        elif tag in self.BLOCS:
            self.morceaux.append("\n")

    def handle_data(self, data):
        if not self._ignore:
            self.morceaux.append(data)


def _html_en_texte(html):
    analyseur = _TexteHtml()
    try:
        analyseur.feed(html)
        analyseur.close()
    except Exception:
        return re.sub(r"<[^>]+>", " ", html)
    return "".join(analyseur.morceaux)


def _contenu(partie):
    """Texte d'une partie, même si son jeu de caractères est inconnu ou erroné (jamais d'exception)."""
    try:
        return partie.get_content()
    except Exception:
        donnees = partie.get_payload(decode=True) or b""
        return donnees.decode(partie.get_content_charset() or "utf-8", errors="replace")


def corps(message):
    """Corps en texte brut : partie `text/plain` (sinon `text/html` converti), sans citations de réponse (lignes `>`) ni signature
    (après une ligne `--`), lignes vides en trop retirées, 4000 caractères au plus."""
    partie = message.get_body(preferencelist=("plain", "html"))
    if partie is None:
        return ""
    texte = _contenu(partie)
    if partie.get_content_type() == "text/html":
        texte = _html_en_texte(texte)
    lignes = []
    for ligne in texte.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if ligne.rstrip() == "--":
            break                                           # signature
        if ligne.lstrip().startswith(">"):
            continue                                        # citation d'un message précédent
        lignes.append(_CONTROLES.sub("", ligne).rstrip())
    texte = re.sub(r"\n{3,}", "\n\n", "\n".join(lignes)).strip()
    return texte[:MAX_DESCRIPTION - 1].rstrip() + "…" if len(texte) > MAX_DESCRIPTION else texte


def titre(message, texte_corps):
    """(titre, corps restant) : l'objet sans « Re: » / « Fwd: » ; à défaut, la première ligne du corps."""
    objet = _PREFIXES.sub("", " ".join(_CONTROLES.sub(" ", str(message.get("Subject", ""))).split()))
    if objet.strip():
        return objet.strip(), texte_corps
    lignes = texte_corps.split("\n")
    for i, ligne in enumerate(lignes):
        if ligne.strip():
            return ligne.strip(), "\n".join(lignes[i + 1:]).strip()
    return "(courriel sans objet)", ""


def pieces_jointes(message):
    """[(nom, octets)] des pièces jointes (noms assainis : jamais de chemin, jamais de point initial, uniques)."""
    trouvees, pris = [], set()
    for numero, partie in enumerate(message.iter_attachments(), start=1):
        donnees = partie.get_payload(decode=True)
        if donnees is None:
            donnees = partie.as_bytes()                     # message joint (message/rfc822)
        if not donnees:
            continue
        nom = _CONTROLES.sub("", os.path.basename((partie.get_filename() or "").replace("\\", "/"))).strip().lstrip(".")
        nom = nom or f"piece-{numero}"
        base, extension = os.path.splitext(nom)
        n = 1
        while nom.lower() in pris:
            n += 1
            nom = f"{base}-{n}{extension}"
        pris.add(nom.lower())
        trouvees.append((nom, donnees))
    return trouvees


# --------------------------------------------------------------------------- pas de doublon (Message-ID)
def empreinte(message, texte_corps):
    """Empreinte stable du message : son Message-ID ; à défaut, de quoi le reconnaître (expéditeur, date, objet, début du corps)."""
    identifiant = str(message.get("Message-ID", "")).strip()
    if not identifiant:
        identifiant = "|".join((expediteur(message), str(message.get("Date", "")), str(message.get("Subject", "")), texte_corps[:200]))
    return hashlib.sha256(identifiant.encode("utf-8", errors="replace")).hexdigest()[:32]


def _chemin_vus():
    return os.path.join(config.DB_DIR, FICHIER_VUS)


def _lire_vus():
    try:
        with open(_chemin_vus(), encoding="utf-8") as f:
            return [l.strip() for l in f if l.strip()]
    except OSError:
        return []


def deja_vu(cle):
    return cle in _lire_vus()


def noter_vu(cle):
    """Retient le message (les MAX_VUS plus récents) ; écriture atomique, droits 0600. Ne lève jamais : un échec ici ne doit pas
    faire perdre la tâche (au pire, un doublon si le message est redélivré)."""
    chemin = _chemin_vus()
    vus = [v for v in _lire_vus() if v != cle] + [cle]
    tmp = chemin + ".tmp"
    try:
        descripteur = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descripteur, "w", encoding="utf-8") as f:
            f.write("\n".join(vus[-MAX_VUS:]) + "\n")
        os.replace(tmp, chemin)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
