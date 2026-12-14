#!/usr/bin/env python3
"""Producteur d'exemple : envoyer une tâche à todo par Redis, avec redis-py seul (sans todo-cli).

    pip install redis
    REDIS_URL=redis://domotique:mot-de-passe@pi.local:6379/0 python3 envoyer.py maison "Acheter du pain demain #courses"
    python3 envoyer.py maison --json '{"titre": "Rappeler le garage", "date_echeance": "2026-12-16", "tags": ["auto"]}'

Le message part dans le stream todo:inbox:<projet> (préfixe réglable par REDIS_PREFIX) :
  - `text` : de la saisie rapide (une ligne = une tâche) ;
  - `task` : un objet JSON aux champs de POST /api/v1/tasks (titre, description, priorite, date_echeance, tags, etapes…) ;
  - `id`   : un identifiant unique du message ; `todo redis listen` ignore un message dont l'id a déjà été traité, ce qui
             permet de renvoyer sans risque de doublon après une erreur réseau.

Le compte n'a besoin que de XADD sur son ou ses streams (règle ACL de « domotique » dans `todo redis setup --dry-run`).
"""
import json
import os
import sys
import uuid

import redis


def main(argv):
    if len(argv) < 2 or (argv[1] == "--json" and len(argv) < 3):
        sys.exit(__doc__)
    projet = argv[0]
    if argv[1] == "--json":
        donnees = json.loads(argv[2])
        if not isinstance(donnees, dict):
            sys.exit("--json attend un objet")
        champs = {"task": json.dumps(donnees, ensure_ascii=False)}
    else:
        champs = {"text": " ".join(argv[1:])}
    champs.update(id=str(uuid.uuid4()), source="envoyer.py")
    client = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"), socket_timeout=5)
    cle = f"{os.environ.get('REDIS_PREFIX', 'todo:')}inbox:{projet}"
    try:
        ident = client.xadd(cle, champs)
    except redis.RedisError as e:
        sys.exit(f"envoi impossible : {e}")
    print(f"envoyé dans {cle} : {ident.decode() if isinstance(ident, bytes) else ident} (id {champs['id']})")


if __name__ == "__main__":
    main(sys.argv[1:])
