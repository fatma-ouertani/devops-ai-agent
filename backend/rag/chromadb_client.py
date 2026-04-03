"""
AIDA — ChromaDB Client
Interface avec la base vectorielle pour le RAG.
ChromaDB nouvelle version utilise /api/v2
"""
import httpx
import uuid
import structlog
from backend.config import settings

logger = structlog.get_logger()

# ChromaDB nouvelle version utilise /api/v2
CHROMA_API = "http://{{}CHROMA_HOST}:{{}CHROMA_PORT}/api/v2"


def _chroma_url() -> str:
    return f"http://localhost:8001/api/v2"


CHROMA_BASE = "http://localhost:8001/api/v2/tenants/default_tenant/databases/default_database"


async def search_rag(collection: str, query: str, n_results: int = 3) -> list:
    """Cherche des documents similaires dans ChromaDB v2."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            # Récupérer l'UUID de la collection
            resp = await client.get(
                f"{CHROMA_BASE}/collections/{collection}",
                timeout=5.0
            )
            if resp.status_code != 200:
                return []
            coll_id = resp.json().get("id", collection)

            # Faire la recherche
            resp = await client.post(
                f"{CHROMA_BASE}/collections/{coll_id}/query",
                json={
                    "query_texts": [query],
                    "n_results": n_results,
                    "include": ["documents", "distances"]
                }
            )
            if resp.status_code == 200:
                data = resp.json()
                documents = data.get("documents", [[]])[0]
                distances = data.get("distances", [[]])[0]
                results = []
                for doc, dist in zip(documents, distances):
                    results.append({
                        "document": doc,
                        "distance": dist,
                        "relevance": round(1 - dist, 3)
                    })
                return results
    except Exception as e:
        logger.warning("rag_unavailable", error=str(e))
    return []


async def add_to_rag(collection: str, document: str, metadata: dict = None) -> bool:
    """Ajoute un document dans ChromaDB v2."""
    import uuid as uuid_lib
    doc_id = str(uuid_lib.uuid4())
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            # Créer la collection si elle n'existe pas
            await client.post(
                f"{CHROMA_BASE}/collections",
                json={"name": collection},
                timeout=10.0
            )
            # Récupérer l'UUID
            resp = await client.get(
                f"{CHROMA_BASE}/collections/{collection}",
                timeout=5.0
            )
            if resp.status_code != 200:
                return False
            coll_id = resp.json().get("id", collection)

            # Ajouter le document
            resp = await client.post(
                f"{CHROMA_BASE}/collections/{coll_id}/add",
                json={
                    "ids": [doc_id],
                    "documents": [document],
                    "metadatas": [metadata or {}]
                }
            )
            return resp.status_code == 200
    except Exception as e:
        logger.warning("rag_add_failed", error=str(e))
    return False