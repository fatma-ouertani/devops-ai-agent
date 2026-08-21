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


async def get_episode_count() -> int:
    """Nombre TOTAL d'épisodes en base (non borné par limit) — pour le compteur History."""
    try:
        conn = await _get_connection()
        total = await conn.fetchval("SELECT COUNT(*) FROM aida_memory")
        await conn.close()
        return int(total or 0)
    except Exception as e:
        logger.warning("get_episode_count_failed", error=str(e))
        return 0


async def get_success_rate() -> int:
    """
    Taux de succès GLOBAL (% d'épisodes réussis) sur toute la base PostgreSQL.

    « Réussi » = statut completed/success/deployed/pass/ok (insensible à la casse) —
    aligné sur la logique d'échantillon de main.py. Retourne 0 si table vide / erreur
    (l'appelant applique alors son propre fallback).
    """
    try:
        conn = await _get_connection()
        row = await conn.fetchrow("""
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN LOWER(status) IN
                       ('completed','success','deployed','pass','ok')
                       THEN 1 ELSE 0 END) AS success
            FROM aida_memory
        """)
        await conn.close()
        total = (row["total"] or 0) if row else 0
        success = (row["success"] or 0) if row else 0
        return round(success / total * 100) if total else 0
    except Exception as e:
        logger.warning("get_success_rate_failed", error=str(e))
        return 0


async def get_risk_hours_stats() -> dict:
    """
    Taux d'ÉCHEC par heure de la journée (0-23) sur toute la base PostgreSQL.

    Retourne {heure_int: pourcentage_d_echec_int}. Sert à répondre « quelles sont les
    heures à risque ? ». Même définition d'échec que analyze_patterns (status !=
    'completed'). Dict vide si table vide / erreur → l'appelant applique son fallback.
    """
    try:
        conn = await _get_connection()
        rows = await conn.fetch("""
            SELECT hour_of_day,
                   COUNT(*) AS total,
                   SUM(CASE WHEN status != 'completed' THEN 1 ELSE 0 END) AS failures
            FROM aida_memory
            WHERE hour_of_day IS NOT NULL
            GROUP BY hour_of_day
        """)
        await conn.close()
        stats = {}
        for row in rows:
            total = row["total"] or 0
            failures = row["failures"] or 0
            if total:
                stats[int(row["hour_of_day"])] = round(failures / total * 100)
        return stats
    except Exception as e:
        logger.warning("get_risk_hours_stats_failed", error=str(e))
        return {}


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


# ── Analyse des patterns d'apprentissage ─────────────────────────────────────

async def analyze_patterns() -> dict:
    """
    Analyse la mémoire épisodique pour extraire des patterns d'apprentissage.
    Retourne des insights basés sur les vrais épisodes PostgreSQL.
    """
    conn = await _get_connection()
    try:
        patterns = {}

        # 1. Taux de succès par framework
        rows = await conn.fetch("""
            SELECT framework,
                   COUNT(*) as total,
                   SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) as success,
                   AVG(risk_score) as avg_risk,
                   SUM(incidents_count) as total_incidents
            FROM aida_memory
            WHERE framework IS NOT NULL AND framework != 'unknown'
            GROUP BY framework
            ORDER BY total DESC
        """)
        framework_stats = {}
        for row in rows:
            fw = row['framework']
            total = row['total']
            success = row['success'] or 0
            success_rate = round((success / total) * 100) if total > 0 else 0
            framework_stats[fw] = {
                "total": total,
                "success": success,
                "success_rate": success_rate,
                "avg_risk": round(float(row['avg_risk'] or 0)),
                "incidents": row['total_incidents'] or 0,
                "alert": success_rate < 50 and total >= 3,
            }
        patterns["framework_stats"] = framework_stats

        # 2. Heures risquées (taux d'échec > 40%)
        rows = await conn.fetch("""
            SELECT hour_of_day,
                   COUNT(*) as total,
                   SUM(CASE WHEN status != 'completed' THEN 1 ELSE 0 END) as failures
            FROM aida_memory
            WHERE hour_of_day IS NOT NULL
            GROUP BY hour_of_day
            HAVING COUNT(*) >= 3
            ORDER BY hour_of_day
        """)
        risky_hours = []
        safe_hours = []
        for row in rows:
            hour = row['hour_of_day']
            total = row['total']
            failures = row['failures'] or 0
            failure_rate = (failures / total) * 100
            if failure_rate > 40:
                risky_hours.append({"hour": hour, "failure_rate": round(failure_rate), "total": total})
            elif failure_rate < 15:
                safe_hours.append({"hour": hour, "failure_rate": round(failure_rate), "total": total})
        patterns["risky_hours"] = risky_hours
        patterns["safe_hours"] = safe_hours

        # 3. Stratégies les plus efficaces par framework
        rows = await conn.fetch("""
            SELECT framework, strategy,
                   COUNT(*) as total,
                   SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) as success
            FROM aida_memory
            WHERE framework IS NOT NULL AND framework != 'unknown'
            GROUP BY framework, strategy
            ORDER BY framework, total DESC
        """)
        best_strategies = {}
        for row in rows:
            fw = row['framework']
            if fw not in best_strategies:
                best_strategies[fw] = []
            total = row['total']
            success = row['success'] or 0
            best_strategies[fw].append({
                "strategy": row['strategy'],
                "total": total,
                "success_rate": round((success / total) * 100) if total > 0 else 0,
            })
        patterns["best_strategies"] = best_strategies

        # 4. Tendance récente (7 derniers jours vs avant)
        rows = await conn.fetch("""
            SELECT
                SUM(CASE WHEN timestamp > NOW() - INTERVAL '7 days' THEN 1 ELSE 0 END) as recent,
                SUM(CASE WHEN timestamp > NOW() - INTERVAL '7 days'
                    AND status='completed' THEN 1 ELSE 0 END) as recent_success,
                SUM(CASE WHEN timestamp <= NOW() - INTERVAL '7 days' THEN 1 ELSE 0 END) as older,
                SUM(CASE WHEN timestamp <= NOW() - INTERVAL '7 days'
                    AND status='completed' THEN 1 ELSE 0 END) as older_success
            FROM aida_memory
        """)
        row = rows[0]
        recent = row['recent'] or 0
        recent_success = row['recent_success'] or 0
        older = row['older'] or 0
        older_success = row['older_success'] or 0
        recent_rate = round((recent_success / recent) * 100) if recent > 0 else 0
        older_rate = round((older_success / older) * 100) if older > 0 else 0
        patterns["trend"] = {
            "recent_7d": {"total": recent, "success_rate": recent_rate},
            "before_7d": {"total": older, "success_rate": older_rate},
            "improving": recent_rate >= older_rate,
        }

        # 5. Alerte patterns répétés d'échec (24h)
        rows = await conn.fetch("""
            SELECT framework, strategy, COUNT(*) as consecutive_failures
            FROM aida_memory
            WHERE status = 'failed'
            AND timestamp > NOW() - INTERVAL '24 hours'
            AND framework IS NOT NULL
            AND framework != 'unknown'
            GROUP BY framework, strategy
            HAVING COUNT(*) >= 2
        """)
        failure_alerts = []
        for row in rows:
            failure_alerts.append({
                "framework": row['framework'],
                "strategy": row['strategy'],
                "count": row['consecutive_failures'],
                "message": f"ALERTE: {row['consecutive_failures']} echecs consecutifs avec {row['framework']}/{row['strategy']} dans les dernières 24h",
            })
        patterns["failure_alerts"] = failure_alerts

        return patterns

    finally:
        await conn.close()


async def get_recommendation_for_deployment(
    framework: str,
    hour: int,
    current_strategy: str,
) -> dict:
    """
    Retourne des recommandations basées sur l'historique.
    Appelé avant chaque déploiement pour adapter la stratégie.
    """
    conn = await _get_connection()
    try:
        recommendations = []
        warnings = []

        # 1. Taux de succès du framework
        row = await conn.fetchrow("""
            SELECT COUNT(*) as total,
                   SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) as success,
                   AVG(risk_score) as avg_risk
            FROM aida_memory
            WHERE framework = $1
        """, framework)
        if row and row['total'] >= 3:
            total = row['total']
            success = row['success'] or 0
            success_rate = round((success / total) * 100)
            if success_rate < 50:
                warnings.append(
                    f"ATTENTION: Framework {framework} a un taux de succès historique de seulement "
                    f"{success_rate}% ({success}/{total} déploiements)"
                )
            else:
                recommendations.append(
                    f"OK: Framework {framework} : {success_rate}% de succès sur {total} déploiements passés"
                )

        # 2. Taux d'échec à cette heure (30 derniers jours)
        row = await conn.fetchrow("""
            SELECT COUNT(*) as total,
                   SUM(CASE WHEN status != 'completed' THEN 1 ELSE 0 END) as failures
            FROM aida_memory
            WHERE hour_of_day = $1 AND timestamp > NOW() - INTERVAL '30 days'
        """, hour)
        if row and row['total'] >= 3:
            total = row['total']
            failures = row['failures'] or 0
            failure_rate = round((failures / total) * 100)
            if failure_rate > 40:
                warnings.append(
                    f"ATTENTION: Deploiements a {hour}h ont {failure_rate}% d'échec dans les 30 derniers jours"
                )

        # 3. Meilleure stratégie pour ce framework
        rows = await conn.fetch("""
            SELECT strategy,
                   COUNT(*) as total,
                   SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) as success
            FROM aida_memory
            WHERE framework = $1
            GROUP BY strategy
            ORDER BY (SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END)::float / COUNT(*)) DESC
            LIMIT 1
        """, framework)
        if rows:
            best = rows[0]
            best_total = best['total']
            best_success = best['success'] or 0
            best_rate = round((best_success / best_total) * 100) if best_total > 0 else 0
            if best['strategy'] != current_strategy and best_rate > 70:
                recommendations.append(
                    f"💡 Stratégie {best['strategy']} recommandée pour {framework} "
                    f"({best_rate}% succès historique)"
                )

        return {
            "framework": framework,
            "hour": hour,
            "current_strategy": current_strategy,
            "recommendations": recommendations,
            "warnings": warnings,
            "has_insights": len(recommendations) > 0 or len(warnings) > 0,
        }

    finally:
        await conn.close()