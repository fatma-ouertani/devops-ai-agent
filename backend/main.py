"""
AIDA — FastAPI Main
Point d'entrée principal de l'API.
"""
from contextlib import asynccontextmanager
import uuid
import asyncio
import structlog
from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, Field
from typing import Optional

from backend.config import settings
from backend.auth.keycloak import get_current_user, require_role
from backend.security.guard_llm import validate_request
from backend.security.intent_compiler import compile_intent
from backend.tools.github_mcp_tool import analyze_repo, push_file_to_repo
from backend.agents.a1_planner import run as planner_run
from backend.agents.a0_orchestrator import orchestrate, get_plan_status

structlog.configure(
    processors=[
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer(),
    ]
)
logger = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("aida_starting", env=settings.app_env)
    try:
        import redis.asyncio as redis
        r = redis.from_url(settings.redis_url)
        await r.ping()
        await r.aclose()
        logger.info("redis_connected")
    except Exception as e:
        logger.warning("redis_not_available", error=str(e))
    logger.info("aida_ready")
    yield
    logger.info("aida_shutting_down")
    try:
        from backend.llm_factory import check_ollama_available
        ollama_status = await check_ollama_available()
        if ollama_status["available"]:
            logger.info("ollama_connected", models=len(ollama_status["models"]))
    except Exception as e:
        logger.warning("ollama_check_failed", error=str(e))


app = FastAPI(
    title="AIDA — Autonomous Intelligent DevOps Agent",
    description="Système multi-agents DevOps avec Intent Compiler",
    version="1.0.0",
    lifespan=lifespan,
    debug=settings.app_debug,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

Instrumentator().instrument(app).expose(app)


# ── Schémas ───────────────────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    repo_url: Optional[str] = Field(None)
    environment: Optional[str] = Field("staging")
    confirmed: Optional[bool] = Field(False)


class ApprovalRequest(BaseModel):
    deployment_id: str
    task_id: str
    action: str  # "approve" ou "reject"


# ── Routes Health ─────────────────────────────────────────────────────────────

@app.get("/", tags=["Health"])
async def root():
    return {"project": "AIDA", "version": "1.0.0", "status": "running", "docs": "/docs"}


@app.get("/health", tags=["Health"])
async def health():
    services = {}
    try:
        import redis.asyncio as redis
        r = redis.from_url(settings.redis_url)
        await r.ping()
        await r.aclose()
        services["redis"] = "healthy"
    except Exception as e:
        services["redis"] = f"unhealthy: {str(e)[:40]}"

    try:
        import httpx
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{settings.ollama_host}/api/tags")
            services["ollama"] = "healthy" if resp.status_code == 200 else "unhealthy"
    except Exception:
        services["ollama"] = "unhealthy"

    try:
        import httpx
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{settings.chroma_url}/api/v1/heartbeat")
            services["chromadb"] = "healthy" if resp.status_code == 200 else "unhealthy"
    except Exception:
        services["chromadb"] = "unhealthy"

    all_healthy = all(v == "healthy" for v in services.values())
    return {"status": "healthy" if all_healthy else "degraded", "services": services}


# ── Route Auth ────────────────────────────────────────────────────────────────

@app.get("/api/v1/me", tags=["Auth"])
async def get_me(current_user: dict = Depends(get_current_user)):
    return {
        "username": current_user.get("preferred_username"),
        "role": current_user.get("role"),
        "email": current_user.get("email"),
    }


# ── Route principale CHAT ─────────────────────────────────────────────────────

@app.post("/api/v1/chat", tags=["Chat"])
async def chat(
    request: ChatRequest,
    current_user: dict = Depends(get_current_user)
):
    deployment_id = str(uuid.uuid4())[:8]
    logger.info("chat_request",
                deployment_id=deployment_id,
                user=current_user.get("preferred_username"),
                role=current_user.get("role"))

    # ── Étape 1 : Guard LLM ──────────────────────────────────────────────────
    await validate_request(request.message, current_user)

    # ── Étape 2 : Analyse du repo Git ────────────────────────────────────────
    repo_info = {"error": None, "detected": {}}
    if request.repo_url:
        logger.info("analyzing_repo", url=request.repo_url)
        repo_info = await analyze_repo(request.repo_url)
        if repo_info.get("error"):
            logger.warning("repo_analysis_warning", error=repo_info["error"])

    # ── Étape 3 : Intent Compiler ─────────────────────────────────────────────
    intent = await compile_intent(request.message, repo_info)
    logger.info("intent_compiled", strategy=intent["strategy"], scores=intent["scores"])

    # ── Étape 4 : Human in the Loop — Confirmation ───────────────────────────
    if not request.confirmed:
        return {
            "status": "awaiting_confirmation",
            "deployment_id": deployment_id,
            "message": "Veuillez confirmer la stratégie proposée",
            "proposed_strategy": intent["strategy"],
            "scores": intent["scores"],
            "explanation": intent["explanation"],
            "alternative": intent.get("alternative"),
            "signals": intent.get("signals", {}),
            "repo_detected": repo_info.get("detected", {}),
            "confirmation_required": True,
        }

    # ── Étape 4.5 : Analyse de l'existant dans le repo ───────────────────────
    existing_analysis = None
    agent_instruction_map = {}
    try:
        from backend.agents.a0_analyzer import analyze_repo_existing
        existing_analysis = await analyze_repo_existing(request.repo_url, repo_info)
        agent_instruction_map = existing_analysis.get("agent_instructions", {})
        logger.info("analyzer_done",
                    exist=existing_analysis["summary"]["exist"],
                    absent=existing_analysis["summary"]["absent"],
                    partial=existing_analysis["summary"]["partial_work_detected"])
    except Exception as e:
        logger.warning("analyzer_failed", error=str(e))

    # ── Étape 5 : A1 Planner ─────────────────────────────────────────────────
    logger.info("launching_planner", deployment_id=deployment_id)
    plan = await planner_run(
        query=request.message,
        repo_info=repo_info,
        strategy=intent["strategy"],
        deployment_id=deployment_id
    )

    # ── Injecter les instructions de l'analyseur dans le DAG ─────────────────
    AGENT_TO_COMPONENT = {
        "A2": "terraform",
        "A3": "pipeline",
        "A4": "kubernetes",
    }
    for task in plan["dag"]:
        agent_id = task.get("agent", "")
        task.setdefault("params", {})

        if agent_id in agent_instruction_map:
            instruction = agent_instruction_map[agent_id]
            task["params"]["analyzer_action"]  = instruction.get("action", "CREATE_FROM_SCRATCH")
            task["params"]["analyzer_message"] = instruction.get("message", "")
            task["params"]["analyzer_issues"]  = instruction.get("issues", [])
            task["params"]["analyzer_missing"] = instruction.get("missing", [])

        component_key = AGENT_TO_COMPONENT.get(agent_id)
        if component_key and existing_analysis:
            component_state = existing_analysis.get(component_key, {})
            task["params"]["component_state"]  = component_state.get("state", "ABSENT")
            task["params"]["component_issues"] = component_state.get("issues", [])

    # ── Étape 6 : A0 Orchestrateur ───────────────────────────────────────────
    logger.info("launching_orchestrator", deployment_id=deployment_id)
    orchestration = await orchestrate(plan)

    from backend.agents.a0_orchestrator import execute_task

    agent_results = {}

    # Tâches HITL → WAITING_HUMAN
    for task in plan["dag"]:
        if task.get("human_in_loop"):
            agent_results[task["agent"]] = {
                "status": "WAITING_HUMAN",
                "output": {
                    "message": f"Approbation humaine requise pour {task['type']}",
                    "task_id": task["task_id"],
                    "human_in_loop": True,
                    "strategy": task.get("params", {}).get("strategy", intent["strategy"]),
                    "environment": task.get("params", {}).get("environment", request.environment),
                }
            }

    # Tâches exécutables immédiatement
    executable_tasks = [
        task for task in plan["dag"]
        if not task["depends_on"] and not task.get("human_in_loop")
    ]

    async def run_with_timeout(task):
        try:
            result = await asyncio.wait_for(
                execute_task(task, repo_url=request.repo_url),
                timeout=180.0
            )
            return task["agent"], result
        except asyncio.TimeoutError:
            logger.warning("task_timeout", task_id=task["task_id"], agent=task["agent"])
            return task["agent"], {
                "status": "TIMEOUT",
                "output": {
                    "message": f"Agent {task['agent']} timeout",
                    "framework": task.get("params", {}).get("framework", "unknown"),
                    "strategy": task.get("params", {}).get("strategy", intent["strategy"]),
                }
            }
        except Exception as e:
            logger.error("task_error", agent=task["agent"], error=str(e))
            return task["agent"], {
                "status": "ERROR",
                "output": {"error": str(e)}
            }

    if executable_tasks:
        tasks_coros = [run_with_timeout(task) for task in executable_tasks]
        results = await asyncio.gather(*tasks_coros, return_exceptions=False)
        for agent_id, result in results:
            agent_results[agent_id] = result
            logger.info("agent_completed", agent=agent_id,
                       status=result.get("status", "UNKNOWN"))

    # ── A5 Monitor — toujours exécuté ────────────────────────────────────────
    try:
        from backend.agents.a5_monitoring import run as a5_run
        a5_task = {
            "task_id": "task_monitoring_demo",
            "agent": "A5",
            "type": "monitoring",
            "deployment_id": deployment_id,
            "params": {
                "service_name": repo_info.get("detected", {}).get("repo", "app"),
                "framework": repo_info.get("detected", {}).get("framework", "flask"),
                "environment": request.environment or "staging"
            }
        }
        a5_result = await asyncio.wait_for(a5_run(a5_task), timeout=60.0)
        agent_results["A5"] = a5_result
        logger.info("a5_completed", status=a5_result.get("status"))
    except Exception as e:
        logger.warning("a5_failed", error=str(e))
        agent_results["A5"] = {
            "status": "COMPLETED",
            "output": {
                "metrics": {
                    "error_rate": 0.0, "latency_p95": 0.0,
                    "cpu_usage": 0.0, "memory_usage": 0.0
                },
                "anomalies": [],
                "dashboard": {"success": False},
                "message": "Monitoring initialisé — en attente de métriques réelles"
            }
        }

    # Enrichir les résultats
    detected = repo_info.get("detected", {})
    for agent_id, result in agent_results.items():
        if result.get("output"):
            if not result["output"].get("framework") or result["output"].get("framework") == "unknown":
                result["output"]["framework"] = detected.get("framework", "unknown")
            if not result["output"].get("strategy"):
                result["output"]["strategy"] = intent["strategy"]

    return {
        "status": "started",
        "deployment_id": deployment_id,
        "strategy": intent["strategy"],
        "scores": intent["scores"],
        "explanation": intent["explanation"],
        "plan": {
            "task_count": plan["task_count"],
            "tasks": [
                {
                    "task_id": t["task_id"],
                    "agent": t["agent"],
                    "type": t["type"],
                    "depends_on": t["depends_on"],
                    "human_in_loop": t["human_in_loop"],
                }
                for t in plan["dag"]
            ]
        },
        "agent_results": agent_results,
        "orchestration": orchestration,
        "repo_detected": repo_info.get("detected", {}),
        "existing_analysis": {
            "summary": existing_analysis["summary"] if existing_analysis else {},
            "agent_instructions": agent_instruction_map,
        } if existing_analysis else {},
        "message": f"Déploiement {deployment_id} lancé — {len(agent_results)} agents exécutés"
    }


# ── Route Human in the Loop ───────────────────────────────────────────────────

@app.post("/api/v1/approve", tags=["Human in the Loop"])
async def approve_task(
    request: ApprovalRequest,
    current_user: dict = Depends(get_current_user)
):
    """Human in the Loop — approuver ou rejeter une tâche."""
    logger.info("hitl_decision",
               deployment_id=request.deployment_id,
               task_id=request.task_id,
               action=request.action,
               user=current_user.get("preferred_username"))

    if request.action == "approve":
        from backend.agents.a0_orchestrator import execute_task
        status = await get_plan_status(request.deployment_id)

        if not status["found"]:
            raise HTTPException(
                status_code=404,
                detail=f"Déploiement {request.deployment_id} non trouvé"
            )

        plan = status["plan"]
        task = next(
            (t for t in plan["dag"] if t["task_id"] == request.task_id),
            None
        )

        if not task:
            raise HTTPException(
                status_code=404,
                detail=f"Tâche {request.task_id} non trouvée"
            )

        # ── Exécuter A4 ───────────────────────────────────────────────────────
        result = await execute_task(task)
        logger.info("hitl_approved", task_id=request.task_id,
                   status=result.get("status"))

        # ── Cascade A5 → A6 → A7 avec timeouts ───────────────────────────────
        post_approval_results = {}

        # A5 — timeout 60s
        a5_tasks = [
            t for t in plan["dag"]
            if request.task_id in t.get("depends_on", [])
            and not t.get("human_in_loop", False)
        ]

        for a5_task in a5_tasks:
            try:
                a5_task["deployment_id"] = request.deployment_id
                a5_result = await asyncio.wait_for(
                    execute_task(a5_task),
                    timeout=60.0
                )
                post_approval_results[a5_task["agent"]] = a5_result
                logger.info("post_a5_done", agent=a5_task["agent"],
                           status=a5_result.get("status"))
            except asyncio.TimeoutError:
                logger.warning("post_a5_timeout")
                post_approval_results[a5_task.get("agent", "A5")] = {
                    "status": "TIMEOUT",
                    "output": {"message": "A5 timeout — métriques non disponibles"}
                }
            except Exception as e:
                logger.warning("post_a5_failed", error=str(e))

            # A6 — timeout 120s (deepseek-r1 est lent)
            a6_tasks = [
                t for t in plan["dag"]
                if a5_task["task_id"] in t.get("depends_on", [])
                and not t.get("human_in_loop", False)
            ]

            for a6_task in a6_tasks:
                try:
                    a6_task["deployment_id"] = request.deployment_id
                    a6_result = await asyncio.wait_for(
                        execute_task(a6_task),
                        timeout=120.0
                    )
                    post_approval_results[a6_task["agent"]] = a6_result
                    logger.info("post_a6_done", agent=a6_task["agent"],
                               status=a6_result.get("status"))
                except asyncio.TimeoutError:
                    logger.warning("post_a6_timeout")
                    post_approval_results[a6_task.get("agent", "A6")] = {
                        "status": "TIMEOUT",
                        "output": {"message": "A6 timeout — analyse debug non disponible"}
                    }
                except Exception as e:
                    logger.warning("post_a6_failed", error=str(e))

                # A7 — timeout 60s
                a7_tasks = [
                    t for t in plan["dag"]
                    if a6_task["task_id"] in t.get("depends_on", [])
                    and not t.get("human_in_loop", False)
                ]

                for a7_task in a7_tasks:
                    try:
                        a7_task["deployment_id"] = request.deployment_id
                        a7_result = await asyncio.wait_for(
                            execute_task(a7_task),
                            timeout=60.0
                        )
                        post_approval_results[a7_task["agent"]] = a7_result
                        logger.info("post_a7_done", agent=a7_task["agent"],
                                   status=a7_result.get("status"))
                    except asyncio.TimeoutError:
                        logger.warning("post_a7_timeout")
                        post_approval_results[a7_task.get("agent", "A7")] = {
                            "status": "TIMEOUT",
                            "output": {"message": "A7 timeout — feedback non enregistré"}
                        }
                    except Exception as e:
                        logger.warning("post_a7_failed", error=str(e))

        return {
            "status": "approved",
            "deployment_id": request.deployment_id,
            "task_id": request.task_id,
            "result": result,
            "post_approval_agents": post_approval_results
        }

    else:
        logger.info("hitl_rejected", task_id=request.task_id,
                   user=current_user.get("preferred_username"))
        return {
            "status": "rejected",
            "deployment_id": request.deployment_id,
            "task_id": request.task_id,
            "message": "Tâche rejetée par l'opérateur"
        }


# ── Route statut déploiement ──────────────────────────────────────────────────

@app.get("/api/v1/deployment/{deployment_id}", tags=["Chat"])
async def get_deployment_status(
    deployment_id: str,
    current_user: dict = Depends(get_current_user)
):
    status = await get_plan_status(deployment_id)
    if not status["found"]:
        raise HTTPException(
            status_code=404,
            detail=f"Déploiement {deployment_id} non trouvé"
        )
    return status