"""
AIDA — Parser de manifest .md
Permet le déploiement sans accès GitHub.
L'utilisateur fournit un fichier aida-manifest.md avec les infos nécessaires.
"""
import re
import structlog

logger = structlog.get_logger()

FRAMEWORK_PORT_MAP = {
    "django": 8000,
    "fastapi": 8000,
    "flask": 5000,
    "express": 3000,
    "nextjs": 3000,
    "nestjs": 3000,
    "next": 3000,
    "react": 3000,
    "vue": 3000,
    "nuxt": 3000,
    "go": 8080,
    "gin": 8080,
    "echo": 8080,
    "fiber": 8080,
    "spring": 8080,
}


def parse_manifest(content: str) -> dict:
    """
    Parse un fichier aida-manifest.md et retourne un dict
    compatible avec repo_info["detected"].
    """
    # Normaliser les fins de ligne Windows (\r\n → \n) et retirer les BOM
    content = content.replace('\r\n', '\n').replace('\r', '\n').lstrip('﻿')

    result = {
        "framework": "unknown",
        "language": "unknown",
        "port": 8000,
        "app_name": "aida-app",
        "start_command": "",
        "test_command": "",
        "env_vars": {},
        "dockerfile_content": "",
        "has_dockerfile": False,
        "has_requirements": False,
        "has_package_json": False,
        "has_github_actions": False,
        "has_terraform": False,
        "has_kubernetes": False,
        "dependencies_count": 0,
        "from_manifest": True,
    }

    lines = content.split("\n")

    for line in lines:
        l = line.strip()

        # Nom de l'application
        if "**Nom**" in l:
            m = re.search(r':\s*(.+)', l)
            if m:
                raw = m.group(1).strip().strip('`').strip()
                result["app_name"] = (
                    re.sub(r'[^a-z0-9-]', '-', raw.lower()).strip('-')[:30]
                    or "aida-app"
                )

        # Framework
        elif "**Framework**" in l:
            m = re.search(r':\s*`?(\w+)', l)
            if m:
                fw = m.group(1).strip().lower()
                result["framework"] = fw
                result["port"] = FRAMEWORK_PORT_MAP.get(fw, 8000)

        # Langage
        elif "**Langage**" in l:
            m = re.search(r':\s*`?(\w+)', l)
            if m:
                result["language"] = m.group(1).strip().lower()

        # Port
        elif "**Port**" in l:
            m = re.search(r':\s*`?(\d+)', l)
            if m:
                result["port"] = int(m.group(1))

        # Start command
        elif "**Start command**" in l:
            m = re.search(r'`([^`]+)`', l)
            if m:
                result["start_command"] = m.group(1)

        # Test command
        elif "**Test command**" in l:
            m = re.search(r'`([^`]+)`', l)
            if m:
                result["test_command"] = m.group(1)

        # Fichiers existants
        elif "**Fichiers existants**" in l:
            low = l.lower()
            if "dockerfile" in low:
                result["has_dockerfile"] = True
            if "cicd" in low or "ci/cd" in low:
                result["has_github_actions"] = True
            if "terraform" in low:
                result["has_terraform"] = True
            if "kubernetes" in low:
                result["has_kubernetes"] = True

    # ── Détection Dockerfile — 4 niveaux par ordre de confiance ─────────────────

    # Niveau 1 : tag de bloc de code explicitement dockerfile/docker
    _tagged = re.search(
        r'```[ \t]*docker(?:file)?[ \t]*\n(.*?)```',
        content, re.DOTALL | re.IGNORECASE,
    )
    if _tagged:
        result["dockerfile_content"] = _tagged.group(1).strip()
        result["has_dockerfile"] = True

    # Niveau 2 : n'importe quel bloc de code dont la 1re instruction est FROM
    if not result["has_dockerfile"]:
        for _blk in re.finditer(r'```[^\n]*\n(.*?)```', content, re.DOTALL):
            _blk_txt = _blk.group(1).strip()
            _first = next(
                (l.strip() for l in _blk_txt.splitlines()
                 if l.strip() and not l.strip().startswith('#')),
                ''
            )
            if _first.upper().startswith('FROM '):
                result["dockerfile_content"] = _blk_txt
                result["has_dockerfile"] = True
                break

    # Niveau 3 : section ## Dockerfile ou ### Dockerfile dans le document
    if not result["has_dockerfile"]:
        if re.search(r'^#{1,4}\s*Dockerfile', content, re.MULTILINE | re.IGNORECASE):
            result["has_dockerfile"] = True

    # Niveau 4 : ligne "Fichiers existants" mentionne dockerfile/docker
    if not result["has_dockerfile"]:
        for _ln in content.split("\n"):
            _ll = _ln.strip().lower()
            if "fichiers existants" in _ll and ("dockerfile" in _ll or "docker" in _ll):
                result["has_dockerfile"] = True
                break

    # Synchronisation finale — guarantee : si le contenu est là, le flag aussi
    if result.get("dockerfile_content"):
        result["has_dockerfile"] = True

    # Extraire les variables d'environnement
    env_blocks = re.findall(
        r'```(?:env|bash|shell|)?\n((?:[A-Z_][A-Z0-9_]*=.+\n?)+)```',
        content
    )
    for block in env_blocks:
        for env_line in block.strip().split("\n"):
            if "=" in env_line and not env_line.startswith("#"):
                key, _, val = env_line.partition("=")
                result["env_vars"][key.strip()] = val.strip()

    # Framework non déclaré explicitement (pas de ligne **Framework**) → le déduire
    # du CONTENU du .md (django/fastapi/flask…). Défaut : python-generic (PAS flask).
    if result["framework"] == "unknown":
        low = content.lower()
        for fw in ("django", "fastapi", "flask", "starlette",
                   "express", "nestjs", "nextjs", "spring", "quarkus", "rails", "laravel"):
            if re.search(rf'\b{re.escape(fw)}\b', low):
                result["framework"] = fw
                result["port"] = FRAMEWORK_PORT_MAP.get(fw, 8000)
                break
        else:
            result["framework"] = "python-generic"

    # Déduire le langage depuis le framework si non spécifié
    if result["language"] == "unknown":
        if result["framework"] in ("django", "fastapi", "flask", "starlette", "tornado", "python-generic"):
            result["language"] = "python"
        elif result["framework"] in ("express", "nextjs", "nestjs", "next", "react", "vue", "nuxt", "fastify", "koa"):
            result["language"] = "javascript"
        elif result["framework"] in ("gin", "go", "echo", "fiber"):
            result["language"] = "go"
        elif result["framework"] in ("spring", "quarkus", "micronaut"):
            result["language"] = "java"

    logger.info(
        "manifest_parsed",
        framework=result["framework"],
        language=result["language"],
        port=result["port"],
        app_name=result["app_name"],
        has_dockerfile=result["has_dockerfile"],
        env_vars_count=len(result["env_vars"]),
    )

    return result


def manifest_to_repo_info(manifest: dict) -> dict:
    """
    Convertit le manifest parsé en format repo_info compatible avec AIDA.
    Remplace analyze_repo() quand il n'y a pas d'URL GitHub.
    """
    detected = {
        **manifest,
        "repo": manifest["app_name"],
        "owner": "manifest",
        "name": manifest["app_name"],
        "description": "Déployé depuis manifest AIDA",
        "default_branch": "main",
        "repo_size_kb": 0,
        "stars": 0,
        "is_private": True,
        "has_tests": bool(manifest.get("test_command")),
        "project_type": "api",
        "existing_files": {},
        "secondary_languages": [],
        "framework_version": None,
        "test_framework": None,
        "has_docker_compose": False,
        "has_pom_xml": False,
        "has_gradle": False,
        "has_pipfile": False,
        "has_poetry": False,
        "has_readme": False,
        "has_contributing": False,
        "has_changelog": False,
        "has_license": False,
        "has_database_migrations": False,
        "has_frontend": False,
        "has_api": True,
        "has_helm": False,
        "has_dependabot": False,
        "has_security_policy": False,
        "has_linting": False,
        "has_coverage": False,
        "has_health_endpoint": False,
        "has_metrics": False,
        "has_logging_config": False,
        "has_gitlab_ci": False,
        "has_jenkins": False,
        "has_circleci": False,
        "has_travis": False,
        "has_env_file": bool(manifest.get("env_vars")),
        "has_env_example": False,
        "has_gitignore": False,
        "exposed_secrets_risk": False,
        "files": [],
        "all_files_count": 0,
        "terraform_files": [],
        "kubernetes_files": [],
        "github_actions_workflows": [],
    }
    return {"error": None, "detected": detected}


def generate_manifest_template() -> str:
    """Génère un template de manifest .md vide à télécharger."""
    return """# AIDA Manifest — Informations de déploiement

## Application
- **Nom** : mon-application
- **Framework** : django
- **Langage** : python
- **Port** : 8000

## Dépendances
- **Base de données** : postgresql
- **Fichiers existants** : dockerfile

## Commandes
- **Start command** : `gunicorn myapp.wsgi:application --bind 0.0.0.0:8000`
- **Test command** : `python manage.py test`

## Variables d'environnement
DATABASE_URL=postgresql://user:pass@host:5432/db
SECRET_KEY=your-secret-key
DEBUG=false
ALLOWED_HOSTS=*

## Dockerfile (optionnel — collez le vôtre ici)
```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
EXPOSE 8000
CMD ["gunicorn", "myapp.wsgi:application", "--bind", "0.0.0.0:8000"]
```
"""