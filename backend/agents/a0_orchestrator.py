"""
AIDA — Agent A0 Orchestrateur
Rôle : coordonner tous les agents selon le DAG du Planner.
NE comprend PAS le NL — reçoit un plan structuré de A1.

Communication : Redis Streams (Actor Model)
- Publie les tâches sur Redis quand leurs dépendances sont satisfaites
- Écoute les résultats et débloque les tâches suivantes
- Gère les timeouts et les erreurs
- Déclenche les Human in the Loop
"""
import redis.asyncio as redis
import json
import uuid
from datetime import datetime
import structlog
from backend.config import settings

logger = structlog.get_logger()

# Noms des channels Redis
STREAM_TASKS    = "aida:tasks"       # A0 publie les tâches ici
STREAM_RESULTS  = "aida:results"     # Les agents publient leurs résultats ici
STREAM_HITL     = "aida:hitl"        # Human in the Loop — attend confirmation


async def _get_redis():
    """Connexion Redis."""
    return redis.from_url(settings.redis_url, decode_responses=True)


async def publish_task(r, task: dict, deployment_id: str):
    """
    Publie une tâche sur Redis Streams.
    Les agents écoutent ce stream et prennent les tâches qui leur sont destinées.
    """
    message = {
        "deployment_id": deployment_id,
        "task_id":   task["task_id"],
        "agent":     task["agent"],
        "type":      task["type"],
        "params":    json.dumps(task.get("params", {})),
        "priority":  task.get("priority", "normal"),
        "timestamp": datetime.now().isoformat(),
    }
    await r.xadd(STREAM_TASKS, message)
    logger.info("orchestrator_task_published",
                task_id=task["task_id"],
                agent=task["agent"])


async def orchestrate(plan: dict) -> dict:
    """
    Orchestre l'exécution du plan selon le DAG.

    Algorithme :
    1. Identifier les tâches sans dépendances → publier immédiatement
    2. Quand une tâche est complète → vérifier quelles tâches sont débloquées
    3. Si human_in_loop → publier sur stream HITL et attendre confirmation
    4. Répéter jusqu'à ce que toutes les tâches soient complètes
    """
    deployment_id = plan["deployment_id"]
    dag = plan["dag"]

    logger.info("orchestrator_start",
                deployment_id=deployment_id,
                task_count=len(dag))

    r = await _get_redis()

    # État de chaque tâche
    task_states = {task["task_id"]: "pending" for task in dag}
    task_map = {task["task_id"]: task for task in dag}

    # Résultats accumulés
    results = {}
    tasks_needing_human = []

    try:
        # Sauvegarder le plan dans Redis (checkpoint LangGraph-style)
        await r.set(
            f"aida:plan:{deployment_id}",
            json.dumps(plan),
            ex=86400  # expire après 1 heure
        )

        # Trouver et publier les tâches sans dépendances
        for task in dag:
            if not task["depends_on"]:
                if task.get("human_in_loop") and task["type"] == "deployment":
                    # Human in the Loop — on note mais on ne publie pas encore
                    tasks_needing_human.append(task)
                    task_states[task["task_id"]] = "waiting_human"
                    logger.info("orchestrator_hitl_pending", task_id=task["task_id"])
                else:
                    await publish_task(r, task, deployment_id)
                    task_states[task["task_id"]] = "published"

        # Sauvegarder l'état dans Redis
        await r.set(
            f"aida:state:{deployment_id}",
            json.dumps({
                "task_states": task_states,
                "published_at": datetime.now().isoformat()
            }),
            ex=86400
        )

        logger.info("orchestrator_initial_tasks_published",
                    deployment_id=deployment_id,
                    published=[t for t, s in task_states.items() if s == "published"])

    finally:
        await r.aclose()

    # Retourner l'état initial
    return {
        "deployment_id": deployment_id,
        "status": "orchestrating",
        "task_states": task_states,
        "tasks_published": [t for t, s in task_states.items() if s == "published"],
        "tasks_waiting_human": [t["task_id"] for t in tasks_needing_human],
        "message": f"{len([s for s in task_states.values() if s == 'published'])} tâches lancées, "
                   f"{len(tasks_needing_human)} en attente de confirmation humaine"
    }


async def get_plan_status(deployment_id: str) -> dict:
    """Récupère l'état actuel du plan depuis Redis."""
    r = await _get_redis()
    try:
        state_raw = await r.get(f"aida:state:{deployment_id}")
        plan_raw = await r.get(f"aida:plan:{deployment_id}")
        if state_raw:
            return {
                "found": True,
                "state": json.loads(state_raw),
                "plan": json.loads(plan_raw) if plan_raw else None
            }
        return {"found": False}
    finally:
        await r.aclose()

        
async def execute_task(task: dict, repo_url: str = None) -> dict:
    """
    Exécute une tâche en appelant le bon agent.
    Appelé par l'Orchestrateur quand les dépendances sont satisfaites.
    """
    agent = task.get("agent")
    task_type = task.get("type")

    logger.info("executing_task", agent=agent, type=task_type)

    try:
        if agent == "A2":
            from backend.agents.a2_infrastructure import run as a2_run
            return await a2_run(task)

        elif agent == "A3":
            from backend.agents.a3_cicd import run as a3_run
            return await a3_run(task, repo_url=repo_url)

        elif agent == "A4":
            from backend.agents.a4_deployment import run as a4_run
            return await a4_run(task, repo_url=repo_url or "")
        
        elif agent == "A5":
            from backend.agents.a5_monitoring import run as a5_run
            return await a5_run(task)
        
        elif agent == "A6":
            from backend.agents.a6_debug import run as a6_run
            return await a6_run(task)

        elif agent == "A8":
            from backend.agents.a8_security import run as a8_run
            return await a8_run(task)
        elif agent == "A7":
            from backend.agents.a7_feedback import run as a7_run
            return await a7_run(task)

        else:
            return {
                "status": "SKIPPED",
                "agent": agent,
                "message": f"Agent {agent} pas encore implémenté"
            }

    except Exception as e:
        logger.error("task_execution_failed", agent=agent, error=str(e))
        return {
            "status": "FAILED",
            "agent": agent,
            "error": str(e)
        }
    
