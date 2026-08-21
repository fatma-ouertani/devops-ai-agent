"""
AIDA — Hybrid Search (RRF + optional cross-encoder reranker)

Pipeline :
  1. Branche sémantique : ChromaDB multilingual → top-N par similarité cosinus
  2. Branche lexicale   : BM25 sur le corpus en cache → top-N par score TF-IDF
  3. RRF Fusion         : score(d) = Σ 1/(k + rank_i(d)),  k=60 (standard)
  4. Reranker optionnel : cross-encoder BAAI/bge-reranker-v2-m3 sur le top-10 fusionné
  5. Filtrage           : min_relevance=0.35 → "aucune information pertinente" si vide

Usage :
  from backend.rag.hybrid_search import hybrid_search, warm_up_bm25

  # Au démarrage (facultatif mais recommandé pour la performance)
  await warm_up_bm25("aida_knowledge_base")

  # Recherche
  results = await hybrid_search("OOMKilled pod kubernetes", collection="aida_knowledge_base")
"""
import asyncio
import time
import structlog
from typing import Optional

logger = structlog.get_logger()

# ── Configuration ──────────────────────────────────────────────────────────────

RRF_K              = 60       # Constante RRF standard (Cormack et al., 2009)
DEFAULT_MIN_REL    = 0.35     # Seuil sous lequel on dit "aucune info pertinente"
SEMANTIC_FETCH     = 20       # Candidats sémantiques à récupérer avant fusion
BM25_FETCH         = 20       # Candidats BM25 à récupérer avant fusion
RERANKER_TOP_N     = 10       # Top-N envoyé au reranker
FINAL_TOP_K        = 5        # Résultats finaux retournés
RERANKER_MODEL     = "BAAI/bge-reranker-v2-m3"  # Cross-encoder multilingue ~1.1 Go

# ── Cache BM25 par collection ──────────────────────────────────────────────────
# { collection_name: {"bm25": BM25Okapi, "docs": [...], "ids": [...], "built_at": float} }
_BM25_CACHE: dict = {}
_BM25_LOCK = asyncio.Lock()
_BM25_TTL = 3600  # Re-indexer si le cache a plus de 1h

# ── Cache reranker (singleton) ────────────────────────────────────────────────
_RERANKER = None
_RERANKER_AVAILABLE = None  # None = pas encore testé, True/False après premier appel


def _get_reranker():
    """Charge le cross-encoder BAAI/bge-reranker-v2-m3 (singleton, lazy)."""
    global _RERANKER, _RERANKER_AVAILABLE
    if _RERANKER_AVAILABLE is False:
        return None
    if _RERANKER is not None:
        return _RERANKER
    try:
        from sentence_transformers import CrossEncoder
        _RERANKER = CrossEncoder(RERANKER_MODEL, max_length=512)
        _RERANKER_AVAILABLE = True
        logger.info("reranker_loaded", model=RERANKER_MODEL)
        return _RERANKER
    except Exception as e:
        _RERANKER_AVAILABLE = False
        logger.warning("reranker_unavailable", model=RERANKER_MODEL, error=str(e),
                       fallback="RRF score seul")
        return None


# ── BM25 Index ────────────────────────────────────────────────────────────────

async def _build_bm25_index(collection_name: str) -> dict | None:
    """
    Récupère tous les documents de ChromaDB et construit un index BM25.
    Met le résultat en cache (_BM25_CACHE) pour éviter de tout recharger à chaque requête.
    """
    try:
        from rank_bm25 import BM25Okapi
        from backend.rag.chromadb_client import _get_client, get_multilingual_ef

        def _fetch():
            client = _get_client()
            ef = get_multilingual_ef()
            kwargs = {"name": collection_name}
            if ef:
                kwargs["embedding_function"] = ef
            try:
                coll = client.get_collection(**kwargs)
            except Exception:
                coll = client.get_or_create_collection(**kwargs)
            count = coll.count()
            if count == 0:
                return None
            # Récupérer jusqu'à 2000 documents (suffisant pour nos collections)
            result = coll.get(
                limit=2000,
                include=["documents", "metadatas"]
            )
            return result

        raw = await asyncio.get_event_loop().run_in_executor(None, _fetch)
        if not raw or not raw.get("ids"):
            return None

        ids       = raw["ids"]
        docs      = raw.get("documents", []) or []
        metadatas = raw.get("metadatas", []) or []

        # Tokenisation simple (minuscules + split) — suffisant pour BM25
        tokenized = [d.lower().split() for d in docs]
        bm25 = BM25Okapi(tokenized)

        entry = {
            "bm25":       bm25,
            "ids":        ids,
            "docs":       docs,
            "metadatas":  metadatas,
            "tokenized":  tokenized,
            "built_at":   time.time(),
            "count":      len(ids),
        }
        logger.info("bm25_index_built", collection=collection_name, docs=len(ids))
        return entry

    except ImportError:
        logger.warning("rank_bm25_missing")
        return None
    except Exception as e:
        logger.warning("bm25_build_failed", collection=collection_name, error=str(e))
        return None


async def _get_bm25(collection_name: str) -> dict | None:
    """Retourne le cache BM25 pour une collection (reconstruit si expiré)."""
    async with _BM25_LOCK:
        cached = _BM25_CACHE.get(collection_name)
        if cached and (time.time() - cached["built_at"]) < _BM25_TTL:
            return cached
        entry = await _build_bm25_index(collection_name)
        if entry:
            _BM25_CACHE[collection_name] = entry
        return entry


async def warm_up_bm25(collection_name: str) -> int:
    """
    Pré-charge l'index BM25 au démarrage pour éviter la latence sur la première requête.
    Retourne le nombre de documents indexés (0 si échec).
    """
    entry = await _get_bm25(collection_name)
    return entry["count"] if entry else 0


def invalidate_bm25_cache(collection_name: str | None = None) -> None:
    """
    Invalide le cache BM25 (appeler après un re-seed de la collection).
    Si collection_name=None, invalide tout.
    """
    if collection_name:
        _BM25_CACHE.pop(collection_name, None)
    else:
        _BM25_CACHE.clear()
    logger.info("bm25_cache_invalidated", collection=collection_name or "all")


# ── RRF Fusion ────────────────────────────────────────────────────────────────

def _rrf_score(rank: int, k: int = RRF_K) -> float:
    """Formule Reciprocal Rank Fusion : 1 / (k + rank)."""
    return 1.0 / (k + rank)


def _reciprocal_rank_fusion(
    semantic_hits: list,   # [{"id", "document", "metadata", "relevance"}, ...]
    bm25_hits:     list,   # [{"id", "document", "metadata", "bm25_score"}, ...]
    k:             int = RRF_K,
) -> list:
    """
    Fusionne deux listes de résultats via Reciprocal Rank Fusion.
    Retourne une liste triée par score RRF décroissant.
    """
    scores: dict[str, dict] = {}

    # Contribution de la branche sémantique
    for rank, hit in enumerate(semantic_hits, start=1):
        doc_id = hit["id"]
        if doc_id not in scores:
            scores[doc_id] = {
                "id":          doc_id,
                "document":    hit.get("document", ""),
                "metadata":    hit.get("metadata", {}),
                "relevance":   hit.get("relevance", 0.0),
                "bm25_score":  0.0,
                "rrf_score":   0.0,
                "rank_sem":    rank,
                "rank_bm25":   None,
            }
        scores[doc_id]["rrf_score"] += _rrf_score(rank, k)

    # Contribution de la branche lexicale
    for rank, hit in enumerate(bm25_hits, start=1):
        doc_id = hit["id"]
        if doc_id not in scores:
            scores[doc_id] = {
                "id":          doc_id,
                "document":    hit.get("document", ""),
                "metadata":    hit.get("metadata", {}),
                "relevance":   0.0,
                "bm25_score":  hit.get("bm25_score", 0.0),
                "rrf_score":   0.0,
                "rank_sem":    None,
                "rank_bm25":   rank,
            }
        else:
            scores[doc_id]["bm25_score"] = hit.get("bm25_score", 0.0)
            scores[doc_id]["rank_bm25"]  = rank
        scores[doc_id]["rrf_score"] += _rrf_score(rank, k)

    merged = sorted(scores.values(), key=lambda x: x["rrf_score"], reverse=True)
    return merged


# ── Reranking ──────────────────────────────────────────────────────────────────

def _rerank(query: str, candidates: list, top_n: int = RERANKER_TOP_N) -> list:
    """
    Applique le cross-encoder BAAI/bge-reranker-v2-m3 sur les top-N candidats RRF.
    Si le modèle est indisponible, retourne les candidats tels quels.
    """
    if len(candidates) <= 1:
        return candidates

    reranker = _get_reranker()
    if reranker is None:
        # Pas de reranker : on garde le classement RRF, on ajoute reranker_score = rrf_score
        for c in candidates:
            c["reranker_score"] = c["rrf_score"]
        return candidates

    subset = candidates[:top_n]
    pairs  = [(query, c["document"]) for c in subset]

    try:
        raw_scores = reranker.predict(pairs)
        # Normaliser entre 0 et 1 (sigmoid approximation)
        import math
        norm_scores = [1 / (1 + math.exp(-s)) for s in raw_scores]

        for c, score in zip(subset, norm_scores):
            c["reranker_score"] = round(float(score), 4)

        # Trier par reranker_score décroissant
        subset.sort(key=lambda x: x["reranker_score"], reverse=True)
        logger.info("reranker_applied", query=query[:50], top_n=top_n)
        # Les candidats hors top_n n'ont pas été rerankés → leur donner un
        # reranker_score (= rrf_score) pour rester cohérents (sinon KeyError plus loin).
        tail = [{**c, "reranker_score": c.get("rrf_score", 0.0)} for c in candidates[top_n:]]
        return subset + tail

    except Exception as e:
        logger.warning("reranker_failed", error=str(e))
        for c in candidates:
            c["reranker_score"] = c["rrf_score"]
        return candidates


# ── Fonction principale ────────────────────────────────────────────────────────

async def hybrid_search(
    query:          str,
    collection:     str = "aida_knowledge_base",
    top_k:          int = FINAL_TOP_K,
    min_relevance:  float = DEFAULT_MIN_REL,
    use_reranker:   bool = True,
    semantic_fetch: int = SEMANTIC_FETCH,
    bm25_fetch:     int = BM25_FETCH,
) -> list:
    """
    Recherche hybride complète : sémantique + BM25 → RRF → reranker optionnel.

    Retourne une liste de dicts :
    {
        "id":             str,
        "document":       str,
        "metadata":       dict,
        "relevance":      float,   # Score sémantique cosinus
        "bm25_score":     float,   # Score BM25 normalisé
        "rrf_score":      float,   # Score RRF fusionné
        "reranker_score": float,   # Score cross-encoder (ou rrf_score si absent)
        "rank_sem":       int|None,
        "rank_bm25":      int|None,
    }

    Si aucun résultat ne dépasse min_relevance, retourne [] (le caller doit
    afficher "Aucune information pertinente trouvée").
    """
    t0 = time.time()

    # ── 1. Branche sémantique ──────────────────────────────────────────────────
    from backend.rag.chromadb_client import search_rag
    semantic_raw = await search_rag(
        collection=collection,
        query=query,
        n_results=semantic_fetch,
        min_relevance=0.0,     # On ne filtre PAS ici — RRF s'en charge
    )
    # Enrichir avec l'ID ChromaDB (search_rag ne le retourne pas — on l'ajoute)
    # Pour RRF, on utilise le document comme clé d'identité si l'ID manque
    semantic_hits = []
    for i, item in enumerate(semantic_raw):
        doc_id = item.get("metadata", {}).get("chunk_index", "")
        title  = item.get("metadata", {}).get("title", "")
        doc_id = f"sem_{title}_{doc_id}_{i}" if not doc_id else f"sem_{title}_{doc_id}"
        semantic_hits.append({
            "id":        doc_id,
            "document":  item["document"],
            "metadata":  item.get("metadata", {}),
            "relevance": item.get("relevance", 0.0),
        })

    # ── 2. Branche lexicale BM25 ──────────────────────────────────────────────
    bm25_hits = []
    bm25_entry = await _get_bm25(collection)

    if bm25_entry:
        bm25_obj   = bm25_entry["bm25"]
        all_docs   = bm25_entry["docs"]
        all_ids    = bm25_entry["ids"]
        all_metas  = bm25_entry["metadatas"]

        tokenized_query = query.lower().split()
        raw_scores      = bm25_obj.get_scores(tokenized_query)

        # Normaliser BM25 [0, max] → [0, 1]
        max_score = max(raw_scores) if raw_scores.any() and max(raw_scores) > 0 else 1.0
        norm      = [float(s) / max_score for s in raw_scores]

        # Prendre les top bm25_fetch
        ranked_indices = sorted(range(len(norm)), key=lambda i: norm[i], reverse=True)[:bm25_fetch]

        for rank_i, idx in enumerate(ranked_indices):
            if norm[idx] < 0.01:   # Ignorer les scores quasi-nuls
                continue
            title   = (all_metas[idx] or {}).get("title", "")
            chunk_i = (all_metas[idx] or {}).get("chunk_index", str(idx))
            doc_id  = f"sem_{title}_{chunk_i}"   # Même clé que la branche sémantique

            bm25_hits.append({
                "id":         doc_id,
                "document":   all_docs[idx],
                "metadata":   all_metas[idx] or {},
                "bm25_score": round(norm[idx], 4),
            })

    # ── 3. RRF Fusion ─────────────────────────────────────────────────────────
    merged = _reciprocal_rank_fusion(semantic_hits, bm25_hits)

    if not merged:
        logger.info("hybrid_search_empty", collection=collection, query=query[:50])
        return []

    # ── 4. Reranking (optionnel) ──────────────────────────────────────────────
    if use_reranker and len(merged) > 1:
        merged = await asyncio.get_event_loop().run_in_executor(
            None, _rerank, query, merged, RERANKER_TOP_N
        )

    # ── 5. Filtrage min_relevance ──────────────────────────────────────────────
    # On utilise reranker_score si disponible, sinon rrf_score normalisé
    # Normaliser rrf_score max → 1.0 pour comparaison avec min_relevance
    score_field = "reranker_score" if "reranker_score" in merged[0] else "rrf_score"
    max_rrf = max((c.get(score_field, 0) for c in merged), default=0) or 1.0

    final = []
    for c in merged[:top_k * 2]:  # Prendre plus large, filtrer ensuite
        score = c.get(score_field, 0)
        # Si reranker disponible : score en [0,1] directement
        # Si RRF seul : normaliser par rapport au max
        normalized = score if score_field == "reranker_score" else score / max_rrf
        c["final_score"] = round(normalized, 4)
        if normalized >= min_relevance:
            final.append(c)

    elapsed = round(time.time() - t0, 3)
    logger.info(
        "hybrid_search_done",
        collection=collection,
        query=query[:60],
        semantic_hits=len(semantic_hits),
        bm25_hits=len(bm25_hits),
        merged=len(merged),
        final=len(final),
        elapsed_s=elapsed,
        reranker=score_field == "reranker_score",
    )

    return final[:top_k]


# ── Fonction de compatibilité (drop-in pour search_rag) ───────────────────────

async def search_hybrid_compat(
    collection:    str,
    query:         str,
    n_results:     int = 5,
    min_relevance: float = DEFAULT_MIN_REL,
) -> list:
    """
    Interface compatible avec search_rag() — remplace les anciens appels.
    Retourne le même format que search_rag() (clé "document", "relevance", "metadata").
    """
    results = await hybrid_search(
        query=query,
        collection=collection,
        top_k=n_results,
        min_relevance=min_relevance,
    )
    # Normaliser le format de sortie pour compatibilité avec l'ancien code
    compat = []
    for r in results:
        compat.append({
            "document":      r["document"],
            "relevance":     r.get("final_score", r.get("reranker_score", r.get("rrf_score", 0))),
            "metadata":      r.get("metadata", {}),
            "distance":      1.0 - r.get("relevance", 0),
            "hybrid_score":  r.get("rrf_score", 0),
            "bm25_score":    r.get("bm25_score", 0),
            "reranker_score": r.get("reranker_score", 0),
        })
    return compat
