"""
AIDA — GitHub Tool (version enrichie)
Analyse complète d'un repo Git pour alimenter le Planner.

Ce qui est détecté :
- Langage principal + langages secondaires
- Framework (Flask, Django, FastAPI, Express, Spring, etc.)
- Infrastructure existante (Dockerfile, docker-compose, Terraform, K8s)
- CI/CD existant (GitHub Actions, GitLab CI, Jenkins, CircleCI)
- Qualité du code (tests, linting, coverage)
- Sécurité (fichiers secrets, .env exposés)
- Dépendances et versions
- Structure du projet (microservices, monolith, API)
- Environnements configurés

Pourquoi c'est important : plus AIDA détecte, plus la stratégie
choisie par l'Intent Compiler est adaptée à la réalité du projet.
"""
import httpx
import base64
import json
import structlog
from backend.config import settings

logger = structlog.get_logger()


def _parse_repo_url(url: str) -> tuple[str, str]:
    url = url.rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    parts = url.split("/")
    if len(parts) >= 2:
        return parts[-2], parts[-1]
    raise ValueError(f"URL GitHub invalide : {url}")


async def _get_headers() -> dict:
    """Headers avec token Vault si disponible."""
    headers = {"Accept": "application/vnd.github.v3+json"}
    try:
        from backend.tools.vault_client import get_github_token
        token = await get_github_token()
        if token and not token.startswith("ghp_VOTRE") and len(token) > 20:
            headers["Authorization"] = f"token {token}"
            logger.info("github_using_vault_token")
    except Exception:
        if settings.github_token:
            headers["Authorization"] = f"token {settings.github_token}"
    return headers


async def _get_file_content(client, owner, repo, path, headers) -> str:
    """Récupère et décode le contenu d'un fichier GitHub."""
    try:
        resp = await client.get(
            f"https://api.github.com/repos/{owner}/{repo}/contents/{path}",
            headers=headers
        )
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict) and "content" in data:
                return base64.b64decode(data["content"]).decode("utf-8", errors="ignore")
    except Exception:
        pass
    return ""


async def _list_directory(client, owner, repo, path, headers) -> list:
    """Liste les fichiers d'un dossier."""
    try:
        resp = await client.get(
            f"https://api.github.com/repos/{owner}/{repo}/contents/{path}",
            headers=headers
        )
        if resp.status_code == 200:
            items = resp.json()
            if isinstance(items, list):
                return items
    except Exception:
        pass
    return []


def _detect_framework_from_requirements(content: str) -> str:
    """Détecte le framework Python depuis requirements.txt."""
    content = content.lower()
    if "fastapi" in content:
        return "fastapi"
    elif "flask" in content:
        return "flask"
    elif "django" in content:
        return "django"
    elif "tornado" in content:
        return "tornado"
    elif "starlette" in content:
        return "starlette"
    elif "aiohttp" in content:
        return "aiohttp"
    return "python-generic"


def _detect_framework_from_package_json(content: str) -> str:
    """Détecte le framework Node depuis package.json."""
    content = content.lower()
    try:
        pkg = json.loads(content)
        deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
        dep_names = [k.lower() for k in deps.keys()]
        if "express" in dep_names:
            return "express"
        elif "next" in dep_names:
            return "nextjs"
        elif "nuxt" in dep_names:
            return "nuxtjs"
        elif "react" in dep_names:
            return "react"
        elif "vue" in dep_names:
            return "vue"
        elif "angular" in dep_names or "@angular/core" in dep_names:
            return "angular"
        elif "nestjs" in dep_names or "@nestjs/core" in dep_names:
            return "nestjs"
        elif "fastify" in dep_names:
            return "fastify"
        elif "koa" in dep_names:
            return "koa"
    except Exception:
        if "express" in content:
            return "express"
    return "node-generic"


def _detect_java_framework(files: list, content_map: dict) -> str:
    """Détecte le framework Java."""
    file_names = [f.lower() for f in files]
    pom = content_map.get("pom.xml", "").lower()
    if "spring-boot" in pom or "springframework" in pom:
        return "spring-boot"
    elif "quarkus" in pom:
        return "quarkus"
    elif "micronaut" in pom:
        return "micronaut"
    elif "pom.xml" in file_names:
        return "java-maven"
    elif "build.gradle" in file_names:
        return "java-gradle"
    return "java-generic"


def _analyze_terraform_content(content: str) -> dict:
    issues = []
    has_provider = "provider " in content or "terraform {" in content
    has_backend = "backend " in content
    resources = [l.strip() for l in content.split("\n") if l.strip().startswith("resource ")]
    if not has_provider:
        issues.append("Aucun provider configuré")
    if not has_backend:
        issues.append("Pas de backend (state local)")
    if "latest" in content:
        issues.append("Version image non pinned (latest)")
    if "0.0.0.0/0" in content:
        issues.append("Règle firewall trop permissive")
    return {
        "type": "terraform",
        "has_provider": has_provider,
        "has_backend": has_backend,
        "resources_count": len(resources),
        "issues": issues,
        "quality_score": max(0, 100 - len(issues) * 15),
    }


def _analyze_cicd_content(content: str) -> dict:
    issues = []
    cl = content.lower()
    has_tests = any(k in cl for k in ["pytest", "jest", "mvn test", "npm test", "go test"])
    has_docker = "docker/build-push-action" in cl or "docker build" in cl
    has_push = "push: true" in cl or "docker push" in cl
    has_sonar = "sonar" in cl
    has_v4 = "actions/checkout@v4" in cl
    has_trivy = "trivy" in cl
    if not has_tests:
        issues.append("Aucun step de tests")
    if not has_docker:
        issues.append("Pas de build Docker")
    if not has_push:
        issues.append("Pas de push registry")
    if not has_sonar:
        issues.append("SonarQube absent")
    if not has_v4:
        issues.append("checkout pas en @v4")
    if not has_trivy:
        issues.append("Scan sécurité Trivy absent")
    return {
        "type": "cicd",
        "has_tests": has_tests,
        "has_docker": has_docker,
        "has_push": has_push,
        "has_sonarqube": has_sonar,
        "has_trivy": has_trivy,
        "issues": issues,
        "quality_score": max(0, 100 - len(issues) * 12),
    }


def _analyze_k8s_content(content: str) -> dict:
    import re
    issues = []
    image_name = None
    cl = content.lower()

    image_match = re.search(r'image:\s*([^\s\n]+)', content)
    if image_match:
        image_name = image_match.group(1).strip()

    has_resources = "resources:" in cl and ("limits:" in cl or "requests:" in cl)
    has_limits = "limits:" in cl
    has_requests = "requests:" in cl
    has_readiness = "readinessprobe" in cl
    has_liveness = "livenessprobe" in cl
    has_strategy = "rollingupdate" in cl or "strategy:" in cl

    replicas = 1
    replica_match = re.search(r'replicas:\s*(\d+)', content)
    if replica_match:
        replicas = int(replica_match.group(1))

    if not has_resources:
        issues.append("Manque resources.limits et resources.requests")
    elif not has_limits:
        issues.append("Manque resources.limits")
    elif not has_requests:
        issues.append("Manque resources.requests")
    if not has_readiness:
        issues.append("Pas de readinessProbe")
    if not has_liveness:
        issues.append("Pas de livenessProbe")
    if not has_strategy:
        issues.append("Pas de stratégie de déploiement (rollingUpdate)")
    if image_name and ":latest" in image_name:
        issues.append("Image tag 'latest' non reproductible")

    return {
        "type": "kubernetes",
        "image_name": image_name,
        "replicas": replicas,
        "has_resources": has_resources,
        "has_readiness_probe": has_readiness,
        "has_liveness_probe": has_liveness,
        "has_rolling_update": has_strategy,
        "issues": issues,
        "quality_score": max(0, 100 - len(issues) * 15),
    }


async def analyze_repo(repo_url: str) -> dict:
    """
    Analyse complète d'un repo GitHub.
    Détecte tout ce dont AIDA a besoin pour prendre les meilleures décisions.
    """
    if not repo_url:
        return {"error": "Pas de repo URL fourni", "detected": {}}

    try:
        owner, repo = _parse_repo_url(repo_url)
    except ValueError as e:
        return {"error": str(e), "detected": {}}

    headers = await _get_headers()

    detected = {
        # Identification
        "owner": owner,
        "repo": repo,
        "description": "",
        "default_branch": "main",
        "repo_size_kb": 0,
        "stars": 0,
        "is_private": False,

        # Langage et framework
        "language": "unknown",
        "secondary_languages": [],
        "framework": "unknown",
        "framework_version": None,

        # Infrastructure existante
        "has_dockerfile": False,
        "has_docker_compose": False,
        "has_terraform": False,
        "terraform_files": [],
        "has_kubernetes": False,
        "kubernetes_files": [],
        "has_helm": False,

        # CI/CD existant
        "has_github_actions": False,
        "github_actions_workflows": [],
        "has_gitlab_ci": False,
        "has_jenkins": False,
        "has_circleci": False,
        "has_travis": False,

        # Dépendances
        "has_requirements": False,
        "has_package_json": False,
        "has_pom_xml": False,
        "has_gradle": False,
        "has_pipfile": False,
        "has_poetry": False,
        "dependencies_count": 0,

        # Qualité et tests
        "has_tests": False,
        "test_framework": None,
        "has_linting": False,
        "has_coverage": False,
        "test_directories": [],

        # Sécurité
        "has_env_file": False,
        "has_env_example": False,
        "has_gitignore": False,
        "has_security_policy": False,
        "has_dependabot": False,
        "exposed_secrets_risk": False,

        # Documentation
        "has_readme": False,
        "has_contributing": False,
        "has_changelog": False,
        "has_license": False,

        # Structure projet
        "project_type": "unknown",
        "has_api": False,
        "has_frontend": False,
        "has_database_migrations": False,
        "has_docker_entrypoint": False,
        "entry_point": None,

        # Monitoring
        "has_health_endpoint": False,
        "has_metrics": False,
        "has_logging_config": False,

        # Fichiers racine
        "files": [],
        "all_files_count": 0,

        # Analyse profonde des fichiers existants
        "image_name": None,
        "existing_files": {},
    }

    async with httpx.AsyncClient(timeout=15.0) as client:

        # ── 1. Infos générales du repo ────────────────────────────────────────
        try:
            resp = await client.get(
                f"https://api.github.com/repos/{owner}/{repo}",
                headers=headers
            )
            if resp.status_code == 200:
                data = resp.json()
                detected["description"] = data.get("description") or ""
                detected["default_branch"] = data.get("default_branch", "main")
                detected["language"] = (data.get("language") or "unknown").lower()
                detected["repo_size_kb"] = data.get("size", 0)
                detected["stars"] = data.get("stargazers_count", 0)
                detected["is_private"] = data.get("private", False)
                logger.info("github_repo_found", owner=owner, repo=repo,
                           language=detected["language"])
            elif resp.status_code == 404:
                return {"error": f"Repo {owner}/{repo} non trouvé", "detected": detected}
            elif resp.status_code == 403:
                return {"error": "Accès refusé — token requis", "detected": detected}
        except Exception as e:
            logger.warning("github_repo_info_failed", error=str(e))

        # ── 2. Fichiers à la racine ───────────────────────────────────────────
        root_items = await _list_directory(client, owner, repo, "", headers)
        root_files = [f["name"] for f in root_items if f.get("type") == "file"]
        root_dirs = [f["name"] for f in root_items if f.get("type") == "dir"]
        file_names_lower = [f.lower() for f in root_files]
        dir_names_lower = [d.lower() for d in root_dirs]

        detected["files"] = root_files
        detected["all_files_count"] = len(root_files)

        # Dépendances
        detected["has_dockerfile"] = "dockerfile" in file_names_lower
        detected["has_docker_compose"] = any(
            f in file_names_lower for f in ["docker-compose.yml", "docker-compose.yaml"]
        )
        detected["has_requirements"] = "requirements.txt" in file_names_lower
        detected["has_package_json"] = "package.json" in file_names_lower
        detected["has_pom_xml"] = "pom.xml" in file_names_lower
        detected["has_gradle"] = "build.gradle" in file_names_lower or "build.gradle.kts" in file_names_lower
        detected["has_pipfile"] = "pipfile" in file_names_lower
        detected["has_poetry"] = "pyproject.toml" in file_names_lower

        # Terraform à la racine
        tf_files = [f for f in file_names_lower if f.endswith(".tf")]
        detected["has_terraform"] = len(tf_files) > 0
        detected["terraform_files"] = tf_files

        # CI/CD
        detected["has_gitlab_ci"] = ".gitlab-ci.yml" in file_names_lower
        detected["has_jenkins"] = "jenkinsfile" in file_names_lower
        detected["has_circleci"] = ".circleci" in dir_names_lower
        detected["has_travis"] = ".travis.yml" in file_names_lower

        # Sécurité
        detected["has_env_file"] = ".env" in file_names_lower
        detected["has_env_example"] = any(
            f in file_names_lower for f in [".env.example", ".env.sample", ".env.template"]
        )
        detected["has_gitignore"] = ".gitignore" in file_names_lower
        detected["exposed_secrets_risk"] = detected["has_env_file"]

        # Documentation
        detected["has_readme"] = any("readme" in f.lower() for f in root_files)
        detected["has_contributing"] = "contributing.md" in file_names_lower
        detected["has_changelog"] = any("changelog" in f.lower() for f in file_names_lower)
        detected["has_license"] = any("license" in f.lower() for f in file_names_lower)

        # Structure dossiers importants
        detected["has_tests"] = any(
            d in dir_names_lower for d in ["tests", "test", "__tests__", "spec", "specs"]
        )
        if detected["has_tests"]:
            detected["test_directories"] = [
                d for d in root_dirs
                if d.lower() in ["tests", "test", "__tests__", "spec", "specs"]
            ]

        detected["has_database_migrations"] = any(
            d in dir_names_lower for d in ["migrations", "alembic", "flyway", "liquibase"]
        )

        detected["has_frontend"] = any(
            d in dir_names_lower for d in ["frontend", "client", "web", "ui", "static", "public"]
        )

        detected["has_api"] = any(
            d in dir_names_lower for d in ["api", "routes", "controllers", "endpoints", "views"]
        )

        detected["has_helm"] = "helm" in dir_names_lower or "charts" in dir_names_lower

        # ── 3. GitHub Actions ─────────────────────────────────────────────────
        workflows = await _list_directory(client, owner, repo, ".github/workflows", headers)
        if workflows:
            detected["has_github_actions"] = True
            detected["github_actions_workflows"] = [
                w["name"] for w in workflows if w.get("type") == "file"
            ]

        # Dependabot
        dep_bot = await _list_directory(client, owner, repo, ".github", headers)
        if dep_bot:
            gh_files = [f["name"].lower() for f in dep_bot if f.get("type") == "file"]
            detected["has_dependabot"] = "dependabot.yml" in gh_files or "dependabot.yaml" in gh_files
            detected["has_security_policy"] = "security.md" in gh_files

        # ── 4. Kubernetes manifests ───────────────────────────────────────────
        for k8s_dir in ["k8s", "kubernetes", "manifests", "deploy", "deployment"]:
            if k8s_dir in dir_names_lower:
                k8s_items = await _list_directory(client, owner, repo, k8s_dir, headers)
                k8s_files = [
                    f["name"] for f in k8s_items
                    if f.get("type") == "file" and
                    (f["name"].endswith(".yaml") or f["name"].endswith(".yml"))
                ]
                if k8s_files:
                    detected["has_kubernetes"] = True
                    detected["kubernetes_files"] = k8s_files
                break

        # ── 5. Lire requirements.txt ──────────────────────────────────────────
        content_map = {}
        if detected["has_requirements"]:
            content = await _get_file_content(client, owner, repo, "requirements.txt", headers)
            content_map["requirements.txt"] = content
            if content:
                detected["framework"] = _detect_framework_from_requirements(content)
                detected["dependencies_count"] = len([
                    l for l in content.split("\n")
                    if l.strip() and not l.startswith("#")
                ])
                # Détecter test framework
                if "pytest" in content.lower():
                    detected["test_framework"] = "pytest"
                    detected["has_tests"] = True
                elif "unittest" in content.lower():
                    detected["test_framework"] = "unittest"
                # Linting
                detected["has_linting"] = any(
                    t in content.lower() for t in ["flake8", "pylint", "black", "ruff", "mypy"]
                )
                # Coverage
                detected["has_coverage"] = "coverage" in content.lower() or "pytest-cov" in content.lower()

        # ── 6. Lire package.json ──────────────────────────────────────────────
        if detected["has_package_json"] and detected["framework"] == "unknown":
            content = await _get_file_content(client, owner, repo, "package.json", headers)
            if content:
                detected["framework"] = _detect_framework_from_package_json(content)
                try:
                    pkg = json.loads(content)
                    all_deps = {
                        **pkg.get("dependencies", {}),
                        **pkg.get("devDependencies", {})
                    }
                    detected["dependencies_count"] = len(all_deps)
                    if "jest" in all_deps or "mocha" in all_deps or "vitest" in all_deps:
                        detected["test_framework"] = "jest" if "jest" in all_deps else "mocha"
                        detected["has_tests"] = True
                    if "eslint" in all_deps or "prettier" in all_deps:
                        detected["has_linting"] = True
                    # Entry point
                    detected["entry_point"] = pkg.get("main") or pkg.get("module")
                except Exception:
                    pass

        # ── 7. Détecter framework Java ────────────────────────────────────────
        if detected["language"] == "java":
            pom_content = await _get_file_content(client, owner, repo, "pom.xml", headers)
            content_map["pom.xml"] = pom_content
            detected["framework"] = _detect_java_framework(root_files, content_map)

        # ── 8. Lire Dockerfile pour infos supplémentaires ─────────────────────
        if detected["has_dockerfile"]:
            dockerfile = await _get_file_content(client, owner, repo, "Dockerfile", headers)
            if dockerfile:
                lines = dockerfile.lower().split("\n")
                # Détecter le port exposé
                for line in lines:
                    if line.startswith("expose"):
                        try:
                            port = line.split()[1]
                            detected["exposed_port"] = int(port)
                        except Exception:
                            pass
                # Détecter l'entrypoint
                for line in lines:
                    if line.startswith("cmd") or line.startswith("entrypoint"):
                        detected["has_docker_entrypoint"] = True
                        break
                # Détecter le framework depuis l'image de base
                for line in lines:
                    if line.startswith("from"):
                        base_image = line
                        if "python" in base_image and detected["language"] == "unknown":
                            detected["language"] = "python"
                        elif "node" in base_image and detected["language"] == "unknown":
                            detected["language"] = "javascript"
                        elif "java" in base_image or "openjdk" in base_image:
                            detected["language"] = "java"
                        break

        # ── 9. Pyproject.toml (Poetry / modern Python) ────────────────────────
        if detected["has_poetry"]:
            pyproject = await _get_file_content(client, owner, repo, "pyproject.toml", headers)
            if pyproject and detected["framework"] == "unknown":
                pyproject_lower = pyproject.lower()
                if "fastapi" in pyproject_lower:
                    detected["framework"] = "fastapi"
                elif "flask" in pyproject_lower:
                    detected["framework"] = "flask"
                elif "django" in pyproject_lower:
                    detected["framework"] = "django"

        # ── 10. Détecter health endpoint et monitoring ────────────────────────
        # Chercher dans les fichiers Python/JS communs
        for main_file in ["app.py", "main.py", "server.py", "index.js", "server.js", "app.js"]:
            if main_file in file_names_lower:
                detected["entry_point"] = main_file
                content = await _get_file_content(client, owner, repo, main_file, headers)
                if content:
                    content_lower = content.lower()
                    detected["has_health_endpoint"] = (
                        "/health" in content_lower or
                        "/healthz" in content_lower or
                        "/ready" in content_lower
                    )
                    detected["has_metrics"] = (
                        "prometheus" in content_lower or
                        "metrics" in content_lower
                    )
                    detected["has_logging_config"] = (
                        "logging" in content_lower or
                        "logger" in content_lower
                    )
                break

        # ── 11. Forcer le langage selon le framework ──────────────────────────
        if detected["framework"] in ["flask", "django", "fastapi", "tornado", "starlette"]:
            detected["language"] = "python"
        elif detected["framework"] in ["express", "nextjs", "react", "vue", "angular", "nestjs"]:
            detected["language"] = "javascript"
        elif detected["framework"] in ["spring-boot", "quarkus", "micronaut"]:
            detected["language"] = "java"

        # ── 12. Détecter le type de projet ────────────────────────────────────
        if detected["has_api"] and detected["has_frontend"]:
            detected["project_type"] = "fullstack"
        elif detected["has_api"] or detected["framework"] in ["flask", "fastapi", "express", "spring-boot"]:
            detected["project_type"] = "api"
        elif detected["has_frontend"]:
            detected["project_type"] = "frontend"
        elif detected["has_terraform"]:
            detected["project_type"] = "infrastructure"
        else:
            detected["project_type"] = "library"

        # ── 13. Analyse profonde du contenu des fichiers d'infrastructure ─────
        existing_files = {}

        if detected["has_github_actions"] and detected["github_actions_workflows"]:
            workflow_name = detected["github_actions_workflows"][0]
            wf_content = await _get_file_content(
                client, owner, repo, f".github/workflows/{workflow_name}", headers
            )
            if wf_content:
                existing_files["cicd"] = _analyze_cicd_content(wf_content)
                logger.info("github_cicd_analyzed",
                            workflow=workflow_name,
                            score=existing_files["cicd"]["quality_score"],
                            issues=existing_files["cicd"]["issues"])

        if detected["has_terraform"] and detected["terraform_files"]:
            tf_name = detected["terraform_files"][0]
            tf_content = await _get_file_content(client, owner, repo, tf_name, headers)
            if tf_content:
                existing_files["terraform"] = _analyze_terraform_content(tf_content)
                logger.info("github_terraform_analyzed",
                            file=tf_name,
                            score=existing_files["terraform"]["quality_score"],
                            issues=existing_files["terraform"]["issues"])

        if detected["has_kubernetes"] and detected["kubernetes_files"]:
            k8s_dir = next(
                (d for d in ["k8s", "kubernetes", "manifests", "deploy", "deployment"]
                 if d in dir_names_lower), "k8s"
            )
            k8s_file = detected["kubernetes_files"][0]
            k8s_content = await _get_file_content(
                client, owner, repo, f"{k8s_dir}/{k8s_file}", headers
            )
            if k8s_content:
                k8s_analysis = _analyze_k8s_content(k8s_content)
                existing_files["kubernetes"] = k8s_analysis
                if k8s_analysis.get("image_name"):
                    detected["image_name"] = k8s_analysis["image_name"]
                logger.info("github_k8s_analyzed",
                            file=k8s_file,
                            score=k8s_analysis["quality_score"],
                            image=detected["image_name"],
                            issues=k8s_analysis["issues"])

        detected["existing_files"] = existing_files

    logger.info(
        "github_analysis_done",
        repo=f"{owner}/{repo}",
        language=detected["language"],
        framework=detected["framework"],
        project_type=detected["project_type"],
        has_dockerfile=detected["has_dockerfile"],
        has_kubernetes=detected["has_kubernetes"],
        has_github_actions=detected["has_github_actions"],
        has_terraform=detected["has_terraform"],
        has_tests=detected["has_tests"],
    )

    return {"error": None, "detected": detected}


async def push_file_to_repo(
    repo_url: str,
    file_path: str,
    content: str,
    commit_message: str
) -> dict:
    """Commit un fichier dans le repo via l'API GitHub."""
    try:
        owner, repo = _parse_repo_url(repo_url)
    except ValueError as e:
        return {"success": False, "message": str(e)}

    headers = await _get_headers()
    headers["Content-Type"] = "application/json"

    encoded = base64.b64encode(content.encode()).decode()

    async with httpx.AsyncClient(timeout=15.0) as client:
        # Vérifier si le fichier existe déjà (pour le SHA)
        sha = None
        try:
            resp = await client.get(
                f"https://api.github.com/repos/{owner}/{repo}/contents/{file_path}",
                headers=headers
            )
            if resp.status_code == 200:
                sha = resp.json().get("sha")
        except Exception:
            pass

        payload = {
            "message": commit_message,
            "content": encoded,
        }
        if sha:
            payload["sha"] = sha

        try:
            resp = await client.put(
                f"https://api.github.com/repos/{owner}/{repo}/contents/{file_path}",
                headers=headers,
                json=payload
            )
            if resp.status_code in [200, 201]:
                data = resp.json()
                commit_url = data.get("commit", {}).get("html_url", "")
                logger.info("github_file_pushed",
                           repo=f"{owner}/{repo}",
                           file=file_path,
                           commit_url=commit_url)
                return {
                    "success": True,
                    "commit_url": commit_url,
                    "message": f"Fichier {file_path} commité avec succès"
                }
            else:
                return {
                    "success": False,
                    "message": f"GitHub API {resp.status_code}: {resp.text[:100]}"
                }
        except Exception as e:
            return {"success": False, "message": str(e)}


async def check_repo_ownership(repo_url: str) -> tuple[bool, str, str]:
    """
    Returns (is_owner, repo_owner_login, authenticated_user_login).
    Falls back to (True, owner, '') if no token configured or API unreachable.
    When no token → the commit would fail anyway, so treat as dry-run (False).
    """
    try:
        owner, _ = _parse_repo_url(repo_url)
    except ValueError:
        return True, "", ""

    headers = await _get_headers()
    if "Authorization" not in headers:
        # No token → cannot commit, force dry-run
        return False, owner, ""

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get("https://api.github.com/user", headers=headers)
            if resp.status_code == 200:
                authenticated_login = resp.json().get("login", "")
                is_owner = authenticated_login.lower() == owner.lower()
                logger.info("github_ownership_check",
                            repo_owner=owner,
                            auth_user=authenticated_login,
                            is_owner=is_owner)
                return is_owner, owner, authenticated_login
    except Exception as e:
        logger.warning("github_ownership_check_failed", error=str(e))

    # Default: assume owner if API unreachable (avoids blocking legitimate cases)
    return True, owner, ""