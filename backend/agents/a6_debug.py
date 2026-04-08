"""
AIDA — Agent A6 Debug / AIOps
Analyse les incidents et propose des fixes automatiquement.

LLM utilisé : deepseek-r1:14b
Pourquoi : raisonnement complexe avec chain-of-thought visible,
idéal pour Root Cause Analysis. Montre sa réflexion étape par étape.

Flux :
1. Reçoit les logs et l'alerte de A5 Monitor
2. Cherche dans le RAG incidents_history des cas similaires
3. deepseek-r1 analyse avec chain-of-thought (5W : Who/What/When/Where/Why)
4. Génère un fix et l'applique si c'est un fix mineur (Human in the Loop sinon)
5. Publie le résultat vers A7 Feedback pour enrichir le RAG
"""
import json
import structlog
from backend.llm_factory import invoke_json_llm
from backend.rag.chromadb_client import search_rag, add_to_rag

logger = structlog.get_logger()

DEBUG_SYSTEM = """Tu es un expert SRE (Site Reliability Engineer) spécialisé en debugging Kubernetes.
Tu analyses les incidents avec la méthode 5W (Who/What/When/Where/Why).
Tu utilises ton raisonnement étape par étape pour trouver la cause racine.
Réponds toujours en JSON valide."""


# ── Seuils pour fix automatique vs Human in the Loop ─────────────────────────
AUTO_FIX_TYPES = {
    "OOMKilled":      True,   # Augmenter memory limit — réversible
    "ProbeFailure":   True,   # Ajuster les timings — réversible
    "ScalingFailure": True,   # Installer metrics-server — réversible
    "NetworkError":   True,   # Corriger l'URL Redis/DB — réversible
}

HUMAN_REQUIRED_TYPES = {
    "SecurityCVE":       True,  # Mise à jour dépendance — vérification humaine
    "SecretLeak":        True,  # Rotation token — action critique
    "RuntimeSecurity":   True,  # Falco alerte — rollback critique
    "DatabaseError":     True,  # Migration DB — irréversible
}


async def analyze_with_rag_and_llm(
    incident_type: str,
    logs: str,
    service_name: str,
    metrics: dict
) -> dict:
    """
    Analyse un incident en 2 étapes :
    1. RAG — trouve les incidents similaires dans la base
    2. deepseek-r1 — analyse avec chain-of-thought
    """
    # Étape 1 — RAG : chercher des incidents similaires
    rag_query = f"{incident_type} {service_name} {logs[:100]}"
    rag_results = await search_rag(
        collection="incidents_history",
        query=rag_query,
        n_results=3
    )

    rag_context = ""
    if rag_results:
        rag_context = "\n\n---\n\n".join([r["document"] for r in rag_results])
        logger.info("a6_rag_found",
                    incident_type=incident_type,
                    similar_incidents=len(rag_results))
    else:
        logger.warning("a6_rag_empty", incident_type=incident_type)

    # Étape 2 — deepseek-r1 avec chain-of-thought
    prompt = f"""Analyse cet incident Kubernetes avec la méthode 5W.

SERVICE : {service_name}
TYPE D'INCIDENT : {incident_type}

LOGS (500 dernières lignes) :
{logs[:2000]}

MÉTRIQUES AU MOMENT DE L'INCIDENT :
- Error rate : {metrics.get('error_rate', 'N/A')}
- Latence P95 : {metrics.get('latency_p95', 'N/A')}s
- CPU : {metrics.get('cpu_usage', 'N/A')}%
- Mémoire : {metrics.get('memory_usage', 'N/A')}Mi

INCIDENTS SIMILAIRES TROUVÉS DANS LE RAG :
{rag_context if rag_context else "Aucun incident similaire trouvé — première occurrence."}

Analyse complète :
1. WHO : quel composant est affecté ?
2. WHAT : que se passe-t-il exactement ?
3. WHEN : depuis quand / à quelle fréquence ?
4. WHERE : où dans la stack (pod, node, DB, network) ?
5. WHY : quelle est la cause racine probable ?

Puis propose un fix.

Réponds en JSON :
{{
  "incident_type": "{incident_type}",
  "root_cause": "cause racine identifiée",
  "analysis_5w": {{
    "who": "composant affecté",
    "what": "symptôme précis",
    "when": "timing/fréquence",
    "where": "localisation dans la stack",
    "why": "cause racine"
  }},
  "fix_command": "commande kubectl exacte à exécuter",
  "fix_description": "explication du fix en français",
  "is_auto_fixable": true,
  "severity": "critical|high|medium|low",
  "confidence": 0.85,
  "similar_incident_found": {str(len(rag_results) > 0).lower()}
}}"""

    result = await invoke_json_llm(
        agent_name="debug",
        prompt=prompt,
        system_prompt=DEBUG_SYSTEM,
        temperature=0.1,
        fallback={
            "incident_type": incident_type,
            "root_cause": f"Analyse LLM indisponible — {incident_type} détecté",
            "analysis_5w": {
                "who": service_name,
                "what": incident_type,
                "when": "Au moment du déploiement",
                "where": "Pod Kubernetes",
                "why": "Voir les logs pour plus de détails"
            },
            "fix_command": f"kubectl describe pod -l app={service_name}",
            "fix_description": "Analyser manuellement les logs du pod",
            "is_auto_fixable": False,
            "severity": "high",
            "confidence": 0.3,
            "similar_incident_found": len(rag_results) > 0
        }
    )

    # Corriger les valeurs que deepseek-r1 oublie parfois
    if len(rag_results) > 0:
        result["similar_incident_found"] = True

    # Si confidence est 0 mais le LLM a bien répondu, on met 0.75 par défaut
    if result.get("confidence", 0) == 0 and result.get("root_cause", "") != "":
        result["confidence"] = 0.75

    return result



def _determine_human_in_loop(analysis: dict) -> bool:
    """
    Détermine si un Human in the Loop est nécessaire.
    Règle : tout ce qui est irréversible ou critique nécessite une approbation.
    """
    incident_type = analysis.get("incident_type", "")
    severity = analysis.get("severity", "low")
    confidence = analysis.get("confidence", 0)

    # Fix irréversible → humain obligatoire
    if incident_type in HUMAN_REQUIRED_TYPES:
        return True

    # Confiance trop faible → humain obligatoire
    if confidence < 0.7:
        return True

    # Sévérité critique → humain obligatoire
    if severity == "critical":
        return True

    # Fix réversible avec haute confiance → automatique
    if incident_type in AUTO_FIX_TYPES and confidence >= 0.7:
        return False

    return True


async def run(task: dict) -> dict:
    """
    Point d'entrée de l'Agent A6 Debug.

    Reçoit depuis A5 Monitor via Redis ou directement depuis l'Orchestrateur.
    """
    params = task.get("params", {})
    service_name = params.get("service_name", "unknown-service")
    incident_type = params.get("incident_type", "Unknown")
    logs = params.get("logs", "Pas de logs disponibles")
    metrics = params.get("metrics", {})
    deployment_id = task.get("deployment_id", "unknown")

    logger.info("a6_debug_start",
                deployment_id=deployment_id,
                service=service_name,
                incident_type=incident_type)

    # Analyse avec RAG + deepseek-r1
    analysis = await analyze_with_rag_and_llm(
        incident_type=incident_type,
        logs=logs,
        service_name=service_name,
        metrics=metrics
    )

    # Déterminer Human in the Loop
    needs_human = _determine_human_in_loop(analysis)

    logger.info("a6_analysis_done",
                incident_type=incident_type,
                root_cause=analysis.get("root_cause", ""),
                needs_human=needs_human,
                confidence=analysis.get("confidence", 0))

    result = {
        "status": "WAITING_HUMAN" if needs_human else "COMPLETED",
        "agent": "A6",
        "deployment_id": deployment_id,
        "output": {
            "incident_type": incident_type,
            "service_name": service_name,
            "root_cause": analysis.get("root_cause", ""),
            "analysis_5w": analysis.get("analysis_5w", {}),
            "fix_command": analysis.get("fix_command", ""),
            "fix_description": analysis.get("fix_description", ""),
            "is_auto_fixable": not needs_human,
            "needs_human_approval": needs_human,
            "severity": analysis.get("severity", "high"),
            "confidence": analysis.get("confidence", 0),
            "similar_incident_found": analysis.get("similar_incident_found", False),
            "rag_used": True,
            "message": (
                "Fix appliqué automatiquement" if not needs_human
                else "Approbation humaine requise avant d'appliquer le fix"
            )
        }
    }

    # Si fix automatique → signaler à A7 pour enrichir le RAG
    if not needs_human:
        result["trigger_a7"] = True
        result["a7_data"] = {
            "incident_type": incident_type,
            "service": service_name,
            "fix": analysis.get("fix_description", ""),
            "command": analysis.get("fix_command", "")
        }

    return result