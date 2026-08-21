"""
AIDA — Agent A1 Planner
Migré vers LangChain + qwen3:8b.

qwen3:8b choisi car :
- Meilleur raisonnement multilingue (comprend le français)
- Excellent sur les tâches d'extraction d'information structurée
- Surpasse Llama 3.1 8B sur instruction following (benchmarks 2026)
"""
import json
import structlog
from backend.llm_factory import invoke_json_llm

logger = structlog.get_logger()

PLANNER_SYSTEM = """Tu es un agent DevOps expert. Tu analyses des requêtes en langage
naturel et tu extrais les informations de déploiement de façon structurée.
Réponds toujours en JSON."""


async def _analyze_with_llm(query: str, repo_info: dict, strategy: str) -> dict:
    """Utilise directement les règles — LLM trop lent."""
    return _analyze_with_rules(query, repo_info)

    prompt = f"""Analyse cette requête DevOps et retourne un JSON structuré.

Requête : "{query}"
Repo détecté : language={repo.get('language','unknown')}, framework={repo.get('framework','unknown')}
Stratégie de déploiement choisie : {strategy}

Retourne UNIQUEMENT ce JSON :
{{
  "language": "python|javascript|java|unknown",
  "framework": "flask|django|fastapi|express|unknown",
  "environment": "staging|production",
  "action": "deploy|generate_pipeline|analyze|monitor",
  "needs_infrastructure": true,
  "needs_cicd": true,
  "needs_security_scan": true,
  "needs_monitoring": true,
  "detected_app_name": "nom ou null"
}}"""

    return await invoke_json_llm(
        agent_name="planner",
        prompt=prompt,
        system_prompt=PLANNER_SYSTEM,
        temperature=0.1,
        fallback=_analyze_with_rules(query, repo_info),
    )


def _analyze_with_rules(query: str, repo_info: dict) -> dict:
    repo = repo_info.get("detected", {})
    query_lower = query.lower()

    language = repo.get("language", "unknown")
    framework = repo.get("framework", "unknown")

    if language == "unknown":
        if any(k in query_lower for k in ["python", "flask", "django", "fastapi"]):
            language = "python"
        elif any(k in query_lower for k in ["node", "express", "javascript"]):
            language = "javascript"
        elif "java" in query_lower:
            language = "java"

    if framework == "unknown":
        for fw in ["flask", "django", "fastapi", "express"]:
            if fw in query_lower:
                framework = fw
                break

    # Environnement : production seulement si explicitement mentionné
    environment = "production" if any(
        k in query_lower for k in ["production", "prod", "en production"]
    ) else "staging"

    return {
        "language": language,
        "framework": framework,
        "environment": environment,
        "action": "deploy",
        "needs_infrastructure": True,
        "needs_cicd": True,
        "needs_security_scan": True,
        "needs_monitoring": True,
        "detected_app_name": repo.get("repo", None)
    }


def _build_dag(analysis: dict, strategy: str, deployment_id: str = "unknown") -> list:
    """Construit le DAG des tâches avec dépendances."""
    tasks = []

    tasks.append({
        "task_id": "task_security_sast",
        "agent": "A8",
        "type": "security_sast",
        "description": "Scan code source (Bandit + Semgrep + Checkov)",
        "depends_on": [],
        "priority": "high",
        "human_in_loop": False,
        "params": {"scan_types": ["bandit", "checkov"], "language": analysis["language"]}
    })

    if analysis.get("needs_infrastructure"):
        tasks.append({
            "task_id": "task_infrastructure",
            "agent": "A2",
            "type": "infrastructure",
            "description": f"Génération Terraform pour {analysis['language']}/{analysis['framework']}",
            "depends_on": [],
            "priority": "normal",
            "human_in_loop": analysis["environment"] == "production",
            "params": {
                "language": analysis["language"],
                "framework": analysis["framework"],
                "environment": analysis["environment"],
                "strategy": strategy
            }
        })

    if analysis.get("needs_cicd"):
        tasks.append({
            "task_id": "task_cicd",
            "agent": "A3",
            "type": "cicd",
            "description": f"Pipeline GitHub Actions pour {analysis['framework']}",
            "depends_on": [],
            "priority": "normal",
            "human_in_loop": False,
            "params": {
                "language": analysis["language"],
                "framework": analysis["framework"],
                "strategy": strategy,
                "environment": analysis["environment"]
            }
        })

    tasks.append({
        "task_id": "task_security_image",
        "agent": "A8",
        "type": "security_image_scan",
        "description": "Scan image Docker (Trivy CVE)",
        "depends_on": ["task_deploy"],
        "priority": "high",
        "human_in_loop": False,
        "params": {"scan_types": ["trivy"]}
    })

    deploy_depends = ["task_security_sast", "task_cicd"]
    if analysis.get("needs_infrastructure"):
        deploy_depends.append("task_infrastructure")

    tasks.append({
        "task_id": "task_deploy",
        "agent": "A4",
        "type": "deployment",
        "description": f"Déploiement {strategy} sur {analysis['environment']}",
        "depends_on": deploy_depends,
        "priority": "high",
        "human_in_loop": True,
        "params": {
            "strategy": strategy,
            "environment": analysis["environment"],
            "language": analysis["language"],
            "framework": analysis["framework"]
        }
    })

    if analysis.get("needs_monitoring"):
        tasks.append({
            "task_id": "task_monitoring",
            "agent": "A5",
            "type": "monitoring",
            "description": "Dashboard Grafana + alertes",
            "depends_on": ["task_deploy"],
            "priority": "low",
            "human_in_loop": False,
            "params": {
                "framework": analysis["framework"],
                "environment": analysis["environment"]
            }
        })

    tasks.append({
        "task_id": "task_debug",
        "agent": "A6",
        "type": "debug",
        "description": "Analyse incidents et debug AIOps",
        "depends_on": ["task_monitoring"],
        "priority": "low",
        "human_in_loop": False,
        "params": {
            "framework": analysis["framework"],
            "environment": analysis["environment"],
            "deployment_id": deployment_id
        }
    })
    tasks.append({
        "task_id": "task_feedback",
        "agent": "A7",
        "type": "feedback",
        "description": "Mise a jour memoire RAG et PostgreSQL",
        "depends_on": ["task_debug"],
        "priority": "low",
        "human_in_loop": False,
        "params": {
            "framework": analysis["framework"],
            "environment": analysis["environment"],
            "strategy": strategy,
            "deployment_id": deployment_id
        }
    })
    return tasks


async def run(query: str, repo_info: dict, strategy: str, deployment_id: str) -> dict:
    """Point d'entrée de l'Agent A1 Planner."""
    logger.info("planner_start", deployment_id=deployment_id, query=query[:50])

    analysis = await _analyze_with_llm(query, repo_info, strategy)
    logger.info("planner_analysis", **analysis)

    dag = _build_dag(analysis, strategy, deployment_id)
    logger.info("planner_dag_built", task_count=len(dag))

    return {
        "deployment_id": deployment_id,
        "analysis": analysis,
        "dag": dag,
        "task_count": len(dag),
        "strategy": strategy,
        "status": "planned"
    }