"""Texte enrichi (4.87.0) : un Markdown léger pour les descriptions, les notes, les étapes et les autres zones de texte.

Le texte est stocké tel qu'on l'écrit : le CLI, l'API, les exports et la synchronisation le voient brut, et le Markdown
reste lisible ainsi. Seul l'affichage change (web, puis TUI). Ce module n'a aucune dépendance, pour servir aux deux.

Syntaxe reconnue, volontairement réduite :
- **gras**, *italique* ou _italique_ (pas au milieu d'un mot : 2*3*4 et nom_de_variable restent tels quels),
  `code` (rien n'est interprété dedans) ;
- [texte](https://…) et les adresses nues (http://, https://, www.…), cliquables ; mailto: aussi dans [texte](…) ;
- listes : lignes commençant par « - », « * » ou « + » suivi d'une espace, ou « 1. » / « 1) » ;
- une ligne vide sépare les paragraphes ; un retour à la ligne simple est gardé ;
- une barre oblique inverse rend un caractère littéral : \\* \\_ \\` \\[ \\].

Sûreté : tout le texte est échappé avant d'être mis en HTML, et un lien ne mène qu'à http, https ou mailto
(un « javascript: » reste du texte).
"""
import re
from html import escape
from typing import NamedTuple

GRAS, ITALIQUE, CODE = "gras", "italique", "code"
SCHEMAS = ("http://", "https://", "mailto:")


class Morceau(NamedTuple):
    """Bout de texte d'une ligne, avec ses styles (frozenset de GRAS, ITALIQUE, CODE) et son lien éventuel."""
    texte: str
    styles: frozenset = frozenset()
    url: str | None = None


class Bloc(NamedTuple):
    """Paragraphe (`nature` "para", une entrée de `lignes` par ligne) ou liste ("puces", "numeros" ; une entrée par élément)."""
    nature: str
    lignes: list
    debut: int = 1                  # premier numéro d'une liste numérotée


# Ordre = priorité : le code d'abord (rien n'est interprété dedans), puis les liens, puis les styles.
_ELEMENT = re.compile(r"""
    \\(?P<echappe>[*_`\[\]\\])
  | `(?P<code>[^`\n]+)`
  | \[(?P<lien_texte>[^\]\n]+)\]\((?P<lien_url>[^\s()]+)\)
  | (?P<url>(?:https?://|www\.)[^\s<>"]+)
  | \*\*(?P<gras>\S(?:.*?\S)?)\*\*
  | (?<![\w*])\*(?P<ital1>[^\s*](?:[^*\n]*?[^\s*])?)\*(?![\w*])
  | (?<![\w])_(?P<ital2>[^\s_](?:[^_\n]*?[^\s_])?)_(?![\w])
""", re.VERBOSE)

_PUCE = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMERO = re.compile(r"^\s*(\d{1,4})[.)]\s+(.*)$")
_FIN_URL = ".,;:!?'\"»…"


def lien_sur(url):
    """L'adresse si elle est sûre à mettre dans un lien (http, https, mailto), sinon None. « www.x » devient https://www.x."""
    if url.lower().startswith("www."):
        url = "https://" + url
    if not url.isprintable():                       # caractère de contrôle (ESC…) : jamais dans un lien
        return None
    return url if url.lower().startswith(SCHEMAS) and len(url) > len("mailto:") else None


def _couper_url(url):
    """(URL, reste) : la ponctuation finale et une parenthèse fermante sans ouvrante ne font pas partie de l'adresse."""
    reste = ""
    while url:
        if url[-1] in _FIN_URL:
            reste = url[-1] + reste
            url = url[:-1]
        elif url[-1] == ")" and url.count(")") > url.count("("):
            reste = ")" + reste
            url = url[:-1]
        else:
            break
    return url, reste


def morceaux(texte, styles=frozenset(), url=None):
    """Morceaux d'une ligne de texte (sans retour à la ligne) ; les bouts voisins de même style sont fusionnés."""
    sortie = []

    def ajouter(t, s=styles, u=url):
        if not t:
            return
        if sortie and sortie[-1].styles == s and sortie[-1].url == u:
            sortie[-1] = Morceau(sortie[-1].texte + t, s, u)
        else:
            sortie.append(Morceau(t, s, u))

    position = 0
    for m in _ELEMENT.finditer(texte):
        ajouter(texte[position:m.start()])
        position = m.end()
        if m["echappe"] is not None:
            ajouter(m["echappe"])
        elif m["code"] is not None:
            ajouter(m["code"], styles | {CODE})
        elif m["lien_texte"] is not None:
            cible = lien_sur(m["lien_url"]) if url is None else None
            if cible:
                for p in morceaux(m["lien_texte"], styles, cible):
                    ajouter(p.texte, p.styles, p.url)
            else:                       # schéma refusé (javascript:…) ou lien dans un lien : texte brut
                ajouter(m.group(0))
        elif m["url"] is not None:
            adresse, reste = _couper_url(m["url"])
            cible = lien_sur(adresse) if url is None and adresse else None
            if cible:
                ajouter(adresse, styles, cible)
            else:
                ajouter(adresse)
            ajouter(reste)
        else:
            interieur = m["gras"] if m["gras"] is not None else (m["ital1"] if m["ital1"] is not None else m["ital2"])
            style = GRAS if m["gras"] is not None else ITALIQUE
            for p in morceaux(interieur, styles | {style}, url):
                ajouter(p.texte, p.styles, p.url)
    ajouter(texte[position:])
    return sortie


def blocs(texte):
    """Blocs (paragraphes, listes) d'un texte de plusieurs lignes ; chaque ligne ou élément est une liste de morceaux."""
    resultat = []
    for ligne in (texte or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        puce, numero = _PUCE.match(ligne), _NUMERO.match(ligne)
        if not ligne.strip():
            resultat.append(None)                       # séparateur : le prochain texte ouvre un nouveau bloc
        elif puce or numero:
            nature = "puces" if puce else "numeros"
            contenu = morceaux(puce[1] if puce else numero[2])
            if resultat and resultat[-1] is not None and resultat[-1].nature == nature:
                resultat[-1].lignes.append(contenu)
            else:
                resultat.append(Bloc(nature, [contenu], int(numero[1]) if numero else 1))
        elif resultat and resultat[-1] is not None and resultat[-1].nature == "para":
            resultat[-1].lignes.append(morceaux(ligne.rstrip()))
        else:
            resultat.append(Bloc("para", [morceaux(ligne.rstrip())]))
    return [b for b in resultat if b is not None]


def liens(texte):
    """[(texte affiché, adresse)] des liens du texte, dans l'ordre, sans doublon d'adresse."""
    vus, sortie = set(), []
    for b in blocs(texte):
        for ligne in b.lignes:
            for p in ligne:
                if p.url and p.url not in vus:
                    vus.add(p.url)
                    sortie.append((p.texte, p.url))
    return sortie


def brut(texte):
    """Le texte sans sa syntaxe (une ligne par ligne d'origine ; « • » ou « 1. » devant les éléments de liste)."""
    lignes = []
    for b in blocs(texte):
        if lignes and (b.nature == "para" or lignes[-1]):
            lignes.append("")
        for i, ligne in enumerate(b.lignes):
            prefixe = "• " if b.nature == "puces" else (f"{b.debut + i}. " if b.nature == "numeros" else "")
            lignes.append(prefixe + "".join(p.texte for p in ligne))
    return "\n".join(lignes)


# ------------------------------------------------------------------------------------------------ HTML

def _html_ligne(ligne):
    parties = []
    for p in ligne:
        h = escape(p.texte, quote=False)
        if CODE in p.styles:
            h = f"<code>{h}</code>"
        if ITALIQUE in p.styles:
            h = f"<em>{h}</em>"
        if GRAS in p.styles:
            h = f"<strong>{h}</strong>"
        if p.url:
            h = f'<a href="{escape(p.url)}" rel="noopener noreferrer nofollow" target="_blank">{h}</a>'
        parties.append(h)
    return "".join(parties)


def en_html(texte):
    """HTML sûr (chaîne) d'un texte de plusieurs lignes : <p>, <ul>/<ol>, <br> entre les lignes d'un paragraphe."""
    sortie = []
    for b in blocs(texte):
        if b.nature == "para":
            sortie.append("<p>" + "<br>\n".join(_html_ligne(l) for l in b.lignes) + "</p>")
        else:
            balise = "ul" if b.nature == "puces" else "ol"
            debut = f' start="{b.debut}"' if b.nature == "numeros" and b.debut != 1 else ""
            sortie.append(f"<{balise}{debut}>" + "".join(f"<li>{_html_ligne(l)}</li>" for l in b.lignes) + f"</{balise}>")
    return "\n".join(sortie)


def en_html_ligne(texte):
    """HTML sûr d'un texte d'une seule ligne (étape, description de projet…) : styles et liens, sans paragraphe ni liste."""
    return _html_ligne(morceaux(" ".join((texte or "").split())))


# ------------------------------------------------------------------------------------------------ terminal (TUI, 4.88.0)

def _fusionner(ligne):
    sortie = []
    for p in ligne:
        if sortie and sortie[-1].styles == p.styles and sortie[-1].url == p.url:
            sortie[-1] = Morceau(sortie[-1].texte + p.texte, p.styles, p.url)
        elif p.texte:
            sortie.append(p)
    return sortie


def _mots(ligne):
    """[(mot, styles, url, espace_avant)] : les morceaux coupés aux espaces ; un mot peut tenir sur plusieurs morceaux."""
    mots, espace = [], False
    for p in ligne:
        for i, bout in enumerate(re.split(r"(\s+)", p.texte)):
            if i % 2:
                espace = True
            elif bout:
                if mots and not espace:                      # suite du même mot dans un autre style (« **gras**, »)
                    mots[-1].append(Morceau(bout, p.styles, p.url))
                else:
                    mots.append([Morceau(bout, p.styles, p.url)])
                espace = False
    return mots


def _envelopper_ligne(ligne, largeur, prefixe, suite):
    lignes, courante, place = [], [Morceau(prefixe)] if prefixe else [], largeur - len(prefixe)
    debut = True
    for mot in _mots(ligne):
        long = sum(len(p.texte) for p in mot)
        if not debut and long + 1 > place:
            lignes.append(courante)
            courante, place, debut = ([Morceau(suite)] if suite else []), largeur - len(suite), True
        if not debut:
            # l'espace prend le style commun aux deux mots (un lien coupé par une espace reste souligné d'un bout à l'autre)
            avant = courante[-1]
            courante.append(Morceau(" ", avant.styles & mot[0].styles, avant.url if avant.url == mot[0].url else None))
            place -= 1
        while long > place and debut and place > 0 and long > largeur - len(suite):   # mot plus long qu'une ligne : coupé
            reste, coupe = [], place
            for p in mot:
                if coupe <= 0:
                    reste.append(p)
                elif len(p.texte) <= coupe:
                    courante.append(p)
                    coupe -= len(p.texte)
                else:
                    courante.append(Morceau(p.texte[:coupe], p.styles, p.url))
                    reste.append(Morceau(p.texte[coupe:], p.styles, p.url))
                    coupe = 0
            lignes.append(courante)
            courante, place, mot = ([Morceau(suite)] if suite else []), largeur - len(suite), reste
            long = sum(len(p.texte) for p in mot)
        courante.extend(mot)
        place -= long
        debut = False
    lignes.append(courante)
    return [_fusionner(x) for x in lignes]


def envelopper(texte, largeur, retrait=""):
    """Lignes d'écran (listes de morceaux) d'un texte de plusieurs lignes, coupées aux espaces pour tenir dans `largeur`
    colonnes : la syntaxe disparaît (les styles restent dans les morceaux), « • » ou « 1. » devant les éléments de liste,
    lignes suivantes d'un élément alignées sur son texte, une ligne vide entre deux blocs. Un texte vide donne [[]]."""
    largeur = max(largeur, len(retrait) + 10)
    sortie = []
    for b in blocs(texte):
        if sortie:
            sortie.append([Morceau(retrait.rstrip())] if retrait.rstrip() else [])
        for i, ligne in enumerate(b.lignes):
            marque = "• " if b.nature == "puces" else (f"{b.debut + i}. " if b.nature == "numeros" else "")
            sortie += _envelopper_ligne(ligne, largeur, retrait + marque, retrait + " " * len(marque))
    return sortie or [[]]


def morceaux_ligne(texte):
    """Morceaux d'un texte d'une seule ligne (étape, note du temps passé) : espaces et retours réduits à une espace."""
    return morceaux(" ".join((texte or "").split()))
