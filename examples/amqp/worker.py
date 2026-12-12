#!/usr/bin/env python3
"""Worker d'exemple : prend les étapes confiées par todo dans une file de travail RabbitMQ, les « fait », et renvoie le résultat.

    pip install pika
    export AMQP_URL='amqp://worker:mot-de-passe@serveur/todo'
    ./worker.py maison                                   # simule le travail : 3 secondes par étape, puis « fait »
    ./worker.py maison --duree 0 --nom atelier-1         # nom affiché dans les notes et la sortie de `todo amqp consume`
    ./worker.py maison perso --commande ./faire-etape.sh # lance une commande par étape ; code ≠ 0 = échec

La commande reçoit l'étape par l'environnement (TODO_STEP_TEXT, TODO_STEP_ID, TODO_STEP_RANK, TODO_STEP_TOTAL, TODO_TASK_ID,
TODO_TASK_TITLE, TODO_PROJECT) et le message entier en JSON sur l'entrée standard ; la dernière ligne de sa sortie devient la
note du résultat. Elle n'est pas passée à un shell : rien du message n'est jamais inséré dans la ligne de commande.

Ce que montre l'exemple :
- **file de travail** : plusieurs workers lancés sur la même file se partagent les étapes (*round-robin*) ;
- **prefetch_count = 1** : un worker ne reçoit une nouvelle étape qu'après avoir acquitté la précédente (répartition équitable,
  un worker lent ne bloque pas les autres) ;
- **acquittement après le travail** : un worker arrêté en plein travail rend l'étape à la file, un autre la reprend ;
- **schéma RPC** : le résultat part vers `reply_to` (l'exchange todo.resultats) avec le même `correlation_id`
  (<projet>/<tâche>/<étape>) ; `todo amqp consume` coche l'étape, et en mode séquentiel la suivante part aussitôt.

Arrêt : Ctrl+C. Le compte RabbitMQ du worker a besoin de lire les files `todo.etapes.*` et d'écrire sur `todo.resultats`
(voir docs/amqp.md, « Un compte par worker »).
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import time
import warnings

import pika


def faire(message, args):
    """Fait le travail d'une étape ; retourne (statut, note)."""
    etape, tache = message["etape"], message["tache"]
    if not args.commande:
        time.sleep(args.duree)
        return "fait", ""
    env = {**os.environ, "TODO_STEP_TEXT": etape["texte"], "TODO_STEP_ID": etape["id"], "TODO_STEP_RANK": str(etape["rang"]),
           "TODO_STEP_TOTAL": str(etape["total"]), "TODO_TASK_ID": tache["id"], "TODO_TASK_TITLE": tache["titre"],
           "TODO_PROJECT": message["projet"]}
    try:
        r = subprocess.run(shlex.split(args.commande), input=json.dumps(message, ensure_ascii=False), capture_output=True,
                           text=True, env=env, timeout=args.delai)
    except (OSError, subprocess.TimeoutExpired) as e:
        return "echec", str(e)
    lignes = (r.stdout if r.returncode == 0 else (r.stderr or r.stdout)).strip().splitlines()
    return ("fait" if r.returncode == 0 else "echec"), (lignes[-1][:400] if lignes else "")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("projets", nargs="+", help="projet(s) dont on prend les étapes (file todo.etapes.<projet>)")
    p.add_argument("--duree", type=float, default=3, help="secondes de « travail » simulé par étape, sans --commande (3)")
    p.add_argument("--commande", help="commande à lancer pour chaque étape (code 0 = fait)")
    p.add_argument("--delai", type=float, default=300, help="secondes au plus par commande (300)")
    p.add_argument("--nom", default=f"worker@{os.uname().nodename}", help="nom du worker (app_id du résultat)")
    p.add_argument("--prefixe", default="todo", help="préfixe des noms ([amqp] prefix de todo)")
    p.add_argument("--count", type=int, help="s'arrêter après N étapes (essai)")
    args = p.parse_args()

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)          # pika 1.5 : BlockingConnection annoncé obsolète
        connexion = pika.BlockingConnection(pika.URLParameters(os.environ.get("AMQP_URL", "amqp://guest:guest@localhost/todo")))
    canal = connexion.channel()
    canal.confirm_delivery()
    canal.basic_qos(prefetch_count=1)
    faites = 0

    def recevoir(ch, methode, proprietes, corps):
        nonlocal faites
        message = json.loads(corps)
        etape = message["etape"]
        print(f"⚙️  {message['projet']} · {message['tache']['titre']} · étape {etape['rang']}/{etape['total']} : {etape['texte']}",
              flush=True)
        statut, note = faire(message, args)
        resultat = json.dumps({"statut": statut, "note": note}, ensure_ascii=False).encode("utf-8")
        ch.basic_publish(proprietes.reply_to or f"{args.prefixe}.resultats", "", resultat,
                         properties=pika.BasicProperties(content_type="application/json", correlation_id=proprietes.correlation_id,
                                                         app_id=args.nom, delivery_mode=2))
        ch.basic_ack(methode.delivery_tag)          # après le résultat : un arrêt avant rend l'étape à la file
        print(f"   {'✔️' if statut == 'fait' else '✖️'} {statut}" + (f" : {note}" if note else ""), flush=True)
        faites += 1
        if args.count and faites >= args.count:
            ch.stop_consuming()

    for projet in args.projets:
        canal.basic_consume(f"{args.prefixe}.etapes.{projet}", recevoir)
    print(f"👂 {args.nom} attend les étapes de : {', '.join(args.projets)} (Ctrl+C pour arrêter)", flush=True)
    try:
        canal.start_consuming()
    except KeyboardInterrupt:
        canal.stop_consuming()
    finally:
        connexion.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
