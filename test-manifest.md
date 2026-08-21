# AIDA Manifest — Informations de déploiement

## Application
- **Nom** : mon-app-flask
- **Framework** : flask
- **Langage** : python
- **Port** : 5000

## Dépendances
- **Base de données** : postgresql
- **Fichiers existants** : none

## Commandes
- **Start command** : `gunicorn app:app --bind 0.0.0.0:5000`
- **Test command** : `pytest`

## Variables d'environnement
DATABASE_URL=postgresql://user:pass@host:5432/db
SECRET_KEY=mysecretkey
DEBUG=false
