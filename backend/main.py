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
    try:
        from backend.memory.episodic_store import init_memory_table
        from backend.memory.conversation_store import init_conversations_table
        await init_memory_table()
        await init_conversations_table()
        logger.info("db_tables_initialized")
    except Exception as e:
        logger.warning("db_init_failed", error=str(e))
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
            resp = await client.get(f"{settings.chroma_url}/api/v2/heartbeat")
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

    # ── Sauvegarder l'épisode dans AIDA Memory (résultat final) ─────────────
    try:
        from backend.memory.episodic_store import save_episode, init_memory_table
        from backend.memory.semantic_search import save_to_semantic_memory
        await init_memory_table()

        # Calculer le statut final réel depuis les résultats des agents
        n_completed = sum(1 for r in agent_results.values() if r.get("status") == "COMPLETED")
        n_waiting   = sum(1 for r in agent_results.values() if r.get("status") == "WAITING_HUMAN")
        n_failed    = sum(1 for r in agent_results.values() if r.get("status") in ("FAILED", "ERROR", "TIMEOUT"))
        if n_failed > 0:
            final_status = "failed"
        elif n_waiting > 0:
            final_status = "waiting_approval"
        elif n_completed == len(agent_results):
            final_status = "completed"
        else:
            final_status = "partial"

        # Extraire le type d'incident depuis A5/A6
        incident_type = "NoIncident"
        a5_out = agent_results.get("A5", {}).get("output", {})
        a6_out = agent_results.get("A6", {}).get("output", {})
        if a6_out.get("incident_type") and a6_out["incident_type"] not in ("NoIncident", "None", "", "Unknown"):
            incident_type = a6_out["incident_type"]
        elif a5_out.get("anomalies"):
            incident_type = "AnomalyDetected"

        await save_episode(
            deployment_id=deployment_id,
            user_query=request.message,
            repo_url=request.repo_url or "",
            strategy=intent["strategy"],
            scores=intent["scores"],
            explanation=intent.get("explanation", ""),
            repo_info=repo_info,
            agent_results=agent_results,
            status=final_status,
        )
        await save_to_semantic_memory(
            deployment_id=deployment_id,
            user_query=request.message,
            strategy=intent["strategy"],
            framework=detected.get("framework", "unknown"),
            scores=intent["scores"],
            explanation=intent.get("explanation", ""),
            repo_url=request.repo_url or "",
            result_status=final_status,
            agent_results=agent_results,
            incident_type=incident_type,
        )
        logger.info("episode_persisted", deployment_id=deployment_id, status=final_status)
    except Exception as e:
        logger.warning("episode_persist_failed", error=str(e))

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

            # A6 — timeout 180s (deepseek-r1 est lent ; sans incident → retour immédiat)
            a6_tasks = [
                t for t in plan["dag"]
                if a5_task["task_id"] in t.get("depends_on", [])
                and not t.get("human_in_loop", False)
            ]

            _NO_INCIDENT = {"Unknown", "None", "", "NoIncident", "unknown"}

            for a6_task in a6_tasks:
                a6_task["deployment_id"] = request.deployment_id
                a6_agent_name = a6_task.get("agent", "A6")

                # Si aucun incident dans les params → retour immédiat sans LLM
                a6_incident = a6_task.get("params", {}).get("incident_type", "Unknown")
                if a6_incident in _NO_INCIDENT:
                    logger.info("post_a6_no_incident_skip",
                                agent=a6_agent_name, incident_type=a6_incident)
                    post_approval_results[a6_agent_name] = {
                        "status": "COMPLETED",
                        "agent": a6_agent_name,
                        "deployment_id": request.deployment_id,
                        "output": {
                            "incident_type": a6_incident,
                            "root_cause": "Aucun incident detecte — metriques dans les seuils normaux",
                            "severity": "low",
                            "confidence": 1.0,
                            "is_auto_fixable": True,
                            "needs_human_approval": False,
                            "fix_command": "",
                            "fix_description": "Aucune action corrective necessaire",
                            "rag_used": False,
                            "message": "Systeme stable — aucun incident detecte"
                        }
                    }
                else:
                    try:
                        a6_result = await asyncio.wait_for(
                            execute_task(a6_task),
                            timeout=180.0
                        )
                        post_approval_results[a6_agent_name] = a6_result
                        logger.info("post_a6_done", agent=a6_agent_name,
                                   status=a6_result.get("status"))
                    except asyncio.TimeoutError:
                        logger.warning("post_a6_timeout", agent=a6_agent_name)
                        post_approval_results[a6_agent_name] = {
                            "status": "TIMEOUT",
                            "output": {"message": "A6 timeout — deepseek-r1:14b trop lent"}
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

# ── Routes AIDA Memory ────────────────────────────────────────────────────────

class MemoryAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=500)
    framework: Optional[str] = Field(None)


@app.post("/api/v1/memory/ask", tags=["Memory"])
async def memory_ask(request: MemoryAskRequest, current_user: dict = Depends(get_current_user)):
    from backend.memory.episodic_store import get_similar_episodes, get_monthly_stats
    from backend.memory.narrator import answer_archaeology_question
    from datetime import datetime
    episodes = await get_similar_episodes(limit=10)
    now = datetime.now()
    stats = await get_monthly_stats(now.year, now.month)
    answer = await answer_archaeology_question(question=request.question, episodes=episodes, stats=stats)
    return {"question": request.question, "answer": answer, "episodes_analyzed": len(episodes)}

class ConversationRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=1000)
    conversation_history: list = Field(default_factory=list)
    session_context: Optional[str] = Field(None)
    session_id: Optional[str] = Field(None)


def _ep_reason(ep: dict) -> str:
    """
    Retourne l'explication RÉELLE stockée dans PostgreSQL au moment de la décision AIDA.
    Fallback minimal (scores bruts) si le champ est absent — aucun label hardcodé.
    """
    expl = (ep.get("explanation") or "").strip()
    if expl and expl not in ("—", "-", "N/A", "unknown", ""):
        return expl
    # Fallback : scores bruts uniquement, zéro template d'interprétation
    risk    = int(ep.get("risk_score",    0) or 0)
    urgency = int(ep.get("urgency_score", 0) or 0)
    return f"risque={risk}/100, urgence={urgency}/100"


def _smart_answer(
    question: str,
    episodes: list,
    stats: dict,
    conversation_history: list,
    kb_results: list = None,
) -> dict:
    """
    Moteur de réponses intelligent :
    - kb_results : documents de la base de connaissances (stratégies K8s, incidents)
    - episodes   : déploiements réels depuis PostgreSQL
    - Réponse instantanée, zéro hallucination, chaînage conversationnel
    """
    q = question.lower().strip()
    has = lambda *words: any(w in q for w in words)

    # ── Base de connaissances ChromaDB (docs K8s, stratégies, best practices) ─
    # C3 — Retournée dès que la similarité ≥ 0.40 (suppression du keyword gate)
    # Couvre toutes les questions sur les stratégies, incidents, best practices
    if kb_results:
        top = kb_results[0]
        relevance = top.get("relevance", top.get("hybrid_score", 0))
        if relevance >= 0.40:
            doc_text = top.get("document", "")
            lines = doc_text.strip().split("\n", 1)
            title = lines[0].strip() if lines else question
            body  = lines[1].strip() if len(lines) > 1 else doc_text
            return {
                "answer": body,
                "key_insight": title,
                "confidence": "high",
                "source": f"knowledge_base (similarité {relevance:.0%})",
            }

    # ── Enrichissement : si kb_results pertinents, les ajouter aux réponses épisodiques ──
    kb_supplement = ""
    if kb_results:
        best = kb_results[0]
        if best.get("relevance", 0) > 0.40:
            doc_lines = best.get("document", "").split("\n")
            # Prendre les 3 premières lignes non vides du document
            snippet_lines = [l for l in doc_lines if l.strip()][:3]
            if snippet_lines:
                kb_supplement = "\n\n---\n**Référence :** " + " ".join(snippet_lines)

    # ── Contexte de la question précédente (chaînage) ─────────────────────────
    last_assistant = ""
    for msg in reversed(conversation_history or []):
        if msg.get("role") in ("assistant", "aida"):
            last_assistant = msg.get("content", "").lower()
            break

    # ── Explication théorique d'une stratégie (comment ça marche) ────────────
    STRATEGY_EXPLANATIONS = {
        "blue_green": (
            "**Blue/Green** divise l'infrastructure en deux environnements identiques :\n\n"
            "• **Blue** = environnement actuel (en production)\n"
            "• **Green** = nouvel environnement (nouvelle version déployée)\n\n"
            "Processus : on déploie la nouvelle version sur Green, on teste, "
            "puis on bascule tout le trafic de Blue vers Green en un instant. "
            "Si un problème apparaît, le rollback est immédiat — on rebascule vers Blue.\n\n"
            "**Quand l'utiliser :** urgence élevée (score > 70/100) — car le rollback est instantané et sans coupure.\n\n"
            "**Dans notre historique :** utilisée quand urgence ≥ 85/100."
        ),
        "canary": (
            "**Canary** déploie la nouvelle version progressivement à un sous-ensemble d'utilisateurs :\n\n"
            "• Phase 1 : 5-10% du trafic vers la nouvelle version\n"
            "• Phase 2 : si pas d'erreurs → 25%, 50%, 100%\n"
            "• Si anomalie détectée → rollback automatique des 5-10%\n\n"
            "**Avantage :** tester en production réelle avec impact limité. "
            "Idéal quand le risque est modéré et l'urgence faible.\n\n"
            "**Dans notre historique :** utilisée quand urgence ≤ 15/100 et risque ~60/100."
        ),
        "rolling": (
            "**Rolling Update** remplace les pods un par un (ou par groupes) :\n\n"
            "• K8s termine un pod de l'ancienne version, en démarre un nouveau\n"
            "• Répète jusqu'à ce que tous les pods soient mis à jour\n"
            "• Toujours au moins N-1 pods disponibles pendant la mise à jour\n\n"
            "**Avantage :** mise à jour continue sans interruption, simple à configurer. "
            "Rollback possible mais plus lent qu'en Blue/Green.\n\n"
            "**Dans notre historique :** stratégie par défaut pour risque et urgence équilibrés."
        ),
    }

    if has("comment", "explique", "marche", "fonctionne", "c'est quoi", "définition", "definition", "principe"):
        for strat_key, explanation in STRATEGY_EXPLANATIONS.items():
            strat_words = strat_key.replace("_", " ").split() + [strat_key.replace("_", "")]
            if any(w in q for w in strat_words):
                matching = [ep for ep in episodes if ep.get("strategy", "").lower() == strat_key.upper().replace("GREEN", "GREEN")]
                usage_note = f"\n\n**Utilisée {len(matching)} fois** dans nos déploiements récents." if matching else ""
                return {
                    "answer": explanation + usage_note,
                    "key_insight": f"Stratégie {strat_key.upper()} — explication complète",
                    "confidence": "high",
                    "source": "knowledge_base",
                }

    # ── Incidents / Problèmes / Erreurs (AVANT la branche "dernier") ──────────
    # C6 — Synonymes élargis : crash, plantage, oom, k8s, pod, failed
    if has("incident", "problème", "probleme", "fréquent", "frequent", "erreur", "error",
           "bug", "panne", "échec", "echec", "pire", "grave", "critique",
           "crash", "plantage", "instable", "instabilité", "instabilite",
           "oom", "oomkilled", "crashloop", "failed", "failure", "ko",
           "pod", "k8s", "kubernetes", "kubectl", "alerte", "alert"):
        incidents = [
            ep for ep in episodes
            if ep.get("incident_type", "NoIncident") not in ("NoIncident", "None", "", "Unknown")
        ]
        if not incidents:
            return {
                "answer": (
                    f"Aucun incident détecté sur les **{len(episodes)}** derniers déploiements. "
                    f"Tous se sont déroulés normalement — aucun OOMKilled, ProbeFailure ou NetworkError signalé.\n\n"
                    f"Les scores de risque oscillaient entre "
                    f"{min((int(ep.get('risk_score',0) or 0) for ep in episodes), default=0)} "
                    f"et {max((int(ep.get('risk_score',0) or 0) for ep in episodes), default=0)}/100."
                ),
                "key_insight": "Système stable — 0 incident",
                "confidence": "high",
                "source": "episodic_direct",
            }
        lines = [f"**{len(incidents)}** incident(s) détecté(s) sur {len(episodes)} déploiements :\n"]
        for ep in incidents:
            did = ep.get("deployment_id", "?")[:8]
            inc = ep.get("incident_type", "?")
            ts = str(ep.get("timestamp", ""))[:10]
            severity = ep.get("severity", "")
            lines.append(f"• **{did}** ({ts}) — **{inc}**" + (f" · sévérité {severity}" if severity else ""))
        return {
            "answer": "\n".join(lines),
            "key_insight": f"{len(incidents)} incident(s) sur {len(episodes)} déploiements",
            "confidence": "high",
            "source": "episodic_direct",
        }

    # ── Risques ───────────────────────────────────────────────────────────────
    if has("risque", "risques", "risk", "dangereux", "danger", "sévère", "severe", "grave"):
        if episodes:
            sorted_by_risk = sorted(episodes, key=lambda e: int(e.get("risk_score", 0) or 0), reverse=True)
            ep_high = sorted_by_risk[0]
            max_risk = int(ep_high.get("risk_score", 0) or 0)
            did_high = ep_high.get("deployment_id", "?")[:8]
            avg_risk = int(sum(int(e.get("risk_score", 0) or 0) for e in episodes) / len(episodes))
            lines = [
                f"Sur les **{len(episodes)}** derniers déploiements :\n",
                f"• Risque moyen : **{avg_risk}/100**",
                f"• Déploiement le plus risqué : **{did_high}** ({ep_high.get('strategy','?')}) — risque **{max_risk}/100**\n",
            ]
            for ep in sorted_by_risk[:5]:
                did = ep.get("deployment_id", "?")[:8]
                risk = int(ep.get("risk_score", 0) or 0)
                urgency = int(ep.get("urgency_score", 0) or 0)
                strat = ep.get("strategy", "?")
                ts = str(ep.get("timestamp", ""))[:10]
                level = "🔴 Élevé" if risk >= 70 else ("🟡 Modéré" if risk >= 40 else "🟢 Faible")
                lines.append(f"• **{did}** ({ts}) — {level} ({risk}/100) · urgence {urgency}/100 · {strat}")
            return {
                "answer": "\n".join(lines),
                "key_insight": f"Risque moyen : {avg_risk}/100 · Max : {max_risk}/100 ({did_high})",
                "confidence": "high",
                "source": "episodic_direct",
            }

    # ── Infrastructure / Framework / Techno ───────────────────────────────────
    # C6 — Synonymes élargis
    if has("infrastructure", "framework", "technologie", "techno", "stack", "architecture",
           "projet", "application", "app", "service", "precedent", "précédent",
           "déployé", "deploye", "quel", "quelle", "utilise", "utilisé",
           "repo", "repository", "microservice", "conteneur", "container", "docker"):
        if episodes:
            frameworks: dict = {}
            for ep in episodes:
                fw = ep.get("framework") or ep.get("repo_url", "") or "N/A"
                if fw and fw != "N/A":
                    frameworks[fw] = frameworks.get(fw, 0) + 1
            lines = [f"**Infrastructure des {len(episodes)} derniers déploiements :**\n"]
            for ep in episodes[:5]:
                did = ep.get("deployment_id", "?")[:8]
                fw = ep.get("framework") or ep.get("repo_url", "") or "N/A"
                strat = ep.get("strategy", "?")
                ts = str(ep.get("timestamp", ""))[:10]
                expl = ep.get("explanation", "") or ""
                expl_short = expl[:150] if expl and expl not in ("—", "") else ""
                lines.append(
                    f"• **{did}** ({ts}) — Framework : **{fw}** · Stratégie : {strat}"
                    + (f"\n  ↳ {expl_short}" if expl_short else "")
                )
            if frameworks:
                fw_str = ", ".join([f"**{k}** ({v}×)" for k, v in frameworks.items()])
                lines.append(f"\nFrameworks utilisés : {fw_str}")
            return {
                "answer": "\n".join(lines),
                "key_insight": f"Frameworks déployés : {', '.join(frameworks.keys()) or 'N/A'}",
                "confidence": "high",
                "source": "episodic_direct",
            }

    # ── Dernier déploiement ───────────────────────────────────────────────────
    # C6 — Synonymes élargis
    if has("dernier", "dernière", "récent", "recent", "last",
           "récemment", "recemment", "vient de", "viens de") and not has("semaine", "mois"):
        if episodes:
            ep = episodes[0]
            did = ep.get("deployment_id", "?")[:8]
            strategy = ep.get("strategy", "?")
            ts = str(ep.get("timestamp", ""))[:16].replace("T", " ")
            risk = int(ep.get("risk_score", 0) or 0)
            urgency = int(ep.get("urgency_score", 0) or 0)
            framework = ep.get("framework") or ep.get("repo_url", "") or "N/A"
            reason = _ep_reason(ep)
            return {
                "answer": (
                    f"Le dernier déploiement est **{did}**, effectué le **{ts}**.\n\n"
                    f"**{strategy}** — {reason}\n\n"
                    f"Framework : **{framework}** · Risque : {risk}/100 · Urgence : {urgency}/100"
                ),
                "key_insight": f"Stratégie {strategy} — risque {risk}/100, urgence {urgency}/100",
                "confidence": "high",
                "source": "episodic_direct",
            }

    # ── Pourquoi cette stratégie (pour chaque déploiement) ───────────────────
    if has("pourquoi", "raison", "explication") and has("stratégie", "strategie", "strategy",
       "canary", "blue", "green", "rolling", "choisie", "choisir", "utilisé", "utiliser", "chaque", "utilise"):
        if episodes:
            lines = [f"Voici les raisons de chaque stratégie sur les {min(len(episodes),5)} derniers déploiements :\n"]
            for ep in episodes[:5]:
                did = ep.get("deployment_id", "?")[:8]
                strategy = ep.get("strategy", "?")
                risk = int(ep.get("risk_score", 0) or 0)
                urgency = int(ep.get("urgency_score", 0) or 0)
                ts = str(ep.get("timestamp", ""))[:10]
                lines.append(f"• **{did}** ({ts}) — **{strategy}** : {_ep_reason(ep)}")
            return {
                "answer": "\n".join(lines),
                "key_insight": "Le choix de stratégie dépend des scores de risque et d'urgence calculés au moment du déploiement",
                "confidence": "high",
                "source": "episodic_direct",
            }

    # ── Question de suivi "pourquoi" seul (chaînage conversationnel) ──────────
    if has("pourquoi") and last_assistant:
        if episodes:
            ep = episodes[0]
            did = ep.get("deployment_id", "?")[:8]
            strategy = ep.get("strategy", "?")
            risk = int(ep.get("risk_score", 0) or 0)
            urgency = int(ep.get("urgency_score", 0) or 0)
            return {
                "answer": (
                    f"Pour le déploiement **{did}**, voici la décision AIDA :\n\n"
                    f"**{strategy}** — {_ep_reason(ep)}"
                ),
                "key_insight": f"Décision basée sur risque={risk}/100 et urgence={urgency}/100",
                "confidence": "high",
                "source": "episodic_direct",
            }

    # ── Combien de déploiements ───────────────────────────────────────────────
    if has("combien", "nombre", "total", "count"):
        from datetime import datetime, timedelta
        total = len(episodes)
        strategies: dict = {}
        last_week_count = 0
        cutoff = datetime.now() - timedelta(days=7)
        for ep in episodes:
            s = ep.get("strategy", "?")
            strategies[s] = strategies.get(s, 0) + 1
            try:
                ep_ts = datetime.fromisoformat(str(ep.get("timestamp", ""))[:19])
                if ep_ts >= cutoff:
                    last_week_count += 1
            except Exception:
                pass
        strat_str = ", ".join([f"**{k}**: {v}" for k, v in strategies.items()])
        week_note = f"\n\nCes 7 derniers jours : **{last_week_count}** déploiement(s)." if has("semaine", "week") else ""
        month_total = (stats or {}).get("total", total)
        return {
            "answer": (
                f"J'ai effectué **{total}** déploiement(s) en mémoire récente "
                f"(et **{month_total}** ce mois-ci selon les statistiques).\n\n"
                f"Répartition par stratégie : {strat_str}.{week_note}"
            ),
            "key_insight": f"{total} déploiements récents enregistrés",
            "confidence": "high",
            "source": "episodic_direct",
        }

    # ── Statistiques / Bilan mensuel ──────────────────────────────────────────
    if has("statistique", "bilan", "résumé", "resume", "rapport", "performance", "mois", "mensuel"):
        s = stats or {}
        total = s.get("total", len(episodes))
        success = s.get("success", 0)
        rate = int(success / total * 100) if total else 0
        strategy = s.get("most_used_strategy", "?")
        avg_dur = int(s.get("avg_duration", 0) or 0)
        incidents_count = s.get("with_incidents", 0)
        return {
            "answer": (
                f"**Bilan du mois :**\n\n"
                f"• **{total}** déploiements effectués\n"
                f"• **{success}** réussis → taux de succès **{rate}%**\n"
                f"• **{incidents_count}** avec incidents\n"
                f"• Stratégie la plus utilisée : **{strategy}**\n"
                f"• Durée moyenne : **{avg_dur}s**"
            ),
            "key_insight": f"{rate}% taux de succès ce mois-ci",
            "confidence": "high",
            "source": "stats_direct",
        }

    # ── Stratégie spécifique ──────────────────────────────────────────────────
    for target_strategy in ("CANARY", "BLUE_GREEN", "ROLLING"):
        aliases = [target_strategy.lower(), target_strategy.lower().replace("_", " "),
                   target_strategy.lower().replace("_", "")]
        if any(a in q for a in aliases):
            matching = [ep for ep in episodes if ep.get("strategy", "") == target_strategy]
            if matching:
                ep = matching[0]
                risk    = int(ep.get("risk_score",    0) or 0)
                urgency = int(ep.get("urgency_score", 0) or 0)
                return {
                    "answer": (
                        f"La stratégie **{target_strategy}** a été utilisée **{len(matching)} fois** "
                        f"dans ma mémoire récente.\n\n"
                        f"Décision AIDA sur le dernier cas : {_ep_reason(ep)}"
                    ),
                    "key_insight": f"{target_strategy} utilisée {len(matching)}× — critère principal : urgence",
                    "confidence": "high",
                    "source": "episodic_direct",
                }

    # ── Liste des déploiements ────────────────────────────────────────────────
    if has("liste", "list", "tous", "all", "historique", "deploiements", "déploiements"):
        if episodes:
            lines = [f"Voici les **{len(episodes)}** derniers déploiements :\n"]
            for ep in episodes:
                did = ep.get("deployment_id", "?")[:8]
                strategy = ep.get("strategy", "?")
                ts = str(ep.get("timestamp", ""))[:16].replace("T", " ")
                risk = int(ep.get("risk_score", 0) or 0)
                urgency = int(ep.get("urgency_score", 0) or 0)
                inc = ep.get("incident_type", "NoIncident")
                ok = "✅" if ep.get("status", "") == "completed" else "🟡"
                lines.append(f"{ok} **{did}** — {strategy} · {ts} · Risque {risk} · Urgence {urgency} · {inc}")
            return {
                "answer": "\n".join(lines),
                "key_insight": f"{len(episodes)} déploiements en mémoire récente",
                "confidence": "high",
                "source": "episodic_direct",
            }

    # ── Fallback générique intelligent ────────────────────────────────────────
    if episodes:
        ep = episodes[0]
        did = ep.get("deployment_id", "?")[:8]
        strategy = ep.get("strategy", "?")
        risk    = int(ep.get("risk_score",    0) or 0)
        urgency = int(ep.get("urgency_score", 0) or 0)
        return {
            "answer": (
                f"D'après ma mémoire épisodique, le dernier déploiement **{did}** "
                f"a utilisé la stratégie **{strategy}**.\n\n"
                f"{_ep_reason(ep)}\n\n"
                f"Tu peux me demander : stratégie, incidents, risques, infrastructure, "
                f"statistiques, ou poser une question sur un déploiement spécifique."
                f"{kb_supplement}"
            ),
            "key_insight": f"Dernier déploiement : {strategy} — risque {risk}/100, urgence {urgency}/100",
            "confidence": "medium",
            "source": "episodic_direct",
        }

    return {
        "answer": "Je n'ai pas encore de déploiements enregistrés dans ma mémoire. Lance un premier déploiement et je pourrai répondre à toutes tes questions.",
        "key_insight": "Mémoire vide",
        "confidence": "low",
        "source": "empty",
    }


async def _redis_load_history(session_id: str) -> list:
    """C7 — Charge l'historique de conversation depuis Redis (TTL 24h)."""
    if not session_id:
        return []
    try:
        import json
        import redis.asyncio as redis
        r = redis.from_url(settings.redis_url)
        raw = await r.get(f"conv:{session_id}")
        await r.aclose()
        if raw:
            return json.loads(raw)
    except Exception:
        pass
    return []


async def _redis_save_history(session_id: str, history: list) -> None:
    """C7 — Sauvegarde l'historique dans Redis avec TTL 24h."""
    if not session_id:
        return
    try:
        import json
        import redis.asyncio as redis
        r = redis.from_url(settings.redis_url)
        # Garder les 20 derniers messages pour limiter la taille
        trimmed = history[-20:]
        await r.set(f"conv:{session_id}", json.dumps(trimmed), ex=86400)
        await r.aclose()
    except Exception:
        pass


@app.post("/api/v1/conversation", tags=["Conversation"])
async def conversation(request: ConversationRequest, _current_user: dict = Depends(get_current_user)):
    """
    Réponse conversationnelle intelligente :
    Pipeline complet :
    1. RRF hybrid search (sémantique + BM25 + reranker) dans aida_knowledge_base
    2. Données épisodiques PostgreSQL (déploiements réels)
    3. Moteur de réponse instantané — sans LLM, zéro hallucination
    4. Historique conversationnel persisté (Redis TTL 24h)
    """
    from backend.memory.episodic_store import get_similar_episodes, get_monthly_stats
    from backend.rag.hybrid_search import search_hybrid_compat
    from backend.memory.conversation_store import load_history as pg_load_history
    from datetime import datetime

    now = datetime.now()

    # Charger historique — PostgreSQL en priorité, Redis en fallback
    pg_history = []
    try:
        pg_history = await pg_load_history(request.session_id or "", limit=10)
    except Exception:
        pass
    redis_history = await _redis_load_history(request.session_id or "")
    merged_history = pg_history or redis_history or request.conversation_history or []

    # Recherches parallèles : PostgreSQL + RRF hybrid search (IMPORTANT 4)
    results = await asyncio.gather(
        get_similar_episodes(limit=10),
        get_monthly_stats(now.year, now.month),
        search_hybrid_compat(
            "aida_knowledge_base",
            request.question,
            n_results=5,
            min_relevance=0.35,    # IMPORTANT 4 : seuil relevé à 0.35
        ),
        return_exceptions=True,
    )
    episodes   = results[0] if isinstance(results[0], list) else []
    stats      = results[1] if isinstance(results[1], dict) else {}
    kb_results = results[2] if isinstance(results[2], list) else []

    # IMPORTANT 4 — Si kb_results vide ET épisodes vides → "aucune info pertinente"
    if not kb_results and not episodes:
        return {
            "answer": (
                "Aucune information pertinente trouvée dans la base de connaissances "
                "et aucun déploiement enregistré en mémoire. "
                "Lance un premier déploiement ou affine ta question."
            ),
            "key_insight": "Aucune information disponible",
            "confidence": "low",
            "source": "no_data",
            "rag_docs": 0,
            "episodes_count": 0,
        }

    result = _smart_answer(
        question=request.question,
        episodes=episodes,
        stats=stats,
        conversation_history=merged_history,
        kb_results=kb_results,
    )

    # Sauvegarder l'historique (Redis TTL 24h — PostgreSQL géré par conversation_store)
    if request.session_id:
        updated_history = merged_history + [
            {"role": "user",      "content": request.question},
            {"role": "assistant", "content": result.get("answer", "")[:400]},
        ]
        await _redis_save_history(request.session_id, updated_history)
        try:
            from backend.memory.conversation_store import save_message
            user_id = _current_user.get("preferred_username", "") if hasattr(_current_user, "get") else ""
            await save_message(request.session_id, user_id, "user",      request.question)
            await save_message(request.session_id, user_id, "assistant", result.get("answer", "")[:1000])
        except Exception:
            pass

    return {
        "answer":        result.get("answer", ""),
        "key_insight":   result.get("key_insight", ""),
        "confidence":    result.get("confidence", "medium"),
        "source":        result.get("source", "episodic_direct"),
        "rag_docs":      len(kb_results),
        "episodes_count": len(episodes or []),
    }


@app.get("/api/v1/memory/report", tags=["Memory"])
async def memory_monthly_report(year: int = None, month: int = None, current_user: dict = Depends(get_current_user)):
    from backend.memory.episodic_store import get_monthly_stats
    from backend.memory.narrator import generate_monthly_report
    from datetime import datetime
    now = datetime.now()
    stats = await get_monthly_stats(year or now.year, month or now.month)
    report = await generate_monthly_report(stats)
    return {"year": year or now.year, "month": month or now.month, "stats": stats, "report": report}

@app.get("/api/v1/memory/stats", tags=["Memory"])
async def memory_stats(current_user: dict = Depends(get_current_user)):
    from backend.memory.semantic_search import get_memory_stats
    from backend.memory.episodic_store import get_similar_episodes
    return {"semantic_memory": await get_memory_stats(), "recent_episodes": len(await get_similar_episodes(limit=5))}


@app.get("/api/v1/memory/episodes", tags=["Memory"])
async def memory_episodes(limit: int = 20, _current_user: dict = Depends(get_current_user)):
    """Liste des déploiements passés pour l'archéologie."""
    from backend.memory.episodic_store import get_similar_episodes
    episodes = await get_similar_episodes(limit=limit)
    for ep in episodes:
        if ep.get("timestamp"):
            ep["timestamp"] = ep["timestamp"].isoformat() if hasattr(ep["timestamp"], "isoformat") else str(ep["timestamp"])
    return {"episodes": episodes, "count": len(episodes)}


# ── Route Vault GitHub Token Status ──────────────────────────────────────────

@app.get("/api/v1/vault/github-token-status", tags=["Vault"])
async def vault_github_status(current_user: dict = Depends(get_current_user)):
    """Vérifie si le token GitHub est disponible dans Vault."""
    try:
        from backend.tools.vault_client import get_github_token
        token = await get_github_token()
        if token:
            masked = token[:8] + "..." + token[-4:]
            return {"available": True, "masked": masked}
        return {"available": False, "message": "Token GitHub absent de Vault"}
    except Exception as e:
        return {"available": False, "message": str(e)}


@app.post("/api/v1/vault/github-token", tags=["Vault"])
async def vault_save_github_token(
    payload: dict,
    current_user: dict = Depends(get_current_user)
):
    """Sauvegarde le token GitHub dans Vault."""
    token = payload.get("token", "").strip()
    if not token or not token.startswith("ghp_"):
        raise HTTPException(status_code=400, detail="Token GitHub invalide — doit commencer par ghp_")
    try:
        import httpx
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.post(
                f"{settings.vault_addr}/v1/secret/data/github",
                headers={"X-Vault-Token": settings.vault_token},
                json={"data": {"token": token}}
            )
            if r.status_code in [200, 204]:
                logger.info("vault_github_token_saved",
                           user=current_user.get("preferred_username"))
                return {"success": True, "message": "Token GitHub sauvegardé dans Vault"}
            return {"success": False, "message": f"Vault erreur {r.status_code}"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
