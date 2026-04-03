"""
AIDA — FastAPI Main
Point d'entrée principal de l'API.
"""
from contextlib import asynccontextmanager
import uuid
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
    # Vérification Ollama + modèles disponibles
    try:
        from backend.llm_factory import check_ollama_available
        ollama_status = await check_ollama_available()
        if ollama_status["available"]:
            logger.info("ollama_connected", models=len(ollama_status["models"]))
            if ollama_status.get("missing"):
                logger.warning(
                    "ollama_models_missing",
                    missing=ollama_status["missing"],
                    hint="Lancez : docker exec devops-ai-ollama ollama pull <model>"
                )
        else:
            logger.warning("ollama_not_available")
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
    message: str = Field(..., min_length=1, max_length=2000,
                        example="déploie mon app Flask en staging")
    repo_url: Optional[str] = Field(None,
                                    example="https://github.com/user/flask-app")
    environment: Optional[str] = Field("staging", example="staging")
    confirmed: Optional[bool] = Field(False,
                                      description="True = l'utilisateur confirme après l'Intent Compiler")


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
        services["ollama"] = "unhealthy (not started)"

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
    """
    Route principale d'AIDA.

    Flux complet :
    1. Guard LLM          → vérifie que la requête est sûre
    2. GitHub Tool        → analyse le repo Git
    3. Intent Compiler    → calcule les scores et choisit la stratégie
    4. Confirmation       → attend que l'utilisateur confirme (si confirmed=False)
    5. A1 Planner         → crée le DAG de tâches
    6. A0 Orchestrateur   → lance les agents via Redis

    Utilisation :
    - Premier appel (confirmed=False) → retourne la stratégie proposée
    - Deuxième appel (confirmed=True) → lance les agents
    """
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
        # Premier appel → on retourne la proposition et on ATTEND
        return {
            "status": "awaiting_confirmation",
            "deployment_id": deployment_id,
            "message": "Veuillez confirmer la stratégie proposée (relancez avec confirmed=true)",
            "proposed_strategy": intent["strategy"],
            "scores": intent["scores"],
            "explanation": intent["explanation"],
            "alternative": intent.get("alternative"),
            "signals": intent.get("signals", {}),
            "repo_detected": repo_info.get("detected", {}),
            "confirmation_required": True,
        }

    # ── Étape 5 : A1 Planner ─────────────────────────────────────────────────
    logger.info("launching_planner", deployment_id=deployment_id)
    plan = await planner_run(
        query=request.message,
        repo_info=repo_info,
        strategy=intent["strategy"],
        deployment_id=deployment_id
    )

   # ── Étape 6 : A0 Orchestrateur + exécution des agents ────────────────────
    logger.info("launching_orchestrator", deployment_id=deployment_id)
    orchestration = await orchestrate(plan)

    # Exécuter les tâches sans dépendances immédiatement
    from backend.agents.a0_orchestrator import execute_task
    task_results = {}
    for task in plan["dag"]:
        if not task["depends_on"] and not task.get("human_in_loop"):
            result = await execute_task(task, repo_url=request.repo_url)
            task_results[task["task_id"]] = result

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
        "task_results": task_results,
        "orchestration": orchestration,
        "repo_detected": repo_info.get("detected", {}),
        "message": f"Déploiement {deployment_id} lancé — {orchestration['message']}"
    }


@app.get("/api/v1/deployment/{deployment_id}", tags=["Chat"])
async def get_deployment_status(
    deployment_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Récupère l'état d'un déploiement en cours."""
    status = await get_plan_status(deployment_id)
    if not status["found"]:
        raise HTTPException(status_code=404, detail=f"Déploiement {deployment_id} non trouvé")
    return status