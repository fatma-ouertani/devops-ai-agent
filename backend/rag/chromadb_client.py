"""
AIDA — ChromaDB Client
Interface avec la base vectorielle pour le RAG.
ChromaDB nouvelle version utilise /api/v2
"""
import httpx
import uuid
import structlog
from backend.config import settings
import structlog
import uuid as uuid_lib

logger = structlog.get_logger()

# ChromaDB nouvelle version utilise /api/v2
CHROMA_API = "http://{{}CHROMA_HOST}:{{}CHROMA_PORT}/api/v2"


def _chroma_url() -> str:
    return f"http://localhost:8001/api/v2"


CHROMA_BASE = "http://localhost:8001/api/v2/tenants/default_tenant/databases/default_database"

CHROMA_HOST = "localhost"
CHROMA_PORT = 8001


def _get_client():
    """Retourne un client ChromaDB HTTP."""
    import chromadb
    return chromadb.HttpClient(host=CHROMA_HOST, port=CHROMA_PORT)


async def search_rag(collection: str, query: str, n_results: int = 3) -> list:
    """
    Cherche des documents similaires dans ChromaDB.
    Le client Python gère les embeddings automatiquement.
    """
    import asyncio
    try:
        def _search():
            client = _get_client()
            try:
                coll = client.get_collection(collection)
                results = coll.query(
                    query_texts=[query],
                    n_results=min(n_results, coll.count()),
                    include=["documents", "distances"]
                )
                documents = results.get("documents", [[]])[0]
                distances = results.get("distances", [[]])[0]
                return [
                    {"document": doc, "distance": dist, "relevance": round(1 - dist, 3)}
                    for doc, dist in zip(documents, distances)
                ]
            except Exception as e:
                logger.warning("rag_collection_error",
                               collection=collection, error=str(e))
                return []

        results = await asyncio.get_event_loop().run_in_executor(None, _search)
        logger.info("rag_search_done",
                    collection=collection,
                    query=query[:50],
                    results=len(results))
        return results

    except Exception as e:
        logger.warning("rag_unavailable", error=str(e))
        return []


async def add_to_rag(collection: str, document: str,
                     metadata: dict = None) -> bool:
    """Ajoute un document dans ChromaDB."""
    import asyncio
    doc_id = str(uuid_lib.uuid4())

    def _add():
        client = _get_client()
        try:
            coll = client.get_or_create_collection(collection)
            coll.add(
                ids=[doc_id],
                documents=[document],
                metadatas=[{k: v for k, v in (metadata or {}).items()
                            if v is not None}]
            )
            return True
        except Exception as e:
            logger.warning("rag_add_failed", error=str(e))
            return False

    return await asyncio.get_event_loop().run_in_executor(None, _add)