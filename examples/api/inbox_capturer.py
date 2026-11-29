#!/usr/bin/env python3
"""Capture dans la boîte `todo` par l'API REST : un script autonome (bibliothèque standard seule, pas même `requests`).

    TODO_SERVER_TOKEN=… python3 inbox_capturer.py "Appeler Paul demain !high"
    echo "Arroser les plantes" | python3 inbox_capturer.py            # texte sur l'entrée standard (une ligne = une tâche)
    python3 inbox_capturer.py --litteral "Réunion #3 !urgent"         # sans saisie rapide
    python3 inbox_capturer.py --doublons "Idée déjà notée"            # crée même si elle est déjà dans la boîte
    python3 inbox_capturer.py -p perso "Réserver le gîte"             # un autre projet

Variables : TODO_CLIENT_URL (défaut http://127.0.0.1:8765), TODO_SERVER_TOKEN (ou TODO_CLIENT_TOKEN).
Pratique derrière un raccourci de téléphone (Termux, Shortcuts avec un tunnel SSH) ou un script de sauvegarde de notes.
Code de sortie : 0 (capturé, ou déjà dans la boîte), 1 (refusé ou serveur injoignable), 2 (usage).
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


def capturer(texte, url, jeton, projet=None, saisie_rapide=True, doublons=False, delai=15):
    """Liste des tâches créées (vide si tout était déjà dans la boîte) ; urllib.error.HTTPError si le serveur refuse."""
    adresse = url.rstrip("/") + "/api/v1/inbox" + ("?" + urllib.parse.urlencode({"project": projet}) if projet else "")
    requete = urllib.request.Request(
        adresse, method="POST", data=json.dumps({"texte": texte, "saisie_rapide": saisie_rapide, "doublons": doublons}).encode(),
        headers={"Authorization": "Bearer " + jeton, "Content-Type": "application/json"})
    with urllib.request.urlopen(requete, timeout=delai) as reponse:
        return json.load(reponse)["tasks"]


def main(argv=None):
    p = argparse.ArgumentParser(description="Capture dans la boîte todo (API REST).")
    p.add_argument("texte", nargs="*", help="texte à capturer ; sinon lu sur l'entrée standard")
    p.add_argument("-p", "--projet")
    p.add_argument("--litteral", action="store_true", help="texte pris tel quel : ni date, ni priorité, ni tag interprétés")
    p.add_argument("--doublons", action="store_true", help="crée aussi une ligne déjà présente dans la boîte")
    args = p.parse_args(argv)
    texte = " ".join(args.texte) if args.texte else ("" if sys.stdin.isatty() else sys.stdin.read())
    jeton = os.environ.get("TODO_CLIENT_TOKEN") or os.environ.get("TODO_SERVER_TOKEN", "")
    if not texte.strip() or not jeton:
        print("usage : TODO_SERVER_TOKEN=… inbox_capturer.py \"texte\"   (ou le texte sur l'entrée standard)", file=sys.stderr)
        return 2
    try:
        creees = capturer(texte, os.environ.get("TODO_CLIENT_URL", "http://127.0.0.1:8765"), jeton, args.projet,
                          not args.litteral, args.doublons)
    except urllib.error.HTTPError as e:
        try:
            message = json.load(e)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = e.reason
        print(f"refusé (HTTP {e.code}) : {message}", file=sys.stderr)
        return 1
    except (urllib.error.URLError, OSError) as e:
        print(f"serveur injoignable : {getattr(e, 'reason', e)}", file=sys.stderr)
        return 1
    for t in creees:
        print(f"📥 {t['titre']}  ({t['id'][:8]})")
    if not creees:
        print("Déjà dans la boîte : rien d'ajouté.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
