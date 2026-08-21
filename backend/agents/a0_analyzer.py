"""
AIDA — Agent A0 Analyzer
Analyse ce qui existe déjà dans le repo avant de générer quoi que ce soit.

Principe :
  EXIST      → garder tel quel
  INCOMPLETE → compléter ce qui manque
  INCORRECT  → corriger les erreurs
  ABSENT     → créer from scratch

Ce module s'exécute AVANT A1 Planner et enrichit le contexte
avec l'état réel du repo pour que chaque agent sache quoi faire.
"""
import re
import base64
import structlog
import httpx
from backend.config import settings

logger = structlog.get_logger()


# ── Templates de référence pour validation ────────────────────────────────────

REQUIRED_PIPELINE_STEPS = ["checkout", "setup-python", "pip install", "pytest"]
REQUIRED_K8S_FIELDS = ["apiVersion", "kind", "metadata", "spec"]
REQUIRED_DOCKERFILE_LINES = ["FROM", "WORKDIR", "COPY", "CMD"]
REQUIRED_TERRAFORM_BLOCKS = ["terraform", "provider", "resource"]


# ── Récupération des fichiers GitHub ─────────────────────────────────────────

async def _get_github_file(repo: str, path: str, token: str) -> str | None:
    """Récupère le contenu d'un fichier depuis GitHub."""
    url = f"https://api.github.com/repos/{repo}/contents/{path}"
    headers = {"Authorization": f"token {token}"}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                content = data.get("content", "")
                return base64.b64decode(content).decode("utf-8", errors="ignore")
    except Exception as e:
        logger.warning("github_file_fetch_failed", path=path, error=str(e))
    return None


async def _list_github_files(repo: str, path: str, token: str) -> list:
    """Liste les fichiers dans un répertoire GitHub."""
    url = f"https://api.github.com/repos/{repo}/contents/{path}"
    headers = {"Authorization": f"token {token}"}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200:
                return [f["name"] for f in resp.json() if isinstance(resp.json(), list)]
    except Exception as e:
        logger.warning("github_list_failed", path=path, error=str(e))
    return []


# ── Analyseurs par type de fichier ────────────────────────────────────────────

def _analyze_dockerfile(content: str | None) -> dict:
    """Analyse un Dockerfile existant."""
    if not content:
        return {
            "state": "ABSENT",
            "action": "CREATE",
            "issues": [],
            "message": "Dockerfile absent — à créer from scratch"
        }

    issues = []
    missing = []

    for line in REQUIRED_DOCKERFILE_LINES:
        if line not in content:
            missing.append(line)
            issues.append(f"Instruction {line} manquante")

    if "HEALTHCHECK" not in content:
        issues.append("HEALTHCHECK absent — recommandé pour Kubernetes")

    if missing:
        return {
            "state": "INCOMPLETE",
            "action": "COMPLETE",
            "issues": issues,
            "missing": missing,
            "message": f"Dockerfile incomplet — {len(missing)} instructions manquantes"
        }

    return {
        "state": "EXIST",
        "action": "KEEP",
        "issues": issues,
        "message": "Dockerfile valide — conservé tel quel"
    }


def _analyze_pipeline(content: str | None) -> dict:
    """Analyse un pipeline GitHub Actions existant."""
    if not content:
        return {
            "state": "ABSENT",
            "action": "CREATE",
            "issues": [],
            "message": "Pipeline CI/CD absent — à créer from scratch"
        }

    issues = []
    missing = []

    for step in REQUIRED_PIPELINE_STEPS:
        if step not in content:
            missing.append(step)
            issues.append(f"Étape '{step}' manquante dans le pipeline")

    # Vérifier si docker build est présent mais Dockerfile absent
    has_docker_build = "docker build" in content or "build-push-action" in content

    # Vérifier cov-fail-under qui casse souvent le pipeline
    if "cov-fail-under" in content:
        issues.append("cov-fail-under détecté — risque d'échec si coverage < seuil")

    # Vérifier asyncio-mode pour pytest-asyncio
    if "pytest" in content and "asyncio" not in content:
        issues.append("pytest-asyncio non configuré — les tests async seront skippés")

    if missing:
        return {
            "state": "INCOMPLETE",
            "action": "COMPLETE",
            "issues": issues,
            "missing": missing,
            "has_docker": has_docker_build,
            "message": f"Pipeline incomplet — {len(missing)} étapes manquantes"
        }

    if issues:
        return {
            "state": "INCORRECT",
            "action": "FIX",
            "issues": issues,
            "has_docker": has_docker_build,
            "message": f"Pipeline avec {len(issues)} problème(s) à corriger"
        }

    return {
        "state": "EXIST",
        "action": "KEEP",
        "issues": [],
        "has_docker": has_docker_build,
        "message": "Pipeline CI/CD valide — conservé tel quel"
    }


def _analyze_terraform(content: str | None) -> dict:
    """Analyse des fichiers Terraform existants."""
    if not content:
        return {
            "state": "ABSENT",
            "action": "CREATE",
            "issues": [],
            "message": "Infrastructure Terraform absente — à créer from scratch"
        }

    issues = []
    missing = []

    for block in REQUIRED_TERRAFORM_BLOCKS:
        if block not in content:
            missing.append(block)
            issues.append(f"Bloc Terraform '{block}' manquant")

    if missing:
        return {
            "state": "INCOMPLETE",
            "action": "COMPLETE",
            "issues": issues,
            "missing": missing,
            "message": f"Terraform incomplet — {len(missing)} blocs manquants"
        }

    return {
        "state": "EXIST",
        "action": "KEEP",
        "issues": [],
        "message": "Terraform valide — conservé tel quel"
    }


def _analyze_kubernetes(files: list) -> dict:
    """Analyse les manifests Kubernetes existants."""
    if not files:
        return {
            "state": "ABSENT",
            "action": "CREATE",
            "files_found": [],
            "message": "Manifests Kubernetes absents — à créer from scratch"
        }

    expected = ["deployment", "service"]
    missing = []

    for exp in expected:
        if not any(exp in f.lower() for f in files):
            missing.append(exp)

    if missing:
        return {
            "state": "INCOMPLETE",
            "action": "COMPLETE",
            "files_found": files,
            "missing": missing,
            "message": f"Manifests K8s incomplets — {', '.join(missing)} manquants"
        }

    return {
        "state": "EXIST",
        "action": "KEEP",
        "files_found": files,
        "message": f"Manifests K8s trouvés ({len(files)} fichiers) — à analyser"
    }


# ── Génération des instructions pour chaque agent ────────────────────────────

def _build_agent_instructions(analysis: dict) -> dict:
    """
    Traduit l'analyse en instructions concrètes pour chaque agent.
    Chaque agent sait exactement quoi faire avant de commencer.
    """
    instructions = {}

    # Instructions pour A2 (Terraform)
    tf_state = analysis["terraform"]["state"]
    if tf_state == "ABSENT":
        instructions["A2"] = {
            "action": "CREATE_FROM_SCRATCH",
            "message": "Créer la configuration Terraform complète"
        }
    elif tf_state == "INCOMPLETE":
        instructions["A2"] = {
            "action": "COMPLETE_EXISTING",
            "message": "Compléter la configuration Terraform existante",
            "missing": analysis["terraform"].get("missing", [])
        }
    else:
        instructions["A2"] = {
            "action": "KEEP_AND_VALIDATE",
            "message": "Terraform existant valide — valider et garder"
        }

    # Instructions pour A3 (CI/CD)
    pipeline_state = analysis["pipeline"]["state"]
    if pipeline_state == "ABSENT":
        instructions["A3"] = {
            "action": "CREATE_FROM_SCRATCH",
            "message": "Créer le pipeline CI/CD complet avec docker build"
        }
    elif pipeline_state in ["INCOMPLETE", "INCORRECT"]:
        instructions["A3"] = {
            "action": "FIX_EXISTING",
            "message": "Corriger et compléter le pipeline existant",
            "issues": analysis["pipeline"].get("issues", [])
        }
    else:
        instructions["A3"] = {
            "action": "UPDATE_ONLY",
            "message": "Pipeline valide — mettre à jour le timestamp uniquement"
        }

    # Instructions pour A4 (Deployment)
    k8s_state = analysis["kubernetes"]["state"]
    if k8s_state == "ABSENT":
        instructions["A4"] = {
            "action": "CREATE_FROM_SCRATCH",
            "message": "Créer tous les manifests Kubernetes"
        }
    elif k8s_state == "INCOMPLETE":
        instructions["A4"] = {
            "action": "COMPLETE_EXISTING",
            "message": "Compléter les manifests manquants",
            "missing": analysis["kubernetes"].get("missing", [])
        }
    else:
        instructions["A4"] = {
            "action": "KEEP_AND_UPDATE",
            "message": "Manifests existants — mettre à jour les versions"
        }

    # Instructions pour Dockerfile
    df_state = analysis["dockerfile"]["state"]
    if df_state == "ABSENT":
        instructions["DOCKERFILE"] = {
            "action": "CREATE",
            "message": "Générer un Dockerfile adapté au framework"
        }
    elif df_state == "INCOMPLETE":
        instructions["DOCKERFILE"] = {
            "action": "COMPLETE",
            "message": "Compléter le Dockerfile existant",
            "missing": analysis["dockerfile"].get("missing", [])
        }
    else:
        instructions["DOCKERFILE"] = {
            "action": "KEEP",
            "message": "Dockerfile existant valide"
        }

    return instructions


# ── Point d'entrée principal ──────────────────────────────────────────────────

async def analyze_repo_existing(repo_url: str, repo_info: dict) -> dict:
    """
    Analyse complète de ce qui existe déjà dans le repo.
    Retourne un rapport détaillé avec les instructions pour chaque agent.

    Appelé par main.py avant A1 Planner.
    """
    if not repo_url:
        logger.info("analyzer_no_repo", reason="pas de repo fourni")
        return _empty_analysis()

    # Extraire owner/repo depuis l'URL
    repo_path = repo_url.replace("https://github.com/", "").rstrip("/")
    if "/" not in repo_path:
        return _empty_analysis()

    # Récupérer le token GitHub depuis Vault ou settings
    token = ""
    try:
        import hvac
        client = hvac.Client(url=settings.vault_addr, token=settings.vault_token)
        secret = client.secrets.kv.v2.read_secret_version(path="github")
        token = secret["data"]["data"].get("token", "")
    except Exception:
        token = getattr(settings, "github_token", "")

    if not token:
        logger.warning("analyzer_no_token")
        return _empty_analysis()

    logger.info("analyzer_start", repo=repo_path)

    # Analyser chaque composant en parallèle
    import asyncio

    dockerfile_content, pipeline_content, terraform_content = await asyncio.gather(
        _get_github_file(repo_path, "Dockerfile", token),
        _get_github_file(repo_path, ".github/workflows/aida-deploy.yml", token),
        _get_github_file(repo_path, "main.tf", token),
        return_exceptions=True
    )

    # Récupérer la liste des fichiers K8s si le dossier existe
    k8s_files = await _list_github_files(repo_path, "k8s", token)
    if not k8s_files:
        k8s_files = await _list_github_files(repo_path, "kubernetes", token)

    # Gérer les exceptions asyncio
    if isinstance(dockerfile_content, Exception):
        dockerfile_content = None
    if isinstance(pipeline_content, Exception):
        pipeline_content = None
    if isinstance(terraform_content, Exception):
        terraform_content = None

    # Analyser chaque composant
    analysis = {
        "repo": repo_path.split("/")[-1] if "/" in repo_path else repo_path,
        "owner": repo_path.split("/")[0] if "/" in repo_path else "",
        "name": repo_path.split("/")[-1] if "/" in repo_path else repo_path,
        "dockerfile": _analyze_dockerfile(dockerfile_content),
        "pipeline": _analyze_pipeline(pipeline_content),
        "terraform": _analyze_terraform(terraform_content),
        "kubernetes": _analyze_kubernetes(k8s_files),
    }

    # ── Enrichissement depuis l'analyse profonde de github_mcp_tool ──────────
    existing_files = repo_info.get("detected", {}).get("existing_files", {})

    if existing_files.get("cicd"):
        deep = existing_files["cicd"]
        extra_issues = deep.get("issues", [])
        score = deep.get("quality_score", 100)
        analysis["pipeline"]["quality_score"] = score
        analysis["pipeline"]["issues"] = list({
            *analysis["pipeline"].get("issues", []),
            *extra_issues
        })
        if analysis["pipeline"]["state"] == "EXIST" and score < 70:
            analysis["pipeline"]["state"] = "INCOMPLETE"
            analysis["pipeline"]["action"] = "FIX"
            analysis["pipeline"]["message"] = (
                f"Pipeline détecté mais qualité insuffisante (score {score}/100)"
            )

    if existing_files.get("terraform"):
        deep = existing_files["terraform"]
        extra_issues = deep.get("issues", [])
        score = deep.get("quality_score", 100)
        analysis["terraform"]["quality_score"] = score
        analysis["terraform"]["issues"] = list({
            *analysis["terraform"].get("issues", []),
            *extra_issues
        })
        if analysis["terraform"]["state"] == "EXIST" and score < 70:
            analysis["terraform"]["state"] = "INCOMPLETE"
            analysis["terraform"]["action"] = "COMPLETE"
            analysis["terraform"]["message"] = (
                f"Terraform détecté mais qualité insuffisante (score {score}/100)"
            )

    if existing_files.get("kubernetes"):
        deep = existing_files["kubernetes"]
        extra_issues = deep.get("issues", [])
        score = deep.get("quality_score", 100)
        analysis["kubernetes"]["quality_score"] = score
        analysis["kubernetes"]["issues"] = list({
            *analysis["kubernetes"].get("issues", []),
            *extra_issues
        })
        if analysis["kubernetes"]["state"] == "EXIST" and score < 70:
            analysis["kubernetes"]["state"] = "INCOMPLETE"
            analysis["kubernetes"]["action"] = "COMPLETE"
            analysis["kubernetes"]["message"] = (
                f"Manifests K8s détectés mais qualité insuffisante (score {score}/100): "
                + ", ".join(extra_issues[:3])
            )

    # Générer les instructions pour chaque agent
    analysis["agent_instructions"] = _build_agent_instructions(analysis)

    # Résumé global
    states = [
        analysis["dockerfile"]["state"],
        analysis["pipeline"]["state"],
        analysis["terraform"]["state"],
        analysis["kubernetes"]["state"],
    ]

    analysis["summary"] = {
        "total_components": 4,
        "exist": states.count("EXIST"),
        "incomplete": states.count("INCOMPLETE"),
        "incorrect": states.count("INCORRECT"),
        "absent": states.count("ABSENT"),
        "from_scratch": states.count("ABSENT") == 4,
        "partial_work_detected": states.count("ABSENT") < 4,
    }

    logger.info("analyzer_done",
                repo=repo_path,
                exist=analysis["summary"]["exist"],
                incomplete=analysis["summary"]["incomplete"],
                absent=analysis["summary"]["absent"],
                quality_scores={
                    "cicd": existing_files.get("cicd", {}).get("quality_score"),
                    "terraform": existing_files.get("terraform", {}).get("quality_score"),
                    "kubernetes": existing_files.get("kubernetes", {}).get("quality_score"),
                })

    return analysis


def _empty_analysis() -> dict:
    """Retourne une analyse vide quand pas de repo fourni."""
    return {
        "repo": None,
        "dockerfile": {"state": "ABSENT", "action": "CREATE", "message": "Pas de repo fourni"},
        "pipeline": {"state": "ABSENT", "action": "CREATE", "message": "Pas de repo fourni"},
        "terraform": {"state": "ABSENT", "action": "CREATE", "message": "Pas de repo fourni"},
        "kubernetes": {"state": "ABSENT", "action": "CREATE", "files_found": [], "message": "Pas de repo fourni"},
        "agent_instructions": {
            "A2": {"action": "CREATE_FROM_SCRATCH", "message": "Créer Terraform"},
            "A3": {"action": "CREATE_FROM_SCRATCH", "message": "Créer pipeline CI/CD"},
            "A4": {"action": "CREATE_FROM_SCRATCH", "message": "Créer manifests K8s"},
            "DOCKERFILE": {"action": "CREATE", "message": "Créer Dockerfile"},
        },
        "summary": {
            "total_components": 4,
            "exist": 0,
            "incomplete": 0,
            "incorrect": 0,
            "absent": 4,
            "from_scratch": True,
            "partial_work_detected": False,
        }
    }