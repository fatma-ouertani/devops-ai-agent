"""
AIDA — GitHub Tool
Analyse un repo Git (public ou privé) et détecte automatiquement :
- Le langage principal (Python, Node, Java...)
- Le framework (Flask, Django, Express...)
- Les fichiers présents (Dockerfile, requirements.txt...)
- La structure du projet
Pourquoi : le Planner a besoin de ces infos pour créer le bon plan.
Le token GitHub vient de Vault — jamais du code.
"""
import httpx
import base64
import structlog
from backend.config import settings

logger = structlog.get_logger()


def _parse_repo_url(url: str) -> tuple[str, str]:
    """
    Extrait owner et repo depuis une URL GitHub.
    https://github.com/user/flask-app → ("user", "flask-app")
    """
    url = url.rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    parts = url.split("/")
    if len(parts) >= 2:
        return parts[-2], parts[-1]
    raise ValueError(f"URL GitHub invalide : {url}")


async def analyze_repo(repo_url: str) -> dict:
    """
    Analyse complète d'un repo GitHub.
    Retourne un dict avec toutes les infos détectées.
    """
    if not repo_url:
        return {"error": "Pas de repo URL fourni", "detected": {}}

    try:
        owner, repo = _parse_repo_url(repo_url)
    except ValueError as e:
        return {"error": str(e), "detected": {}}

    # Headers HTTP — token GitHub si dispo (repo privé)
    headers = {"Accept": "application/vnd.github.v3+json"}
    # Récupère le token depuis Vault (pas depuis le code ou .env)
    from backend.tools.vault_client import get_github_token
    github_token = await get_github_token()
    if github_token:
        headers["Authorization"] = f"token {github_token}"
        logger.info("github_using_vault_token")

    detected = {
        "owner": owner,
        "repo": repo,
        "language": "unknown",
        "framework": "unknown",
        "has_dockerfile": False,
        "has_requirements": False,
        "has_package_json": False,
        "has_pom_xml": False,
        "has_github_actions": False,
        "has_terraform": False,
        "files": [],
        "description": "",
        "default_branch": "main",
    }

    async with httpx.AsyncClient(timeout=10.0) as client:

        # 1. Infos générales du repo
        try:
            resp = await client.get(
                f"https://api.github.com/repos/{owner}/{repo}",
                headers=headers
            )
            if resp.status_code == 200:
                data = resp.json()
                detected["description"] = data.get("description", "")
                detected["default_branch"] = data.get("default_branch", "main")
                detected["language"] = (data.get("language") or "unknown").lower()
                logger.info("github_repo_found", owner=owner, repo=repo,
                           language=detected["language"])
            elif resp.status_code == 404:
                return {"error": f"Repo {owner}/{repo} non trouvé ou privé", "detected": detected}
            elif resp.status_code == 403:
                return {"error": "Accès refusé — repo privé, token requis", "detected": detected}
        except Exception as e:
            logger.warning("github_repo_info_failed", error=str(e))

        # 2. Liste des fichiers à la racine
        try:
            resp = await client.get(
                f"https://api.github.com/repos/{owner}/{repo}/contents/",
                headers=headers
            )
            if resp.status_code == 200:
                files = resp.json()
                detected["files"] = [f["name"] for f in files if isinstance(f, dict)]

                # Détection par fichiers présents
                file_names = [f.lower() for f in detected["files"]]
                detected["has_dockerfile"] = "dockerfile" in file_names
                detected["has_requirements"] = "requirements.txt" in file_names
                detected["has_package_json"] = "package.json" in file_names
                detected["has_pom_xml"] = "pom.xml" in file_names
                detected["has_terraform"] = any(f.endswith(".tf") for f in file_names)

        except Exception as e:
            logger.warning("github_contents_failed", error=str(e))

        # 3. Vérifier si GitHub Actions existe
        try:
            resp = await client.get(
                f"https://api.github.com/repos/{owner}/{repo}/contents/.github/workflows",
                headers=headers
            )
            detected["has_github_actions"] = resp.status_code == 200
        except Exception:
            pass

        # 4. Lire requirements.txt pour détecter le framework
        if detected["has_requirements"]:
            try:
                resp = await client.get(
                    f"https://api.github.com/repos/{owner}/{repo}/contents/requirements.txt",
                    headers=headers
                )
                if resp.status_code == 200:
                    content = base64.b64decode(
                        resp.json().get("content", "")
                    ).decode("utf-8").lower()

                    if "flask" in content:
                        detected["framework"] = "flask"
                    elif "django" in content:
                        detected["framework"] = "django"
                    elif "fastapi" in content:
                        detected["framework"] = "fastapi"
                    elif "tornado" in content:
                        detected["framework"] = "tornado"
                    else:
                        detected["framework"] = "python-generic"
            except Exception as e:
                logger.warning("github_requirements_failed", error=str(e))

        # 5. Détecter framework Node.js
        if detected["has_package_json"] and detected["framework"] == "unknown":
            try:
                resp = await client.get(
                    f"https://api.github.com/repos/{owner}/{repo}/contents/package.json",
                    headers=headers
                )
                if resp.status_code == 200:
                    pkg = base64.b64decode(
                        resp.json().get("content", "")
                    ).decode("utf-8").lower()
                    if "express" in pkg:
                        detected["framework"] = "express"
                    elif "next" in pkg:
                        detected["framework"] = "nextjs"
                    elif "react" in pkg:
                        detected["framework"] = "react"
                    else:
                        detected["framework"] = "node-generic"
            except Exception as e:
                logger.warning("github_package_json_failed", error=str(e))

        # 6. Forcer le langage si framework détecté
        if detected["framework"] in ["flask", "django", "fastapi"]:
            detected["language"] = "python"
        elif detected["framework"] in ["express", "nextjs", "react"]:
            detected["language"] = "javascript"

    logger.info(
        "github_analysis_done",
        repo=f"{owner}/{repo}",
        language=detected["language"],
        framework=detected["framework"],
        has_dockerfile=detected["has_dockerfile"],
    )
    return {"error": None, "detected": detected}