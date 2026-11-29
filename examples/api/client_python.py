#!/usr/bin/env python3
"""Visite guidée du client Python (`todo_cli.client.Client`) : tâches, ETag, actions, erreurs et boîte de capture.

    pip install requests                  # seule dépendance du client
    export TODO_SERVER_TOKEN=…            # le jeton du serveur (`todo serve` doit tourner)
    python3 examples/api/client_python.py # ATTENTION : crée de vraies tâches, puis les supprime

Variables : TODO_CLIENT_URL (défaut http://127.0.0.1:8765), PROJET (défaut : le projet courant du serveur).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))      # lancé depuis un clone, sans installation
from todo_cli.client import Client, ErreurClient  # noqa: E402

c = Client(os.environ.get("TODO_CLIENT_URL", "http://127.0.0.1:8765"), os.environ["TODO_SERVER_TOKEN"])
projet = os.environ.get("PROJET")                                       # None : le projet courant du serveur
print("serveur :", c.sante())

# -- une tâche : ajouter / modifier / agir. Chaque écriture rend (tâche, etag).
tache, etag = c.ajouter({"titre": "Préparer la démo", "priorite": "high", "tags": ["exemple"], "date_echeance": "+2d"}, projet)
print("créée :", tache["titre"], tache["date_echeance"])

# L'etag protège des modifications concurrentes : si la tâche a changé depuis, le serveur répond 412.
tache, etag = c.modifier(tache["id"], {"description": "à montrer jeudi", "ajouter_tags": ["demo"]}, projet, etag)
tache, etag = c.action(tache["id"], "postpone", {"to": "+3d", "note": "salle indisponible"}, projet, etag)
print("reportée au", tache["date_echeance"], "| tags :", tache["tags"])

try:
    c.modifier(tache["id"], {"titre": "Écrasement ?"}, projet, etag='"obsolète"')
except ErreurClient as e:
    print(f"refusé comme prévu : HTTP {e.statut} {e.code} (conflit : {e.conflit}) ; etag courant {e.etag}")

# -- lire : filtres = options de `todo list` en paramètres
for t in c.taches(projet, status="todo", tag="exemple", sort="due", limit=5):
    print("à faire :", t["titre"])
print("statistiques :", c.stats(projet)["total"], "tâche(s)")

# -- la boîte de capture
creees = c.capturer("Idée : écrire un article\n  sur le client Python\nAcheter du café !low", projet)
print(len(creees), "capture(s) :", [t["titre"] for t in creees])
for t in c.boite(projet):
    print(f"  dans la boîte : {t['age_jours']} j  {t['titre']}")
if creees:
    trie, _ = c.trier(creees[0]["id"], projet)                          # « c'est trié » : retire seulement le tag de la boîte
    print("triée :", trie["titre"], "→ tags", trie["tags"])

# -- la checklist d'une tâche : étapes désignées par leur numéro (ou leur identifiant stable, « s3 »)
voyage, _ = c.ajouter({"titre": "Préparer le voyage", "tags": ["exemple"], "etapes": ["Réserver le train", "Faire les valises"]}, projet)
voyage, _ = c.ajouter_etapes(voyage["id"], ["Prendre les billets", "Arroser les plantes"], projet)
voyage, _ = c.cocher_etape(voyage["id"], 1, projet)
voyage, _ = c.deplacer_etape(voyage["id"], 4, 2, projet)
print("progression :", voyage["progression"], "|", [("✓" if e["fait"] else "·") + " " + e["texte"] for e in voyage["etapes"]])

# -- ménage : l'exemple ne laisse rien derrière lui
for t in c.taches(projet, tag="exemple") + creees:
    try:
        c.supprimer(t["id"], projet)
    except ErreurClient:
        pass
