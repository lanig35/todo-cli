Certificats **de test uniquement** (jamais à utiliser ailleurs) : une autorité `ca.pem` (sa clé n'est pas gardée) et un
certificat de serveur `serveur.pem` / `serveur.key` pour l'adresse 127.0.0.1, valables cent ans. Ils servent au faux
CouchDB en HTTPS de `tests/test_couchdb.py` (réglage `[couchdb] ca_file`).
