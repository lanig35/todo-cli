"""Origine d'une tâche : champ facultatif `source` (aujourd'hui, le courriel reçu par `inbox mail` ou `inbox fetch`).

Un dictionnaire de textes courts : `type` (« mail »), `de` (nom affiché), `adresse`, `date` (envoi, AAAA-MM-JJ HH:MM) et `message_id`.
Absent des tâches qui n'ont pas d'origine : le champ n'est écrit que s'il y a quelque chose à garder.
"""

_CLES = ("type", "de", "adresse", "date", "message_id")
MAX = 500                                   # caractères par valeur


def normaliser(valeur):
    """Source valide (clés connues, textes sur une ligne de 500 caractères au plus), ou None si rien n'est exploitable."""
    if not isinstance(valeur, dict):
        return None
    source = {}
    for cle in _CLES:
        v = valeur.get(cle)
        if isinstance(v, str) and v.strip():
            source[cle] = " ".join(v.split())[:MAX]
    if not any(cle in source for cle in _CLES[1:]):
        return None
    source.setdefault("type", "mail")
    return source


def libelle(source):
    """Une phrase : « courriel de Alain <a@b.fr>, envoyé le 2026-12-05 14:02 »."""
    qui = source.get("adresse") or source.get("de") or "expéditeur inconnu"
    if source.get("de") and source.get("adresse"):
        qui = f"{source['de']} <{source['adresse']}>"
    envoi = f", envoyé le {source['date']}" if source.get("date") else ""
    return f"courriel de {qui}{envoi}"
