#!/usr/bin/env python3
"""Envoie une tâche à todo par RabbitMQ, avec pika seul : ce producteur n'a besoin ni de todo ni de sa base.

    pip install pika
    export AMQP_URL='amqp://producteur:mot-de-passe@serveur/todo'
    ./envoyer.py maison "Acheter du pain demain #courses"                  # texte : saisie rapide, une ligne = une tâche
    ./envoyer.py maison --json '{"titre": "Réparer le vélo", "priorite": "high", "etapes": ["Roue", "Chambre à air"]}'
    echo "Appeler le plombier" | ./envoyer.py maison -                    # depuis l'entrée standard

Le message part sur l'exchange `todo.taches` avec le nom du projet comme clé de routage : RabbitMQ le range dans la file
`todo.taches.<projet>`, que `todo amqp consume` transforme en tâche de la boîte de réception. Un projet inconnu du broker
finit dans la file `todo.inconnu`, un message refusé dans `todo.rejets` (`todo amqp rejects`).

Le message est persistant (`delivery_mode=2`), porte un `message_id` (un renvoi n'est traité qu'une fois) et attend la
confirmation du broker (*publisher confirms*) : si le script se termine sans erreur, RabbitMQ a bien le message.
"""
import json
import os
import sys
import time
import uuid
import warnings

import pika


def main(argv):
    if len(argv) < 2 or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    projet, reste = argv[0], argv[1:]
    en_json = reste[0] == "--json"
    if en_json:
        reste = reste[1:]
    texte = sys.stdin.read() if reste in ([], ["-"]) else "\n".join(reste)
    if en_json:
        json.loads(texte)                          # refuser ici un JSON mal formé, plutôt que dans la file des rejets
    url = os.environ.get("AMQP_URL", "amqp://guest:guest@localhost/todo")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)    # pika 1.5 : BlockingConnection annoncé obsolète
        connexion = pika.BlockingConnection(pika.URLParameters(url))
    try:
        canal = connexion.channel()
        canal.confirm_delivery()
        proprietes = pika.BasicProperties(content_type="application/json" if en_json else "text/plain; charset=utf-8",
                                          message_id=str(uuid.uuid4()), app_id="envoyer.py", timestamp=int(time.time()),
                                          delivery_mode=2)
        try:
            canal.basic_publish("todo.taches", projet, texte.encode("utf-8"), properties=proprietes)
        except pika.exceptions.ChannelClosedByBroker as e:     # ex. 403 : ce compte n'a pas le droit d'écrire pour ce projet
            print(f"Refusé par le broker : {e.reply_text}", file=sys.stderr)
            return 1
        print(f"Envoyé à {projet} : message_id {proprietes.message_id}")
    finally:
        connexion.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
