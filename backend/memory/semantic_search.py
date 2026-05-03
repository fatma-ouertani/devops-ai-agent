"""
AIDA Memory — Semantic Search
Recherche sémantique dans ChromaDB pour retrouver les déploiements similaires.

Principe :
- Chaque conversation est transformée en embedding vectoriel
- La recherche par similarité retrouve les épisodes proches par sens
- "déploie comme pour Dupont" retrouve le déploiement Dupont
  même si les mots exacts sont différents
"""
import structlog
from backend.config import settings
from backend.rag.chromadb_client import get_multilingual_ef

logger = structlog.get_logger()

MEMORY_COLLECTION = "aida_episodic_memory"


async def _get_chroma_client():
    """Retourne un client ChromaDB."""
    import chromadb
    return chromadb.HttpClient(
        host=settings.chroma_host,
        port=settings.chroma_port
    )


async def _get_or_create_collection(client):
    """Récupère ou crée la collection avec embedding multilingue (C1)."""
    ef = get_multilingual_ef()
    kwargs = {
        "name": MEMORY_COLLECTION,
        "metadata": {"description": "AIDA episodic memory — deployment history"},
    }
    if ef is not None:
        kwargs["embedding_function"] = ef

    try:
        return client.get_or_create_collection(**kwargs)
    except Exception as e:
        if "conflict" in str(e).lower() or "already exists" in str(e).lower():
            # Conflit d'embedding : supprimer et recréer avec le bon modèle
            try:
                client.delete_collection(name=MEMORY_COLLECTION)
                logger.info("episodic_memory_reset", reason="embedding_conflict")
                return client.get_or_create_collection(**kwargs)
            except Exception as e2:
                logger.warning("chroma_collection_reset_failed", error=str(e2))
                return None
        logger.warning("chroma_collection_failed", error=str(e))
        return None


def _build_episode_text(
    user_query: str,
    strategy: str,
    framework: str,
    scores: dict,
    explanation: str,
    result_status: str = "completed",
    agent_results: dict = None,
    incident_type: str = "NoIncident",
    duration_seconds: int = 0,
    repo_url: str = "",
) -> str:
    """
    Construit le texte représentatif d'un épisode pour l'embedding.
    Texte riche (~500 chars) pour une recherche sémantique de qualité.
    """
    risk = scores.get("risk", 0)
    urgency = scores.get("urgency", 0)
    compliance = scores.get("compliance", 0)

    # Résumé des agents
    agents_ok = []
    agents_ko = []
    for agent_id, res in (agent_results or {}).items():
        status = res.get("status", "")
        if status == "COMPLETED":
            agents_ok.append(agent_id)
        elif status in ("FAILED", "ERROR", "TIMEOUT"):
            agents_ko.append(agent_id)

    agents_summary = f"{len(agents_ok)} agents complétés"
    if agents_ko:
        agents_summary += f", {len(agents_ko)} en erreur ({', '.join(agents_ko)})"

    incident_note = (
        f"Incident détecté : {incident_type}."
        if incident_type not in ("NoIncident", "None", "", "Unknown")
        else "Aucun incident."
    )

    duration_note = f"Durée : {duration_seconds}s." if duration_seconds > 0 else ""

    return (
        f"Déploiement {framework} avec stratégie {strategy}.\n"
        f"Requête opérateur : {user_query}.\n"
        f"Scores : risque {risk}/100, urgence {urgency}/100, conformité {compliance}/100.\n"
        f"Décision AIDA : {explanation}\n"
        f"Résultat final : {result_status}. {agents_summary}. {duration_note}\n"
        f"{incident_note}"
    )


async def save_to_semantic_memory(
    deployment_id: str,
    user_query: str,
    strategy: str,
    framework: str,
    scores: dict,
    explanation: str,
    repo_url: str = "",
    result_status: str = "completed",
    agent_results: dict = None,
    incident_type: str = "NoIncident",
    duration_seconds: int = 0,
) -> bool:
    """
    Sauvegarde un épisode dans ChromaDB — appelé à la FIN du déploiement
    avec les vraies données (résultat final, incidents, durée, agents).
    Utilise upsert pour écraser l'entrée initiale si elle existe déjà.
    """
    try:
        client = await _get_chroma_client()
        collection = await _get_or_create_collection(client)
        if not collection:
            return False

        episode_text = _build_episode_text(
            user_query=user_query,
            strategy=strategy,
            framework=framework,
            scores=scores,
            explanation=explanation,
            result_status=result_status,
            agent_results=agent_results or {},
            incident_type=incident_type,
            duration_seconds=duration_seconds,
        )

        metadata = {
            "deployment_id": deployment_id,
            "strategy": strategy,
            "framework": framework,
            "risk": scores.get("risk", 0),
            "urgency": scores.get("urgency", 0),
            "result": result_status,
            "repo_url": repo_url or "",
            "incident_type": incident_type or "NoIncident",
        }

        collection.upsert(
            ids=[deployment_id],
            documents=[episode_text],
            metadatas=[metadata]
        )

        logger.info("semantic_memory_saved", deployment_id=deployment_id)
        return True

    except Exception as e:
        logger.warning("semantic_memory_save_failed", error=str(e))
        return False


async def search_similar_deployments(
    query: str,
    n_results: int = 3,
    framework: str = None
) -> list:
    """
    Recherche les déploiements similaires par similarité sémantique.
    
    Exemples de requêtes qui fonctionnent :
    - "déploie comme pour Dupont"
    - "on avait eu un problème le mois dernier"
    - "même chose qu'en janvier"
    - "déploie en urgence comme d'habitude"
    """
    try:
        client = await _get_chroma_client()
        collection = await _get_or_create_collection(client)
        if not collection:
            return []

        # Construire le filtre si framework spécifié
        where = {"framework": framework} if framework else None

        results = collection.query(
            query_texts=[query],
            n_results=min(n_results, 10),
            where=where,
            include=["documents", "metadatas", "distances"]
        )

        if not results or not results.get("ids") or not results["ids"][0]:
            return []

        episodes = []
        for i, doc_id in enumerate(results["ids"][0]):
            distance = results["distances"][0][i] if results.get("distances") else 1.0
            similarity = max(0, 1 - distance)

            episodes.append({
                "deployment_id": doc_id,
                "similarity": round(similarity, 3),
                "text": results["documents"][0][i] if results.get("documents") else "",
                "metadata": results["metadatas"][0][i] if results.get("metadatas") else {},
            })

        # Trier par similarité décroissante
        episodes.sort(key=lambda x: x["similarity"], reverse=True)
        logger.info("semantic_search_done", query=query[:50], results=len(episodes))
        return episodes

    except Exception as e:
        logger.warning("semantic_search_failed", error=str(e))
        return []


async def get_memory_stats() -> dict:
    """Statistiques de la mémoire sémantique."""
    try:
        client = await _get_chroma_client()
        collection = await _get_or_create_collection(client)
        if not collection:
            return {"total": 0, "available": False}

        count = collection.count()
        return {
            "total": count,
            "available": True,
            "collection": MEMORY_COLLECTION
        }
    except Exception as e:
        return {"total": 0, "available": False, "error": str(e)}