#!/usr/bin/env python3
"""Mesure les temps de réponse de l'interface web de `todo serve` à partir de l'en-tête Server-Timing (4.48.0).

Lecture seule : le script se connecte comme un navigateur, affiche chaque page plusieurs fois et ne modifie rien. Il sert à
prendre une mesure de référence avant une amélioration, puis à comparer :

    TODO_SERVER_TOKEN=… python3 mesurer_web.py --url http://127.0.0.1:8765 --enregistrer avant.json
    … (mise à jour de todo, redémarrage du serveur) …
    TODO_SERVER_TOKEN=… python3 mesurer_web.py --url http://127.0.0.1:8765 --comparer avant.json

Pour chaque page : la médiane et le pire du temps total mesuré par le serveur, le nombre d'appels au CLI et leur détail (pour la
mesure médiane). Depuis 4.49.0, les appels d'une page peuvent tourner en même temps : le total est alors plus petit que leur somme.

Nécessite `requests` (pip install requests, ou l'extra `todo-cli[tui]`). Le serveur doit avoir `[server] timing = true` (le
défaut). Les actions (terminer, déplacer…) ne sont pas mesurées ici, pour ne rien modifier : voir l'onglet Réseau du navigateur.
"""
import argparse
import json
import os
import re
import statistics
import sys

try:
    import requests
except ImportError:
    sys.exit("requests n'est pas installé : pip install requests")

PAGES = ["/", "/agenda", "/inbox", "/board", "/stats", "/archive", "/views", "/system"]
DELAI = 60                                   # secondes accordées à une page


def lire_jeton(args):
    """Jeton du serveur : --token-file, sinon la variable TODO_SERVER_TOKEN."""
    if args.token_file:
        with open(os.path.expanduser(args.token_file), encoding="utf-8") as f:
            return f.read().strip()
    jeton = os.environ.get("TODO_SERVER_TOKEN", "")
    if not jeton:
        sys.exit("jeton manquant : TODO_SERVER_TOKEN ou --token-file")
    return jeton


def connecter(url, jeton):
    """Session `requests` connectée à l'interface web : formulaire /login, avec son jeton CSRF ; le cookie reste dans la session."""
    session = requests.Session()
    page = session.get(f"{url}/login", timeout=DELAI)
    page.raise_for_status()
    trouve = re.search(r'name="csrf" value="([^"]+)"', page.text)
    if not trouve:
        sys.exit("page /login inattendue (interface web désactivée ? [server] web)")
    reponse = session.post(f"{url}/login", data={"jeton": jeton, "csrf": trouve.group(1)}, timeout=DELAI)
    if reponse.url.rstrip("/").endswith("/login"):         # renvoyé vers /login : jeton refusé
        sys.exit("connexion refusée : jeton invalide ?")
    return session


def analyser(entete):
    """En-tête Server-Timing → (total en ms, [(commande, ms), …])."""
    appels, total = [], None
    for entree in filter(None, (e.strip() for e in (entete or "").split(","))):
        nom, _, reste = entree.partition(";")
        desc = re.search(r'desc="([^"]*)"', reste)
        dur = re.search(r"dur=([\d.]+)", reste)
        if nom == "total" and dur:
            total = float(dur.group(1))
        elif dur:
            appels.append((desc.group(1) if desc else nom, float(dur.group(1))))
    return total, appels


def mesurer(session, url, page, repetitions):
    """Affiche `page` `repetitions` fois ; médiane, pire cas et détail des appels de l'essai médian."""
    essais = []
    for _ in range(repetitions):
        reponse = session.get(url + page, timeout=DELAI)
        if not reponse.ok:
            return {"page": page, "erreur": reponse.status_code}
        total, appels = analyser(reponse.headers.get("Server-Timing"))
        if total is None:
            sys.exit(f"{page} : pas d'en-tête Server-Timing ([server] timing = false, ou serveur antérieur à 4.48.0)")
        essais.append((total, appels))
    essais.sort(key=lambda e: e[0])
    median = essais[len(essais) // 2]
    return {"page": page, "mediane_ms": round(statistics.median(e[0] for e in essais), 1),
            "pire_ms": round(essais[-1][0], 1), "appels": len(median[1]),
            "detail": [{"commande": c, "ms": round(d, 1)} for c, d in median[1]]}


def afficher(resultats, reference=None):
    """Tableau des résultats ; avec une référence, la médiane d'avant et l'écart en pourcentage."""
    avant = {r["page"]: r for r in (reference or {}).get("pages", [])}
    entete = f"{'page':<10} {'médiane':>9} {'pire':>9} {'appels':>6}" + (f" {'avant':>9} {'écart':>8}" if reference else "")
    print(entete)
    print("-" * len(entete))
    for r in resultats:
        if "erreur" in r:
            print(f"{r['page']:<10} erreur HTTP {r['erreur']}")
            continue
        ligne = f"{r['page']:<10} {r['mediane_ms']:>7.0f}ms {r['pire_ms']:>7.0f}ms {r['appels']:>6}"
        if reference and "mediane_ms" in avant.get(r["page"], {}):
            a = avant[r["page"]]["mediane_ms"]
            ligne += f" {a:>7.0f}ms {(r['mediane_ms'] - a) / a * 100:>+7.0f}%"
        print(ligne)
        print(" " * 11 + ", ".join(f"{d['commande']} {d['ms']:.0f}" for d in r["detail"]))


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--url", default="http://127.0.0.1:8765", help="adresse de todo serve")
    p.add_argument("--token-file", help="fichier qui contient le jeton (sinon TODO_SERVER_TOKEN)")
    p.add_argument("--repetitions", type=int, default=7, help="affichages par page (7 par défaut)")
    p.add_argument("--pages", nargs="+", default=PAGES, help="pages à mesurer")
    p.add_argument("--enregistrer", metavar="FICHIER", help="garder les résultats (JSON) comme référence")
    p.add_argument("--comparer", metavar="FICHIER", help="comparer à une référence enregistrée")
    args = p.parse_args()
    url = args.url.rstrip("/")
    try:
        session = connecter(url, lire_jeton(args))
        session.get(url + "/", timeout=DELAI)                  # première visite : remplit le cache de navigation
        resultats = [mesurer(session, url, page, max(1, args.repetitions)) for page in args.pages]
    except requests.RequestException as e:
        sys.exit(f"serveur injoignable ou en erreur : {e}")
    reference = None
    if args.comparer:
        with open(args.comparer, encoding="utf-8") as f:
            reference = json.load(f)
    afficher(resultats, reference)
    if args.enregistrer:
        with open(args.enregistrer, "w", encoding="utf-8") as f:
            json.dump({"url": url, "pages": resultats}, f, ensure_ascii=False, indent=2)
        print(f"\nrésultats enregistrés dans {args.enregistrer}")


if __name__ == "__main__":
    main()
