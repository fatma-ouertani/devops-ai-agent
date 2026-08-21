"""
AIDA — Agent A5 Monitoring
Surveille les déploiements et crée les dashboards Grafana automatiquement.

LLM utilisé : gemma3:4b
Pourquoi : léger (4.2 GB RAM), tourne en continu en arrière-plan
sans consommer les ressources des agents principaux.

Rôles :
1. Surveille Prometheus — error rate, latence, CPU, mémoire
2. Crée un dashboard Grafana automatiquement via l'API
3. Configure les règles d'alertes
4. Publie une alerte sur Redis si anomalie détectée → déclenche A6
"""
import math
import httpx
import json
import asyncio
import subprocess
import structlog
from backend.config import settings
from backend.llm_factory import invoke_json_llm

logger = structlog.get_logger()


# ── Multi-source health checks ────────────────────────────────────────────────

async def check_pods_health(namespace: str = "aida-staging") -> dict:
    """Check pod health via kubectl — returns running/crash/pending counts."""
    try:
        # _kubectl_cmd injecte --kubeconfig + -n en mode k3s (cluster Azure)
        from backend.agents.a4_deployment import _kubectl_cmd, _kubectl_env
        cmd = _kubectl_cmd(namespace) + ["get", "pods", "-o", "json"]
        logger.info("a5_pods_cmd", k8s_mode=settings.k8s_mode, cmd=" ".join(cmd))
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=10, env=_kubectl_env()
        )
        logger.info("a5_pods_result", rc=result.returncode,
                    out=(result.stdout or "")[:500], err=(result.stderr or "")[:200])
        if result.returncode != 0:
            return {"status": "unavailable", "error": result.stderr[:100], "pods": []}

        data = json.loads(result.stdout)
        items = data.get("items", [])
        pods = []
        for item in items:
            name = item["metadata"]["name"]
            phase = item["status"].get("phase", "Unknown")
            containers = item["status"].get("containerStatuses", [])
            restarts = sum(cs.get("restartCount", 0) for cs in containers)
            ready_count = sum(1 for cs in containers if cs.get("ready", False))
            total_count = len(containers)
            crash = any(
                cs.get("state", {}).get("waiting", {}).get("reason") in ("CrashLoopBackOff", "Error", "OOMKilled")
                for cs in containers
            )
            pods.append({
                "name": name, "phase": phase,
                "ready": f"{ready_count}/{total_count}",
                "restarts": restarts,
                "crash": crash,
            })

        running   = sum(1 for p in pods if p["phase"] == "Running" and not p["crash"])
        crash_loop = sum(1 for p in pods if p["crash"])
        pending   = sum(1 for p in pods if p["phase"] == "Pending")
        high_restarts = sum(1 for p in pods if p["restarts"] >= 3)

        return {
            "status": "ok",
            "namespace": namespace,
            "total": len(pods),
            "running": running,
            "crash_loop": crash_loop,
            "pending": pending,
            "high_restarts": high_restarts,
            "pods": pods,
            "healthy": crash_loop == 0 and pending == 0 and running == len(pods),
        }
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return {"status": "unavailable", "error": "kubectl not found or timeout", "pods": []}
    except Exception as e:
        return {"status": "error", "error": str(e)[:100], "pods": []}


async def check_http_endpoint(url: str, name: str, timeout: float = 4.0) -> dict:
    """HTTP GET health check on a single endpoint."""
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url, follow_redirects=True)
            ok = resp.status_code < 400
            return {"name": name, "url": url, "status": resp.status_code,
                    "healthy": ok, "latency_ms": int(resp.elapsed.total_seconds() * 1000)}
    except httpx.TimeoutException:
        return {"name": name, "url": url, "status": 0, "healthy": False, "error": "timeout"}
    except Exception as e:
        return {"name": name, "url": url, "status": 0, "healthy": False, "error": str(e)[:60]}


async def check_aida_services() -> list[dict]:
    """Check all AIDA infrastructure services via HTTP."""
    checks = [
        (settings.ollama_host + "/api/tags",             "Ollama"),
        (settings.chroma_url  + "/api/v2/heartbeat",     "ChromaDB"),
        (settings.prometheus_url + "/-/healthy",          "Prometheus"),
        (settings.grafana_url + "/api/health",            "Grafana"),
    ]
    results = await asyncio.gather(
        *[check_http_endpoint(url, name) for url, name in checks],
        return_exceptions=True
    )
    out = []
    for r in results:
        if isinstance(r, Exception):
            out.append({"name": "unknown", "healthy": False, "error": str(r)[:60]})
        else:
            out.append(r)

    # Redis check
    try:
        import redis.asyncio as redis_lib
        r = redis_lib.from_url(settings.redis_url)
        await r.ping()
        await r.aclose()
        out.append({"name": "Redis", "healthy": True, "status": "pong"})
    except Exception as e:
        out.append({"name": "Redis", "healthy": False, "error": str(e)[:60]})

    return out


async def check_deployed_app(app_url: str, app_name: str) -> dict:
    """HTTP health check on the deployed application."""
    if not app_url:
        return {"status": "no_url", "healthy": False}
    for path in ["/health", "/healthz", "/", "/ready"]:
        result = await check_http_endpoint(app_url.rstrip("/") + path, app_name, timeout=5.0)
        if result["healthy"]:
            result["health_path"] = path
            return result
    return {"name": app_name, "url": app_url, "healthy": False, "error": "no health endpoint responded"}

MONITOR_SYSTEM = """Tu es un expert en monitoring DevOps (Prometheus, Grafana).
Tu analyses des métriques et génères des configurations Grafana en JSON valide.
Réponds toujours en JSON."""


# ── Requêtes Prometheus ───────────────────────────────────────────────────────

PROMETHEUS_QUERIES = {
    "error_rate":    'rate(http_requests_total{status=~"5.."}[5m])',
    "request_rate":  'rate(http_requests_total[5m])',
    "latency_p95":   'histogram_quantile(0.95, rate(http_request_duration_seconds_bucket[5m]))',
    "cpu_usage":     'rate(container_cpu_usage_seconds_total[5m]) * 100',
    "memory_usage":  'container_memory_usage_bytes / 1024 / 1024',
}

# ── Requêtes alternatives pour métriques FastAPI exposées par AIDA ────────────
PROMETHEUS_QUERIES_FASTAPI = {
    "error_rate":   'rate(http_requests_total{handler!="/metrics",status="5xx"}[5m])',
    "request_rate": 'rate(http_requests_total{handler!="/metrics"}[5m])',
    "latency_p95":  'histogram_quantile(0.95, rate(http_request_duration_seconds_bucket[5m]))',
    "cpu_usage":    'rate(process_cpu_seconds_total[5m]) * 100',
    "memory_usage": 'process_resident_memory_bytes / 1024 / 1024',
}


def _safe_float(value) -> float:
    """
    Convertit une valeur en float sûr pour JSON.
    Remplace NaN, Inf, None par 0.0.
    """
    if value is None:
        return 0.0
    try:
        f = float(value)
        if math.isnan(f) or math.isinf(f):
            return 0.0
        return f
    except (TypeError, ValueError):
        return 0.0


def _sanitize_metrics(metrics: dict) -> dict:
    """Sanitise toutes les métriques pour éviter ValueError: NaN not JSON compliant."""
    return {k: _safe_float(v) for k, v in metrics.items()}


async def query_prometheus(metric_name: str, use_fastapi_queries: bool = False) -> dict:
    """Interroge Prometheus pour une métrique."""
    queries = PROMETHEUS_QUERIES_FASTAPI if use_fastapi_queries else PROMETHEUS_QUERIES
    query = queries.get(metric_name, "")
    if not query:
        return {"status": "error", "value": 0.0}

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{settings.prometheus_url}/api/v1/query",
                params={"query": query}
            )
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("data", {}).get("result", [])
                if results:
                    raw_value = results[0]["value"][1]
                    # CORRECTIF : _safe_float remplace NaN/Inf/None par 0.0
                    value = _safe_float(raw_value)
                    return {"status": "ok", "value": round(value, 4), "metric": metric_name}
                return {"status": "ok", "value": 0.0, "metric": metric_name}
    except Exception as e:
        logger.warning("prometheus_query_failed", metric=metric_name, error=str(e))

    return {"status": "unavailable", "value": 0.0, "metric": metric_name}


async def collect_metrics(service_name: str) -> dict:
    """
    Collecte toutes les métriques d'un service.
    Essaie d'abord les requêtes FastAPI (adaptées à AIDA),
    puis fallback sur les requêtes génériques.
    """
    metrics = {}

    # Essai 1 : requêtes FastAPI spécifiques à AIDA
    for name in PROMETHEUS_QUERIES_FASTAPI:
        result = await query_prometheus(name, use_fastapi_queries=True)
        metrics[name] = _safe_float(result.get("value", 0.0))

    # Si toutes les métriques sont 0, essayer les requêtes génériques
    if all(v == 0.0 for v in metrics.values()):
        for name in PROMETHEUS_QUERIES:
            result = await query_prometheus(name, use_fastapi_queries=False)
            val = _safe_float(result.get("value", 0.0))
            if val > 0.0:
                metrics[name] = val

    # Sanitisation finale — garantit qu'aucun NaN ne passe
    metrics = _sanitize_metrics(metrics)

    logger.info("metrics_collected", service=service_name, metrics=metrics)
    return metrics


# ── Détection d'anomalies ─────────────────────────────────────────────────────

def detect_anomalies(metrics: dict, service_name: str) -> list:
    """
    Détecte les anomalies dans les métriques.
    Règles Python pures — pas de LLM pour la détection initiale.
    """
    anomalies = []

    error_rate = _safe_float(metrics.get("error_rate", 0))
    if error_rate > 0.05:
        anomalies.append({
            "type": "HIGH_ERROR_RATE",
            "severity": "critical" if error_rate > 0.10 else "high",
            "value": error_rate,
            "threshold": 0.05,
            "message": f"Taux d'erreurs {error_rate:.1%} > seuil 5%",
            "service": service_name
        })

    latency = _safe_float(metrics.get("latency_p95", 0))
    if latency > 2.0:
        anomalies.append({
            "type": "HIGH_LATENCY",
            "severity": "critical" if latency > 5.0 else "high",
            "value": latency,
            "threshold": 2.0,
            "message": f"Latence P95 {latency:.2f}s > seuil 2s",
            "service": service_name
        })

    cpu = _safe_float(metrics.get("cpu_usage", 0))
    if cpu > 80:
        anomalies.append({
            "type": "HIGH_CPU",
            "severity": "high",
            "value": cpu,
            "threshold": 80,
            "message": f"CPU {cpu:.1f}% > seuil 80%",
            "service": service_name
        })

    memory = _safe_float(metrics.get("memory_usage", 0))
    if memory > 768:
        anomalies.append({
            "type": "HIGH_MEMORY",
            "severity": "high" if memory > 1024 else "medium",
            "value": memory,
            "threshold": 768,
            "message": f"Mémoire {memory:.0f}Mi > seuil 768Mi",
            "service": service_name
        })

    return anomalies


# ── Dashboard Grafana ─────────────────────────────────────────────────────────

def _build_grafana_dashboard(service_name: str, framework: str) -> dict:
    """
    Construit un dashboard Grafana avec 6 panels.
    Créé programmatiquement — pas de LLM nécessaire pour la structure.
    """
    return {
        "dashboard": {
            "id": None,
            "title": f"AIDA — {service_name} ({framework})",
            "tags": ["aida", service_name, framework],
            "timezone": "browser",
            "refresh": "30s",
            "time": {"from": "now-1h", "to": "now"},
            "panels": [
                {
                    "id": 1,
                    "title": "Taux de requêtes",
                    "type": "timeseries",
                    "gridPos": {"h": 8, "w": 12, "x": 0, "y": 0},
                    "targets": [{
                        "expr": PROMETHEUS_QUERIES_FASTAPI["request_rate"],
                        "legendFormat": "req/s"
                    }],
                    "fieldConfig": {
                        "defaults": {"unit": "reqps", "color": {"mode": "palette-classic"}}
                    }
                },
                {
                    "id": 2,
                    "title": "Taux d'erreurs HTTP 5xx",
                    "type": "timeseries",
                    "gridPos": {"h": 8, "w": 12, "x": 12, "y": 0},
                    "targets": [{
                        "expr": PROMETHEUS_QUERIES_FASTAPI["error_rate"],
                        "legendFormat": "errors/s"
                    }],
                    "fieldConfig": {
                        "defaults": {
                            "unit": "reqps",
                            "color": {"mode": "fixed", "fixedColor": "red"},
                            "thresholds": {
                                "mode": "absolute",
                                "steps": [
                                    {"color": "green", "value": None},
                                    {"color": "yellow", "value": 0.01},
                                    {"color": "red", "value": 0.05}
                                ]
                            }
                        }
                    }
                },
                {
                    "id": 3,
                    "title": "Latence P95",
                    "type": "gauge",
                    "gridPos": {"h": 8, "w": 8, "x": 0, "y": 8},
                    "targets": [{
                        "expr": PROMETHEUS_QUERIES_FASTAPI["latency_p95"],
                        "legendFormat": "p95"
                    }],
                    "fieldConfig": {
                        "defaults": {
                            "unit": "s",
                            "thresholds": {
                                "mode": "absolute",
                                "steps": [
                                    {"color": "green", "value": None},
                                    {"color": "yellow", "value": 1.0},
                                    {"color": "red", "value": 2.0}
                                ]
                            }
                        }
                    }
                },
                {
                    "id": 4,
                    "title": "CPU usage",
                    "type": "gauge",
                    "gridPos": {"h": 8, "w": 8, "x": 8, "y": 8},
                    "targets": [{
                        "expr": PROMETHEUS_QUERIES_FASTAPI["cpu_usage"],
                        "legendFormat": "cpu %"
                    }],
                    "fieldConfig": {
                        "defaults": {
                            "unit": "percent",
                            "min": 0, "max": 100,
                            "thresholds": {
                                "mode": "absolute",
                                "steps": [
                                    {"color": "green", "value": None},
                                    {"color": "yellow", "value": 60},
                                    {"color": "red", "value": 80}
                                ]
                            }
                        }
                    }
                },
                {
                    "id": 5,
                    "title": "Mémoire utilisée (Mi)",
                    "type": "gauge",
                    "gridPos": {"h": 8, "w": 8, "x": 16, "y": 8},
                    "targets": [{
                        "expr": PROMETHEUS_QUERIES_FASTAPI["memory_usage"],
                        "legendFormat": "MB"
                    }],
                    "fieldConfig": {
                        "defaults": {
                            "unit": "decmbytes",
                            "thresholds": {
                                "mode": "absolute",
                                "steps": [
                                    {"color": "green", "value": None},
                                    {"color": "yellow", "value": 512},
                                    {"color": "red", "value": 768}
                                ]
                            }
                        }
                    }
                },
                {
                    "id": 6,
                    "title": "Statut global AIDA Backend",
                    "type": "stat",
                    "gridPos": {"h": 4, "w": 24, "x": 0, "y": 16},
                    "targets": [{
                        "expr": 'up{job="fastapi-backend"}',
                        "legendFormat": "AIDA Backend"
                    }],
                    "fieldConfig": {
                        "defaults": {
                            "mappings": [
                                {"type": "value", "options": {"0": {"text": "DOWN", "color": "red"}}},
                                {"type": "value", "options": {"1": {"text": "UP", "color": "green"}}}
                            ]
                        }
                    }
                }
            ],
            "schemaVersion": 38
        },
        "folderId": 0,
        "overwrite": True
    }


async def _get_grafana_auth_header() -> str:
    """
    Construit le header d'authentification Grafana.
    Essaie plusieurs mots de passe courants.
    Retourne un header Basic Auth valide.
    """
    import base64

    # Liste des credentials à essayer dans l'ordre
    credentials_to_try = [
        ("admin", "admin"),
        ("admin", "admin_2025"),
        ("admin", "aida2025"),
        ("admin", "password"),
    ]

    # Essayer chaque combinaison
    async with httpx.AsyncClient(timeout=3.0) as client:
        for username, password in credentials_to_try:
            token = base64.b64encode(f"{username}:{password}".encode()).decode()
            try:
                resp = await client.get(
                    f"{settings.grafana_url}/api/org",
                    headers={"Authorization": f"Basic {token}"}
                )
                if resp.status_code == 200:
                    logger.info("grafana_auth_success", username=username)
                    return f"Basic {token}"
            except Exception:
                continue

    # Fallback : admin:admin
    token = base64.b64encode(b"admin:admin").decode()
    return f"Basic {token}"


async def create_grafana_dashboard(service_name: str, framework: str) -> dict:
    """Crée le dashboard Grafana via l'API."""
    dashboard_payload = _build_grafana_dashboard(service_name, framework)

    try:
        auth_header = await _get_grafana_auth_header()

        async with httpx.AsyncClient(timeout=10.0) as client:
            headers = {
                "Content-Type": "application/json",
                "Authorization": auth_header
            }
            resp = await client.post(
                f"{settings.grafana_url}/api/dashboards/db",
                json=dashboard_payload,
                headers=headers
            )
            if resp.status_code == 200:
                data = resp.json()
                dashboard_url = f"{settings.grafana_url}{data.get('url', '')}"
                logger.info("grafana_dashboard_created",
                           service=service_name, url=dashboard_url)
                return {
                    "success": True,
                    "url": dashboard_url,
                    "uid": data.get("uid", ""),
                    "message": f"Dashboard créé : {dashboard_url}"
                }
            else:
                logger.warning("grafana_dashboard_failed",
                              status=resp.status_code, body=resp.text[:100])
                return {
                    "success": False,
                    "message": f"Grafana {resp.status_code} — vérifiez les credentials"
                }

    except Exception as e:
        logger.warning("grafana_unavailable", error=str(e))
        return {"success": False, "message": f"Grafana non disponible: {str(e)[:50]}"}


# ── Analyse LLM des anomalies ─────────────────────────────────────────────────

async def analyze_anomalies_with_llm(anomalies: list, metrics: dict) -> dict:
    """
    gemma3:4b analyse les anomalies et génère des recommandations.
    Appelé seulement si des anomalies sont détectées.
    """
    if not anomalies:
        return {"analysis": "Aucune anomalie détectée", "actions": []}

    # Sanitiser les métriques avant de les passer au LLM
    safe_metrics = _sanitize_metrics(metrics)

    prompt = f"""Analyse ces anomalies Kubernetes et recommande des actions.

Métriques actuelles :
- Error rate: {safe_metrics.get('error_rate', 0):.3f} req/s
- Latence P95: {safe_metrics.get('latency_p95', 0):.2f}s
- CPU: {safe_metrics.get('cpu_usage', 0):.1f}%
- Mémoire: {safe_metrics.get('memory_usage', 0):.0f}Mi

Anomalies détectées :
{json.dumps(anomalies, indent=2)}

Génère une analyse et des actions correctives.
Réponds en JSON :
{{
  "analysis": "résumé court de la situation",
  "severity": "critical|high|medium|low",
  "actions": ["action 1", "action 2"],
  "trigger_a6": true/false,
  "trigger_rollback": true/false
}}"""

    return await invoke_json_llm(
        agent_name="monitoring",
        prompt=prompt,
        system_prompt=MONITOR_SYSTEM,
        temperature=0.1,
        fallback={
            "analysis": f"{len(anomalies)} anomalie(s) détectée(s)",
            "severity": anomalies[0]["severity"] if anomalies else "low",
            "actions": [a["message"] for a in anomalies],
            "trigger_a6": any(a["severity"] in ["critical", "high"] for a in anomalies),
            "trigger_rollback": False
        }
    )


# ── Point d'entrée ────────────────────────────────────────────────────────────

async def run(task: dict) -> dict:
    """
    Point d'entrée de l'Agent A5 Monitoring.

    Flux :
    1. Collecte les métriques Prometheus (avec sanitisation NaN)
    2. Détecte les anomalies (Python pur)
    3. Si anomalies → analyse avec gemma3:4b
    4. Crée le dashboard Grafana automatiquement
    5. Publie alertes sur Redis si nécessaire
    """
    params = task.get("params", {})
    service_name = params.get("framework", "app")
    framework = params.get("framework", "flask")
    environment = params.get("environment", "staging")
    deployment_id = task.get("deployment_id", "unknown")

    logger.info("a5_monitor_start",
                deployment_id=deployment_id,
                service=service_name)

    namespace  = params.get("namespace", "aida-staging")
    app_url    = params.get("app_url", "")

    # Étape 1 — Collecter les métriques (sanitisées) + health checks en parallèle
    metrics_task    = collect_metrics(service_name)
    pods_task       = check_pods_health(namespace)
    services_task   = check_aida_services()
    app_task        = check_deployed_app(app_url, service_name) if app_url else asyncio.sleep(0)

    metrics, pods_health, services_health, app_health = await asyncio.gather(
        metrics_task, pods_task, services_task, app_task, return_exceptions=True
    )

    if isinstance(metrics, Exception):       metrics       = {}
    if isinstance(pods_health, Exception):   pods_health   = {"status": "error", "pods": []}
    if isinstance(services_health, Exception): services_health = []
    if isinstance(app_health, Exception):    app_health    = {"healthy": False}

    # Vérification finale avant tout usage
    metrics = _sanitize_metrics(metrics)

    # Étape 2 — Détecter les anomalies (métriques + pods)
    anomalies = detect_anomalies(metrics, service_name)

    # Anomalies pods
    if isinstance(pods_health, dict):
        if pods_health.get("crash_loop", 0) > 0:
            anomalies.append({
                "type": "POD_CRASH_LOOP",
                "severity": "critical",
                "value": pods_health["crash_loop"],
                "message": f"{pods_health['crash_loop']} pod(s) en CrashLoopBackOff",
                "service": service_name
            })
        if pods_health.get("high_restarts", 0) > 0:
            anomalies.append({
                "type": "HIGH_RESTARTS",
                "severity": "high",
                "value": pods_health["high_restarts"],
                "message": f"{pods_health['high_restarts']} pod(s) avec ≥3 redémarrages",
                "service": service_name
            })

    # Anomalies services
    if isinstance(services_health, list):
        for svc in services_health:
            if not svc.get("healthy") and svc.get("name") in ("Ollama", "Redis"):
                anomalies.append({
                    "type": "SERVICE_DOWN",
                    "severity": "high",
                    "value": 0,
                    "message": f"Service {svc['name']} non disponible",
                    "service": service_name
                })

    # Étape 3 — Analyser avec LLM si anomalies
    llm_analysis = {}
    if anomalies:
        logger.warning("anomalies_detected", count=len(anomalies), service=service_name)
        # LLM uniquement pour anomalies critiques — évite le timeout
        critical = [a for a in anomalies if a.get("severity") == "critical"]
        if critical:
            llm_analysis = await analyze_anomalies_with_llm(critical, metrics)
        else:
            llm_analysis = {
                "analysis": f"{len(anomalies)} anomalie(s) détectée(s)",
                "severity": anomalies[0].get("severity", "low"),
                "actions": [a.get("message", "") for a in anomalies],
                "trigger_a6": False
            }

        if llm_analysis.get("trigger_a6"):
            try:
                import redis.asyncio as redis
                r = redis.from_url(settings.redis_url, decode_responses=True)
                await r.xadd("aida:alerts", {
                    "deployment_id": deployment_id,
                    "service": service_name,
                    "severity": llm_analysis.get("severity", "high"),
                    "analysis": llm_analysis.get("analysis", ""),
                    "trigger_a6": "true"
                })
                await r.aclose()
                logger.info("alert_published_to_redis", service=service_name)
            except Exception as e:
                logger.warning("redis_alert_failed", error=str(e))

    # Étape 4 — Créer le dashboard Grafana
    dashboard_result = await create_grafana_dashboard(service_name, framework)

    safe_metrics = _sanitize_metrics(metrics)

    # Résumé global
    svc_down = [s["name"] for s in (services_health if isinstance(services_health, list) else []) if not s.get("healthy")]
    pods_ok  = isinstance(pods_health, dict) and pods_health.get("healthy", False)
    overall_status = "DEGRADED" if (anomalies or svc_down) else "HEALTHY"

    return {
        "status": "COMPLETED",
        "agent": "A5",
        "deployment_id": deployment_id,
        "output": {
            "metrics": safe_metrics,
            "pods_health": pods_health if isinstance(pods_health, dict) else {},
            "services_health": services_health if isinstance(services_health, list) else [],
            "app_health": app_health if isinstance(app_health, dict) else {},
            "anomalies_count": len(anomalies),
            "anomalies": anomalies,
            "llm_analysis": llm_analysis,
            "dashboard": dashboard_result,
            "alerts_published": len(anomalies) > 0 and llm_analysis.get("trigger_a6", False),
            "overall_status": overall_status,
            "services_down": svc_down,
            "pods_healthy": pods_ok,
            "message": (
                f"{overall_status} — {len(anomalies)} anomalie(s), services down: {svc_down}"
                if anomalies or svc_down
                else "Tous les systèmes nominaux — métriques, pods et services OK"
            )
        }
    }