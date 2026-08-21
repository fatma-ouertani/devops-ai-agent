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


async def execute_fix(incident_data: dict) -> dict:
    """Exécute vraiment la commande kubectl de fix."""
    import subprocess as _sp
    fix_command = incident_data.get("fix_command", "")
    needs_human = incident_data.get("needs_human_approval", True)
    fix_risk = incident_data.get("fix_risk", 1.0)

    if not fix_command:
        return {"executed": False, "reason": "Pas de commande de fix disponible"}

    if needs_human or fix_risk >= 0.7:
        return {"executed": False, "reason": "Approbation humaine requise", "waiting_human": True}

    # Exécution automatique — fix_risk < 0.7
    try:
        logger.info("a7_executing_fix", command=fix_command, fix_risk=fix_risk)
        cmd_parts = fix_command.split()
        result = _sp.run(
            cmd_parts,
            capture_output=True, text=True, timeout=60
        )
        success = result.returncode == 0
        output = result.stdout[:500] if result.stdout else result.stderr[:300]
        logger.info("a7_fix_executed",
                   success=success,
                   command=fix_command,
                   output=output[:100])
        return {
            "executed": True,
            "success": success,
            "command": fix_command,
            "output": output,
            "fix_risk": fix_risk,
        }
    except Exception as e:
        logger.warning("a7_fix_failed", error=str(e))
        return {"executed": False, "reason": str(e)[:100]}


async def run(task: dict) -> dict:
    """
    Point d'entrée de l'Agent A7 Feedback.
    1. Exécute le fix kubectl si fix_risk < 0.7
    2. Sauvegarde dans ChromaDB + PostgreSQL
    """
    params = task.get("params", {})
    incident_data = params.get("incident_data", {})
    deployment_id = task.get("deployment_id", "unknown")

    logger.info("a7_feedback_start",
                deployment_id=deployment_id,
                incident_type=incident_data.get("incident_type", "unknown"),
                fix_risk=incident_data.get("fix_risk", 1.0))

    # Étape 1 — Exécuter le fix si auto-fixable
    fix_result = await execute_fix(incident_data)

    # Étape 2 — Sauvegarder dans RAG et PostgreSQL
    incident_data["auto_resolved"] = fix_result.get("success", False)
    rag_saved = await save_to_rag(incident_data)
    pg_saved = await save_to_postgres(incident_data, deployment_id)

    logger.info("a7_feedback_done",
                fix_executed=fix_result.get("executed", False),
                fix_success=fix_result.get("success", False),
                rag_saved=rag_saved,
                pg_saved=pg_saved)

    return {
        "status": "COMPLETED",
        "agent": "A7",
        "deployment_id": deployment_id,
        "output": {
            "fix_executed": fix_result.get("executed", False),
            "fix_success": fix_result.get("success", False),
            "fix_command": fix_result.get("command", ""),
            "fix_output": fix_result.get("output", ""),
            "waiting_human": fix_result.get("waiting_human", False),
            "rag_updated": rag_saved,
            "postgres_updated": pg_saved,
            "incident_type": incident_data.get("incident_type", "unknown"),
            "message": (
                f"Fix {'exécuté automatiquement' if fix_result.get('success') else 'en attente approbation humaine'} — "
                "Mémoire organisationnelle mise à jour"
            )
        }
    }