# AIDA — Architecture RAG Hybride

## Pipeline complet

```
 User question
       |
       v
 ┌─────────────────────────────────────────────────────────────────┐
 │  /api/v1/conversation                                           │
 │                                                                 │
 │  1. Charger historique ─── PostgreSQL (aida_conversations)      │
 │                       └── Redis TTL 24h (fallback)              │
 └──────────────────┬──────────────────────────────────────────────┘
                    │
         asyncio.gather() — 3 taches paralleles
                    │
       ┌────────────┼────────────────┐
       v            v                v
 PostgreSQL   PostgreSQL      RRF Hybrid Search
 episodes     stats mois    (backend/rag/hybrid_search.py)
                                     │
                    ┌────────────────┘
                    │
                    v
 ┌──────────────────────────────────────────────────────────────┐
 │  hybrid_search()                                             │
 │                                                              │
 │  A. Recherche semantique ─── ChromaDB HTTP (:8001)           │
 │     paraphrase-multilingual-MiniLM-L12-v2 (384 dims)         │
 │     --> hits_semantic [{doc, distance, relevance}]           │
 │                                                              │
 │  B. Recherche BM25 (lexicale) ─── rank_bm25.BM25Okapi        │
 │     Indexed in-memory, cache TTL 1h par collection           │
 │     Tokenisation lowercase, whitespace                        │
 │     --> hits_bm25 [{doc, bm25_score}]                        │
 │                                                              │
 │  C. RRF — Reciprocal Rank Fusion                             │
 │     score(d) = 1/(k + rank_semantic) + 1/(k + rank_bm25)     │
 │     k = 60  (Cormack et al., 2009)                           │
 │     --> candidates ranked by rrf_score                       │
 │                                                              │
 │  D. Reranker (optionnel)                                     │
 │     BAAI/bge-reranker-v2-m3  (~1.1 GB, multilingue)          │
 │     CrossEncoder.predict() -> sigmoid -> [0,1]               │
 │     Skipped si modele absent (graceful fallback)             │
 │                                                              │
 │  E. Filtre min_relevance >= 0.35                             │
 │     Retourne top_k resultats avec rrf_score >= seuil         │
 └──────────────────────────────────────────────────────────────┘
                    │
                    v
 ┌──────────────────────────────────────────────────────────────┐
 │  _smart_answer() — moteur de reponse instant (sans LLM)      │
 │                                                              │
 │  Inputs :                                                    │
 │    episodes    — historique PostgreSQL (aida_memory)         │
 │    stats       — statistiques du mois                        │
 │    kb_results  — chunks RAG hybrides (aida_knowledge_base)   │
 │    history     — derniers tours de conversation              │
 │                                                              │
 │  Logique de routing (ordre de priorite) :                    │
 │    1. Question incidents ?  --> episodes avec incidents       │
 │    2. Bilan / stats ?       --> stats mensuelles             │
 │    3. Strategie specifique? --> recherche semantique RAG      │
 │    4. Dernier deploiement ? --> episodes triés DESC          │
 │    5. Defaut                --> synthese episodes + RAG      │
 │                                                              │
 │  Fallback si kb_results == [] ET episodes == [] :            │
 │    "Aucune information pertinente trouvee..."                 │
 └──────────────────────────────────────────────────────────────┘
                    │
                    v
 ┌──────────────────────────────────────────────────────────────┐
 │  Persistance historique                                      │
 │    PostgreSQL  aida_conversations (session_id, role, content) │
 │    Redis       conv:{session_id} TTL 86400s (fallback)        │
 └──────────────────────────────────────────────────────────────┘
                    |
                    v
              Response JSON
              { answer, key_insight, confidence, source,
                rag_docs, episodes_count }
```

## Collections ChromaDB

| Collection             | Contenu                          | Chunks | Embedding              |
|------------------------|----------------------------------|--------|------------------------|
| `aida_knowledge_base`  | Docs stratégies (74 KB)          | ~74    | multilingual-MiniLM    |
| `incidents_history`    | Fiches incidents Kubernetes       | ~53    | multilingual-MiniLM    |
| `aida_episodic_memory` | Mémoire sémantique déploiements   | N      | multilingual-MiniLM    |

## Modèles

| Modèle | Usage | Taille |
|--------|-------|--------|
| `paraphrase-multilingual-MiniLM-L12-v2` | Embedding vectoriel (50+ langues) | ~470 MB |
| `BAAI/bge-reranker-v2-m3` | Reranker cross-encoder (optionnel) | ~1.1 GB |

## Paramètres clés

| Paramètre | Valeur | Raison |
|-----------|--------|--------|
| `chunk_size` | 400 chars | Fenêtre optimale pour MiniLM-L12 |
| `overlap` | 80 chars | Contexte entre chunks (~20%) |
| `min_relevance` | 0.35 | Filtre bruit sous-seuil |
| `k` (RRF) | 60 | Valeur standard Cormack 2009 |
| `top_k` | 5 | Résultats finaux retournés |
| `history_limit` | 10 | Messages chargés depuis PostgreSQL |

## Tables PostgreSQL

```sql
-- Mémoire épisodique déploiements
aida_memory (deployment_id, user_query, strategy, risk_score,
             urgency_score, explanation, status, ...)

-- Historique conversationnel par session
aida_conversations (session_id, user_id, role, content, created_at, metadata)
```

## Fichiers source

```
backend/
  rag/
    chromadb_client.py     — client ChromaDB + search_rag() + multilingual EF
    hybrid_search.py       — hybrid_search() : RRF + BM25 + reranker
  memory/
    episodic_store.py      — PostgreSQL aida_memory CRUD
    conversation_store.py  — PostgreSQL aida_conversations CRUD
    semantic_search.py     — ChromaDB aida_episodic_memory
  scripts/
    seed_knowledge_base.py — chunking + upsert collections
    test_rag.py            — suite de tests (T1-T9)
    migrations/
      001_create_aida_conversations.sql
  main.py                  — /api/v1/conversation endpoint
```
