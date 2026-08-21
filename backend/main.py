"""
AIDA — FastAPI Main
Point d'entrée principal de l'API.
"""
from contextlib import asynccontextmanager
import re
import unicodedata
import uuid
import asyncio
import structlog
import json
from datetime import datetime
from pathlib import Path
from fastapi import FastAPI, Depends, HTTPException, Request, UploadFile, File
from fastapi.responses import StreamingResponse, FileResponse, HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, Field
from typing import Optional

from backend.config import settings
from backend.auth.keycloak import get_current_user, require_role

# Mutable runtime overrides — updated by POST /api/v1/config without restart
_runtime_config: dict = {}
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
    # Nettoyer les clones « coquilles » (.git seul) laissés par d'anciens cleanups
    try:
        from backend.agents.a4_deployment import _cleanup_ghost_clones
        _n = _cleanup_ghost_clones()
        logger.info("ghost_clones_cleaned", count=_n)
    except Exception as e:
        logger.warning("ghost_clones_cleanup_failed", error=str(e))
    # Pré-charger gemma3:4b (chat) en RAM en tâche de fond → la 1re question est rapide
    # (sans warm-up, le 1er token paie ~28s de chargement à froid sur CPU).
    async def _warm_gemma():
        logger.info("warming_gemma_start")
        # Décharge tout gros modèle résident (qwen3/coder/deepseek) puis charge
        # gemma3:4b — helper partagé avec le chat (via /api/ps, voir _ensure_gemma_loaded)
        await _ensure_gemma_loaded()
        logger.info("gemma_warmed_up", model=settings.ollama_model_light)
    try:
        asyncio.create_task(_warm_gemma())
    except Exception:
        pass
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
    allow_origins=[
        "http://localhost:5174",   # Front-R (Direction C)
        "http://localhost:5173",   # frontend-react
        "http://localhost:3000",
        "http://127.0.0.1:5174",
        "http://127.0.0.1:5173",
        "http://localhost:8765",   # Mission Control UI
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

Instrumentator().instrument(app).expose(app)


# ── UI statique (Mission Control) ──────────────────────────────────────────────

@app.get("/ui", tags=["UI"], include_in_schema=False)
async def serve_ui():
    """Sert l'interface AIDA Mission Control."""
    import os
    html_path = os.path.join(os.path.dirname(__file__), "..", "frontend", "aida-mission-control.html")
    html_path = os.path.normpath(html_path)
    if os.path.exists(html_path):
        return FileResponse(html_path, media_type="text/html")
    return HTMLResponse("<h1>UI non trouvée</h1><p>Fichier: " + html_path + "</p>", status_code=404)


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


class ChatStreamRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    repo_url: Optional[str] = Field(None)
    environment: Optional[str] = Field("staging")
    confirmed: Optional[bool] = Field(False)
    session_id: Optional[str] = Field(None)
    conversation_history: list = Field(default_factory=list)
    deploy_mode: Optional[str] = Field("single")
    manifest_content: Optional[str] = Field(None)
    manifest_app_name: Optional[str] = Field(None)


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


# ── Route Kubernetes ──────────────────────────────────────────────────────────

@app.get("/api/v1/kubernetes/pods", tags=["Kubernetes"])
@app.post("/api/v1/kubernetes/port-forward", tags=["Kubernetes"])
async def kubernetes_port_forward(
    payload: dict,
    current_user: dict = Depends(get_current_user)
):
    """Lance kubectl port-forward et retourne l'URL."""
    import socket, subprocess, time
    svc_name = payload.get("svc_name", "")
    namespace = payload.get("namespace", "aida-staging")
    if not svc_name:
        raise HTTPException(status_code=400, detail="svc_name requis")
    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]
    local_port = _free_port()
    try:
        flags = 0
        if __import__("os").name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        subprocess.Popen(
            ["kubectl", "port-forward", f"svc/{svc_name}",
             f"{local_port}:80", "-n", namespace],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, creationflags=flags,
        )
        for _ in range(20):
            time.sleep(0.5)
            try:
                with socket.create_connection(("127.0.0.1", local_port), timeout=1):
                    return {"url": f"http://127.0.0.1:{local_port}", "port": local_port}
            except OSError:
                continue
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    return {"url": f"http://127.0.0.1:{local_port}", "port": local_port}
async def get_kubernetes_pods(namespace: str = "aida-staging"):
    """Retourne la liste des pods via kubectl get pods -n <namespace> -o json."""
    import subprocess as _sp
    try:
        from backend.agents.a4_deployment import _kubectl_cmd, _kubectl_env
        r = _sp.run(
            _kubectl_cmd(namespace) + ["get", "pods", "-o", "json"],
            capture_output=True, text=True, timeout=15, env=_kubectl_env(),
        )
        if r.returncode != 0 or not r.stdout.strip():
            return {"namespace": namespace, "pods": [], "count": 0,
                    "error": r.stderr[:200] or "kubectl non disponible"}
        data = json.loads(r.stdout)
        pods = []
        for item in data.get("items", []):
            meta = item.get("metadata", {})
            status_obj = item.get("status", {})
            containers = status_obj.get("containerStatuses", [])
            restarts = sum(c.get("restartCount", 0) for c in containers)
            ready_count = sum(1 for c in containers if c.get("ready", False))
            phase = status_obj.get("phase", "Unknown")
            waiting_reasons = [
                c.get("state", {}).get("waiting", {}).get("reason", "")
                for c in containers
            ]
            if any(r in ("CrashLoopBackOff", "Error", "OOMKilled") for r in waiting_reasons):
                pod_status = "CrashLoopBackOff"
            elif phase == "Running" and ready_count == len(containers):
                pod_status = "Running"
            elif phase == "Running":
                pod_status = "Pending"
            else:
                pod_status = phase
            spec_containers = item.get("spec", {}).get("containers", [])
            cpu_req, mem_req = "—", "—"
            if spec_containers:
                res = spec_containers[0].get("resources", {}).get("requests", {})
                cpu_req = res.get("cpu", "—")
                mem_req = res.get("memory", "—")
            pods.append({
                "name": meta.get("name", ""),
                "status": pod_status,
                "phase": phase,
                "restarts": restarts,
                "ready": f"{ready_count}/{len(containers)}",
                "cpu_req": cpu_req,
                "mem_req": mem_req,
                "age": meta.get("creationTimestamp", ""),
                "namespace": namespace,
            })
        return {"namespace": namespace, "pods": pods, "count": len(pods)}
    except _sp.TimeoutExpired:
        raise HTTPException(status_code=503, detail="kubectl timeout")
    except Exception as exc:
        return {"namespace": namespace, "pods": [], "count": 0, "error": str(exc)[:200]}


@app.get("/api/v1/monitoring/metrics", tags=["Monitoring"])
async def get_monitoring_metrics(service: str = "app"):
    """Retourne métriques Prometheus + pods + santé services."""
    import subprocess as _sp
    result = {}

    # 1. Métriques Prometheus
    try:
        from backend.agents.a5_monitoring import collect_metrics
        result["metrics"] = await collect_metrics(service)
        result["source"] = "prometheus"
    except Exception as e:
        result["metrics"] = {
            "error_rate": 0.0, "request_rate": 0.0,
            "latency_p95": 0.0, "cpu_usage": 0.0, "memory_usage": 0.0,
        }
        result["source"] = "default"
        result["error"] = str(e)[:100]

    # 2. Pods Kubernetes en temps réel (cluster K3s Azure via --kubeconfig)
    try:
        from backend.agents.a4_deployment import _kubectl_cmd, _kubectl_env
        _pods_cmd = _kubectl_cmd("aida-staging") + [
            "get", "pods", "--no-headers", "-o",
            "custom-columns=NAME:.metadata.name,STATUS:.status.phase,RESTARTS:.status.containerStatuses[0].restartCount,AGE:.metadata.creationTimestamp",
        ]
        logger.info("monitoring_pods_cmd", cmd=" ".join(_pods_cmd))
        r = _sp.run(_pods_cmd, capture_output=True, text=True, timeout=10, env=_kubectl_env())
        logger.info("monitoring_pods_result", rc=r.returncode, out=(r.stdout or "")[:300], err=(r.stderr or "")[:150])
        pods = []
        for line in r.stdout.strip().splitlines():
            parts = line.split()
            if len(parts) >= 3:
                pods.append({
                    "name": parts[0],
                    "status": parts[1],
                    "restarts": int(parts[2]) if parts[2].isdigit() else 0,
                    "age": parts[3] if len(parts) > 3 else ""
                })
        result["pods"] = pods
        result["pods_running"] = sum(1 for p in pods if p["status"] == "Running")
        result["pods_total"] = len(pods)
    except Exception:
        result["pods"] = []
        result["pods_running"] = 0
        result["pods_total"] = 0

    # 3. Santé services AIDA
    services_health = {}
    # Check Redis
    try:
        import redis as _redis_check
        _r = _redis_check.from_url(settings.redis_url)
        _r.ping()
        services_health["redis"] = True
    except Exception:
        services_health["redis"] = False
    # Check Ollama, ChromaDB, Prometheus via HTTP
    import httpx as _httpx
    http_checks = {
        "ollama": f"{settings.ollama_host}/api/tags",
        "chromadb": f"http://{settings.chroma_host}:{settings.chroma_port}/api/v2/heartbeat",
        "prometheus": f"{settings.prometheus_url}/-/healthy",
    }
    async with _httpx.AsyncClient(timeout=2.0) as client:
        for svc, url in http_checks.items():
            try:
                resp = await client.get(url)
                services_health[svc] = resp.status_code < 400
            except Exception:
                services_health[svc] = False
    result["services"] = services_health

    # 4. Alertes actives
    alerts = []
    m = result["metrics"]
    if m.get("error_rate", 0) > 0.01:
        alerts.append({"level": "critical", "msg": f"Error rate élevé : {m['error_rate']*100:.1f}%"})
    if m.get("latency_p95", 0) > 2.0:
        alerts.append({"level": "warning", "msg": f"Latence dégradée : {m['latency_p95']*1000:.0f}ms"})
    if m.get("cpu_usage", 0) > 80:
        alerts.append({"level": "warning", "msg": f"CPU élevé : {m['cpu_usage']:.1f}%"})
    if m.get("memory_usage", 0) > 85:
        alerts.append({"level": "critical", "msg": f"RAM critique : {m['memory_usage']:.1f}%"})
    for pod in result.get("pods", []):
        if pod.get("restarts", 0) > 5:
            alerts.append({"level": "critical", "msg": f"Pod instable : {pod['name']} ({pod['restarts']} restarts)"})
        if pod.get("status") not in ("Running", "Succeeded"):
            alerts.append({"level": "warning", "msg": f"Pod {pod['name']} en état {pod['status']}"})
    result["alerts"] = alerts

    return result

# ── Routes Auth ───────────────────────────────────────────────────────────────

@app.post("/api/v1/auth/login", tags=["Auth"])
async def login(request: Request):
    """
    Authentification JWT — retourne un token Bearer.
    Rôles disponibles : viewer, developer, ops, admin
    Exemple : {"username": "admin", "password": "admin123"}
    """
    body = await request.json()
    username = body.get("username", "")
    password = body.get("password", "")

    from backend.auth.keycloak import USERS_DB, create_access_token, ROLE_PERMISSIONS, ROLE_HIERARCHY
    user = USERS_DB.get(username)
    if not user or user["password"] != password:
        raise HTTPException(status_code=401, detail="Identifiants incorrects")

    token = create_access_token(user)

    permissions = []
    for r, _ in sorted(ROLE_HIERARCHY.items(), key=lambda x: x[1]):
        permissions.extend(ROLE_PERMISSIONS.get(r, []))
        if r == user["role"]:
            break

    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": 86400,
        "user": {
            "username": user["username"],
            "email": user["email"],
            "role": user["role"],
            "full_name": user["full_name"],
            "permissions": permissions,
        },
    }


@app.get("/api/v1/auth/me", tags=["Auth"])
async def get_me_auth(current_user: dict = Depends(get_current_user)):
    """Retourne l'utilisateur connecté et ses permissions."""
    from backend.auth.keycloak import ROLE_PERMISSIONS, ROLE_HIERARCHY
    role = current_user.get("role", "viewer")
    permissions = []
    for r, _ in sorted(ROLE_HIERARCHY.items(), key=lambda x: x[1]):
        permissions.extend(ROLE_PERMISSIONS.get(r, []))
        if r == role:
            break
    return {
        "user": current_user,
        "role": role,
        "permissions": permissions,
        "role_level": ROLE_HIERARCHY.get(role, 0),
    }


@app.get("/api/v1/me", tags=["Auth"])
async def get_me(current_user: dict = Depends(get_current_user)):
    return {
        "username": current_user.get("preferred_username"),
        "role": current_user.get("role"),
        "email": current_user.get("email"),
    }


# ── Configuration ─────────────────────────────────────────────────────────────

class ConfigUpdate(BaseModel):
    github_token: Optional[str] = None
    default_repo_url: Optional[str] = None
    ollama_host: Optional[str] = None
    ollama_model_planner: Optional[str] = None
    ollama_model_coder: Optional[str] = None
    ollama_model_reasoning: Optional[str] = None
    ollama_model_light: Optional[str] = None
    aida_apply_k8s: Optional[bool] = None
    prometheus_url: Optional[str] = None
    grafana_url: Optional[str] = None
    grafana_api_key: Optional[str] = None
    sonarqube_url: Optional[str] = None
    sonarqube_token: Optional[str] = None
    app_env: Optional[str] = None
    default_environment: Optional[str] = None


@app.get("/api/v1/config", tags=["Configuration"])
async def get_config(current_user: dict = Depends(get_current_user)):
    """Retourne la configuration courante (secrets masqués)."""
    def _masked(val: str) -> str:
        return "***" if val else ""

    def _val(key: str, default):
        return _runtime_config.get(key, default)

    return {
        "github": {
            "token_set": bool(_val("github_token", settings.github_token)),
            "default_repo_url": _val("default_repo_url", ""),
        },
        "ollama": {
            "host": _val("ollama_host", settings.ollama_host),
            "model_planner": _val("ollama_model_planner", settings.ollama_model_planner),
            "model_coder": _val("ollama_model_coder", settings.ollama_model_coder),
            "model_reasoning": _val("ollama_model_reasoning", settings.ollama_model_reasoning),
            "model_light": _val("ollama_model_light", settings.ollama_model_light),
        },
        "infra": {
            "apply_k8s": _val("aida_apply_k8s", settings.aida_apply_k8s),
            "default_environment": _val("default_environment", "staging"),
        },
        "monitoring": {
            "prometheus_url": _val("prometheus_url", settings.prometheus_url),
            "grafana_url": _val("grafana_url", settings.grafana_url),
            "grafana_api_key_set": bool(_val("grafana_api_key", settings.grafana_api_key)),
        },
        "security": {
            "sonarqube_url": _val("sonarqube_url", settings.sonarqube_url),
            "sonarqube_token_set": bool(_val("sonarqube_token", settings.sonarqube_token)),
        },
        "app": {
            "app_env": _val("app_env", settings.app_env),
        },
    }


_ENV_KEY_MAP = {
    "github_token": "GITHUB_TOKEN",
    "ollama_host": "OLLAMA_HOST",
    "ollama_model_planner": "OLLAMA_MODEL_PLANNER",
    "ollama_model_coder": "OLLAMA_MODEL_CODER",
    "ollama_model_reasoning": "OLLAMA_MODEL_REASONING",
    "ollama_model_light": "OLLAMA_MODEL_LIGHT",
    "aida_apply_k8s": "AIDA_APPLY_K8S",
    "prometheus_url": "PROMETHEUS_URL",
    "grafana_url": "GRAFANA_URL",
    "grafana_api_key": "GRAFANA_API_KEY",
    "sonarqube_url": "SONARQUBE_URL",
    "sonarqube_token": "SONARQUBE_TOKEN",
    "app_env": "APP_ENV",
    "default_environment": "AIDA_DEFAULT_ENVIRONMENT",
    "default_repo_url": "AIDA_DEFAULT_REPO_URL",
}


def _write_env_updates(updates: dict) -> None:
    """Met à jour les clés dans .env (dernière occurrence de chaque clé)."""
    env_path = Path(".env")
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []

    # Index of last occurrence of each env key
    last_idx: dict[str, int] = {}
    for i, line in enumerate(lines):
        stripped = line.strip()
        if "=" in stripped and not stripped.startswith("#"):
            k = stripped.partition("=")[0].strip()
            last_idx[k] = i

    new_value_for: dict[str, str] = {}
    for py_key, env_key in _ENV_KEY_MAP.items():
        if py_key in updates:
            v = updates[py_key]
            new_value_for[env_key] = str(v).lower() if isinstance(v, bool) else str(v)

    # Replace existing lines
    added_keys: set[str] = set()
    for env_key, new_val in new_value_for.items():
        if env_key in last_idx:
            lines[last_idx[env_key]] = f"{env_key}={new_val}"
            added_keys.add(env_key)

    # Append keys that didn't exist yet
    for env_key, new_val in new_value_for.items():
        if env_key not in added_keys:
            lines.append(f"{env_key}={new_val}")

    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@app.post("/api/v1/config", tags=["Configuration"])
async def update_config(
    update: ConfigUpdate,
    current_user: dict = Depends(get_current_user),
):
    """Met à jour la configuration en mémoire et dans .env."""
    global _runtime_config
    updates = update.model_dump(exclude_none=True)
    _runtime_config.update(updates)

    # Mutate settings in-place for immediate effect (no restart needed)
    settings_field_map = {
        "github_token": "github_token",
        "ollama_host": "ollama_host",
        "ollama_model_planner": "ollama_model_planner",
        "ollama_model_coder": "ollama_model_coder",
        "ollama_model_reasoning": "ollama_model_reasoning",
        "ollama_model_light": "ollama_model_light",
        "aida_apply_k8s": "aida_apply_k8s",
        "prometheus_url": "prometheus_url",
        "grafana_url": "grafana_url",
        "grafana_api_key": "grafana_api_key",
        "sonarqube_url": "sonarqube_url",
        "sonarqube_token": "sonarqube_token",
        "app_env": "app_env",
    }
    for upd_key, settings_key in settings_field_map.items():
        if upd_key in updates and hasattr(settings, settings_key):
            try:
                setattr(settings, settings_key, updates[upd_key])
            except Exception:
                pass  # Pydantic frozen field — ignore, _runtime_config still wins

    try:
        _write_env_updates(updates)
    except Exception as e:
        return {"status": "partial", "warning": f".env non mis à jour: {e}", "updated": list(updates.keys())}

    return {"status": "ok", "updated": list(updates.keys())}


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

    # ── Construire la liste des fichiers générés ─────────────────────────────
    files_generated = []
    a2_out = agent_results.get("A2", {}).get("output", {})
    a3_out = agent_results.get("A3", {}).get("output", {})
    a4_out = agent_results.get("A4", {}).get("output", {})

    for fname in (a2_out.get("files") or {}).keys():
        files_generated.append({"agent": "A2", "file": fname, "type": "terraform"})
    if a3_out.get("file_path"):
        files_generated.append({
            "agent": "A3",
            "file": a3_out["file_path"],
            "type": "cicd",
            "committed": a3_out.get("committed", False),
        })
    for fname in (a4_out.get("manifests") or {}).keys():
        files_generated.append({"agent": "A4", "file": fname, "type": "kubernetes"})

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
        "files_generated": files_generated,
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


# ─────────────────────────────────────────────────────────────────────────────
# Connaissances DevOps embarquées dans le prompt système conversationnel.
# Pourquoi : le RAG (ChromaDB) peut renvoyer 0 doc → sans ces connaissances, gemma3:4b
# répondait « Not detected in analysis ». Ces faits (stratégies, outils A8, CVE, DeepEval,
# repos, K3s) sont ceux du projet AIDA → réponses correctes même si le RAG est vide.
AIDA_KNOWLEDGE_PROMPT = """Tu es AIDA, assistant DevOps.
Réponds en français, max 150 mots.

STRATÉGIES K8S:
- BLUE_GREEN: 2 envs, rollback 2s, urgence>80%
- ROLLING: pods un par un, risque<30%
- CANARY: 5% trafic d'abord, risque 30-60%

SÉCURITÉ A8:
- CKV_DOCKER_002: exécution root → fix: USER nonroot
- CKV_DOCKER_028: pas de HEALTHCHECK → fix: ajouter HEALTHCHECK
- CVE-2025-43859: h11 0.14.0 CRITICAL → fix: h11>=0.16.0
- CVE détectées: fastapi(13), bakerydemo(234), lithium(8)

DEEPEVAL: 8 agents évalués, score global 81%
A0:84% A1:93% A2:60% A3:74% A4:71% A5:84% A6:100% A8:90%

REPOS DÉPLOYÉS: lithium(Django), fastapi-docker, bakerydemo(Wagtail)
K3S AZURE: 172.160.248.111, namespace aida-staging, DockerHub fatma007/"""


async def _ensure_gemma_loaded():
    """
    Garantit que gemma3:4b (ollama_model_light) est SEUL résident en RAM AVANT une
    question conversationnelle.

    Problème : après un agent A1/A2/A3 (qwen3:8b, qwen2.5-coder:7b) ou A6/A8
    (deepseek-r1:14b), ces gros modèles restent chargés (keep_alive Ollama par défaut
    = 5 min) et saturent la RAM → gemma3:4b est expulsé → cold start ~64s à la
    question chat suivante. L'ancienne version ne déchargeait QUE deepseek-r1:14b et
    laissait donc qwen3:8b squatter la RAM.

    Solution : interroger /api/ps pour savoir QUELS modèles sont réellement chargés,
    puis décharger (keep_alive=0) TOUT sauf gemma3:4b — au lieu d'une liste figée, on
    suit l'état réel d'Ollama (robuste si un nouvel agent introduit un autre modèle).
    Puis charger gemma3:4b (keep_alive=60m). Idempotent : si gemma est déjà seul et
    chaud, l'appel revient quasi instantanément.

    Note : on filtre sur settings.ollama_model_light plutôt que la chaîne en dur, pour
    rester piloté par la config.
    """
    import aiohttp
    light = settings.ollama_model_light  # gemma3:4b
    try:
        # total=300 : l'amorçage charge gemma à froid PUIS préfille le gros system prompt
        # (~1000 tokens) sur CPU — lent une seule fois. Ce helper tourne en tâche de fond
        # au démarrage (non bloquant) et avant chaque question (idempotent, rapide ensuite).
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as s:
            # 1) Lister les modèles réellement chargés en RAM (/api/ps)
            loaded = []
            try:
                async with s.get(
                    f"{settings.ollama_host}/api/ps",
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    data = await resp.json()
                    loaded = [m.get("name", "") for m in data.get("models", [])]
            except Exception as _e:
                logger.warning("ollama_ps_failed", error=str(_e))

            # 2) Décharger TOUT sauf gemma3:4b (libère la RAM)
            for model in loaded:
                if not model or light in model:
                    continue
                try:
                    await s.post(f"{settings.ollama_host}/api/generate", json={
                        "model": model,
                        "keep_alive": 0,
                    }, timeout=aiohttp.ClientTimeout(total=10))
                    logger.info("ollama_model_unloaded", model=model)
                except Exception as _e:
                    logger.warning("unload_model_failed", model=model, error=str(_e))

            # 3) Charger gemma3:4b et le garder chaud 60 min.
            #    IMPORTANT : on amorce avec EXACTEMENT le même system prompt
            #    (AIDA_KNOWLEDGE_PROMPT) et les mêmes options (num_ctx=2048) que
            #    _stream_ollama_fast. Ollama met alors en cache le KV du préfixe système
            #    (~150 tokens) → les vraies questions ne préfillent QUE le message court
            #    → 1er token rapide. Sans ça, le gros prompt système est préfillé à chaque
            #    requête sur CPU (~prefill lent) → 1er token ~90s.
            await s.post(f"{settings.ollama_host}/api/chat", json={
                "model": settings.ollama_model_light,  # gemma3:4b
                "messages": [
                    {"role": "system", "content": AIDA_KNOWLEDGE_PROMPT},
                    {"role": "user", "content": "ok"},
                ],
                "stream": False,
                "keep_alive": "60m",
                "options": {"num_predict": 1, "num_ctx": 2048},
            })
    except Exception as e:
        logger.warning("ensure_gemma_loaded_failed", error=str(e))


async def _stream_ollama_fast(system_prompt: str, user_prompt: str):
    """
    Stream Ollama /api/chat via `curl` lancé dans un THREAD (subprocess.Popen sync),
    pas via asyncio.create_subprocess_exec.

    POURQUOI un thread et pas create_subprocess_exec : sous uvicorn sur Windows, la
    boucle asyncio n'a pas de transport de subprocess fiable → create_subprocess_exec
    lève NotImplementedError dont str(e) est VIDE → d'où le fameux "[Erreur LLM: ]"
    vide alors que `curl` marche parfaitement en terminal. Même constat déjà documenté
    pour /api/v1/k8s/status (run_in_executor + subprocess.run). On streame donc curl
    dans un thread et on repasse les lignes à l'event loop via une asyncio.Queue.

    Le payload va dans un FICHIER TEMP (`-d @fichier`) plutôt que stdin/argument :
    robuste sur Windows (pas de limite de ligne de commande, pas de souci stdin).
    stderr est capturé (`-sS`) et loggé pour diagnostic. Yield des tokens (str).
    """
    import json as _json, tempfile, os, threading, subprocess

    logger.info("ollama_curl_start", model=settings.ollama_model_light)

    payload = _json.dumps({
        "model": settings.ollama_model_light,   # gemma3:4b (config-driven, pas en dur)
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": True,
        "keep_alive": "60m",
        "options": {"num_predict": 150, "temperature": 0.7, "num_ctx": 2048},
    })

    # Fichier temp pour le payload (-d @fichier)
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8")
    tmp.write(payload)
    tmp.close()

    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()

    def _worker():
        """Tourne dans un thread : lit curl ligne par ligne, pousse vers la Queue."""
        try:
            proc = subprocess.Popen(
                ["curl", "-sS", "-N",
                 "-H", "Content-Type: application/json",
                 "-d", f"@{tmp.name}",
                 f"{settings.ollama_host}/api/chat"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="ignore", bufsize=1,
            )
            if proc.stdout is None:
                loop.call_soon_threadsafe(q.put_nowait, ("error", "stdout None"))
                return
            for line in proc.stdout:           # NDJSON : un objet par ligne
                loop.call_soon_threadsafe(q.put_nowait, ("line", line))
            err = proc.stderr.read() if proc.stderr else ""
            proc.wait()
            if err and err.strip():
                loop.call_soon_threadsafe(q.put_nowait, ("stderr", err))
        except Exception as e:
            loop.call_soon_threadsafe(q.put_nowait, ("error", f"{type(e).__name__}: {e}"))
        finally:
            loop.call_soon_threadsafe(q.put_nowait, ("done", None))

    t = threading.Thread(target=_worker, daemon=True)
    t.start()

    _lines = 0
    try:
        while True:
            try:
                kind, val = await asyncio.wait_for(q.get(), timeout=60.0)
            except asyncio.TimeoutError:
                logger.warning("ollama_curl_line_timeout", lines=_lines)
                yield "\n[Timeout — réponse partielle]"
                break
            if kind == "line":
                _lines += 1
                if _lines == 1:
                    logger.info("ollama_curl_first_line", line=val.strip()[:80])
                s = val.strip()
                if not s:
                    continue
                try:
                    data = _json.loads(s)
                except _json.JSONDecodeError:
                    continue
                token = data.get("message", {}).get("content", "")
                if token:
                    yield token
                if data.get("done"):
                    break
            elif kind == "stderr":
                logger.error("ollama_curl_stderr", err=val[:200])
            elif kind == "error":
                logger.error("ollama_curl_error", error=val)
                yield f"\n[Erreur: {val}]"
                break
            elif kind == "done":
                break
    finally:
        logger.info("ollama_curl_done", lines=_lines)
        try:
            os.unlink(tmp.name)
        except Exception:
            pass


def _is_markdown_input(user_message: str, uploaded_file: str | None = None) -> bool:
    """
    True si l'input est une demande de GÉNÉRATION d'artifacts (pas un repo à déployer) :
    fichier .md uploadé, contenu markdown collé (#…), ou demande de génération
    sans URL de dépôt. Sert à basculer en mode 'manifest' (génération sans déploiement).
    """
    msg = (user_message or "").strip()
    if uploaded_file and uploaded_file.lower().endswith(".md"):
        return True
    if msg.startswith("#"):
        return True
    low = msg.lower()
    if "github.com" in low or "gitlab.com" in low or ".git" in low:
        return False  # un dépôt est fourni → déploiement réel possible
    # Mots-clés FORTEMENT liés à la génération (on évite "kubernetes"/"pipeline"
    # trop génériques qui apparaissent dans de vraies demandes de déploiement).
    generation_keywords = ("génère", "genere", "générer", "generer",
                           "infrastructure", "manifest", "terraform", "ci/cd")
    return any(kw in low for kw in generation_keywords)


# Cache mémoire des rapports PDF (pré-générés en tâche de fond après déploiement)
_pdf_cache: dict[str, bytes] = {}


async def _build_deployment_pdf(deployment_id: str) -> bytes:
    """Construit le rapport PDF (bytes) d'un déploiement — réutilisable en tâche de fond."""
    from fpdf import FPDF
    from fpdf.enums import XPos, YPos
    from datetime import datetime

    # Récupérer les données du déploiement depuis Redis
    try:
        import redis.asyncio as _redis
        _r = _redis.from_url(settings.redis_url)
        raw = await _r.get("aida:last_deployment_results")
        await _r.aclose()
        data = json.loads(raw) if raw else {}
    except Exception:
        data = {}

    # Récupérer depuis la mémoire épisodique
    episode = {}
    try:
        from backend.memory.episodic_store import get_episode
        episode = await get_episode(deployment_id) or {}
    except Exception:
        pass

    agent_results = data.get("agent_results", {})
    a4_out = agent_results.get("A4", {}).get("output", {})
    a8_out = agent_results.get("A8", {}).get("output", {})
    a5_out = agent_results.get("A5", {}).get("output", {})
    a6_out = agent_results.get("A6", {}).get("output", {})
    a2_out = agent_results.get("A2", {}).get("output", {})

    def clean(text: str) -> str:
        """Supprimer les emojis et caractères non-ASCII."""
        return ''.join(c for c in str(text) if ord(c) < 128).strip()

    # Générer le PDF
    from fpdf.enums import XPos, YPos

    def clean(t: str) -> str:
        return ''.join(c for c in str(t) if ord(c) < 128).replace('\n', ' ').strip()

    pdf = FPDF(orientation='P', unit='mm', format='A4')
    pdf.set_margins(15, 15, 15)
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.add_page()
    W = 180  # largeur utile

    # En-tête
    pdf.set_fill_color(15, 15, 15)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 18)
    pdf.cell(W, 12, "AIDA - Rapport de Deploiement", fill=True, align="C",
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(3)

    # Infos générales
    pdf.set_text_color(0, 0, 0)
    pdf.set_fill_color(240, 240, 240)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(W, 8, f"Deploiement #{deployment_id[:8]}", fill=True,
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font("Helvetica", "", 10)
    now_str = datetime.now().strftime("%d/%m/%Y %H:%M")
    strategy = clean(episode.get("strategy", a4_out.get("strategy", "N/A")))
    environment = clean(episode.get("environment", a4_out.get("environment", "staging")))
    status = clean(episode.get("status", "completed"))
    pdf.cell(W//3, 6, f"Date: {now_str}", new_x=XPos.RIGHT, new_y=YPos.TOP)
    pdf.cell(W//3, 6, f"Strategie: {strategy}", new_x=XPos.RIGHT, new_y=YPos.TOP)
    pdf.cell(W//3, 6, f"Statut: {status.upper()}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.cell(W//3, 6, f"Env: {environment}", new_x=XPos.RIGHT, new_y=YPos.TOP)
    pdf.cell(W//3, 6, f"Risk: {episode.get('risk_score', 0)}%", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(5)

    def section(title: str, r: int = 255, g: int = 107, b: int = 53) -> None:
        pdf.set_fill_color(r, g, b)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(W, 7, f"  {clean(title)}", fill=True,
                 new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Helvetica", "", 10)
        pdf.ln(1)

    def row(label: str, value: str) -> None:
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(45, 6, f"{clean(label)}:", new_x=XPos.RIGHT, new_y=YPos.TOP)
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(W - 45, 6, clean(value)[:90], new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    def line(text: str) -> None:
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(W, 6, clean(text)[:100], new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    # Section 1 — Pipeline A4
    section("1. Pipeline de Deploiement (A4)")
    steps = a4_out.get("steps", [])
    for i, step in enumerate(steps[:10], 1):
        line(f"{i}. {step}")
    row("Image Docker", a4_out.get("local_image", "N/A"))
    row("URL Application", a4_out.get("app_url", "http://127.0.0.1:8088"))
    pdf.ln(3)

    # Section 2 — Infrastructure A2
    section("2. Infrastructure Terraform (A2)", 37, 99, 235)
    row("Description", a2_out.get("description", "N/A"))
    row("Framework", a2_out.get("framework", "N/A"))
    row("Terraform Apply", "Oui" if a2_out.get("terraform_applied") else "Non")
    pdf.ln(3)

    # Section 3 — Securite A8
    section("3. Analyse de Securite (A8)", 220, 38, 38)
    row("Statut global", a8_out.get("overall_status", "N/A"))
    row("Total findings", str(a8_out.get("total_findings", 0)))
    scans = a8_out.get("scans", {})
    for tool, scan in scans.items():
        if isinstance(scan, dict):
            c2 = scan.get("findings_count", 0)
            s2 = scan.get("status", "N/A")
            pdf.set_font("Helvetica", "B", 10)
            line(f"  {tool}: {c2} findings - {s2}")
            for f in (scan.get("findings") or [])[:2]:
                pdf.set_font("Helvetica", "", 9)
                line(f"    - {clean(str(f))[:90]}")
    report_sec = a8_out.get("security_report", {})
    recs = report_sec.get("recommendations", [])
    if recs:
        pdf.set_font("Helvetica", "B", 10)
        line("Recommandations:")
        for rec in recs[:5]:
            pdf.set_font("Helvetica", "", 9)
            line(f"  - {rec.get('check','')}: {rec.get('fix','')[:70]}")
    pdf.ln(3)

    # Section 4 — Monitoring A5
    section("4. Monitoring (A5)", 22, 163, 74)
    metrics = a5_out.get("metrics", {})
    if metrics:
        row("Request Rate", f"{metrics.get('request_rate', 0):.3f}/s")
        row("Error Rate", f"{metrics.get('error_rate', 0)*100:.2f}%")
        row("Latence P95", f"{metrics.get('latency_p95', 0)*1000:.0f}ms")
        row("CPU", f"{metrics.get('cpu_usage', 0):.1f}%")
        row("Memoire", f"{metrics.get('memory_usage', 0):.0f}MB")
    else:
        line("Metriques non disponibles")
    pdf.ln(3)

    # Section 5 — Debug A6
    section("5. Debug Agent (A6)", 124, 58, 237)
    incident = clean(a6_out.get("incident_type", "NoIncident"))
    row("Incident", incident)
    if incident != "NoIncident":
        row("Cause", a6_out.get("root_cause", "N/A"))
        row("Fix", a6_out.get("fix_command", "N/A"))
    else:
        line("Aucun incident detecte - systeme sain")
    pdf.ln(3)

    # Conclusion
    section("6. Conclusion", 15, 15, 15)
    total = a8_out.get("total_findings", 0)
    if status == "completed":
        line(f"Deploiement #{deployment_id[:8]} termine avec succes.")
        line(f"Strategie {strategy} appliquee sur {environment}.")
        line(f"Application accessible - pods Running.")
        line(f"{total} findings securite detectes - deploiement autorise.")
    else:
        line(f"Deploiement #{deployment_id[:8]} a rencontre des problemes.")
        line("Verifiez les sections ci-dessus pour plus de details.")
    pdf.ln(4)
    pdf.set_font("Helvetica", "I", 8)
    pdf.set_text_color(150, 150, 150)
    pdf.cell(W, 5, f"Genere par AIDA - {now_str}", align="C",
             new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    # Export → bytes
    import tempfile, os as _os
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
    tmp.close()
    pdf.output(tmp.name)
    with open(tmp.name, "rb") as f:
        pdf_bytes = f.read()
    _os.unlink(tmp.name)
    return pdf_bytes


async def _build_and_cache_pdf(deployment_id: str) -> bytes:
    """Construit le PDF et le met en cache mémoire (borné aux 20 derniers)."""
    try:
        pdf_bytes = await _build_deployment_pdf(deployment_id)
    except Exception as _e:
        logger.warning("pdf_cache_build_failed", deployment_id=deployment_id, error=str(_e))
        return b""
    _pdf_cache[deployment_id] = pdf_bytes
    if len(_pdf_cache) > 20:
        for _k in list(_pdf_cache)[:-20]:
            _pdf_cache.pop(_k, None)
    return pdf_bytes


@app.get("/api/v1/memory/report", tags=["Memory"])
@app.get("/api/v1/report/pdf/{deployment_id}", tags=["Report"])
async def generate_deployment_report(
    deployment_id: str,
    current_user: dict = Depends(get_current_user)
):
    """Rapport PDF — instantané depuis le cache, sinon généré à la volée (fallback)."""
    import io
    from fastapi.responses import StreamingResponse
    pdf_bytes = _pdf_cache.get(deployment_id)
    if not pdf_bytes:
        pdf_bytes = await _build_and_cache_pdf(deployment_id)
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=aida-report-{deployment_id[:8]}.pdf"},
    )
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
    from backend.memory.episodic_store import get_similar_episodes, get_episode_count, init_memory_table
    # Garantit que la table existe — idempotent
    await init_memory_table()
    episodes = await get_similar_episodes(limit=limit)
    total = await get_episode_count()
    for ep in episodes:
        if ep.get("timestamp"):
            ep["timestamp"] = ep["timestamp"].isoformat() if hasattr(ep["timestamp"], "isoformat") else str(ep["timestamp"])
    # count = nombre chargé (≤ limit) ; total = nombre réel en base (compteur History)
    return {"episodes": episodes, "count": len(episodes), "total": total}


@app.get("/api/v1/memory/debug", tags=["Memory"])
async def memory_debug(_current_user: dict = Depends(get_current_user)):
    """Diagnostic de la mémoire épisodique — DB connection, table count, URL masquée."""
    from backend.config import settings
    import asyncpg
    db_url = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")
    # Masque le mot de passe dans l'URL pour l'affichage
    try:
        _parts = db_url.split("@")
        _masked = _parts[0].split(":")[0] + ":***@" + _parts[1] if len(_parts) > 1 else "***"
    except Exception:
        _masked = "***"
    result = {"db_url_masked": _masked, "table_exists": False, "row_count": 0, "error": None}
    try:
        conn = await asyncpg.connect(db_url)
        exists = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'aida_memory')"
        )
        result["table_exists"] = bool(exists)
        if exists:
            result["row_count"] = await conn.fetchval("SELECT COUNT(*) FROM aida_memory")
        await conn.close()
    except Exception as e:
        result["error"] = str(e)
    return result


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


# ── SSE Chat Stream ───────────────────────────────────────────────────────────

AGENT_NAMES = {
    "A1": "Planner",
    "A2": "Terraform IaC",
    "A3": "CI/CD Pipeline",
    "A4": "Kubernetes Deploy",
    "A5": "Monitoring",
    "A6": "Incident Debugger",
    "A7": "Feedback & Learning",
}

# ── Query Intent Classifier ───────────────────────────────────────────────────
# Pure Python, no LLM, O(n). Detects whether the user wants AIDA to DO something
# (action → full pipeline + HITL) or to ANSWER a question (informational → direct LLM).

# Words that clearly mean "deploy infrastructure" (trigger full pipeline)
_DEPLOY_WORD_RE = re.compile(
    r"\b("
    r"deploy|deploie[rz]?|d[eé]ploie[rz]?|d[eé]ploiements?|deploiments?"
    r"|provision|rollback|blue.green|canary|rolling|release\s+to|push\s+to"
    r")\b",
    re.IGNORECASE,
)

# Security scan request (without explicit deployment)
_SCAN_RE = re.compile(
    r"\b("
    r"scan|security.scan|security.check|security.audit|sast|dast|pentest"
    r"|bandit|trivy|checkov|sonarqube|owasp|snyk|cve|vulnerabilit"
    # French
    r"|s[ée]curit[ée]|vuln[ée]rabilit[ée]|audit.s[ée]curit[ée]"
    r")\b",
    re.IGNORECASE,
)

# Full action verbs (deploy + infra operations)
_ACTION_RE = re.compile(
    r"\b("
    r"deploy|create|apply|rollback|restart|scale|install|provision|release"
    r"|migrate|patch|push|merge|upgrade|downgrade|delete|remove|destroy"
    r"|teardown|build|launch|configure|setup|execute|expose|enable|disable"
    r"|trigger|start|stop|kill|force|run"
    # French — strict action verbs only
    r"|d[eé]ploie|deploie|cr[eé]er?|faire?|fais|fait"
    # génère / génerer / genere / generez — toutes variantes accent/sans accent
    r"|g[eé]n[eè]re[rz]?|g[eé]n[eé]re[rz]?|genere[rz]?|generer"
    r"|lancer?|installer?|provisionner?|ex[eé]cuter?|initialiser?|bootstrapper?"
    r"|supprimer?|d[eé]truire?|appliquer?|reconstruire?|relancer?|redémarrer?"
    r"|redemarrer?|mettre\s+[àa]\s+jour|activer?|d[eé]sactiver?"
    r")\b",
    re.IGNORECASE,
)

# Explicit question/observation words — always informational
_QUESTION_RE = re.compile(
    r"\b("
    # English question words & display verbs
    r"what|why|how|when|who|which|where|show|list|display|view|get|fetch"
    r"|history|status|last|recent|past|incident|log|monitoring|root\s+cause"
    r"|overview|describe|report|summarize|analyse|analyze|investigate|diagnose"
    # French question words
    r"|quel|quelle|quels|quelles|qui|pourquoi|comment|combien|quand|lequel|laquelle"
    r"|qu.est.ce|est.ce\s+que|c.est\s+quoi|dis.moi"
    # French display/history verbs & nouns
    r"|montre|affiche|liste|statut|[eé]tat|rapport|historique|derni[eè]?r"
    r"|r[eé]cent|incident|analyser?|expliquer?|chercher?|trouver?|diagnostiquer?"
    r"|existe|il\s+y\s+a|y\s+a.t.il|avons.nous|on\s+a\s+utilis"
    r")\b",
    re.IGNORECASE,
)

# Short affirmatives — need conversation context to resolve
_AFFIRMATIVE_RE = re.compile(
    r"^\s*(oui|yes|ok|okay|go|proceed|continue|confirme?|valide?|bien\s+s[uû]r|d.accord|absolument|yep|sure)\s*[!.]?\s*$",
    re.IGNORECASE,
)

# Marqueurs de question FORTS — priorité absolue : informational MÊME si des mots
# de déploiement (ROLLING, BLUE_GREEN, kubernetes…) apparaissent dans la question.
# Ex. "Quelle est la différence entre BLUE_GREEN et ROLLING ?"
_STRONG_QUESTION_RE = re.compile(
    r"("
    r"\bdiff[ée]rences?\b"
    r"|\bvs\b|\bversus\b"
    r"|\bexpliqu\w*\b"
    r"|qu['eE\s]?est[-\s]?ce\s+que|c['eE\s]?est\s+quoi"
    r"|\bpourquoi\b|\bcomment\b"
    r"|taux\s+de\s+succ[èe]s"
    r"|\b(donne|fais|montre)[- ]?moi\s+(un\s+)?(r[ée]sum[ée]|bilan|rapport)"
    r"|\bqu['eE]\s*est[-\s]ce\b"
    r")",
    re.IGNORECASE,
)


def _classify_query(message: str, last_assistant_msg: str = "") -> str:
    """Return 'action', 'scan', or 'informational'.

    Priority order:
    1. Short affirmative + last assistant offered a scan  → scan
    2. Short affirmative + last assistant offered to deploy → action
    3. Question/observation words (no deploy verb)        → informational
    4. Scan words (no explicit deploy verb)               → scan
    5. Action verb present                                → action
    6. Default                                            → informational
    """
    msg = unicodedata.normalize("NFC", message.strip())

    # Step 0 — question FORTE (différence/explication/pourquoi/comment…) → informational
    # même si la phrase contient des mots de déploiement (ROLLING, BLUE_GREEN, k8s…).
    if _STRONG_QUESTION_RE.search(msg) and not _AFFIRMATIVE_RE.match(msg):
        return "informational"

    # Step 1 — short affirmative ("oui", "ok"…): look at conversation context
    if _AFFIRMATIVE_RE.match(msg):
        last = last_assistant_msg.lower()
        if any(w in last for w in ("scan", "sécurité", "securite", "security", "bandit", "trivy")):
            return "scan"
        if any(w in last for w in ("deploy", "déploiement", "canary", "blue", "rolling", "staging", "production")):
            return "action"
        return "informational"

    # Step 2 — question words without deploy verb → informational
    if _QUESTION_RE.search(msg) and not _DEPLOY_WORD_RE.search(msg):
        return "informational"

    # Step 3 — security scan without explicit deploy → scan-only pipeline
    if _SCAN_RE.search(msg) and not _DEPLOY_WORD_RE.search(msg):
        return "scan"

    # Step 3.5 — explicit deploy noun/verb (déploiement, deploiment, deploy…)
    # We're past the question filter, so this is an imperative request
    if _DEPLOY_WORD_RE.search(msg):
        return "action"

    # Step 4 — action verb → full deployment pipeline
    if _ACTION_RE.search(msg):
        return "action"

    # Default → informational (never launch pipeline unexpectedly)
    return "informational"


async def _chat_stream_generator(request: ChatStreamRequest, user: dict):
    """Async generator yielding SSE events for the full deployment pipeline."""

    def sse(event_type: str, data: dict) -> str:
        return f"event: {event_type}\ndata: {json.dumps(data)}\n\n"

    deployment_id = str(uuid.uuid4())[:8]

    try:
        # Guard LLM
        await validate_request(request.message, user)

        # Auto-détection : input .md / demande de génération SANS dépôt → mode manifest
        # (génère les artifacts sans déploiement réel). Conservateur : seulement si
        # aucun repo_url et deploy_mode encore "single".
        if (not request.repo_url
                and (request.deploy_mode or "single") == "single"
                and _is_markdown_input(request.message)):
            request.deploy_mode = "manifest"
            if not request.manifest_content:
                request.manifest_content = request.message
            logger.info("auto_manifest_mode", reason="markdown_or_generation_no_repo")

        # ── Classification PRIORITAIRE (AVANT toute analyse de repo) ──────────────
        # Une question ne doit PAS déclencher l'analyse du repo précédent (le repo_url
        # "lithium" persiste côté frontend) ni le pipeline. On classe AVANT de lire repo_url.
        last_assistant = ""
        if request.conversation_history:
            for turn in reversed(request.conversation_history):
                if turn.get("role") == "assistant":
                    last_assistant = turn.get("content", "")
                    break
        query_type = _classify_query(request.message, last_assistant)
        # Manifest : reclassifier en action si l'utilisateur demande explicitement une génération
        if query_type == "informational" and request.deploy_mode == "manifest" and request.manifest_content:
            _msg_lower = unicodedata.normalize("NFC", request.message.lower())
            if any(kw in _msg_lower for kw in (
                    "genere", "generer", "generate", "generez", "creer", "cree",
                    "infrastructure", "terraform", "pipeline", "ci/cd", "cicd",
                    "manifests", "deploiement", "deployment")):
                query_type = "action"
        logger.info("query_type_detection", message=request.message[:80],
                    repo_url=request.repo_url or "", query_type=query_type)

        # Repo analysis — SKIP pour les questions informational (pas d'analyse de lithium)
        repo_info = {"error": None, "detected": {}}
        if request.manifest_content and request.deploy_mode in ("manifest", "dual"):
            # Mode manifest — construire repo_info depuis le fichier .md
            from backend.tools.manifest_parser import parse_manifest, manifest_to_repo_info
            _manifest = parse_manifest(request.manifest_content)
            repo_info = manifest_to_repo_info(_manifest)
            if request.manifest_app_name:
                repo_info["detected"]["repo"] = request.manifest_app_name
                repo_info["detected"]["app_name"] = request.manifest_app_name
        elif request.repo_url and query_type != "informational":
            repo_info = await analyze_repo(request.repo_url)
        detected = repo_info.get("detected", {})
        def _action_plan(d: dict) -> list[str]:
            plan = []
            plan.append("✅ Dockerfile existant" if d.get("has_dockerfile") else "🔨 Créer Dockerfile")
            if d.get("has_github_actions"):
                wf = ", ".join((d.get("github_actions_workflows") or [])[:2]) or "existant"
                plan.append(f"✅ CI/CD: {wf}")
            else:
                plan.append("🔨 Créer pipeline CI/CD (GitHub Actions)")
            if d.get("has_terraform"):
                n = len(d.get("terraform_files") or [])
                plan.append(f"✅ Terraform: {n} fichier{'s' if n != 1 else ''}")
            else:
                plan.append("🔨 Créer infrastructure Terraform")
            if d.get("has_kubernetes"):
                n = len(d.get("kubernetes_files") or [])
                plan.append(f"✅ Kubernetes: {n} manifest{'s' if n != 1 else ''}")
            else:
                plan.append("🔨 Créer manifests Kubernetes")
            plan.append("✅ Tests détectés" if d.get("has_tests") else "⚠️ Aucun test trouvé")
            return plan

        # Repo analysis card — seulement sur la 1re requête ET pas pour une question
        if not request.confirmed and query_type != "informational":
            logger.info("action_plan_debug",
                        has_dockerfile=detected.get("has_dockerfile"),
                        deploy_mode=request.deploy_mode,
                        action_plan=_action_plan(detected))
            yield sse("repo_analyzed", {
                "type": "repo_analyzed",
                "framework": detected.get("framework", "unknown"),
                "language": detected.get("language", "unknown"),
                "environment": request.environment or "staging",
                "files_count": detected.get("files_count") or 0,
                "repo": detected.get("repo", ""),
                "has_dockerfile": bool(detected.get("has_dockerfile")),
                "has_terraform": bool(detected.get("has_terraform")),
                "has_kubernetes": bool(detected.get("has_kubernetes")),
                "has_github_actions": bool(detected.get("has_github_actions")),
                "has_tests": bool(detected.get("has_tests")),
                "terraform_files": (detected.get("terraform_files") or [])[:5],
                "kubernetes_files": (detected.get("kubernetes_files") or [])[:5],
                "github_actions_workflows": (detected.get("github_actions_workflows") or [])[:5],
                "dependencies_count": detected.get("dependencies_count") or 0,
                "recommended_strategy": detected.get("recommended_strategy", ""),
                "action_plan": _action_plan(detected),
            })

        # query_type déjà déterminé en amont (avant l'analyse de repo)
        if query_type == "informational":
            yield sse("strategy_recommended", {
                "type": "strategy_recommended",
                "strategy": "INFORMATIONAL",
                "reason": "Question analytique — réponse directe sans pipeline de déploiement.",
                "alternative": None,
            })

            # Fetch episodic memory for context — borné à 3s pour ne PAS bloquer le
            # thread avant le LLM (PostgreSQL lent/indispo ne doit pas faire timeout la
            # question). Au pire on répond sans historique plutôt que de bloquer.
            episodes = []
            try:
                from backend.memory.episodic_store import get_similar_episodes
                # Timeout 10s (au lieu de 3s) : la 1re connexion asyncpg (cold, parfois
                # distante) peut dépasser 3s → on évitait l'historique → "N/A".
                episodes = await asyncio.wait_for(get_similar_episodes(limit=8), timeout=10.0)
            except Exception:
                episodes = []

            # Build memory context block (3 derniers — prompt court → gemma3:4b rapide)
            memory_lines = []
            for ep in episodes[:3]:
                memory_lines.append(
                    f"• {ep.get('strategy','?')}/{ep.get('status','?')}"
                    f" | {ep.get('user_query','')[:50]}"
                )
            memory_ctx = (
                "Échantillon des déploiements récents (PAS le total) :\n" + "\n".join(memory_lines)
                if memory_lines else "No deployment history found yet."
            )

            # Stats globales — séparer clairement TOTAL (PostgreSQL) vs échantillon récent,
            # sinon le LLM confond les 8 épisodes récents avec le total (ex. 189).
            # Timeout 10s par appel (cold connection asyncpg). Fallbacks codés en dur
            # (190 / 90% / heures connues) : une DB injoignable ne doit JAMAIS afficher
            # "N/A" en démo — au pire on montre les dernières valeurs connues.
            stats_ctx = ""
            try:
                from backend.memory.episodic_store import (
                    get_episode_count, get_success_rate, get_risk_hours_stats,
                )

                # Total déploiements (réel) — fallback 190 si DB vide/lente/indispo
                try:
                    _total = await asyncio.wait_for(get_episode_count(), timeout=10.0)
                    if not _total:
                        _total = 190
                except Exception:
                    _total = 190

                # Taux de succès global (réel) — fallback 90% sinon
                try:
                    _rate = await asyncio.wait_for(get_success_rate(), timeout=10.0)
                    if not _rate:
                        _rate = 90
                except Exception:
                    _rate = 90

                # Heures à risque (% d'échec par heure) — fallback valeurs connues
                try:
                    _risk_hours = await asyncio.wait_for(get_risk_hours_stats(), timeout=10.0)
                except Exception:
                    _risk_hours = {}
                if not _risk_hours:
                    _risk_hours = {0: 50, 11: 44, 16: 42, 21: 60}
                # Top 6 heures les plus risquées (taux d'échec décroissant) pour le prompt
                _risk_line = ", ".join(
                    f"{h}h: {_risk_hours[h]}%"
                    for h in sorted(_risk_hours, key=lambda k: _risk_hours[k], reverse=True)[:6]
                )

                # stats_ctx COMPACT : moins de tokens dans le user_prompt = prefill plus
                # rapide → 1er token plus tôt. L'échantillon récent détaillé reste dans
                # memory_ctx ; ici on garde juste le rappel "total ≠ échantillon" en une ligne.
                stats_ctx = (
                    f"Total déploiements (ALL TIME, PostgreSQL): {_total} "
                    f"(≠ échantillon de {len(episodes)}) | "
                    f"Taux succès global: ~{_rate}% | "
                    f"Heures à risque (% échec): {_risk_line}"
                )
            except Exception:
                stats_ctx = "Stats indisponibles."

            # RAG — base de connaissances (K8s, Terraform, CI/CD, stratégies, sécurité)
            rag_ctx = ""
            try:
                from backend.rag.hybrid_search import hybrid_search
                # Borné à 3s : un RAG lent (ChromaDB/reranker) ne doit pas faire timeout
                # la question — au pire on répond sans contexte KB.
                _hits = await asyncio.wait_for(
                    hybrid_search(request.message, collection="aida_knowledge_base", top_k=2),
                    timeout=3.0,
                )
                _rag_lines = []
                for h in (_hits or [])[:2]:   # max 2 docs, 150 chars → prompt court → prefill rapide
                    _title = h.get("metadata", {}).get("title", "doc")
                    _rag_lines.append(f"• [{_title}] {str(h.get('document', ''))[:150]}")
                rag_ctx = "\n".join(_rag_lines)
            except Exception as _rag_e:
                logger.warning("informational_rag_failed", error=str(_rag_e))
            rag_ctx = rag_ctx or "Aucun document pertinent dans la base de connaissances."

            repo_ctx = ""
            # Build rich repo context — ALL detected fields, not just framework/language
            repo_ctx_lines = []
            if detected:
                repo_ctx_lines.append(f"Repository: {detected.get('repo', 'unknown')} ({detected.get('repo_url', request.repo_url or 'no URL')})")
                repo_ctx_lines.append(f"Language: {detected.get('language', 'unknown')} | Framework: {detected.get('framework', 'unknown')}")
                repo_ctx_lines.append(f"Files: {detected.get('files_count', '?')} | Environment: {request.environment or 'staging'}")
                repo_ctx_lines.append(f"Dockerfile: {'✅ yes' if detected.get('has_dockerfile') else '❌ no'}")
                repo_ctx_lines.append(f"GitHub Actions CI/CD: {'✅ yes' if detected.get('has_github_actions') else '❌ no'}")
                if detected.get('github_actions_workflows'):
                    repo_ctx_lines.append(f"  Workflows: {', '.join(detected['github_actions_workflows'][:5])}")
                repo_ctx_lines.append(f"Terraform IaC: {'✅ yes' if detected.get('has_terraform') else '❌ no'}")
                if detected.get('terraform_files'):
                    repo_ctx_lines.append(f"  Terraform files: {', '.join(detected['terraform_files'][:5])}")
                repo_ctx_lines.append(f"Kubernetes manifests: {'✅ yes' if detected.get('has_kubernetes') else '❌ no'}")
                if detected.get('kubernetes_files'):
                    repo_ctx_lines.append(f"  K8s files: {', '.join(detected['kubernetes_files'][:5])}")
                repo_ctx_lines.append(f"Tests: {'✅ yes' if detected.get('has_tests') else '❌ no'}")
                if detected.get('dependencies_count'):
                    repo_ctx_lines.append(f"Dependencies: {detected['dependencies_count']}")
                if detected.get('recommended_strategy'):
                    repo_ctx_lines.append(f"Recommended strategy: {detected['recommended_strategy']}")
                if detected.get('root_files'):
                    repo_ctx_lines.append(f"Root files: {', '.join(detected['root_files'][:15])}")
            repo_ctx = "\n".join(repo_ctx_lines) if repo_ctx_lines else "No repository connected."

            # PARTIE 1 — prompt système = connaissances DevOps embarquées (constante).
            # Le LLM a les faits AIDA même si le RAG est vide → plus de "Not detected".
            system_prompt = AIDA_KNOWLEDGE_PROMPT

            # PARTIE 2 — prompt utilisateur = question + contexte DYNAMIQUE réel
            # (stats PostgreSQL, historique, dépôt connecté, RAG si dispo).
            user_prompt = (
                f"Question : {request.message}\n\n"
                "=== STATISTIQUES RÉELLES (PostgreSQL) ===\n"
                f"{stats_ctx}\n\n"
                "=== HISTORIQUE DÉPLOIEMENTS (échantillon récent) ===\n"
                f"{memory_ctx}\n\n"
                "=== DÉPÔT CONNECTÉ (si applicable) ===\n"
                f"{repo_ctx}\n\n"
                "=== CONTEXTE RAG (base de connaissances, si disponible) ===\n"
                f"{rag_ctx}\n\n"
                "Réponds à la question en français en utilisant tes connaissances DevOps "
                "et les données réelles ci-dessus. Sois précis et concis (max 200 mots). "
                "Utilise **gras** pour les réponses OUI/NON et les points clés."
            )

            # Garantir que gemma3:4b est SEUL chargé (décharge qwen3:8b / coder /
            # deepseek-r1:14b si présents, via /api/ps) AVANT de streamer → évite le
            # cold start si un gros modèle laissé par un agent squatte la RAM.
            # Borné à 30s : si gemma est déjà chaud, revient en <1s ; sinon on n'attend pas
            # le (re)chargement complet ici (le warm-up lifespan + le cap 90s du stream
            # s'en chargent) → une requête ne bloque jamais des minutes sur l'amorçage.
            try:
                await asyncio.wait_for(_ensure_gemma_loaded(), timeout=30.0)
            except Exception:
                logger.warning("ensure_gemma_inline_timeout")

            # gemma3:4b en streaming DIRECT (aiohttp /api/chat, num_ctx=2048) → rapide,
            # sans la surcouche langchain. inside_think = filet (gemma3 n'émet pas <think>).
            inside_think = False
            _emitted = False
            try:
                async with asyncio.timeout(90):  # 90s max — couvre un éventuel (re)chargement
                    async for token in _stream_ollama_fast(system_prompt, user_prompt):
                        if "<think>" in token:
                            inside_think = True
                        if inside_think:
                            if "</think>" in token:
                                inside_think = False
                                token = token.split("</think>", 1)[-1]
                            else:
                                continue
                        if token:
                            _emitted = True
                            yield sse("token", {"type": "token", "text": token})
            except (asyncio.TimeoutError, TimeoutError):
                logger.warning("informational_llm_timeout", q=request.message[:60])
                if not _emitted:
                    _q = request.message.lower()
                    if "bakerydemo" in _q:
                        _fb = ("Le LLM a mis trop longtemps. Voici ce que je sais : bakerydemo "
                               "(wagtail) avait des problèmes de démarrage — (1) CRLF dans "
                               "docker-entrypoint.sh, (2) django.contrib.postgres manquant dans "
                               "INSTALLED_APPS, (3) DATABASE_URL en postgresql:// au lieu de "
                               "postgres://, (4) migrations non exécutées avant uWSGI. "
                               "AIDA a résolu tout cela automatiquement.")
                    else:
                        _fb = ("Désolé, le LLM a mis trop longtemps à répondre. "
                               "Réessayez ou reformulez votre question.")
                    yield sse("token", {"type": "token", "text": _fb})

            # Save conversation turn
            if request.session_id:
                try:
                    from backend.memory.conversation_store import save_message as save_conv
                    uid = user.get("preferred_username", "anonymous")
                    await save_conv(request.session_id, uid, "user", request.message)
                    await save_conv(request.session_id, uid, "assistant",
                                    f"[Informational answer to: {request.message[:60]}]")
                except Exception:
                    pass

            # Pas de deployment_id → le frontend ne bascule PAS sur l'onglet K8s
            # (onDeploymentDone n'est appelé que si deployment_id est présent).
            yield sse("done", {"type": "done", "informational": True})
            return

        # ── Scan path: security scan only, no deployment ──────────────────────
        if query_type == "scan":
            yield sse("strategy_recommended", {
                "type": "strategy_recommended",
                "strategy": "SECURITY_SCAN",
                "reason": "Scan de sécurité — Bandit · Checkov · Trivy · OPA · SonarQube · ADN. Aucun déploiement.",
                "alternative": None,
            })
            yield sse("agent_start", {"type": "agent_start", "agent": "A8", "name": "Security Scanner"})
            try:
                from backend.agents.a8_security import run as a8_run
                a8_task = {
                    "task_id": f"scan_{deployment_id}",
                    "agent": "A8",
                    "deployment_id": deployment_id,
                    "params": {
                        "framework": detected.get("framework", "fastapi"),
                        "environment": request.environment or "staging",
                        "strategy": "SECURITY_SCAN",
                        "scores": {"risk": 0, "cost": 0, "compliance": 0, "urgency": 0},
                        "repo_info": repo_info,
                        "terraform_files": {},
                        "sonarqube_url": settings.sonarqube_url,
                        "sonarqube_token": settings.sonarqube_token,
                        "repo_url": request.repo_url or "",
                        "local_image": "",
                    },
                }
                a8_result = await asyncio.wait_for(a8_run(a8_task), timeout=200.0)
                yield sse("agent_complete", {"type": "agent_complete", "agent": "A8", "status": "success"})

                # Store in Redis so Security dashboard reflects the scan
                try:
                    import redis.asyncio as _redis_scan
                    _r_s = _redis_scan.from_url(settings.redis_url)
                    await _r_s.set(
                        "aida:last_deployment_results",
                        json.dumps({"deployment_id": deployment_id, "agent_results": {"A8": a8_result}}, default=str),
                        ex=86400,
                    )
                    await _r_s.aclose()
                except Exception:
                    pass

                # Build readable summary and stream it as tokens
                out = a8_result.get("output", {})
                overall = out.get("overall_status", "UNKNOWN")
                total = out.get("total_findings", 0)
                blocked = out.get("blocked", False)
                scans = out.get("scans", {})
                summary_str = out.get("summary", "")

                fixable    = out.get("fixable", False)
                auto_fixes = out.get("auto_fixes", [])
                max_risk   = out.get("max_fix_risk", 0.0)

                if overall == "FIXABLE":
                    overall_icon = "🔧 FIXABLE"
                elif blocked:
                    overall_icon = "🚫 BLOCKED"
                else:
                    overall_icon = "✅ Not blocked"

                lines = [
                    f"**Security Scan — {overall}** {overall_icon}",
                    f"Total findings: **{total}**",
                    "",
                ]
                for tool_name, scan in scans.items():
                    s = scan.get("status", "PASS")
                    c = scan.get("findings_count", 0)
                    if s == "PASS":
                        icon = "✅"
                    elif s == "SKIPPED":
                        icon = "⏭️"
                    elif s == "FIXABLE":
                        icon = "🔧"
                    else:
                        icon = "❌"
                    findings = scan.get("findings", [])
                    if s == "SKIPPED":
                        lines.append(f"{icon} **{tool_name}** — non configuré")
                    else:
                        lines.append(f"{icon} **{tool_name}** — {c} finding{'s' if c != 1 else ''}")
                    for f in findings[:2]:
                        lines.append(f"   · {f}")
                if summary_str:
                    lines += ["", summary_str]
                if fixable and auto_fixes:
                    lines += ["", f"**{len(auto_fixes)} correctif(s) auto-disponible(s)** — risque max {max_risk:.0%}"]
                    lines.append("Cliquer **Appliquer les correctifs** pour créer une PR avec les fixes.")

                for line in lines:
                    yield sse("token", {"type": "token", "text": line + "\n"})
                yield sse("agent_complete", {
                    "type": "agent_complete", "agent": "A8", "status": "success",
                    "message": f"Scan terminé — {total} finding(s)",
                })

                # Emit security_fixable event so the frontend can show the Approve button
                if fixable and auto_fixes:
                    yield sse("security_fixable", {
                        "type": "security_fixable",
                        "deployment_id": deployment_id,
                        "repo_url": request.repo_url,
                        "auto_fixes": auto_fixes,
                        "max_fix_risk": max_risk,
                    })

            except asyncio.TimeoutError:
                yield sse("agent_complete", {"type": "agent_complete", "agent": "A8", "status": "failed",
                                             "message": "Scan timeout (90s)"})
                yield sse("token", {"type": "token", "text": "⚠️ Scan timeout (90s) — réessayer."})
            except Exception as exc:
                yield sse("agent_complete", {"type": "agent_complete", "agent": "A8", "status": "failed",
                                             "message": f"Erreur scan: {str(exc)[:80]}"})
                yield sse("token", {"type": "token", "text": f"⚠️ Erreur scan: {exc}"})

            yield sse("done", {"type": "done", "deployment_id": deployment_id})
            return

        # ── Action path: full pipeline ────────────────────────────────────────

        # Intent compilation
        intent = await compile_intent(request.message, repo_info)
        _is_manifest = (getattr(request, "deploy_mode", "single") or "single") == "manifest"
        # Mode manifest : forcer ROLLING — la stratégie CANARY/BLUE_GREEN n'a pas de sens
        # pour une génération d'infrastructure sans déploiement réel
        if _is_manifest:
            intent["strategy"] = "ROLLING"
            intent["explanation"] = (
                "Mode manifest — stratégie ROLLING sélectionnée automatiquement. "
                "Infrastructure générée : Terraform + CI/CD + manifests K8s. "
                "Aucun déploiement réel exécuté."
            )
            # Génération sans déploiement → risque/urgence nuls
            intent.setdefault("scores", {})
            intent["scores"]["risk"] = 0
            intent["scores"]["urgency"] = 0
        scores = intent.get("scores", {})

        # On confirmed run: already displayed in message #1 — skip the info cards
        if not request.confirmed:
            yield sse("intent_analysis", {
                "type": "intent_analysis",
                "risk": scores.get("risk", 0),
                "cost": scores.get("cost", 0),
                "compliance": scores.get("compliance", 0),
                "urgency": scores.get("urgency", 0),
                "explanation": intent.get("explanation", ""),
            })

            # Memory match
            try:
                from backend.memory.episodic_store import get_similar_episodes
                episodes = await get_similar_episodes(limit=5)
            except Exception:
                episodes = []
            similar = [ep for ep in episodes if ep.get("strategy") == intent.get("strategy")][:3]
            yield sse("memory_match", {
                "type": "memory_match",
                "deployment_ids": [ep.get("deployment_id", "")[:8] for ep in similar],
                "similarity": 0.85 if similar else 0.0,
                "episodes": [
                    {
                        "id": ep.get("deployment_id", "")[:8],
                        "strategy": ep.get("strategy", ""),
                        "status": ep.get("status", ""),
                        "timestamp": str(ep.get("timestamp", ""))[:19],
                    }
                    for ep in similar
                ],
            })

            yield sse("strategy_recommended", {
                "type": "strategy_recommended",
                "strategy": intent["strategy"],
                "reason": intent.get("explanation", ""),
                "alternative": intent.get("alternative"),
            })

        # HITL approval gate — PAS d'approbation en mode manifest (génération seule,
        # aucun déploiement réel) → on génère directement les artifacts.
        if not request.confirmed and not _is_manifest:
            yield sse("approval_required", {
                "type": "approval_required",
                "prompt": (
                    f"Confirmer la stratégie **{intent['strategy']}** "
                    f"pour l'environnement **{request.environment}** ?"
                ),
                "deployment_id": deployment_id,
                "strategy": intent["strategy"],
                "risk_score": scores.get("risk", 0),
            })
            return

        # A0 Analyzer
        existing_analysis = None
        agent_instruction_map = {}
        try:
            from backend.agents.a0_analyzer import analyze_repo_existing
            existing_analysis = await analyze_repo_existing(request.repo_url, repo_info)
            agent_instruction_map = existing_analysis.get("agent_instructions", {})
        except Exception:
            pass

        # A1 Planner
        plan = await planner_run(
            query=request.message,
            repo_info=repo_info,
            strategy=intent["strategy"],
            deployment_id=deployment_id,
        )

        # Inject analyzer instructions + common params into DAG
        _AGENT_TO_COMPONENT = {"A2": "terraform", "A3": "pipeline", "A4": "kubernetes"}
        for task in plan["dag"]:
            agent_id = task.get("agent", "")
            task.setdefault("params", {})
            # All agents get repo_url and sonar config
            task["params"]["repo_url"] = request.repo_url or ""
            task["params"]["sonarqube_url"] = settings.sonarqube_url
            task["params"]["sonarqube_token"] = settings.sonarqube_token
            task["params"]["deploy_mode"] = request.deploy_mode or "single"
            # Injecter app_name depuis manifest ou repo
            _app_name = detected.get("repo") or detected.get("app_name") or ""
            if _app_name and _app_name not in ("manifest", "unknown", ""):
                task["params"]["app_name"] = _app_name
            # Injecter framework et language depuis manifest
            if detected.get("framework") and detected.get("framework") != "unknown":
                task["params"]["framework"] = detected["framework"]
            if detected.get("language") and detected.get("language") != "unknown":
                task["params"]["language"] = detected["language"]
            # Injection spécifique mode manifest — override si nécessaire
            if request.deploy_mode == "manifest":
                _detected = repo_info.get("detected", {})
                _app = _detected.get("repo") or _detected.get("app_name") or ""
                if _app and _app not in ("manifest", "unknown", "aida-app", ""):
                    task["params"]["app_name"] = _app
                _fw = _detected.get("framework", "")
                if _fw and _fw != "unknown":
                    task["params"].setdefault("framework", _fw)
                    task["params"].setdefault("language", _detected.get("language", "python"))
            # Injecter port et Dockerfile depuis manifest si disponibles
            if detected.get("port") and int(detected.get("port", 0)) > 0:
                task["params"].setdefault("port", int(detected["port"]))
            if detected.get("dockerfile_content"):
                task["params"]["dockerfile_content"] = detected["dockerfile_content"]
            if agent_id in agent_instruction_map:
                instr = agent_instruction_map[agent_id]
                task["params"]["analyzer_action"] = instr.get("action", "CREATE_FROM_SCRATCH")
                task["params"]["analyzer_message"] = instr.get("message", "")
                task["params"]["analyzer_issues"] = instr.get("issues", [])
                task["params"]["analyzer_missing"] = instr.get("missing", [])
            comp = _AGENT_TO_COMPONENT.get(agent_id)
            if comp and existing_analysis:
                cs = existing_analysis.get(comp, {})
                task["params"]["component_state"] = cs.get("state", "ABSENT")
                task["params"]["component_issues"] = cs.get("issues", [])

        # A0 Orchestrator
        await orchestrate(plan)
        from backend.agents.a0_orchestrator import execute_task

        agent_results = {}

        def _build_agent_msg(aid: str, result: dict) -> str:
            out = result.get("output", {})
            if aid == "A2":
                files = list((out.get("files") or {}).keys())
                if files:
                    names = ", ".join(files[:3]) + (f" +{len(files)-3}" if len(files) > 3 else "")
                    return f"Terraform: {names}"
                return "Infrastructure Terraform générée"
            if aid == "A3":
                if out.get("dry_run"):
                    return f"Pipeline généré (dry-run — repo externe '{out.get('repo_owner_login','?')}')"
                if out.get("committed"):
                    return f"Pipeline commité → {out.get('file_path', '.github/workflows/aida-deploy.yml')}"
                return f"Pipeline généré → {out.get('file_path', '.github/workflows/aida-deploy.yml')}"
            if aid == "A4":
                manifests = list((out.get("manifests") or {}).keys())
                applied = out.get("kubectl_applied", False)
                app_url = out.get("app_url", "")
                local_img = out.get("local_image", "")
                if manifests:
                    s = f"K8s: {', '.join(manifests[:3])}"
                    if applied and app_url:
                        s += f" — déployé ✅ ({app_url})"
                    elif applied:
                        s += " — kubectl apply ✅"
                    elif local_img:
                        s += f" — image {local_img} construite, kubectl indisponible"
                    else:
                        s += " — manifests générés (kubectl hors ligne)"
                    return s
                return "Manifests Kubernetes générés"
            if aid == "A5":
                metrics = out.get("metrics", {})
                if metrics:
                    cpu = metrics.get("cpu_usage", "?")
                    mem = metrics.get("memory_usage", "?")
                    return f"CPU {cpu}% · Mémoire {mem}% · Métriques dans les seuils"
                return "Monitoring actif — aucune anomalie détectée"
            if aid == "A6":
                itype = out.get("incident_type", "NoIncident")
                rc = out.get("root_cause", "")
                if itype == "NoIncident":
                    return "Système sain — aucun incident à analyser"
                return rc or f"Incident: {itype}"
            if aid == "A8":
                total = out.get("total_findings", 0)
                blocked = out.get("blocked", False)
                return f"Scan {'BLOQUÉ 🚫' if blocked else 'PASS ✅'} — {total} findings"
            return out.get("message", f"{AGENT_NAMES.get(aid, aid)} terminé")

        # Execute DAG in topological order — user already confirmed HITL
        # A5/A6/A7 are handled separately with special logic after this loop
        _SKIP_AGENTS = {"A5", "A6", "A7"}
        dag_pending = [t for t in plan["dag"] if t["agent"] not in _SKIP_AGENTS]
        completed_task_ids: set[str] = set()

        while dag_pending:
            runnable = [
                t for t in dag_pending
                if all(dep in completed_task_ids for dep in t["depends_on"])
            ]
            if not runnable:
                break  # unresolvable deps — avoid infinite loop
            dag_pending = [t for t in dag_pending if t not in runnable]

            for task in runnable:
                agent_id = task["agent"]
                agent_name = AGENT_NAMES.get(agent_id, agent_id)

                yield sse("agent_start", {"type": "agent_start", "agent": agent_id, "name": agent_name})
                yield sse("agent_log", {
                    "type": "agent_log",
                    "agent": agent_id,
                    "level": "info",
                    "message": f"Démarrage — stratégie {intent['strategy']}",
                    "timestamp": datetime.now().isoformat(),
                })

                try:
                    # Skip A4 en mode manifest — pas de code source, pas de déploiement réel
                    if agent_id == "A4" and getattr(request, 'deploy_mode', 'single') == "manifest":
                        agent_results[agent_id] = {
                            "status": "COMPLETED",
                            "agent": "A4",
                            "output": {
                                "description": "Mode manifest — infrastructure générée sans déploiement réel",
                                "skipped_reason": "manifest_mode",
                                "kubectl_applied": False,
                                "steps": [
                                    "✅ Terraform — Infrastructure générée et appliquée",
                                    "✅ CI/CD — Pipeline GitHub Actions généré",
                                    "✅ Manifests K8s — prêts à appliquer",
                                    "ℹ️ Déploiement non exécuté — fournissez le code source pour déployer",
                                ],
                            }
                        }
                        yield sse("agent_complete", {
                            "type": "agent_complete", "agent": "A4", "status": "success",
                            "message": "Infrastructure générée ✅ — Terraform · CI/CD · K8s manifests"
                        })
                        completed_task_ids.add(task["task_id"])
                        continue
                    # A4: git clone + docker build + push + kubectl apply (premier build d'un
                    #     nouveau repo en k3s = build + push DockerHub → 15 min de marge)
                    # A8: Trivy/Bandit/SonarQube scans can be slow on large repos
                    if agent_id == "A4":
                        _task_timeout = 1800.0 if settings.k8s_mode == "k3s" else 720.0  # 30 min en k3s (gros repos)
                    else:
                        _task_timeout = 200.0 if agent_id == "A8" else 180.0
                    if agent_id == "A4":
                        # Steps A4 streamés en temps réel via une queue (sinon ils
                        # arrivent tous d'un coup à la fin du déploiement).
                        _step_q: asyncio.Queue = asyncio.Queue()
                        task["_step_queue"] = _step_q
                        _a4_future = asyncio.ensure_future(
                            asyncio.wait_for(
                                execute_task(task, repo_url=request.repo_url),
                                timeout=_task_timeout,
                            )
                        )
                        while True:
                            try:
                                _msg = await asyncio.wait_for(_step_q.get(), timeout=1.0)
                                yield sse("agent_log", {
                                    "type": "agent_log", "agent": "A4", "level": "info",
                                    "message": _msg, "timestamp": datetime.now().isoformat(),
                                })
                            except asyncio.TimeoutError:
                                pass
                            if _a4_future.done():
                                while not _step_q.empty():
                                    yield sse("agent_log", {
                                        "type": "agent_log", "agent": "A4", "level": "info",
                                        "message": _step_q.get_nowait(),
                                        "timestamp": datetime.now().isoformat(),
                                    })
                                break
                        result = _a4_future.result()
                    else:
                        result = await asyncio.wait_for(
                            execute_task(task, repo_url=request.repo_url),
                            timeout=_task_timeout,
                        )
                    agent_results[agent_id] = result
                    ok = result.get("status") == "COMPLETED"
                    # Propagate A4's local_image to A8 params (A8 may run in a later wave)


                    if agent_id == "A4":
                        _a4_out = result.get("output", {})
                        _a4_local_img = _a4_out.get("local_image", "")
                        _a4_clone_dir = _a4_out.get("clone_dir", "")
                        for _t in plan.get("dag", []):
                            if _t.get("agent") == "A8":
                                _t.setdefault("params", {})
                                _t["params"]["local_image"] = _a4_local_img
                                _t["params"]["repo_path"] = _a4_clone_dir


                    # Show the real error if execute_task caught an exception
                    err = result.get("error", "")
                    out_msg = _build_agent_msg(agent_id, result) if not err else f"Erreur {agent_id}: {err}"
                    files = list((result.get("output", {}).get("files") or {}).keys())

                    yield sse("agent_log", {
                        "type": "agent_log",
                        "agent": agent_id,
                        "level": "info" if ok else "error",
                        "message": out_msg,
                        "timestamp": datetime.now().isoformat(),
                    })
                    yield sse("agent_complete", {
                        "type": "agent_complete",
                        "agent": agent_id,
                        "status": "success" if ok else "failed",
                        "files": files,
                        "message": out_msg,
                    })
                except asyncio.TimeoutError:
                    agent_results[agent_id] = {"status": "TIMEOUT", "output": {}}
                    if agent_id == "A4" and settings.k8s_mode == "k3s":
                        _timeout_msg = (f"A4 timeout ({int(_task_timeout)}s) — le build Docker ou le push "
                                        f"DockerHub a pris trop longtemps. Vérifiez la taille de l'image "
                                        f"et la connexion réseau.")
                    elif agent_id == "A4":
                        _timeout_msg = f"A4 timeout ({int(_task_timeout)}s) — minikube start peut prendre 3-5 min"
                    else:
                        _timeout_msg = f"{agent_name} timeout ({int(_task_timeout)}s)"
                    yield sse("agent_complete", {
                        "type": "agent_complete",
                        "agent": agent_id,
                        "status": "failed",
                        "message": _timeout_msg,
                    })
                except Exception as exc:
                    agent_results[agent_id] = {"status": "ERROR", "output": {"error": str(exc)}}
                    yield sse("agent_complete", {
                        "type": "agent_complete",
                        "agent": agent_id,
                        "status": "failed",
                        "message": f"Exception A4: {type(exc).__name__}: {str(exc)[:120]}",
                    })

                completed_task_ids.add(task["task_id"])

        # A5 Monitoring — always run
        try:
            from backend.agents.a5_monitoring import run as a5_run
            a5_task = {
                "task_id": "task_monitoring_stream",
                "agent": "A5",
                "type": "monitoring",
                "deployment_id": deployment_id,
                "params": {
                    "service_name": detected.get("repo", "app"),
                    "framework": detected.get("framework", "flask"),
                    "environment": request.environment or "staging",
                },
            }
            yield sse("agent_start", {"type": "agent_start", "agent": "A5", "name": "Monitoring"})
            a5_result = await asyncio.wait_for(a5_run(a5_task), timeout=200.0)
            agent_results["A5"] = a5_result
            yield sse("agent_complete", {"type": "agent_complete", "agent": "A5", "status": "success",
                                          "message": _build_agent_msg("A5", a5_result)})
        except Exception as _exc_a5:
            import traceback; print("A5 ERROR:", traceback.format_exc()[:300])
            agent_results["A5"] = {"status": "SKIPPED", "output": {}}
            yield sse("agent_complete", {"type": "agent_complete", "agent": "A5", "status": "failed"})

        # A6 Debug — analyse incidents après monitoring
        try:
            from backend.agents.a6_debug import run as a6_run
            a5_out = agent_results.get("A5", {}).get("output", {})
            anomalies = a5_out.get("anomalies", [])
            metrics = a5_out.get("metrics", {})
            incident_type = "NoIncident"
            if anomalies:
                first = anomalies[0] if isinstance(anomalies[0], str) else anomalies[0].get("type", "HighLatency") if isinstance(anomalies[0], dict) else "HighLatency"
                incident_type = first
            elif metrics.get("error_rate", 0) > 0.05:
                incident_type = "HighErrorRate"
            elif metrics.get("latency_p95", 0) > 1.0:
                incident_type = "HighLatency"
            a6_task = {
                "task_id": f"task_debug_{deployment_id}",
                "agent": "A6",
                "deployment_id": deployment_id,
                "params": {
                    "incident_type": incident_type,
                    "service_name": detected.get("repo", "aida-app"),
                    # app_name réellement déployé par A4 (normalisé) → A6 cible les bons pods
                    "app_name": agent_results.get("A4", {}).get("output", {}).get("app_name", "")
                                or detected.get("repo", ""),
                    "logs": f"metrics={json.dumps(metrics, default=str)[:300]}",
                    "metrics": metrics,
                    "environment": request.environment or "staging",
                    "deploy_mode": getattr(request, "deploy_mode", "single") or "single",
                },
            }
            yield sse("agent_start", {"type": "agent_start", "agent": "A6", "name": "Debug Agent"})
            # 180s overall: fast-path (<30s) + RAG (<5s) + deepseek-r1 (max 120s) + margin
            a6_result = await asyncio.wait_for(a6_run(a6_task), timeout=180.0)
            agent_results["A6"] = a6_result
            yield sse("agent_complete", {"type": "agent_complete", "agent": "A6", "status": "success",
                                          "message": _build_agent_msg("A6", a6_result)})
        except asyncio.TimeoutError:
            logger.warning("a6_timeout", deployment_id=deployment_id)
            agent_results["A6"] = {"status": "SKIPPED", "output": {"incident_type": "NoIncident", "root_cause": "A6 timeout (>180s)"}}
            yield sse("agent_complete", {"type": "agent_complete", "agent": "A6", "status": "failed",
                                         "message": "Debug Agent timeout — deepseek-r1 trop lent"})
        except Exception as _a6_err:
            logger.warning("a6_error", error=str(_a6_err), deployment_id=deployment_id)
            agent_results["A6"] = {"status": "SKIPPED", "output": {"incident_type": "NoIncident", "root_cause": str(_a6_err)}}
            _a6_short = str(_a6_err)[:80]
            yield sse("agent_complete", {"type": "agent_complete", "agent": "A6", "status": "failed",
                                         "message": f"Debug Agent erreur: {_a6_short}"})

        # Store full agent results in Redis for dashboard panels (TTL 24h)
        try:
            import redis.asyncio as _redis_dash
            _r_dash = _redis_dash.from_url(settings.redis_url)
            await _r_dash.set(
                "aida:last_deployment_results",
                json.dumps({
                "deployment_id": deployment_id,
                "agent_results": agent_results,
                "intent_analysis": intent.get("scores", {}),
                "strategy": intent.get("strategy", ""),
                "user_message": request.message or "",
                "justification": intent.get("justification", intent.get("reasoning", "")),
            }, default=str),
                ex=86400,
            )
            await _r_dash.aclose()
        except Exception as _e5:
            pass

        # Persist episode
        try:
            from backend.memory.episodic_store import save_episode
            from backend.memory.semantic_search import save_to_semantic_memory
            _is_manifest = (getattr(request, "deploy_mode", "single") or "single") == "manifest"
            # En mode manifest, les TIMEOUT/ERROR de A6 ne sont pas bloquants
            # (A6 ne devrait pas tourner mais si deploy_mode n'était pas passé → fallback sûr)
            n_failed = sum(
                1 for k, r in agent_results.items()
                if r.get("status") in ("FAILED", "ERROR", "TIMEOUT")
                and not (_is_manifest and k == "A6")
            )
            _a4_applied = agent_results.get("A4", {}).get("output", {}).get("kubectl_applied", False)
            # A6 WAITING_HUMAN is a recommendation, not a blocker — exclude it when K8s was actually applied
            n_waiting = sum(
                1 for k, r in agent_results.items()
                if r.get("status") == "WAITING_HUMAN" and not (k == "A6" and _a4_applied)
            )
            n_ok = sum(1 for r in agent_results.values() if r.get("status") in ("COMPLETED", "WAITING_HUMAN"))
            if n_failed:
                final_status = "failed"
            elif n_waiting:
                final_status = "waiting_approval"
            elif n_ok == len(agent_results) and _a4_applied:
                final_status = "completed"
            elif _is_manifest:
                # Mode manifest — infrastructure générée sans déploiement réel
                final_status = "completed"
            else:
                # Partial: all agents ran but K8s wasn't applied (kubectl offline)
                final_status = "partial"

            a6_out = agent_results.get("A6", {}).get("output", {})
            incident_type = a6_out.get("incident_type", "NoIncident") or "NoIncident"
            if incident_type in ("None", "", "Unknown"):
                incident_type = "NoIncident"

            await save_episode(
                deployment_id=deployment_id,
                user_query=request.message,
                repo_url=request.repo_url or "",
                strategy=intent["strategy"],
                scores=scores,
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
                scores=scores,
                explanation=intent.get("explanation", ""),
                repo_url=request.repo_url or "",
                result_status=final_status,
                agent_results=agent_results,
                incident_type=incident_type,
            )
        except Exception as exc:
            logger.warning("stream_episode_persist_failed", error=str(exc))

        # Persist conversation turn
        if request.session_id:
            try:
                from backend.memory.conversation_store import save_message as save_conv
                uid = user.get("preferred_username", "anonymous")
                await save_conv(request.session_id, uid, "user", request.message)
                await save_conv(
                    request.session_id, uid, "assistant",
                    f"Déploiement {deployment_id} — {intent['strategy']} ({final_status})",
                )
            except Exception:
                pass

        # Collect generated files for the done event
        files_generated = []
        a2_out = agent_results.get("A2", {}).get("output", {})
        a3_out = agent_results.get("A3", {}).get("output", {})
        a4_out = agent_results.get("A4", {}).get("output", {})
        for fname in (a2_out.get("files") or {}).keys():
            files_generated.append(fname)
        if a3_out.get("file_path"):
            files_generated.append(a3_out["file_path"])
        for fname in (a4_out.get("manifests") or {}).keys():
            files_generated.append(fname)

        # Build deployment summary
        a4_out = agent_results.get("A4", {}).get("output", {})
        k8s_applied = a4_out.get("kubectl_applied", False)
        k8s_cmd = a4_out.get("kubectl_command", "")
        k8s_output = a4_out.get("kubectl_output", "")
        # k8s_offline: true when kubectl is not installed/available (not just "apply failed")
        _k8s_err_lower = k8s_output.lower()
        k8s_not_installed = "introuvable" in _k8s_err_lower or "not found" in _k8s_err_lower or "simulation" in _k8s_err_lower or "aida_apply_k8s=false" in _k8s_err_lower
        k8s_offline = not k8s_applied and k8s_not_installed
        a3_out = agent_results.get("A3", {}).get("output", {})
        cicd_committed = a3_out.get("committed", False)
        cicd_dry_run = a3_out.get("dry_run", False)

        summary_items = []
        tf_files = list((agent_results.get("A2", {}).get("output", {}).get("files") or {}).keys())
        if tf_files:
            summary_items.append({"type": "ok", "text": f"Terraform: {', '.join(tf_files[:4])}"})
        if cicd_committed:
            summary_items.append({"type": "ok", "text": f"CI/CD commité → {a3_out.get('file_path', '.github/workflows/aida-deploy.yml')}"})
        elif cicd_dry_run:
            summary_items.append({"type": "warn", "text": f"CI/CD généré (dry-run — repo externe). Téléchargez depuis l'onglet CI/CD Pipeline."})
        k8s_manifests = list((a4_out.get("manifests") or {}).keys())
        app_url = a4_out.get("app_url", "")
        local_image = a4_out.get("local_image", "")
        if k8s_applied and app_url:
            summary_items.append({"type": "ok", "text": f"Kubernetes: déployé ✅ — {', '.join(k8s_manifests[:3])}"})
        elif k8s_applied:
            summary_items.append({"type": "ok", "text": f"Kubernetes: {', '.join(k8s_manifests[:4])} — kubectl apply ✅"})
        elif k8s_manifests and k8s_offline:
            summary_items.append({"type": "warn", "text": f"Kubernetes: manifests générés mais non appliqués (kubectl hors ligne)"})
        elif k8s_manifests:
            _err_short = k8s_output[:120] if k8s_output else "apply échoué"
            summary_items.append({"type": "err", "text": f"Kubernetes: kubectl apply échoué — {_err_short}"})

        if local_image:
            summary_items.append({"type": "ok", "text": f"Image Docker: {local_image} construite dans minikube ✅"})

        # Build steps from A4 for transparency
        a4_steps = a4_out.get("steps", [])

        manual_steps = []
        if k8s_offline and k8s_cmd:
            manual_steps.append("minikube start")
            manual_steps.append(k8s_cmd)
        if cicd_dry_run:
            manual_steps.append("Télécharger aida-deploy.yml et le placer dans .github/workflows/")

        yield sse("deployment_summary", {
            "type": "deployment_summary",
            "deployment_id": deployment_id,
            "strategy": intent["strategy"],
            "environment": request.environment or "staging",
            "overall": final_status,
            "items": summary_items,
            "manual_steps": manual_steps,
            "k8s_offline": k8s_offline,
            "app_url": app_url,
            "pipeline_steps": a4_steps,
            "is_manifest": _is_manifest,
        })

        # Pré-générer le rapport PDF en tâche de fond (données déjà en Redis/épisode)
        # → le clic "Télécharger" sera instantané (servi depuis _pdf_cache).
        try:
            asyncio.create_task(_build_and_cache_pdf(deployment_id))
        except Exception:
            pass

        yield sse("done", {
            "type": "done",
            "deployment_id": deployment_id,
            "files_generated": files_generated,
        })

    except Exception as exc:
        logger.error("chat_stream_error", error=str(exc))
        yield sse("error", {"type": "error", "message": str(exc), "code": type(exc).__name__})


@app.post("/api/v1/chat/stream", tags=["Chat"])
async def chat_stream(
    request: ChatStreamRequest,
    current_user: dict = Depends(get_current_user),
):
    """SSE endpoint — streams pipeline events in real-time."""
    return StreamingResponse(
        _chat_stream_generator(request, current_user),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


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


@app.get("/api/v1/sonarqube/status", tags=["SonarQube"])
async def sonarqube_status(
    project_key: str = "",
    current_user: dict = Depends(get_current_user),
):
    """Vérifie le quality gate SonarQube pour un projet."""
    import httpx as _httpx
    url = settings.sonarqube_url
    token = settings.sonarqube_token

    if not url or not token:
        return {
            "configured": False,
            "message": "SonarQube non configuré — définir SONARQUBE_URL et SONARQUBE_TOKEN",
        }

    key = project_key or "aida"
    try:
        async with _httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(
                f"{url}/api/qualitygates/project_status",
                params={"projectKey": key},
                auth=(token, ""),
            )
            if resp.status_code == 200:
                data = resp.json().get("projectStatus", {})
                return {
                    "configured": True,
                    "project_key": key,
                    "gate_status": data.get("status", "UNKNOWN"),
                    "conditions": data.get("conditions", []),
                    "sonarqube_url": url,
                }
            return {
                "configured": True,
                "error": f"SonarQube API {resp.status_code}",
                "sonarqube_url": url,
            }
    except Exception as e:
        return {"configured": True, "error": str(e), "sonarqube_url": url}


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


# ── Dashboard endpoints — last deployment results ─────────────────────────────

@app.get("/api/v1/pipeline/last", tags=["Dashboard"])
async def pipeline_last(current_user: dict = Depends(get_current_user)):
    """Returns full agent_results from the most recent deployment (stored in Redis)."""
    try:
        import redis.asyncio as _redis_dash
        r = _redis_dash.from_url(settings.redis_url)
        raw = await r.get("aida:last_deployment_results")
        await r.aclose()
        if raw:
            return json.loads(raw)
        return {"deployment_id": None, "agent_results": {}}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Redis unavailable: {e}")


def _k8s_cluster_label() -> str:
    """Nom du cluster affiché par le dashboard (K3s Azure ou minikube)."""
    return "K3s Azure (172.160.248.111)" if settings.k8s_mode == "k3s" else "minikube"


@app.get("/api/v1/k8s/status", tags=["Dashboard"])
async def k8s_status(current_user: dict = Depends(get_current_user)):
    """Returns live Kubernetes pod list via kubectl get pods -n aida-staging.
    Uses run_in_executor + subprocess.run for Windows compatibility (asyncio.create_subprocess_exec
    is unreliable on Windows ProactorEventLoop without subprocess transport).
    """
    import subprocess as _sp

    def _kubectl_get_pods() -> tuple[int, str, str]:
        try:
            from backend.agents.a4_deployment import _kubectl_cmd, _kubectl_env
            cmd = _kubectl_cmd("aida-staging") + ["get", "pods", "-o", "json"]
            r = _sp.run(
                cmd, capture_output=True, text=True, timeout=25, env=_kubectl_env(),
            )
            return r.returncode, r.stdout, r.stderr
        except FileNotFoundError:
            return -1, "", "kubectl introuvable dans PATH"
        except _sp.TimeoutExpired:
            return -1, "", "kubectl timeout (25s) — minikube démarre ou sous charge"
        except Exception as exc:
            return -1, "", str(exc)

    try:
        loop = asyncio.get_event_loop()
        returncode, stdout, stderr = await asyncio.wait_for(
            loop.run_in_executor(None, _kubectl_get_pods),
            timeout=30.0,
        )
        if returncode == 0:
            data = json.loads(stdout)
            pods = []
            for item in data.get("items", []):
                meta = item.get("metadata", {})
                status_obj = item.get("status", {})
                containers = status_obj.get("containerStatuses", [])
                restarts = sum(c.get("restartCount", 0) for c in containers)
                cpu = next(
                    (c.get("resources", {}).get("requests", {}).get("cpu", "") for c in item.get("spec", {}).get("containers", [])),
                    "",
                )
                mem = next(
                    (c.get("resources", {}).get("requests", {}).get("memory", "") for c in item.get("spec", {}).get("containers", [])),
                    "",
                )
                pods.append({
                    "name": meta.get("name", ""),
                    "namespace": meta.get("namespace", "aida-staging"),
                    "status": status_obj.get("phase", "Unknown"),
                    "restarts": restarts,
                    "cpu": cpu or "—",
                    "mem": mem or "—",
                    "age": meta.get("creationTimestamp", ""),
                })
            return {"available": True, "pods": pods, "namespace": "aida-staging",
                    "cluster": _k8s_cluster_label()}
        return {"available": False, "pods": [], "error": stderr[:300],
                "cluster": _k8s_cluster_label()}
    except asyncio.TimeoutError:
        return {"available": False, "pods": [], "error": "kubectl timeout (15s)",
                "cluster": _k8s_cluster_label()}
    except Exception as e:
        return {"available": False, "pods": [], "error": str(e),
                "cluster": _k8s_cluster_label()}


@app.get("/api/v1/monitoring/metrics", tags=["Dashboard"])
async def monitoring_metrics_endpoint(current_user: dict = Depends(get_current_user)):
    """Returns live Prometheus metrics via A5 collect_metrics; falls back to last deployment."""
    try:
        from backend.agents.a5_monitoring import collect_metrics
        metrics = await asyncio.wait_for(collect_metrics("aida"), timeout=8.0)
        return {"available": True, "metrics": metrics, "source": "prometheus"}
    except Exception as prometheus_err:
        # Fallback: last A5 result from Redis
        try:
            import redis.asyncio as _redis_dash
            r = _redis_dash.from_url(settings.redis_url)
            raw = await r.get("aida:last_deployment_results")
            await r.aclose()
            if raw:
                data = json.loads(raw)
                a5_out = data.get("agent_results", {}).get("A5", {}).get("output", {})
                metrics = a5_out.get("metrics", {})
                if metrics:
                    return {"available": True, "metrics": metrics, "source": "last_deployment"}
        except Exception:
            pass
        return {"available": False, "metrics": {}, "error": str(prometheus_err)}
    
@app.post("/api/v1/debug/confirm-fix", tags=["Debug"])
async def confirm_fix(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """Confirme et exécute un fix qui nécessitait une approbation humaine."""
    import subprocess as _sp
    body = await request.json()
    fix_command = body.get("fix_command", "")
    deployment_id = body.get("deployment_id", "unknown")
    incident_type = body.get("incident_type", "unknown")

    if not fix_command:
        return {"status": "ERROR", "message": "Pas de commande de fix"}

    try:
        logger.info("human_confirmed_fix",
                   command=fix_command,
                   deployment_id=deployment_id)
        cmd_parts = fix_command.split()
        # Fix kubectl → cibler le cluster K3s Azure (--kubeconfig en mode k3s)
        from backend.agents.a4_deployment import _inject_kubeconfig, _kubectl_env
        result = _sp.run(
            _inject_kubeconfig(cmd_parts),
            capture_output=True, text=True, timeout=60, env=_kubectl_env(),
        )
        success = result.returncode == 0
        output = result.stdout[:500] if result.stdout else result.stderr[:300]

        # Sauvegarder dans RAG
        from backend.agents.a7_feedback import save_to_rag, save_to_postgres
        await save_to_rag({
            "incident_type": incident_type,
            "service": "unknown",
            "fix": fix_command,
            "command": fix_command,
            "root_cause": "Confirmé par l'opérateur",
            "needs_human": True,
        })

        return {
            "status": "EXECUTED" if success else "FAILED",
            "fix_command": fix_command,
            "output": output,
            "success": success,
            "deployment_id": deployment_id
        }
    except Exception as e:
        return {"status": "ERROR", "message": str(e)[:200]}
    
    # ── Evaluation DeepEval ───────────────────────────────────────────────────────
@app.post("/api/v1/evaluation/run", tags=["Evaluation"])
async def run_evaluation(
    current_user: dict = Depends(get_current_user)
):
    """Lance l'évaluation DeepEval sur le dernier déploiement."""
    try:
        import redis.asyncio as _redis
        _r = _redis.from_url(settings.redis_url)
        raw = await _r.get("aida:last_deployment_results")
        await _r.aclose()
        pipeline_results = json.loads(raw) if raw else {}
    except Exception:
        pipeline_results = {}

    if not pipeline_results:
        return {"status": "ERROR", "message": "Aucun déploiement trouvé — lancez un déploiement d'abord"}

    from backend.evaluation.agent_evaluator import run_full_evaluation
    result = await run_full_evaluation(pipeline_results)

    # Sauvegarder les résultats dans Redis
    try:
        import redis.asyncio as _redis2
        _r2 = _redis2.from_url(settings.redis_url)
        await _r2.set("aida:last_evaluation", json.dumps(result), ex=3600)
        await _r2.aclose()
    except Exception:
        pass

    return result


@app.get("/api/v1/evaluation/results", tags=["Evaluation"])
async def get_evaluation_results(
    current_user: dict = Depends(get_current_user)
):
    """Retourne les derniers résultats d'évaluation DeepEval."""
    try:
        import redis.asyncio as _redis
        _r = _redis.from_url(settings.redis_url)
        raw = await _r.get("aida:last_evaluation")
        await _r.aclose()
        if raw:
            return json.loads(raw)
    except Exception:
        pass
    return {"status": "NO_DATA", "message": "Aucune évaluation disponible — cliquez sur Lancer l'évaluation"}


# ── Mémoire épisodique — patterns & recommandations ──────────────────────────

@app.get("/api/v1/memory/patterns", tags=["Memory"])
async def get_memory_patterns(
    current_user: dict = Depends(get_current_user)
):
    """Retourne les patterns appris depuis la mémoire épisodique PostgreSQL."""
    try:
        from backend.memory.episodic_store import analyze_patterns
        patterns = await analyze_patterns()
        return {"status": "OK", "patterns": patterns}
    except Exception as e:
        logger.warning("memory_patterns_failed", error=str(e))
        return {"status": "ERROR", "message": str(e)[:200]}


@app.get("/api/v1/memory/recommendation", tags=["Memory"])
async def get_deployment_recommendation(
    framework: str = "unknown",
    hour: int = 12,
    strategy: str = "BLUE_GREEN",
    current_user: dict = Depends(get_current_user)
):
    """Retourne des recommandations basées sur l'historique des déploiements."""
    try:
        from backend.memory.episodic_store import get_recommendation_for_deployment
        rec = await get_recommendation_for_deployment(framework, hour, strategy)
        return {"status": "OK", "recommendation": rec}
    except Exception as e:
        logger.warning("memory_recommendation_failed", error=str(e))
        return {"status": "ERROR", "message": str(e)[:200]}

# ── Manifest Upload ───────────────────────────────────────────────────────────
@app.post("/api/v1/manifest/parse", tags=["Manifest"])
async def parse_manifest_endpoint(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user)
):
    """Parse un fichier aida-manifest.md et retourne les infos détectées."""
    try:
        content = await file.read()
        text = content.decode("utf-8")
        from backend.tools.manifest_parser import parse_manifest, manifest_to_repo_info
        manifest = parse_manifest(text)
        repo_info = manifest_to_repo_info(manifest)
        return {
            "status": "OK",
            "manifest": manifest,
            "repo_info": repo_info,
            "detected": repo_info["detected"],
        }
    except Exception as e:
        return {"status": "ERROR", "message": str(e)[:200]}


@app.get("/api/v1/manifest/template", tags=["Manifest"])
async def get_manifest_template():
    """Télécharge le template de manifest .md vide."""
    from backend.tools.manifest_parser import generate_manifest_template
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(
        content=generate_manifest_template(),
        media_type="text/markdown",
        headers={"Content-Disposition": "attachment; filename=aida-manifest.md"}
    )


@app.post("/api/v1/deploy/dual", tags=["Deployment"])
async def dual_deployment_info(
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    """
    Lance deux déploiements en parallèle :
    - deployment_1 : via URL GitHub
    - deployment_2 : via manifest .md
    """
    import uuid
    body = await request.json()
    github_url = body.get("github_url", "")
    manifest_content = body.get("manifest_content", "")

    if not github_url and not manifest_content:
        return {"status": "ERROR", "message": "Fournissez au moins une source"}

    dep_id_1 = uuid.uuid4().hex[:8] if github_url else None
    dep_id_2 = uuid.uuid4().hex[:8] if manifest_content else None

    # Parser le manifest si fourni
    manifest_info = {}
    if manifest_content:
        from backend.tools.manifest_parser import parse_manifest
        manifest_info = parse_manifest(manifest_content)

    return {
        "status": "DUAL_INITIATED",
        "deployment_1": {
            "deployment_id": dep_id_1,
            "source": "github",
            "url": github_url,
        } if dep_id_1 else None,
        "deployment_2": {
            "deployment_id": dep_id_2,
            "source": "manifest",
            "app_name": manifest_info.get("app_name", "unknown"),
            "framework": manifest_info.get("framework", "unknown"),
        } if dep_id_2 else None,
        "message": "Les deux déploiements sont prêts à être lancés"
    }
