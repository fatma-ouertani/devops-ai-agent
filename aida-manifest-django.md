# AIDA Manifest — Django Application

## Application
- **Nom** : mon-app-django
- **Framework** : django
- **Langage** : python
- **Port** : 8000

## Dépendances
- **Base de données** : postgresql
- **Fichiers existants** : none

## Commandes
- **Start command** : `gunicorn myproject.wsgi:application --bind 0.0.0.0:8000 --workers 3`
- **Test command** : `python manage.py test --verbosity=2`

## Variables d'environnement
```env
DJANGO_SETTINGS_MODULE=myproject.settings.production
SECRET_KEY=change-me-in-production-use-50-chars-min
DEBUG=False
ALLOWED_HOSTS=*
DATABASE_URL=postgresql://user:password@postgres:5432/app
STATIC_ROOT=/app/staticfiles
LOG_LEVEL=INFO
```

## Dockerfile
```dockerfile
FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN python manage.py collectstatic --noinput || true

RUN useradd -m -u 1001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=15s --start-period=60s --retries=3 \
    CMD curl -f http://localhost:8000/ || exit 1

CMD ["gunicorn", "myproject.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3"]
```
