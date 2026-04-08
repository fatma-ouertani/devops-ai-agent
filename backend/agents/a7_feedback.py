"""
AIDA — Agent A7 Feedback Loop
Enrichit la mémoire organisationnelle après chaque incident résolu.

LLM utilisé : gemma3:4b (léger, tâche simple)
Pourquoi : la tâche est de formater et sauvegarder — pas besoin
d'un modèle puissant.

Deux actions :
1. Sauvegarde dans ChromaDB incidents_history — A6 trouve ce fix demain
2. Mise à jour PostgreSQL org_patterns — le Context Scorer s'en souvient
"""
import json
import structlog
from datetime import datetime
from backend.rag.chromadb_client import add_to_rag
from backend.config import settings

logger = structlog.get_logger()


async def save_to_rag(incident_data: dict) -> bool:
    """
    Sauvegarde un incident résolu dans ChromaDB incidents_history.
    La prochaine fois qu'un incident similaire arrive, A6 trouvera ce fix.
    """
    incident_type = incident_data.get("incident_type", "Unknown")
    service = incident_data.get("service", "unknown")
    fix = incident_data.get("fix", "")
    command = incident_data.get("command", "")
    root_cause = incident_data.get("root_cause", "")

    document = f"""Incident résolu — {incident_type} sur {service}
Date: {datetime.now().strftime('%Y-%m-%d')}
Cause racine: {root_cause}
Fix appliqué: {fix}
Commande: {command}
Résultat: Résolu automatiquement par AIDA A6
Leçon: Pattern mémorisé pour les prochains incidents similaires"""

    metadata = {
        "type": incident_type,
        "service": service,
        "auto_fixed": True,
        "date": datetime.now().isoformat(),
        "source": "aida-a7-feedback"
    }

    success = await add_to_rag(
        collection="incidents_history",
        document=document,
        metadata=metadata
    )

    if success:
        logger.info("a7_rag_updated",
                    incident_type=incident_type,
                    service=service)
    else:
        logger.warning("a7_rag_update_failed",
                       incident_type=incident_type)

    return success


async def save_to_postgres(incident_data: dict, deployment_id: str) -> bool:
    """Sauvegarde dans PostgreSQL — adapté à la vraie structure de la table."""
    try:
        import asyncpg
        conn = await asyncpg.connect(
            f"postgresql://{settings.postgres_user}:{settings.postgres_password}"
            f"@{settings.postgres_host}:{settings.postgres_port}/{settings.postgres_db}"
        )

        await conn.execute("""
            INSERT INTO incidents (
                app_name, alert_name, severity,
                root_cause, fix_applied, auto_resolved, metadata
            ) VALUES ($1, $2, $3, $4, $5, $6, $7)
        """,
            incident_data.get("service", "unknown"),
            incident_data.get("incident_type", "Unknown"),
            incident_data.get("severity", "medium"),
            incident_data.get("root_cause", ""),
            incident_data.get("fix", ""),
            not incident_data.get("needs_human", False),
            json.dumps({"deployment_id": deployment_id, "command": incident_data.get("command", "")})
        )

        # Mettre à jour org_patterns
        pattern_key = f"incident_{incident_data.get('incident_type', 'unknown').lower()}"
        await conn.execute("""
            INSERT INTO org_patterns (pattern_type, key, value, confidence, observation_count)
            VALUES ('incident_pattern', $1, $2, 0.7, 1)
            ON CONFLICT (key) DO UPDATE SET
                observation_count = org_patterns.observation_count + 1,
                confidence = LEAST(org_patterns.confidence + 0.05, 1.0),
                last_seen = NOW()
        """,
            pattern_key,
            json.dumps({
                "type": incident_data.get("incident_type"),
                "service": incident_data.get("service"),
                "fix": incident_data.get("fix", "")[:200]
            })
        )

        await conn.close()
        logger.info("a7_postgres_updated", pattern_key=pattern_key)
        return True

    except Exception as e:
        logger.warning("a7_postgres_failed", error=str(e))
        return False


async def run(task: dict) -> dict:
    """
    Point d'entrée de l'Agent A7 Feedback.
    Appelé après chaque fix réussi par A6.
    """
    params = task.get("params", {})
    incident_data = params.get("incident_data", {})
    deployment_id = task.get("deployment_id", "unknown")

    logger.info("a7_feedback_start",
                deployment_id=deployment_id,
                incident_type=incident_data.get("incident_type", "unknown"))

    # Sauvegarder dans le RAG
    rag_saved = await save_to_rag(incident_data)

    # Sauvegarder dans PostgreSQL
    pg_saved = await save_to_postgres(incident_data, deployment_id)

    logger.info("a7_feedback_done",
                rag_saved=rag_saved,
                pg_saved=pg_saved)

    return {
        "status": "COMPLETED",
        "agent": "A7",
        "deployment_id": deployment_id,
        "output": {
            "rag_updated": rag_saved,
            "postgres_updated": pg_saved,
            "incident_type": incident_data.get("incident_type", "unknown"),
            "message": (
                "Mémoire organisationnelle mise à jour — "
                "AIDA sera plus intelligent pour ce type d'incident"
            )
        }
    }