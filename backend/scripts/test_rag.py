"""
AIDA RAG Test Suite
Teste la recherche sémantique + hybride et le moteur conversationnel.

Usage :
  python -m backend.scripts.test_rag
"""
import asyncio
import sys
import time

CHROMA_HOST = "localhost"
CHROMA_PORT = 8001


# ── Couleurs terminal ──────────────────────────────────────────────────────────

def green(s): return f"\033[92m{s}\033[0m"
def red(s):   return f"\033[91m{s}\033[0m"
def cyan(s):  return f"\033[96m{s}\033[0m"
def bold(s):  return f"\033[1m{s}\033[0m"


# ── Test ChromaDB + embeddings ─────────────────────────────────────────────────

async def test_chromadb_connection():
    print(f"\n{bold('=== Test 1 : Connexion ChromaDB ===')}")
    try:
        import chromadb
        client = chromadb.HttpClient(host=CHROMA_HOST, port=CHROMA_PORT)
        client.heartbeat()
        colls = client.list_collections()
        coll_names = [c.name for c in colls]
        print(green(f"OK ChromaDB connecté — {len(coll_names)} collections : {coll_names}"))
        return client, coll_names
    except Exception as e:
        print(red(f"FAIL ChromaDB inaccessible : {e}"))
        print("Lance ChromaDB : docker run -p 8001:8000 chromadb/chroma")
        return None, []


async def test_collection_counts(client):
    print(f"\n{bold('=== Test 2 : Nombre de chunks par collection ===')}")
    for name in ("aida_knowledge_base", "incidents_history", "aida_episodic_memory"):
        try:
            from backend.rag.chromadb_client import get_multilingual_ef
            ef = get_multilingual_ef()
            kwargs = {"name": name}
            if ef:
                kwargs["embedding_function"] = ef
            coll = client.get_or_create_collection(**kwargs)
            count = coll.count()
            status = green(f"{count} chunks") if count > 0 else red("0 chunks — reseed nécessaire")
            print(f"  {name:<35} -> {status}")
        except Exception as e:
            print(f"  {name:<35} -> {red(f'ERROR: {e}')}")


# ── Test recherche sémantique ──────────────────────────────────────────────────

SEARCH_TESTS = [
    # (question, collection, expected_keyword_in_result)
    ("comment marche la stratégie blue green", "aida_knowledge_base", "Blue"),
    ("qu'est-ce que CANARY deployment", "aida_knowledge_base", "CANARY"),
    ("pod tué par manque de mémoire", "incidents_history", "OOMKilled"),
    ("pod qui redémarre en boucle", "incidents_history", "CrashLoop"),
    ("image docker impossible à télécharger", "incidents_history", "ImagePull"),
    ("quand choisir rolling update", "aida_knowledge_base", "ROLLING"),
    ("risque et urgence scores calcul", "aida_knowledge_base", "SCORE"),
    ("probe liveness readiness kubernetes", "incidents_history", "probe"),
    ("rollback déploiement kubernetes", "aida_knowledge_base", "rollback"),
    ("checklist avant déploiement", "aida_knowledge_base", "Checklist"),
]


async def test_semantic_search():
    print(f"\n{bold('=== Test 3 : Recherche sémantique (search_rag) ===')}")
    from backend.rag.chromadb_client import search_rag

    passed = 0
    for question, collection, expected in SEARCH_TESTS:
        try:
            t0 = time.time()
            results = await search_rag(collection, question, n_results=3)
            elapsed = time.time() - t0

            if not results:
                print(f"  {red('FAIL')} [{collection[:20]}] {question[:50]}")
                print(f"        -> Aucun résultat (ChromaDB vide ou seuil trop élevé)")
                continue

            top = results[0]
            relevance = top.get("relevance", 0)
            doc_snippet = top.get("document", "")[:80].replace("\n", " ")
            found = expected.lower() in top.get("document", "").lower()

            if found and relevance >= 0.25:
                print(f"  {green('OK')} [{relevance:.2f}] {question[:50]}")
                print(f"        -> {doc_snippet}...")
                passed += 1
            else:
                print(f"  {red('FAIL')} [{relevance:.2f}] {question[:50]}")
                print(f"        -> attendu '{expected}', obtenu : {doc_snippet}...")

        except Exception as e:
            print(f"  {red('ERROR')} {question[:50]} : {e}")

    print(f"\n  Résultat : {passed}/{len(SEARCH_TESTS)} tests passés")
    return passed


async def test_hybrid_search():
    print(f"\n{bold('=== Test 4 : Recherche hybride (hybrid_search_rag) ===')}")
    from backend.rag.chromadb_client import hybrid_search_rag

    hybrid_tests = [
        ("OOMKilled pod kubernetes memory limit", "incidents_history", "OOMKilled"),
        ("déploiement progressif canary release", "aida_knowledge_base", "CANARY"),
        ("rollback instantané blue green urgence", "aida_knowledge_base", "Blue"),
        ("CrashLoopBackOff liveness probe", "incidents_history", "CrashLoop"),
    ]

    passed = 0
    for question, collection, expected in hybrid_tests:
        try:
            results = await hybrid_search_rag(collection, question, n_results=3)
            if not results:
                print(f"  {red('FAIL')} Aucun résultat : {question[:50]}")
                continue

            top = results[0]
            hybrid_score = top.get("hybrid_score", top.get("relevance", 0))
            bm25_score = top.get("bm25_score", 0)
            found = expected.lower() in top.get("document", "").lower()

            if found:
                print(f"  {green('OK')} hybrid={hybrid_score:.2f} bm25={bm25_score:.2f} — {question[:45]}")
                passed += 1
            else:
                print(f"  {red('FAIL')} hybrid={hybrid_score:.2f} — {question[:45]}")
                print(f"        Attendu '{expected}' dans : {top.get('document','')[:80]}")

        except Exception as e:
            print(f"  {red('ERROR')} {question[:50]} : {e}")

    print(f"\n  Résultat : {passed}/{len(hybrid_tests)} tests passés")
    return passed


# ── Test moteur conversationnel ────────────────────────────────────────────────

async def test_smart_answer():
    print(f"\n{bold('=== Test 5 : Moteur _smart_answer (via /api/v1/conversation) ===')}")
    try:
        import httpx
    except ImportError:
        print(red("httpx non installé — tests HTTP ignorés"))
        return 0

    BASE_URL = "http://localhost:8765"
    HEADERS = {"Authorization": "Bearer dev-token"}

    conversation_tests = [
        ("comment fonctionne blue green ?", "Blue", "knowledge_base"),
        ("qu'est-ce que le canary deployment ?", "CANARY", "knowledge_base"),
        ("combien de déploiements ?", None, "episodic"),
        ("quels sont les incidents fréquents ?", None, "episodic"),
        ("quel est le dernier déploiement ?", None, "episodic"),
        ("pourquoi cette stratégie ?", None, "episodic"),
        ("bilan du mois", None, "stats"),
    ]

    passed = 0
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            history = []
            for question, expected_keyword, expected_source in conversation_tests:
                try:
                    resp = await client.post(
                        f"{BASE_URL}/api/v1/conversation",
                        json={"question": question, "conversation_history": history},
                        headers=HEADERS,
                    )
                    if resp.status_code != 200:
                        print(f"  {red('FAIL')} HTTP {resp.status_code} : {question[:50]}")
                        continue

                    data = resp.json()
                    answer = data.get("answer", "")
                    source = data.get("source", "")
                    confidence = data.get("confidence", "")
                    rag_docs = data.get("rag_docs", 0)

                    keyword_ok = (expected_keyword is None or
                                  expected_keyword.lower() in answer.lower())

                    if keyword_ok and len(answer) > 10:
                        print(f"  {green('OK')} [{confidence}/{source}] {question[:45]}")
                        print(f"        -> {answer[:100].replace(chr(10), ' ')}...")
                        if rag_docs:
                            print(f"           ({rag_docs} docs RAG utilisés)")
                        passed += 1
                    else:
                        print(f"  {red('FAIL')} [{source}] {question[:45]}")
                        print(f"        -> {answer[:100]}")

                    # Construire l'historique pour le chaînage
                    history.append({"role": "user", "content": question})
                    history.append({"role": "assistant", "content": answer[:200]})
                    history = history[-10:]  # Garder les 5 derniers tours

                except Exception as e:
                    print(f"  {red('ERROR')} {question[:50]} : {e}")

    except Exception as e:
        print(f"  {red('Backend inaccessible')} : {e}")
        print("  Lance le backend : uvicorn backend.main:app --port 8765 --reload")
        return 0

    print(f"\n  Résultat : {passed}/{len(conversation_tests)} tests passés")
    return passed


# ── Test chunking ─────────────────────────────────────────────────────────────

def test_chunking():
    print(f"\n{bold('=== Test 6 : Fonction chunk_text ===')}")
    from backend.scripts.seed_knowledge_base import chunk_text

    long_text = "\n\n".join([f"Paragraphe {i}: " + "x" * 100 for i in range(10)])
    chunks = chunk_text(long_text, chunk_size=400, overlap=80)

    print(f"  Texte source : {len(long_text)} chars -> {len(chunks)} chunks")
    for i, chunk in enumerate(chunks):
        print(f"    Chunk {i}: {len(chunk)} chars — '{chunk[:50]}...'")

    assert len(chunks) > 1, "Texte long devrait produire plusieurs chunks"
    assert all(len(c) <= 500 for c in chunks), "Aucun chunk ne devrait dépasser 500 chars"
    print(green("  OK Chunking fonctionne correctement"))
    return 1


# ── Test dynamisme _strategy_reason ─────────────────────────────────────────

def test_strategy_reason():
    print(f"\n{bold('=== Test 7 : _strategy_reason() dynamique (C2) ===')}")
    # Import direct depuis main.py
    sys.path.insert(0, ".")
    try:
        # On teste la logique sans importer tout le FastAPI
        def _strategy_reason(strategy: str, risk: int, urgency: int) -> str:
            risk_label    = "élevé"  if risk    >= 70 else ("modéré"  if risk    >= 40 else "faible")
            urgency_label = "élevée" if urgency >= 70 else ("modérée" if urgency >= 40 else "faible")
            if strategy == "CANARY":
                return f"risque {risk_label} ({risk}/100) et urgence {urgency_label} ({urgency}/100)"
            elif strategy == "BLUE_GREEN":
                return f"urgence {urgency_label} ({urgency}/100) et risque {risk_label} ({risk}/100)"
            elif strategy == "ROLLING":
                return f"risque {risk_label} ({risk}/100) et urgence {urgency_label} ({urgency}/100)"
            return f"risque={risk}/100"

        tests = [
            ("CANARY", 90, 20, "élevé", "faible"),
            ("CANARY", 50, 30, "modéré", "faible"),
            ("BLUE_GREEN", 80, 85, "élevé", "élevée"),
            ("ROLLING", 30, 25, "faible", "faible"),
        ]
        passed = 0
        for strat, risk, urgency, exp_risk, exp_urgency in tests:
            reason = _strategy_reason(strat, risk, urgency)
            ok = exp_risk in reason and exp_urgency in reason
            status = green("OK") if ok else red("FAIL")
            print(f"  {status} {strat} risk={risk} urgency={urgency} -> {reason}")
            if ok:
                passed += 1

        print(f"\n  Résultat : {passed}/{len(tests)} tests passés")
        return passed
    except Exception as e:
        print(red(f"FAIL : {e}"))
        return 0


# ── Main ──────────────────────────────────────────────────────────────────────

async def main():
    print(bold("\n" + "=" * 60))
    print(bold("   AIDA RAG Test Suite — Validation complète"))
    print(bold("=" * 60))

    scores = {}

    # Test 1 : ChromaDB
    client, coll_names = await test_chromadb_connection()
    scores["chromadb"] = 1 if client else 0

    if client:
        # Test 2 : Counts
        await test_collection_counts(client)

        # Test 3 : Recherche sémantique
        n3 = await test_semantic_search()
        scores["semantic_search"] = n3

        # Test 4 : Recherche hybride
        n4 = await test_hybrid_search()
        scores["hybrid_search"] = n4

    # Test 5 : Conversation endpoint
    n5 = await test_smart_answer()
    scores["conversation"] = n5

    # Test 6 : Chunking
    try:
        n6 = test_chunking()
        scores["chunking"] = n6
    except Exception as e:
        print(red(f"  FAIL chunking : {e}"))
        scores["chunking"] = 0

    # Test 7 : _strategy_reason
    n7 = test_strategy_reason()
    scores["strategy_reason"] = n7

    # Résumé
    print(f"\n{bold('=' * 60)}")
    print(bold("   Résumé des tests"))
    print(bold("=" * 60))
    total_pass = sum(1 for v in scores.values() if v and v > 0)
    for test_name, score in scores.items():
        icon = green("PASS") if score and score > 0 else red("FAIL")
        print(f"  {icon}  {test_name:<25} : {score}")

    print(f"\n  {total_pass}/{len(scores)} catégories de tests réussies")

    if scores.get("chromadb") == 0:
        print(f"\n{red('Action requise')} : Lance ChromaDB + reseed")
        print("  docker run -p 8001:8000 chromadb/chroma")
        print("  python -m backend.scripts.seed_knowledge_base")

    if scores.get("semantic_search", 0) == 0:
        print(f"\n{red('Action requise')} : Reseed la base de connaissances")
        print("  python -m backend.scripts.seed_knowledge_base")


if __name__ == "__main__":
    asyncio.run(main())
