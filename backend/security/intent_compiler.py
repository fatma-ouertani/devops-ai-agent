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
from backend.llm_factory import invoke_json_llm

logger = structlog.get_logger()


# ── Context Scorer ────────────────────────────────────────────────────────────

async def _collect_signals(repo_info: dict = None) -> dict:
    """Collecte les 12 signaux contextuels automatiquement."""
    now = datetime.now()
    signals = {
        "day_of_week": now.weekday(),
        "hour": now.hour,
        "day_name": now.strftime("%A"),
        "error_rate_prod": 0.5,
        "incidents_last_7_days": 0,
        "cloud_budget_percent": 75,
        "audit_in_days": 30,
        "cve_critical_count": 0,
        "has_dockerfile": repo_info.get("detected", {}).get("has_dockerfile", False) if repo_info else False,
        "language": repo_info.get("detected", {}).get("language", "unknown") if repo_info else "unknown",
        "framework": repo_info.get("detected", {}).get("framework", "unknown") if repo_info else "unknown",
        "urgent_keywords_detected": False,
    }

    # Prometheus — error rate réel
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(
                f"{settings.prometheus_url}/api/v1/query",
                params={"query": 'rate(http_requests_total{status=~"5.."}[5m])'}
            )
            if resp.status_code == 200:
                results = resp.json().get("data", {}).get("result", [])
                if results:
                    signals["error_rate_prod"] = float(results[0]["value"][1])
    except Exception:
        pass

    return signals


def _score_risk(signals: dict, raw_query: str) -> int:
    score = 0
    if signals["day_of_week"] == 4:
        score += 40
    elif signals["day_of_week"] in [5, 6]:
        score += 30
    if signals["hour"] >= 17:
        score += 20
    elif signals["hour"] >= 22 or signals["hour"] <= 6:
        score += 30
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

EXPLAINER_SYSTEM = """Tu es un expert DevOps. Tu expliques des décisions de déploiement
de façon claire et concise en français. Réponds toujours en JSON."""

async def _explain_decision(
    strategy: str, scores: dict, signals: dict, raw_query: str
) -> dict:
    """
    qwen3:8b explique la décision via LangChain.
    Le LLM n'a PAS décidé — il explique seulement.
    """
    strategy_descriptions = {
        "ROLLING":      "déploiement progressif pod par pod, zéro downtime",
        "CANARY":       "test sur 5% du trafic d'abord",
        "BLUE_GREEN":   "double environnement, rollback en 2 secondes",
        "DARK_LAUNCH":  "déploiement silencieux, aucun utilisateur exposé",
        "DEFER":        "reporter le déploiement à un moment favorable",
    }

    prompt = f"""Explique cette décision DevOps en 2-3 phrases.

Requête : "{raw_query}"
Stratégie : {strategy} — {strategy_descriptions.get(strategy, "")}
Scores :
- Risque : {scores['risk']}/100 (jour: {signals['day_name']}, heure: {signals['hour']}h)
- Coût : {scores['cost']}/100 (budget: {signals['cloud_budget_percent']}%)
- Conformité : {scores['compliance']}/100 (audit dans {signals['audit_in_days']}j)
- Urgence : {scores['urgency']}/100

JSON attendu :
{{"explanation": "explication courte ici", "alternative": "alternative ou null", "confirmation_required": true}}"""

    fallback_map = {
        "ROLLING":      "Conditions favorables. Déploiement progressif recommandé.",
        "CANARY":       f"Risque modéré ({scores['risk']}/100). Test sur 5% du trafic.",
        "BLUE_GREEN":   f"Urgence détectée. Double environnement pour rollback instantané.",
        "DARK_LAUNCH":  f"Risque élevé ({scores['risk']}/100). Déploiement silencieux.",
        "DEFER":        f"Risque trop élevé ({scores['risk']}/100). Reporter recommandé.",
    }

    result = await invoke_json_llm(
        agent_name="intent_compiler",
        prompt=prompt,
        system_prompt=EXPLAINER_SYSTEM,
        temperature=0.3,
        fallback={
            "explanation": fallback_map.get(strategy, "Stratégie sélectionnée."),
            "alternative": None,
            "confirmation_required": True,
        }
    )

    return {
        "explanation": result.get("explanation", fallback_map.get(strategy, "")),
        "alternative": result.get("alternative"),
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