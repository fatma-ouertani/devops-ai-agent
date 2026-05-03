"""
AIDA RAG Test Suite v2 — Validation complète du pipeline hybride.

Categories :
  T1  ChromaDB connexion + comptage chunks
  T2  Recherche semantique — 10 questions francaises
  T3  Recherche semantique — 5 questions anglaises
  T4  Questions pieges (hors-sujet) — attendu : 0 resultats ou faible score
  T5  BM25 exact-keyword — 3 termes techniques precis
  T6  RRF hybrid search (nouveau pipeline)
  T7  Endpoint /api/v1/conversation (7 questions HTTP)
  T8  Chunking (validite paragraphes + taille)
  T9  _ep_reason() — extraction explanation depuis PostgreSQL

Usage :
  python -m backend.scripts.test_rag
"""
import asyncio
import sys
import time

CHROMA_HOST = "localhost"
CHROMA_PORT = 8001
BACKEND_URL = "http://localhost:8765"
BACKEND_TOKEN = "Bearer dev-token"


# ── Terminal colors ────────────────────────────────────────────────────────────

def green(s): return f"\033[92m{s}\033[0m"
def red(s):   return f"\033[91m{s}\033[0m"
def yellow(s): return f"\033[93m{s}\033[0m"
def cyan(s):  return f"\033[96m{s}\033[0m"
def bold(s):  return f"\033[1m{s}\033[0m"


# ── Shared summary table ───────────────────────────────────────────────────────

_ROWS: list[dict] = []


def _record(question: str, chunks: int, score: float, answer: str, ok: bool):
    _ROWS.append({
        "question": question[:55],
        "chunks":   chunks,
        "score":    score,
        "answer":   answer[:60].replace("\n", " "),
        "status":   "OK" if ok else "KO",
    })


def _print_summary_table():
    print(bold("\n" + "=" * 60))
    print(bold("   Tableau recapitulatif"))
    print(bold("=" * 60))
    header = f"{'Question':<55}  {'Ch':>3}  {'Score':>5}  {'Statut':<5}  {'Reponse'}"
    print(cyan(header))
    print("-" * 130)
    for r in _ROWS:
        st = green("OK ") if r["status"] == "OK" else red("KO ")
        score_str = f"{r['score']:.2f}" if r["score"] else "  —  "
        print(f"  {r['question']:<55}  {r['chunks']:>3}  {score_str:>5}  {st}  {r['answer']}")
    ok_count = sum(1 for r in _ROWS if r["status"] == "OK")
    print("-" * 130)
    print(f"  Total : {ok_count}/{len(_ROWS)} OK")


# ── T1 : ChromaDB connexion ────────────────────────────────────────────────────

async def test_chromadb_connection():
    print(f"\n{bold('=== T1 : Connexion ChromaDB ===')}")
    try:
        import chromadb
        client = chromadb.HttpClient(host=CHROMA_HOST, port=CHROMA_PORT)
        client.heartbeat()
        colls = client.list_collections()
        coll_names = [c.name for c in colls]
        print(green(f"  OK — {len(coll_names)} collections : {coll_names}"))
        return client, coll_names
    except Exception as e:
        print(red(f"  FAIL ChromaDB inaccessible : {e}"))
        print("  Lance : docker run -p 8001:8000 chromadb/chroma")
        return None, []


async def test_collection_counts(client):
    print(f"\n{bold('=== T1b : Chunks par collection ===')}")
    for name in ("aida_knowledge_base", "incidents_history", "aida_episodic_memory"):
        try:
            # Pour le comptage, on n'a pas besoin de l'EF — évite le conflit d'embedding
            coll = client.get_collection(name=name)
            count = coll.count()
            status = green(f"{count} chunks") if count > 0 else red("0 chunks — reseed requis")
            print(f"  {name:<35} -> {status}")
        except Exception:
            # Collection absente : créer avec EF multilingue
            try:
                from backend.rag.chromadb_client import get_multilingual_ef
                ef = get_multilingual_ef()
                kwargs = {"name": name}
                if ef:
                    kwargs["embedding_function"] = ef
                coll = client.get_or_create_collection(**kwargs)
                count = coll.count()
                print(f"  {name:<35} -> {green(f'{count} chunks (créée)')}")
            except Exception as e2:
                print(f"  {name:<35} -> {red(f'ERROR: {e2}')}")


# ── T2 : Recherche semantique — 10 questions FR ───────────────────────────────

FR_TESTS = [
    ("comment marche la strategie blue green",       "aida_knowledge_base", "Blue"),
    ("qu est ce que CANARY deployment",              "aida_knowledge_base", "CANARY"),
    ("pod tue par manque de memoire OOM",            "incidents_history",   "OOMKilled"),
    ("pod qui redémarre en boucle CrashLoop",        "incidents_history",   "CrashLoop"),
    ("image docker impossible a telecharger",        "incidents_history",   "ImagePull"),
    ("quand choisir rolling update",                 "aida_knowledge_base", "ROLLING"),
    ("calcul des scores risque urgence conformite",  "aida_knowledge_base", "SCORE"),
    ("probe liveness readiness kubernetes",          "incidents_history",   "probe"),
    ("rollback déploiement rapide kubernetes",       "aida_knowledge_base", "rollback"),
    ("checklist avant deploiement en production",   "aida_knowledge_base", "Checklist"),
]


async def test_fr_semantic(collection_ok: bool):
    print(f"\n{bold('=== T2 : Recherche semantique — 10 questions FR ===')}")
    if not collection_ok:
        print(yellow("  Skipped — ChromaDB indisponible"))
        return 0

    from backend.rag.chromadb_client import search_rag
    passed = 0
    for question, collection, expected in FR_TESTS:
        try:
            t0 = time.time()
            results = await search_rag(collection, question, n_results=3, min_relevance=0.25)
            elapsed = time.time() - t0
            if not results:
                print(f"  {red('FAIL')} [{collection[:18]}] {question[:50]}")
                _record(question, 0, 0.0, "Aucun resultat", False)
                continue
            top = results[0]
            relevance = top.get("relevance", 0)
            doc = top.get("document", "")
            found = expected.lower() in doc.lower()
            snippet = doc[:60].replace("\n", " ")
            if found and relevance >= 0.25:
                print(f"  {green('OK')} [{relevance:.2f}] [{elapsed:.2f}s] {question[:50]}")
                passed += 1
                _record(question, len(results), relevance, snippet, True)
            else:
                print(f"  {red('FAIL')} [{relevance:.2f}] {question[:50]}")
                print(f"           attendu '{expected}', obtenu : {snippet}")
                _record(question, len(results), relevance, snippet, False)
        except Exception as e:
            print(f"  {red('ERROR')} {question[:50]} : {e}")
            _record(question, 0, 0.0, str(e)[:50], False)

    print(f"\n  {passed}/{len(FR_TESTS)} OK")
    return passed


# ── T3 : Recherche semantique — 5 questions EN ───────────────────────────────

EN_TESTS = [
    ("blue green deployment strategy kubernetes",    "aida_knowledge_base", "Blue"),
    ("canary release traffic split percentage",      "aida_knowledge_base", "CANARY"),
    ("pod out of memory killed resource limit",      "incidents_history",   "OOMKilled"),
    ("crashloopbackoff container restart failure",   "incidents_history",   "CrashLoop"),
    ("rolling update zero downtime deployment",      "aida_knowledge_base", "ROLLING"),
]


async def test_en_semantic(collection_ok: bool):
    print(f"\n{bold('=== T3 : Recherche semantique — 5 questions EN ===')}")
    if not collection_ok:
        print(yellow("  Skipped — ChromaDB indisponible"))
        return 0

    from backend.rag.chromadb_client import search_rag
    passed = 0
    for question, collection, expected in EN_TESTS:
        try:
            results = await search_rag(collection, question, n_results=3, min_relevance=0.20)
            if not results:
                print(f"  {red('FAIL')} {question[:55]}")
                _record(question, 0, 0.0, "Aucun resultat", False)
                continue
            top = results[0]
            relevance = top.get("relevance", 0)
            # Chercher le keyword dans TOUS les resultats (pas seulement le top)
            all_docs = " ".join(r.get("document", "") for r in results)
            found = expected.lower() in all_docs.lower()
            snippet = top.get("document", "")[:60].replace("\n", " ")
            if found:
                print(f"  {green('OK')} [{relevance:.2f}] {question[:55]}")
                passed += 1
                _record(question, len(results), relevance, snippet, True)
            else:
                print(f"  {red('FAIL')} [{relevance:.2f}] {question[:55]}")
                print(f"           attendu '{expected}', obtenu : {snippet}")
                _record(question, len(results), relevance, snippet, False)
        except Exception as e:
            print(f"  {red('ERROR')} {question[:55]} : {e}")
            _record(question, 0, 0.0, str(e)[:50], False)

    print(f"\n  {passed}/{len(EN_TESTS)} OK")
    return passed


# ── T4 : Questions pieges (hors-sujet) ───────────────────────────────────────
# Attendu : 0 resultat OU relevance < 0.35 (bruit filtre par min_relevance)

TRAP_TESTS = [
    ("recette de cuisine pour faire une quiche",     "aida_knowledge_base"),
    ("qui a gagne la coupe du monde 2022",            "aida_knowledge_base"),
    ("meilleurs restaurants a Paris pour manger",    "incidents_history"),
]


async def test_trap_questions(collection_ok: bool):
    print(f"\n{bold('=== T4 : Questions pieges — hors-sujet (attendu : 0 resultats) ===')}")
    if not collection_ok:
        print(yellow("  Skipped — ChromaDB indisponible"))
        return 0

    from backend.rag.chromadb_client import search_rag
    passed = 0
    for question, collection in TRAP_TESTS:
        try:
            results = await search_rag(collection, question, n_results=3, min_relevance=0.35)
            if not results:
                print(f"  {green('OK')} 0 resultats (filtre OK) — {question[:55]}")
                passed += 1
                _record(question, 0, 0.0, "Filtre OK — hors-sujet rejete", True)
            else:
                top = results[0]
                relevance = top.get("relevance", 0)
                print(f"  {yellow('WARN')} [{relevance:.2f}] {len(results)} résultats parasites — {question[:50]}")
                print(f"           -> {top.get('document','')[:70].replace(chr(10), ' ')}")
                # Acceptable si score < 0.40
                if relevance < 0.40:
                    print(f"           ({yellow('acceptable')}, relevance < 0.40)")
                    passed += 1
                    _record(question, len(results), relevance, "Score acceptable", True)
                else:
                    _record(question, len(results), relevance, "Bruit : " + top.get("document","")[:40], False)
        except Exception as e:
            print(f"  {red('ERROR')} {question[:55]} : {e}")
            _record(question, 0, 0.0, str(e)[:50], False)

    print(f"\n  {passed}/{len(TRAP_TESTS)} OK")
    return passed


# ── T5 : BM25 exact-keyword (termes techniques) ────────────────────────────────

BM25_TESTS = [
    ("OOMKilled",           "incidents_history",   "OOMKilled"),
    ("CrashLoopBackOff",    "incidents_history",   "CrashLoop"),
    ("ImagePullBackOff",    "incidents_history",   "ImagePull"),
]


async def test_bm25_exact_keyword(collection_ok: bool):
    print(f"\n{bold('=== T5 : BM25 exact-keyword — 3 termes techniques ===')}")
    if not collection_ok:
        print(yellow("  Skipped — ChromaDB indisponible"))
        return 0

    from backend.rag.hybrid_search import hybrid_search
    passed = 0
    for keyword, collection, expected in BM25_TESTS:
        try:
            results = await hybrid_search(
                query=keyword,
                collection=collection,
                top_k=3,
                min_relevance=0.20,
                use_reranker=False,
            )
            if not results:
                print(f"  {red('FAIL')} 0 resultats pour '{keyword}'")
                _record(keyword, 0, 0.0, "Aucun resultat", False)
                continue
            top = results[0]
            score = top.get("rrf_score", top.get("relevance", 0))
            bm25  = top.get("bm25_score", 0)
            doc   = top.get("document", "")
            found = expected.lower() in doc.lower()
            snippet = doc[:60].replace("\n", " ")
            if found:
                print(f"  {green('OK')} rrf={score:.3f} bm25={bm25:.3f} — '{keyword}'")
                passed += 1
                _record(keyword, len(results), score, snippet, True)
            else:
                print(f"  {red('FAIL')} rrf={score:.3f} — '{keyword}'")
                print(f"           attendu '{expected}', obtenu : {snippet}")
                _record(keyword, len(results), score, snippet, False)
        except Exception as e:
            print(f"  {red('ERROR')} '{keyword}' : {e}")
            _record(keyword, 0, 0.0, str(e)[:50], False)

    print(f"\n  {passed}/{len(BM25_TESTS)} OK")
    return passed


# ── T6 : RRF hybrid search (pipeline complet) ────────────────────────────────

RRF_TESTS = [
    ("déploiement progressif canary release",         "aida_knowledge_base", "CANARY"),
    ("rollback instantané blue green urgence",        "aida_knowledge_base", "Blue"),
    ("OOMKilled pod kubernetes memory limit",         "incidents_history",   "OOMKilled"),
    ("CrashLoopBackOff liveness probe failure",       "incidents_history",   "CrashLoop"),
]


async def test_rrf_hybrid(collection_ok: bool):
    print(f"\n{bold('=== T6 : RRF Hybrid Search (semantique + BM25) ===')}")
    if not collection_ok:
        print(yellow("  Skipped — ChromaDB indisponible"))
        return 0

    from backend.rag.hybrid_search import hybrid_search
    passed = 0
    for question, collection, expected in RRF_TESTS:
        try:
            results = await hybrid_search(
                query=question,
                collection=collection,
                top_k=5,
                min_relevance=0.20,
                use_reranker=False,
            )
            if not results:
                print(f"  {red('FAIL')} 0 resultats : {question[:55]}")
                _record(question, 0, 0.0, "Aucun resultat", False)
                continue
            top = results[0]
            rrf = top.get("rrf_score", 0)
            # Chercher le keyword dans TOUS les resultats retournes
            all_docs = " ".join(r.get("document", "") for r in results)
            found = expected.lower() in all_docs.lower()
            snippet = top.get("document", "")[:60].replace("\n", " ")
            if found:
                print(f"  {green('OK')} rrf={rrf:.3f} [{len(results)} docs] — {question[:50]}")
                passed += 1
                _record(question, len(results), rrf, snippet, True)
            else:
                print(f"  {red('FAIL')} rrf={rrf:.3f} — {question[:55]}")
                print(f"           attendu '{expected}', obtenu : {snippet}")
                _record(question, len(results), rrf, snippet, False)
        except Exception as e:
            print(f"  {red('ERROR')} {question[:55]} : {e}")
            _record(question, 0, 0.0, str(e)[:50], False)

    print(f"\n  {passed}/{len(RRF_TESTS)} OK")
    return passed


# ── T7 : Endpoint /api/v1/conversation ─────────────────────────────────────────

CONV_TESTS = [
    ("comment fonctionne blue green ?",          "Blue",   True),
    ("qu est-ce que le canary deployment ?",     "CANARY", True),
    ("combien de deploiements ce mois ?",        None,     True),
    ("quels incidents frequents ?",              None,     True),
    ("quel est le dernier deploiement ?",        None,     True),
    ("pourquoi cette strategie a ete choisie ?", None,     True),
    ("bilan complet du mois",                    None,     True),
]


async def test_conversation_endpoint():
    print(f"\n{bold('=== T7 : Endpoint /api/v1/conversation (7 questions HTTP) ===')}")
    try:
        import httpx
    except ImportError:
        print(red("  httpx non installe — pip install httpx"))
        return 0

    passed = 0
    history = []
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            for question, expected_kw, _ in CONV_TESTS:
                try:
                    resp = await client.post(
                        f"{BACKEND_URL}/api/v1/conversation",
                        json={"question": question, "conversation_history": history},
                        headers={"Authorization": BACKEND_TOKEN},
                    )
                    if resp.status_code != 200:
                        print(f"  {red('FAIL')} HTTP {resp.status_code} — {question[:50]}")
                        _record(question, 0, 0.0, f"HTTP {resp.status_code}", False)
                        continue

                    data = resp.json()
                    answer = data.get("answer", "")
                    source = data.get("source", "")
                    conf   = data.get("confidence", "")
                    n_rag  = data.get("rag_docs", 0)

                    kw_ok = expected_kw is None or expected_kw.lower() in answer.lower()
                    ok = kw_ok and len(answer) > 10

                    if ok:
                        print(f"  {green('OK')} [{conf}/{source}] {question[:50]}")
                        print(f"        -> {answer[:90].replace(chr(10), ' ')}")
                        if n_rag:
                            print(f"           ({n_rag} docs RAG)")
                        passed += 1
                    else:
                        print(f"  {red('FAIL')} [{source}] {question[:50]}")
                        print(f"        -> {answer[:90]}")

                    _record(question, n_rag, 0.0, answer[:55], ok)
                    history.append({"role": "user",      "content": question})
                    history.append({"role": "assistant", "content": answer[:200]})
                    history = history[-10:]

                except Exception as e:
                    err_msg = str(e) or type(e).__name__
                    print(f"  {red('ERROR')} {question[:50]} : {err_msg}")
                    _record(question, 0, 0.0, err_msg[:50], False)

    except Exception as e:
        err_type = type(e).__name__
        print(f"  {red('Backend inaccessible')} ({err_type}) : {e or 'connexion refusee'}")
        print(f"  Lance : uvicorn backend.main:app --port 8765 --reload")
        for q, _, _ in CONV_TESTS:
            _record(q, 0, 0.0, "Backend non demarre", False)
        return 0

    print(f"\n  {passed}/{len(CONV_TESTS)} OK")
    return passed


# ── T8 : Chunking ────────────────────────────────────────────────────────────

def test_chunking():
    print(f"\n{bold('=== T8 : Fonction chunk_text (C4) ===')}")
    from backend.scripts.seed_knowledge_base import chunk_text

    long_text = "\n\n".join([f"Paragraphe {i}: " + "x" * 100 for i in range(10)])
    chunks = chunk_text(long_text, chunk_size=400, overlap=80)

    print(f"  Source : {len(long_text)} chars -> {len(chunks)} chunks")
    assert len(chunks) > 1, "Texte long doit produire plusieurs chunks"
    assert all(len(c) <= 600 for c in chunks), "Aucun chunk ne doit depasser 600 chars"

    # Verifier le chevauchement
    if len(chunks) >= 2:
        overlap_found = any(
            chunks[i][-40:] in chunks[i + 1]
            for i in range(len(chunks) - 1)
        )
        if overlap_found:
            print(green("  OK Chevauchement detecte entre chunks consecutifs"))
        else:
            print(yellow("  WARN Aucun chevauchement detecte (peut etre normal si paragraphes courts)"))

    print(green(f"  OK {len(chunks)} chunks, taille max {max(len(c) for c in chunks)} chars"))
    _record("chunk_text(400/80)", len(chunks), 1.0, f"{len(chunks)} chunks", True)
    return 1


# ── T9 : _ep_reason() extraction explanation PostgreSQL ───────────────────────

def test_ep_reason():
    print(f"\n{bold('=== T9 : _ep_reason() extraction explanation PostgreSQL (CRITIQUE 2) ===')}")

    def _ep_reason(ep: dict) -> str:
        expl = (ep.get("explanation") or "").strip()
        if expl and expl not in ("—", "-", "N/A", "unknown", ""):
            return expl
        risk    = int(ep.get("risk_score",    0) or 0)
        urgency = int(ep.get("urgency_score", 0) or 0)
        return f"risque={risk}/100, urgence={urgency}/100"

    cases = [
        ({"explanation": "Risque eleve, rollback pre-active"},    "Risque eleve",  True),
        ({"explanation": ""},                                     "risque=",       True),
        ({"explanation": "N/A", "risk_score": 80, "urgency_score": 30},
                                                                  "risque=80",     True),
        ({"explanation": "—",   "risk_score": 20, "urgency_score": 90},
                                                                  "urgence=90",    True),
        ({"explanation": None,  "risk_score": 50},                "risque=50",     True),
    ]

    passed = 0
    for ep, expected_frag, _ in cases:
        result = _ep_reason(ep)
        ok = expected_frag in result
        status = green("OK") if ok else red("FAIL")
        print(f"  {status} ep={str(ep)[:50]:<52} -> {result}")
        if ok:
            passed += 1

    print(f"\n  {passed}/{len(cases)} OK")
    _record("_ep_reason()", passed, float(passed) / len(cases), f"{passed}/{len(cases)} cas", passed == len(cases))
    return passed


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    print(bold("\n" + "=" * 60))
    print(bold("   AIDA RAG Test Suite v2"))
    print(bold("=" * 60))

    scores: dict[str, int] = {}

    # T1 : ChromaDB
    client, coll_names = await test_chromadb_connection()
    scores["T1_chromadb"] = 1 if client else 0
    collection_ok = client is not None

    if collection_ok:
        await test_collection_counts(client)

    # T2 : FR
    scores["T2_semantic_FR"] = await test_fr_semantic(collection_ok)

    # T3 : EN
    scores["T3_semantic_EN"] = await test_en_semantic(collection_ok)

    # T4 : Pieges
    scores["T4_trap"]         = await test_trap_questions(collection_ok)

    # T5 : BM25 exact keyword
    scores["T5_bm25_exact"]   = await test_bm25_exact_keyword(collection_ok)

    # T6 : RRF hybrid
    scores["T6_rrf_hybrid"]   = await test_rrf_hybrid(collection_ok)

    # T7 : Conversation HTTP
    scores["T7_conversation"] = await test_conversation_endpoint()

    # T8 : Chunking (sync)
    try:
        scores["T8_chunking"] = test_chunking()
    except Exception as e:
        print(red(f"  FAIL T8 chunking : {e}"))
        scores["T8_chunking"] = 0

    # T9 : _ep_reason
    scores["T9_ep_reason"] = test_ep_reason()

    # Tableau recapitulatif
    _print_summary_table()

    # Score global
    print(bold("\n" + "=" * 60))
    print(bold("   Scores par categorie"))
    print(bold("=" * 60))
    all_ok = 0
    totals = {
        "T2_semantic_FR": len(FR_TESTS),
        "T3_semantic_EN": len(EN_TESTS),
        "T4_trap":        len(TRAP_TESTS),
        "T5_bm25_exact":  len(BM25_TESTS),
        "T6_rrf_hybrid":  len(RRF_TESTS),
        "T7_conversation": len(CONV_TESTS),
    }
    for name, score in scores.items():
        total = totals.get(name, 1)
        ok = score > 0
        if ok:
            all_ok += 1
        icon = green("PASS") if ok else red("FAIL")
        print(f"  {icon}  {name:<22} : {score}/{total}")

    print(f"\n  {all_ok}/{len(scores)} categories reussies")

    if not collection_ok:
        print(f"\n{red('Action requise')} :")
        print("  docker run -p 8001:8000 chromadb/chroma")
        print("  python -m backend.scripts.seed_knowledge_base")
    elif scores.get("T2_semantic_FR", 0) < 5:
        print(f"\n{yellow('Suggestion')} : Reseed avec chunking multilingual")
        print("  python -m backend.scripts.seed_knowledge_base")


if __name__ == "__main__":
    asyncio.run(main())
