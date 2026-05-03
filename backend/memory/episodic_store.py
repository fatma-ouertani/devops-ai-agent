"""
AIDA Memory — Episodic Store
Sauvegarde chaque déploiement comme un épisode complet dans PostgreSQL.

Un épisode = tout ce qu'AIDA savait et a décidé à un moment précis :
- La requête en langage naturel
- Les scores calculés (risk, cost, compliance, urgency)
- La stratégie choisie et pourquoi
- Le résultat (succès, échec, durée, incidents)

C'est la mémoire à long terme d'AIDA — persistante entre les sessions.
"""
import json
import structlog
from datetime import datetime
from backend.config import settings

logger = structlog.get_logger()

# ── Schéma SQL ────────────────────────────────────────────────────────────────

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS aida_memory (
    id              SERIAL PRIMARY KEY,
    deployment_id   VARCHAR(50) UNIQUE NOT NULL,
    timestamp       TIMESTAMP DEFAULT NOW(),
    
    -- Contexte de la requête
    user_query      TEXT,
    repo_url        TEXT,
    framework       VARCHAR(100),
    language        VARCHAR(50),
    environment     VARCHAR(50),
    
    -- Décision de l'Intent Compiler
    strategy        VARCHAR(50),
    risk_score      INTEGER DEFAULT 0,
    cost_score      INTEGER DEFAULT 0,
    compliance_score INTEGER DEFAULT 0,
    urgency_score   INTEGER DEFAULT 0,
    explanation     TEXT,
    
    -- Résultat du déploiement
    status          VARCHAR(50) DEFAULT 'unknown',
    duration_seconds INTEGER DEFAULT 0,
    incidents_count  INTEGER DEFAULT 0,
    kubectl_applied  BOOLEAN DEFAULT FALSE,
    agents_completed INTEGER DEFAULT 0,
    
    -- Données brutes pour l'archéologie
    full_context    JSONB,
    
    -- Index temporel
    day_of_week     INTEGER,
    hour_of_day     INTEGER
);

CREATE INDEX IF NOT EXISTS idx_aida_memory_timestamp ON aida_memory(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_aida_memory_strategy ON aida_memory(strategy);
CREATE INDEX IF NOT EXISTS idx_aida_memory_framework ON aida_memory(framework);
CREATE INDEX IF NOT EXISTS idx_aida_memory_status ON aida_memory(status);
"""


async def _get_connection():
    """Retourne une connexion PostgreSQL asyncpg."""
    import asyncpg
    # Extraire les paramètres de la database_url
    db_url = settings.database_url
    # Convertir postgresql+asyncpg:// en postgresql://
    db_url = db_url.replace("postgresql+asyncpg://", "postgresql://")
    return await asyncpg.connect(db_url)


async def init_memory_table():
    """Crée la table aida_memory si elle n'existe pas."""
    try:
        conn = await _get_connection()
        await conn.execute(CREATE_TABLE_SQL)
        await conn.close()
        logger.info("memory_table_initialized")
    except Exception as e:
        logger.warning("memory_table_init_failed", error=str(e))


async def save_episode(
    deployment_id: str,
    user_query: str,
    repo_url: str,
    strategy: str,
    scores: dict,
    explanation: str,
    repo_info: dict,
    agent_results: dict,
    status: str = "completed",
    duration_seconds: int = 0,
):
    """
    Sauvegarde un épisode complet dans PostgreSQL.
    Appelé automatiquement après chaque déploiement confirmé.
    """
    try:
        conn = await _get_connection()

        detected = repo_info.get("detected", {})
        now = datetime.now()

        # Calculer les métriques de résultat
        agents_completed = sum(
            1 for r in agent_results.values()
            if r.get("status") == "COMPLETED"
        )
        kubectl_applied = any(
            r.get("output", {}).get("kubectl_applied", False)
            for r in agent_results.values()
        )

        # Contexte complet pour l'archéologie
        full_context = {
            "query": user_query,
            "scores": scores,
            "strategy": strategy,
            "explanation": explanation,
            "repo": detected,
            "agents": {
                agent: {
                    "status": res.get("status"),
                    "output_summary": str(res.get("output", {}).get("message", ""))[:200]
                }
                for agent, res in agent_results.items()
            },
            "timestamp": now.isoformat(),
        }

        await conn.execute("""
            INSERT INTO aida_memory (
                deployment_id, user_query, repo_url,
                framework, language, environment,
                strategy, risk_score, cost_score,
                compliance_score, urgency_score, explanation,
                status, duration_seconds, agents_completed,
                kubectl_applied, full_context,
                day_of_week, hour_of_day
            ) VALUES (
                $1, $2, $3, $4, $5, $6, $7, $8, $9,
                $10, $11, $12, $13, $14, $15, $16, $17, $18, $19
            )
            ON CONFLICT (deployment_id) DO UPDATE SET
                status = EXCLUDED.status,
                duration_seconds = EXCLUDED.duration_seconds,
                agents_completed = EXCLUDED.agents_completed,
                kubectl_applied = EXCLUDED.kubectl_applied,
                full_context = EXCLUDED.full_context
        """,
            deployment_id,
            user_query,
            repo_url or "",
            detected.get("framework", "unknown"),
            detected.get("language", "unknown"),
            detected.get("environment", "staging"),
            strategy,
            scores.get("risk", 0),
            scores.get("cost", 0),
            scores.get("compliance", 0),
            scores.get("urgency", 0),
            explanation,
            status,
            duration_seconds,
            agents_completed,
            kubectl_applied,
            json.dumps(full_context),
            now.weekday(),
            now.hour,
        )

        await conn.close()
        logger.info("episode_saved", deployment_id=deployment_id, strategy=strategy)
        return True

    except Exception as e:
        logger.warning("episode_save_failed", error=str(e))
        return False


async def get_similar_episodes(
    strategy: str = None,
    framework: str = None,
    limit: int = 5
) -> list:
    """
    Récupère les épisodes similaires depuis PostgreSQL.
    Utilisé avant chaque déploiement pour informer l'opérateur.
    """
    try:
        conn = await _get_connection()

        conditions = []
        params = []
        idx = 1

        if strategy:
            conditions.append(f"strategy = ${idx}")
            params.append(strategy)
            idx += 1
        if framework:
            conditions.append(f"framework = ${idx}")
            params.append(framework)
            idx += 1

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(limit)

        rows = await conn.fetch(f"""
            SELECT deployment_id, timestamp, user_query, strategy,
                   risk_score, urgency_score, status, duration_seconds,
                   kubectl_applied, framework, explanation
            FROM aida_memory
            {where}
            ORDER BY timestamp DESC
            LIMIT ${idx}
        """, *params)

        await conn.close()

        return [dict(row) for row in rows]

    except Exception as e:
        logger.warning("get_similar_episodes_failed", error=str(e))
        return []


async def get_episode_by_id(deployment_id: str) -> dict | None:
    """Récupère un épisode complet par son ID — pour l'archéologie."""
    try:
        conn = await _get_connection()
        row = await conn.fetchrow(
            "SELECT * FROM aida_memory WHERE deployment_id = $1",
            deployment_id
        )
        await conn.close()
        if row:
            result = dict(row)
            if result.get("full_context"):
                result["full_context"] = json.loads(result["full_context"])
            return result
    except Exception as e:
        logger.warning("get_episode_failed", error=str(e))
    return None


async def get_monthly_stats(year: int, month: int) -> dict:
    """
    Statistiques du mois pour le rapport narratif mensuel.
    Retourne tout ce qu'il faut pour générer le rapport.
    """
    try:
        conn = await _get_connection()

        rows = await conn.fetch("""
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) as success,
                SUM(CASE WHEN incidents_count > 0 THEN 1 ELSE 0 END) as with_incidents,
                AVG(duration_seconds) as avg_duration,
                MODE() WITHIN GROUP (ORDER BY strategy) as most_used_strategy,
                MODE() WITHIN GROUP (ORDER BY framework) as most_used_framework,
                SUM(CASE WHEN day_of_week = 4 AND hour_of_day >= 17 THEN 1 ELSE 0 END) as friday_deploys
            FROM aida_memory
            WHERE EXTRACT(YEAR FROM timestamp) = $1
            AND EXTRACT(MONTH FROM timestamp) = $2
        """, year, month)

        # Récupérer les épisodes avec incidents pour le rapport
        incident_rows = await conn.fetch("""
            SELECT deployment_id, user_query, strategy, timestamp, explanation
            FROM aida_memory
            WHERE EXTRACT(YEAR FROM timestamp) = $1
            AND EXTRACT(MONTH FROM timestamp) = $2
            AND incidents_count > 0
            ORDER BY timestamp
        """, year, month)

        await conn.close()

        stats = dict(rows[0]) if rows else {}
        stats["incidents"] = [dict(r) for r in incident_rows]
        stats["year"] = year
        stats["month"] = month

        return stats

    except Exception as e:
        logger.warning("monthly_stats_failed", error=str(e))
        return {"year": year, "month": month, "total": 0, "success": 0}