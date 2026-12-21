#!/usr/bin/env python3
"""Worker IA d'exemple, sans todo : prend les demandes d'enrichissement de la file RabbitMQ `todo.ia`, appelle l'API
d'Anthropic avec SA clé, et renvoie la réponse. Il ne lit ni la base todo ni sa configuration.

    pip install pika requests
    export AMQP_URL='amqp://worker:mot-de-passe@serveur/todo'
    export ANTHROPIC_API_KEY='sk-ant-…'
    ./ia_worker.py                         # Ctrl+C pour arrêter
    ./ia_worker.py --nom gpu-1 --count 5

Le contrat, côté RabbitMQ (todo `[ai] via = amqp`, `todo inbox enrich`) :
- la demande (JSON) contient tout ce qu'il faut pour appeler l'API : `modele`, `systeme` (les consignes de todo),
  `message` (le courriel, entre balises), `max_tokens`, et `tache` (`id`, `titre`) pour l'affichage ;
- la réponse part vers `reply_to` (l'exchange todo.ia.resultats), avec le même `correlation_id` :
  `{"statut": "fait", "proposition": {…l'objet JSON rendu par l'IA…}}` ou `{"statut": "echec", "raison": "…"}` ;
- facultatif (4.74.0) : `"appel": {"ok", "modele", "usage", "duree"}` avec les jetons de la réponse de l'API ; `consume` les
  compte dans `todo report ai` (sans lui, l'appel n'est pas compté) ;
- `todo amqp consume` valide la proposition (longueurs, dates, tags réservés…) et l'applique : le worker n'a rien à
  vérifier, et une réponse mal formée ne peut rien casser.

C'est le même rôle que `todo amqp ai-worker`, écrit avec pika et requests seulement, pour montrer qu'un worker peut être
n'importe quel programme qui respecte ce contrat (sur une autre machine, dans un autre langage…).
"""
import argparse
import json
import os
import socket
import sys
import time
import warnings

import pika
import requests

API = os.environ.get("ANTHROPIC_URL", "https://api.anthropic.com/v1/messages")


def appeler(demande, cle):
    """(texte de la réponse, description de l'appel avec ses jetons), ou une exception."""
    debut = time.monotonic()
    r = requests.post(API, timeout=60, headers={"x-api-key": cle, "anthropic-version": "2023-06-01",
                                                 "content-type": "application/json"},
                      json={"model": demande["modele"], "max_tokens": demande.get("max_tokens", 1024),
                            "system": demande["systeme"], "messages": [{"role": "user", "content": demande["message"]}]})
    r.raise_for_status()
    reponse = r.json()
    appel = {"ok": True, "modele": reponse.get("model") or demande["modele"], "usage": reponse.get("usage") or {},
             "duree": round(time.monotonic() - debut, 3)}
    return "".join(b.get("text", "") for b in reponse.get("content", []) if b.get("type") == "text"), appel


def proposition(texte):
    """L'objet JSON de la réponse (du texte autour est toléré)."""
    debut, fin = texte.find("{"), texte.rfind("}")
    if debut < 0 or fin < debut:
        raise ValueError("réponse sans JSON")
    return json.loads(texte[debut:fin + 1])


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--nom", default=f"ia_worker@{socket.gethostname()}", help="nom du worker (app_id de la réponse)")
    p.add_argument("--prefixe", default="todo", help="préfixe des noms ([amqp] prefix de todo)")
    p.add_argument("--count", type=int, help="s'arrêter après N demandes")
    args = p.parse_args()
    cle = os.environ.get("ANTHROPIC_API_KEY")
    if not cle:
        sys.exit("ANTHROPIC_API_KEY manque")

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)          # pika 1.5 : BlockingConnection annoncé obsolète
        connexion = pika.BlockingConnection(pika.URLParameters(os.environ.get("AMQP_URL", "amqp://guest:guest@localhost/todo")))
    canal = connexion.channel()
    canal.confirm_delivery()
    canal.basic_qos(prefetch_count=1)            # une demande à la fois
    faites = 0

    def recevoir(ch, methode, proprietes, corps):
        nonlocal faites
        demande = json.loads(corps)
        print(f"🤖 {demande['tache']['titre']} …", end=" ", flush=True)
        appel = None
        try:
            texte, appel = appeler(demande, cle)
            reponse = {"statut": "fait", "proposition": proposition(texte), "appel": appel}
            print(f"proposition prête ({sum(v for v in appel['usage'].values() if isinstance(v, int))} jetons)", flush=True)
        except Exception as e:                   # API injoignable, quota, réponse illisible : un échec, pas un plantage
            reponse = {"statut": "echec", "raison": f"{type(e).__name__} : {e}"[:200],
                       "appel": {**appel, "code": "invalid_json"} if appel else {"ok": False, "code": type(e).__name__[:40]}}
            print(f"échec ({reponse['raison']})", flush=True)
        ch.basic_publish(proprietes.reply_to or f"{args.prefixe}.ia.resultats", "", json.dumps(reponse, ensure_ascii=False).encode(),
                         properties=pika.BasicProperties(content_type="application/json", delivery_mode=2, app_id=args.nom,
                                                         correlation_id=proprietes.correlation_id))
        ch.basic_ack(methode.delivery_tag)       # après la réponse : un worker arrêté avant rend la demande à la file
        faites += 1
        if args.count and faites >= args.count:
            ch.stop_consuming()

    canal.basic_consume(f"{args.prefixe}.ia", recevoir)
    print(f"👂 {args.nom} attend les demandes de {args.prefixe}.ia (Ctrl+C pour arrêter)", flush=True)
    try:
        canal.start_consuming()
    except KeyboardInterrupt:
        canal.stop_consuming()
    finally:
        connexion.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
