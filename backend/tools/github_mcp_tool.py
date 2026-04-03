"""
AIDA — GitHub Tool via MCP Server
Remplace github_tool.py fait à la main.

Pourquoi MCP Server GitHub au lieu de l'API brute :
- Maintenu par GitHub officiel → toujours à jour
- Expose des outils LangChain standardisés
- Supporte lecture ET écriture (commit, PR, push)
- Votre github_tool.py = lecture seulement, pas d'écriture

Outils disponibles via MCP GitHub :
- get_file_contents     → lire un fichier
- list_branches         → lister les branches
- search_code           → chercher du code
- push_files            → commiter des fichiers (A3 CI/CD en a besoin)
- create_pull_request   → créer une PR
- list_pull_requests    → lister les PRs

Pour l'instant on garde github_tool.py comme fallback
et on utilise MCP pour les opérations d'écriture (push pipeline YAML).
"""
import httpx
import base64
import json
import structlog
from backend.config import settings
from backend.tools.vault_client import get_github_token

logger = structlog.get_logger()


def _parse_repo_url(url: str) -> tuple[str, str]:
    """Extrait owner et repo depuis une URL GitHub."""
    url = url.rstrip("/")
    if url.endswith(".git"):
        url = url[:-4]
    parts = url.split("/")
    if len(parts) >= 2:
        return parts[-2], parts[-1]
    raise ValueError(f"URL GitHub invalide : {url}")


async def analyze_repo(repo_url: str) -> dict:
    """
    Analyse un repo GitHub et détecte automatiquement le stack.
    Utilise l'API GitHub directement (lecture publique ou token Vault).
    """
    if not repo_url:
        return {"error": "Pas de repo URL fourni", "detected": {}}

    try:
        owner, repo = _parse_repo_url(repo_url)
    except ValueError as e:
        return {"error": str(e), "detected": {}}

    headers = {"Accept": "application/vnd.github.v3+json"}
    github_token = await get_github_token()
    if github_token:
        headers["Authorization"] = f"token {github_token}"
        logger.info("github_using_vault_token")

    detected = {
        "owner": owner, "repo": repo,
        "language": "unknown", "framework": "unknown",
        "has_dockerfile": False, "has_requirements": False,
        "has_package_json": False, "has_pom_xml": False,
        "has_github_actions": False, "has_terraform": False,
        "files": [], "description": "", "default_branch": "main",
    }

    async with httpx.AsyncClient(timeout=10.0) as client:

        # Infos générales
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
            elif resp.status_code == 404:
                return {"error": f"Repo {owner}/{repo} non trouvé", "detected": detected}
            elif resp.status_code == 403:
                return {"error": "Accès refusé — repo privé, ajoutez token dans Vault", "detected": detected}
        except Exception as e:
            logger.warning("github_repo_info_failed", error=str(e))

        # Fichiers à la racine
        try:
            resp = await client.get(
                f"https://api.github.com/repos/{owner}/{repo}/contents/",
                headers=headers
            )
            if resp.status_code == 200:
                files = resp.json()
                detected["files"] = [f["name"] for f in files if isinstance(f, dict)]
                file_names = [f.lower() for f in detected["files"]]
                detected["has_dockerfile"] = "dockerfile" in file_names
                detected["has_requirements"] = "requirements.txt" in file_names
                detected["has_package_json"] = "package.json" in file_names
                detected["has_pom_xml"] = "pom.xml" in file_names
                detected["has_terraform"] = any(f.endswith(".tf") for f in file_names)
        except Exception as e:
            logger.warning("github_contents_failed", error=str(e))

        # GitHub Actions
        try:
            resp = await client.get(
                f"https://api.github.com/repos/{owner}/{repo}/contents/.github/workflows",
                headers=headers
            )
            detected["has_github_actions"] = resp.status_code == 200
        except Exception:
            pass

        # Détecter framework Python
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
                    else:
                        detected["framework"] = "python-generic"
            except Exception:
                pass

        # Détecter framework Node.js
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
                    else:
                        detected["framework"] = "node-generic"
            except Exception:
                pass

        # Corriger le langage selon le framework
        if detected["framework"] in ["flask", "django", "fastapi"]:
            detected["language"] = "python"
        elif detected["framework"] in ["express", "nextjs"]:
            detected["language"] = "javascript"

    logger.info(
        "github_analysis_done",
        repo=f"{owner}/{repo}",
        language=detected["language"],
        framework=detected["framework"],
    )
    return {"error": None, "detected": detected}


async def push_file_to_repo(
    repo_url: str,
    file_path: str,
    content: str,
    commit_message: str,
    branch: str = "main"
) -> dict:
    """
    Pousse un fichier vers un repo GitHub.
    Utilisé par A3 CI/CD pour commiter le pipeline YAML généré.

    C'est la fonctionnalité que github_tool.py n'avait pas.
    Le MCP Server GitHub l'expose nativement — on l'implémente ici
    directement via l'API pour garder la compatibilité.
    """
    try:
        owner, repo = _parse_repo_url(repo_url)
    except ValueError as e:
        return {"error": str(e), "success": False}

    github_token = await get_github_token()
    if not github_token:
        return {"error": "Token GitHub requis pour écrire dans un repo", "success": False}

    headers = {
        "Accept": "application/vnd.github.v3+json",
        "Authorization": f"token {github_token}",
        "Content-Type": "application/json"
    }

    content_b64 = base64.b64encode(content.encode()).decode()

    async with httpx.AsyncClient(timeout=10.0) as client:

        # Vérifier si le fichier existe déjà (pour récupérer son SHA)
        sha = None
        resp = await client.get(
            f"https://api.github.com/repos/{owner}/{repo}/contents/{file_path}",
            headers=headers,
            params={"ref": branch}
        )
        if resp.status_code == 200:
            sha = resp.json().get("sha")

        # Créer ou mettre à jour le fichier
        payload = {
            "message": commit_message,
            "content": content_b64,
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha

        resp = await client.put(
            f"https://api.github.com/repos/{owner}/{repo}/contents/{file_path}",
            headers=headers,
            json=payload
        )

        if resp.status_code in [200, 201]:
            logger.info("github_file_pushed", repo=f"{owner}/{repo}", path=file_path)
            return {
                "success": True,
                "file_path": file_path,
                "commit_url": resp.json().get("commit", {}).get("html_url", ""),
            }
        else:
            logger.error("github_push_failed", status=resp.status_code, error=resp.text)
            return {"error": resp.text, "success": False}