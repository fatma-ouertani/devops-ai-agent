"""
AIDA — Intent Compiler
Migré vers LangChain init_chat_model + qwen3:8b.

Sous-composants :
1. Context Scorer  — Python pur, 0 LLM, déterministe
2. Strategy Solver — Python pur, 0 LLM, déterministe
3. Decision Explainer — qwen3:8b via LangChain
"""
import httpx
from datetime import datetime
import structlog
from backend.config import settings


logger = structlog.get_logger()


# ── Context Scorer ────────────────────────────────────────────────────────────

async def _query_prometheus(client: httpx.AsyncClient, query: str) -> list:
    """Exécute une requête PromQL et retourne les résultats."""
    try:
        resp = await client.get(
            f"{settings.prometheus_url}/api/v1/query",
            params={"query": query},
        )
        if resp.status_code == 200:
            return resp.json().get("data", {}).get("result", [])
    except Exception:
        pass
    return []


async def _query_postgres_incidents() -> int:
    """Compte les incidents des 7 derniers jours depuis PostgreSQL."""
    try:
        import asyncpg
        conn = await asyncpg.connect(settings.database_url, timeout=3.0)
        try:
            row = await conn.fetchrow(
                """
                SELECT COUNT(*) AS cnt FROM deployments
                WHERE status = 'FAILED'
                  AND created_at >= NOW() - INTERVAL '7 days'
                """
            )
            return int(row["cnt"]) if row else 0
        finally:
            await conn.close()
    except Exception:
        return 0


async def _collect_signals(repo_info: dict = None) -> dict:
    """Collecte les 12 signaux contextuels automatiquement."""
    now = datetime.now()
    detected = repo_info.get("detected", {}) if repo_info else {}
    signals = {
        "day_of_week": now.weekday(),
        "hour": now.hour,
        "day_name": now.strftime("%A"),
        "error_rate_prod": 0.5,
        "incidents_last_7_days": 0,
        "cloud_budget_percent": 75,
        "audit_in_days": 30,
        "cve_critical_count": 0,
        "has_dockerfile": detected.get("has_dockerfile", False),
        "language": detected.get("language", "unknown"),
        "framework": detected.get("framework", "unknown"),
        "urgent_keywords_detected": False,
    }

    async with httpx.AsyncClient(timeout=2.0) as client:
        # Prometheus — error rate réel (5xx/min)
        results = await _query_prometheus(
            client, 'rate(http_requests_total{status=~"5.."}[5m])'
        )
        if results:
            try:
                signals["error_rate_prod"] = float(results[0]["value"][1])
            except Exception:
                pass

        # Prometheus — alertes actives → proxy pour incidents récents
        alert_results = await _query_prometheus(
            client, 'count(ALERTS{alertstate="firing"}) or vector(0)'
        )
        if alert_results:
            try:
                signals["incidents_last_7_days"] = int(float(alert_results[0]["value"][1]))
            except Exception:
                pass

        # Prometheus — CVE critiques depuis Trivy operator
        cve_results = await _query_prometheus(
            client,
            'sum(trivy_vulnerability_id{severity="CRITICAL"}) or vector(0)'
        )
        if cve_results:
            try:
                signals["cve_critical_count"] = int(float(cve_results[0]["value"][1]))
            except Exception:
                pass

    # PostgreSQL — incidents FAILED sur 7 jours (fallback 0 si indispo)
    if signals["incidents_last_7_days"] == 0:
        signals["incidents_last_7_days"] = await _query_postgres_incidents()

    logger.info("signals_collected",
                error_rate=signals["error_rate_prod"],
                incidents=signals["incidents_last_7_days"],
                cve_critical=signals["cve_critical_count"])

    return signals


def _score_risk(signals: dict, raw_query: str) -> int:
    score = 0
    if signals["day_of_week"] == 4:
        score += 40
    elif signals["day_of_week"] in [5, 6]:
        score += 30
    # Bonus horaire — mutuellement exclusif (pas de double comptage).
    # Heures à risque (mémoire épisodique) prioritaires, puis nuit, puis soir.
    hour = signals["hour"]
    if hour in (0, 10, 12, 16, 21):
        score += 15          # heures à fort taux d'échec
    elif hour >= 22 or hour <= 6:
        score += 30          # nuit (hors heures de bureau)
    elif hour >= 17:
        score += 20          # soirée
    score += min(signals["incidents_last_7_days"] * 5, 20)
    if signals["error_rate_prod"] > 5.0:
        score += 25
    elif signals["error_rate_prod"] > 2.0:
        score += 15
    return min(score, 100)


def _score_cost(signals: dict) -> int:
    budget = signals["cloud_budget_percent"]
    if budget < 15: return 90
    elif budget < 30: return 60
    elif budget < 50: return 35
    return 15


def _score_compliance(signals: dict) -> int:
    score = 0
    audit_days = signals["audit_in_days"]
    if audit_days <= 3: score += 80
    elif audit_days <= 7: score += 60
    elif audit_days <= 14: score += 30
    score += min(signals["cve_critical_count"] * 20, 40)
    return min(score, 100)


def _score_urgency(signals: dict, raw_query: str) -> int:
    urgent_keywords = [
        # Anglais
        "urgent", "asap", "immediately", "emergency", "critical",
        "prod down", "production down", "down",
        # Français
        "urgence", "urgent", "urgemment", "immédiatement",
        "en urgence", "critique", "client attend", "bloqué",
        "panne", "incident", "bug critique", "production cassée",
        "ça ne marche plus", "ne fonctionne plus", "crashe",
    ]
    query_lower = raw_query.lower()
    if any(kw in query_lower for kw in urgent_keywords):
        signals["urgent_keywords_detected"] = True
        return 85
    return 15

# ── Strategy Solver ───────────────────────────────────────────────────────────

def _choose_strategy(risk: int, cost: int, compliance: int, urgency: int) -> str:
    """Matrice de décision — Python pur, zéro LLM."""
    if risk >= 85 and urgency < 50:
        return "DEFER"
    if risk >= 70 and cost >= 70:
        return "DARK_LAUNCH"
    if risk >= 70 and compliance >= 60:
        return "DARK_LAUNCH"
    if urgency >= 70:
        return "BLUE_GREEN"
    if risk >= 40:
        return "CANARY"
    return "ROLLING"


# ── Decision Explainer — qwen3:8b via LangChain ───────────────────────────────

async def _explain_decision(
    strategy: str, scores: dict, signals: dict, _raw_query: str
) -> dict:
    """
    Génère une explication déterministe basée uniquement sur les scores réels.
    Pas de LLM — élimine les hallucinations (contextes inventés, urgences fictives).
    """
    risk = scores.get("risk", 0)
    cost = scores.get("cost", 0)
    urgency = scores.get("urgency", 0)
    hour = signals.get("hour", 12)
    day = signals.get("day_name", "")

    time_note = ""
    if signals.get("day_of_week") in (4, 5):  # vendredi/samedi
        time_note = f" Attention : déploiement {day} à {hour}h."
    elif hour >= 18 or hour < 7:
        time_note = f" Heure non standard ({hour}h)."

    alt_map = {
        "ROLLING":     "CANARY si trafic important",
        "CANARY":      "BLUE_GREEN pour rollback instantané",
        "BLUE_GREEN":  "ROLLING si infrastructure limitée",
        "DARK_LAUNCH": "CANARY une fois le risque réduit",
        "DEFER":       "Réessayer après correction des problèmes",
    }

    explanations = {
        "ROLLING":     f"Conditions stables (risque {risk}/100, coût {cost}/100). Déploiement progressif pod par pod sans interruption.",
        "CANARY":      f"Risque modéré ({risk}/100). Test sur 5% du trafic avant promotion complète.{time_note}",
        "BLUE_GREEN":  f"Urgence détectée ({urgency}/100) ou risque élevé ({risk}/100). Double environnement, rollback en 2 secondes.{time_note}",
        "DARK_LAUNCH": f"Risque élevé ({risk}/100). Déploiement silencieux — aucun utilisateur exposé jusqu'à validation manuelle.",
        "DEFER":       f"Risque trop élevé ({risk}/100) ou budget dépassé ({cost}/100). Reporter à un moment plus favorable.",
    }

    return {
        "explanation": explanations.get(strategy, f"Stratégie {strategy} sélectionnée (risque {risk}/100)."),
        "alternative": alt_map.get(strategy),
        "confirmation_required": True,
    }


# ── Point d'entrée principal ──────────────────────────────────────────────────

async def compile_intent(raw_query: str, repo_info: dict = None) -> dict:
    """Fonction principale de l'Intent Compiler."""
    logger.info("intent_compiler_start", query=raw_query[:50])

    signals = await _collect_signals(repo_info)

    scores = {
        "risk":       _score_risk(signals, raw_query),
        "cost":       _score_cost(signals),
        "compliance": _score_compliance(signals),
        "urgency":    _score_urgency(signals, raw_query),
    }

    logger.info("intent_scores", **scores)

    strategy = _choose_strategy(
        scores["risk"], scores["cost"],
        scores["compliance"], scores["urgency"]
    )

    logger.info("intent_strategy", strategy=strategy)

    explanation_data = await _explain_decision(strategy, scores, signals, raw_query)

    return {
        "strategy": strategy,
        "scores": scores,
        "signals": {
            "day": signals["day_name"],
            "hour": signals["hour"],
            "budget_percent": signals["cloud_budget_percent"],
            "audit_in_days": signals["audit_in_days"],
            "language": signals["language"],
            "framework": signals["framework"],
        },
        **explanation_data
    }