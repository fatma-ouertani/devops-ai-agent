# AIDA Manifest — Flask Application

## Application
- **Nom** : mon-api-flask
- **Framework** : flask
- **Langage** : python
- **Port** : 5000

## Dépendances
- **Base de données** : none
- **Fichiers existants** : none

## Commandes
- **Start command** : `gunicorn app:app --bind 0.0.0.0:5000 --workers 2`
- **Test command** : `pytest tests/ -v --tb=short`

## Variables d'environnement
```env
FLASK_ENV=production
FLASK_DEBUG=0
SECRET_KEY=change-me-in-production
LOG_LEVEL=info
PORT=5000
```

## Dockerfile
```dockerfile
FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd -m -u 1001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:5000/health || exit 1

CMD ["gunicorn", "app:app", "--bind", "0.0.0.0:5000", "--workers", "2"]
```
