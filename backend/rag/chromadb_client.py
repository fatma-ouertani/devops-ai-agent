"""
AIDA — ChromaDB Client
Interface avec la base vectorielle pour le RAG.

Corrections appliquées :
- C1 : embedding multilingue paraphrase-multilingual-MiniLM-L12-v2 (50+ langues dont français)
- C5 : seuil de similarité min_relevance dans search_rag (filtre le bruit)
- C8 : hybrid_search_rag = sémantique ChromaDB + BM25 reranking
"""
import asyncio
import uuid as uuid_lib
import structlog

logger = structlog.get_logger()

CHROMA_HOST = "localhost"
CHROMA_PORT = 8001


# ── C1 — Fonction d'embedding multilingue ─────────────────────────────────────
# paraphrase-multilingual-MiniLM-L12-v2 :
#   - 50+ langues dont français, arabe, espagnol, allemand
#   - 384 dimensions, ~470 MB (téléchargé une seule fois)
#   - Beaucoup plus précis que all-MiniLM-L6-v2 (anglais uniquement)
#   - Téléchargé depuis HuggingFace au premier appel, mis en cache localement

_MULTILINGUAL_EF = None


def get_multilingual_ef():
    """Retourne l'embedding function multilingue (singleton, chargé une fois)."""
    global _MULTILINGUAL_EF
    if _MULTILINGUAL_EF is None:
        try:
            from chromadb.utils import embedding_functions
            _MULTILINGUAL_EF = embedding_functions.SentenceTransformerEmbeddingFunction(
                model_name="paraphrase-multilingual-MiniLM-L12-v2"
            )
            logger.info("multilingual_ef_loaded", model="paraphrase-multilingual-MiniLM-L12-v2")
        except Exception as e:
            logger.warning("multilingual_ef_failed", error=str(e),
                           fallback="all-MiniLM-L6-v2 (anglais)")
            _MULTILINGUAL_EF = None
    return _MULTILINGUAL_EF


def _get_client():
    """Retourne un client ChromaDB HTTP."""
    import chromadb
    return chromadb.HttpClient(host=CHROMA_HOST, port=CHROMA_PORT)


def _get_or_create_collection(client, name: str):
    """Récupère ou crée une collection avec l'embedding multilingue."""
    ef = get_multilingual_ef()
    kwargs = {"name": name}
    if ef is not None:
        kwargs["embedding_function"] = ef
    return client.get_or_create_collection(**kwargs)


# ── C5 — search_rag avec seuil de similarité ─────────────────────────────────

async def search_rag(
    collection: str,
    query: str,
    n_results: int = 3,
    min_relevance: float = 0.30,
) -> list:
    """
    Cherche des documents similaires dans ChromaDB.
    C5 : min_relevance filtre les résultats hors-sujet (cosine distance > 0.70 = relevance < 0.30)
    """
    def _search():
        client = _get_client()
        try:
            ef = get_multilingual_ef()
            kwargs = {"name": collection}
            if ef:
                kwargs["embedding_function"] = ef
            coll = client.get_or_create_collection(**kwargs)
            count = coll.count()
            if count == 0:
                return []
            results = coll.query(
                query_texts=[query],
                n_results=min(n_results, count),
                include=["documents", "distances", "metadatas"]
            )
            documents = results.get("documents", [[]])[0]
            distances = results.get("distances", [[]])[0]
            metadatas = results.get("metadatas", [[]])[0]
            items = []
            for doc, dist, meta in zip(documents, distances, metadatas):
                relevance = round(max(0.0, 1.0 - dist), 3)
                if relevance >= min_relevance:
                    items.append({
                        "document": doc,
                        "distance": dist,
                        "relevance": relevance,
                        "metadata": meta or {},
                    })
            return items
        except Exception as e:
            logger.warning("rag_collection_error", collection=collection, error=str(e))
            return []

    try:
        results = await asyncio.get_event_loop().run_in_executor(None, _search)
        logger.info("rag_search_done", collection=collection,
                    query=query[:60], results=len(results))
        return results
    except Exception as e:
        logger.warning("rag_unavailable", error=str(e))
        return []


async def add_to_rag(collection: str, document: str,
                     metadata: dict = None, doc_id: str = None) -> bool:
    """Ajoute un document dans ChromaDB avec embedding multilingue."""
    final_id = doc_id or str(uuid_lib.uuid4())

    def _add():
        client = _get_client()
        try:
            coll = _get_or_create_collection(client, collection)
            coll.upsert(
                ids=[final_id],
                documents=[document],
                metadatas=[{k: v for k, v in (metadata or {}).items()
                            if v is not None}]
            )
            return True
        except Exception as e:
            logger.warning("rag_add_failed", error=str(e))
            return False

    return await asyncio.get_event_loop().run_in_executor(None, _add)


async def delete_collection(collection: str) -> bool:
    """Supprime une collection ChromaDB (utilisé lors du reset pour changer d'embedding)."""
    def _delete():
        client = _get_client()
        try:
            client.delete_collection(name=collection)
            logger.info("collection_deleted", collection=collection)
            return True
        except Exception as e:
            logger.warning("collection_delete_failed", collection=collection, error=str(e))
            return False

    return await asyncio.get_event_loop().run_in_executor(None, _delete)


# ── C8 — Hybrid search : sémantique ChromaDB + BM25 reranking ────────────────

async def hybrid_search_rag(
    collection: str,
    query: str,
    n_results: int = 5,
    min_relevance: float = 0.25,
    semantic_weight: float = 0.65,
    bm25_weight: float = 0.35,
) -> list:
    """
    Recherche hybride : similarité sémantique (vecteurs) + BM25 (lexical).
    Avantage : couvre à la fois la similarité de sens ET les mots exacts.
    Exemple : "OOMKilled" → BM25 matche le mot exact même si embedding est imprécis.

    semantic_weight=0.65, bm25_weight=0.35 → privilégie le sens mais inclut le lexical.
    """
    # 1. Récupérer plus de résultats que nécessaire pour le reranking
    candidates = await search_rag(collection, query, n_results=min(n_results * 4, 20),
                                  min_relevance=min_relevance)
    if not candidates:
        return []

    if len(candidates) == 1:
        return candidates[:n_results]

    # 2. BM25 sur les documents candidats
    try:
        from rank_bm25 import BM25Okapi

        docs = [c["document"] for c in candidates]
        tokenized_docs = [d.lower().split() for d in docs]
        bm25 = BM25Okapi(tokenized_docs)
        tokenized_query = query.lower().split()
        bm25_scores = bm25.get_scores(tokenized_query)

        # Normaliser BM25 [0, max] → [0, 1]
        max_bm25 = max(bm25_scores) if max(bm25_scores) > 0 else 1.0
        bm25_norm = [s / max_bm25 for s in bm25_scores]

        # 3. Score hybride combiné
        for i, candidate in enumerate(candidates):
            semantic_score = candidate["relevance"]
            hybrid_score = semantic_weight * semantic_score + bm25_weight * bm25_norm[i]
            candidate["bm25_score"] = round(bm25_norm[i], 3)
            candidate["hybrid_score"] = round(hybrid_score, 3)

        # 4. Trier par score hybride décroissant
        candidates.sort(key=lambda x: x.get("hybrid_score", 0), reverse=True)
        logger.info("hybrid_search_done", collection=collection,
                    query=query[:60], candidates=len(candidates))

    except ImportError:
        logger.warning("rank_bm25_not_installed", fallback="semantic_only")
        # Fallback : résultats sémantiques uniquement
        for c in candidates:
            c["hybrid_score"] = c["relevance"]

    return candidates[:n_results]
