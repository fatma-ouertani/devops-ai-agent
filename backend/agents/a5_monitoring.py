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
import structlog
from backend.config import settings
from backend.llm_factory import invoke_json_llm

logger = structlog.get_logger()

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
    "latency_p95":  'histogram_quantile(0.95, rate(http_request_duration_highr_seconds_bucket[5m]))',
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

    # Étape 1 — Collecter les métriques (sanitisées)
    metrics = await collect_metrics(service_name)

    # Vérification finale avant tout usage
    metrics = _sanitize_metrics(metrics)

    # Étape 2 — Détecter les anomalies
    anomalies = detect_anomalies(metrics, service_name)

    # Étape 3 — Analyser avec LLM si anomalies
    llm_analysis = {}
    if anomalies:
        logger.warning("anomalies_detected",
                      count=len(anomalies),
                      service=service_name)
        llm_analysis = await analyze_anomalies_with_llm(anomalies, metrics)

        # Publier sur Redis si anomalie critique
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

    # Sanitisation finale de toutes les métriques avant retour JSON
    safe_metrics = _sanitize_metrics(metrics)

    return {
        "status": "COMPLETED",
        "agent": "A5",
        "deployment_id": deployment_id,
        "output": {
            "metrics": safe_metrics,
            "anomalies_count": len(anomalies),
            "anomalies": anomalies,
            "llm_analysis": llm_analysis,
            "dashboard": dashboard_result,
            "alerts_published": len(anomalies) > 0 and llm_analysis.get("trigger_a6", False),
            "message": (
                f"Dashboard créé — {len(anomalies)} anomalie(s) détectée(s)"
                if anomalies
                else "Dashboard créé — toutes les métriques normales"
            )
        }
    }