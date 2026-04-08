"""
Test de la chaîne complète A5 → A6 → A7
"""
import asyncio
import chromadb


async def test_chain():
    print("\n╔══════════════════════════════════════════════╗")
    print("║  Test chaîne A5 → A6 → A7                  ║")
    print("╚══════════════════════════════════════════════╝\n")

    # ── Étape 1 : A5 détecte une anomalie ────────────────────────────────────
    print("▶ Étape 1 — A5 Monitor (détection anomalies)...")
    from backend.agents.a5_monitoring import detect_anomalies

    metrics = {
        "error_rate": 0.12,
        "request_rate": 45.0,
        "latency_p95": 6.5,
        "cpu_usage": 45.0,
        "memory_usage": 285.0
    }
    anomalies = detect_anomalies(metrics, "flask-app")
    print(f"  Métriques simulées : error_rate={metrics['error_rate']}, memory={metrics['memory_usage']}Mi")
    print(f"  Anomalies détectées : {len(anomalies)}")
    for a in anomalies:
        print(f"    - {a['type']} ({a['severity']}) : {a['message']}")

    # ── Étape 2 : A6 analyse et propose un fix ───────────────────────────────
    print("\n▶ Étape 2 — A6 Debug (RAG + deepseek-r1:14b)...")
    from backend.agents.a6_debug import run as a6_run

    a6_task = {
        "deployment_id": "chain-test-001",
        "params": {
            "service_name": "flask-app",
            "incident_type": anomalies[0]["type"] if anomalies else "OOMKilled",
            "logs": "OOMKilled memory limit 256Mi exceeded\nKilled process python\nCrashLoopBackOff",
            "metrics": metrics
        }
    }

    a6_result = await a6_run(a6_task)
    print(f"  Status         : {a6_result['status']}")
    print(f"  Cause racine   : {a6_result['output']['root_cause']}")
    print(f"  Fix            : {a6_result['output']['fix_command'][:60]}...")
    print(f"  Auto fixable   : {a6_result['output']['is_auto_fixable']}")
    print(f"  Confiance      : {a6_result['output']['confidence']}")
    print(f"  RAG utilisé    : {a6_result['output']['similar_incident_found']}")

    # ── Étape 3 : A7 sauvegarde dans ChromaDB ────────────────────────────────
    print("\n▶ Étape 3 — A7 Feedback (mémoire organisationnelle)...")
    from backend.agents.a7_feedback import run as a7_run

    a7_task = {
        "deployment_id": "chain-test-001",
        "params": {
            "incident_data": {
                "incident_type": a6_result["output"]["incident_type"],
                "service": "flask-app",
                "fix": a6_result["output"]["fix_description"],
                "command": a6_result["output"]["fix_command"],
                "root_cause": a6_result["output"]["root_cause"],
                "severity": a6_result["output"]["severity"],
                "needs_human": a6_result["output"]["needs_human_approval"]
            }
        }
    }

    a7_result = await a7_run(a7_task)
    print(f"  Status          : {a7_result['status']}")
    print(f"  RAG mis à jour  : {a7_result['output']['rag_updated']}")
    print(f"  PG mis à jour   : {a7_result['output']['postgres_updated']}")
    print(f"  Message         : {a7_result['output']['message']}")

    # ── Étape 4 : Vérifier que la mémoire a grandi ───────────────────────────
    print("\n▶ Étape 4 — Vérification ChromaDB...")
    client = chromadb.HttpClient(host="localhost", port=8001)
    coll = client.get_collection("incidents_history")
    count = coll.count()
    print(f"  Documents incidents_history : {count}")

    print("\n╔══════════════════════════════════════════════╗")
    print("║              Résumé                         ║")
    print("╠══════════════════════════════════════════════╣")
    print(f"║  A5 : {len(anomalies)} anomalie(s) détectée(s)              ║")
    print(f"║  A6 : {a6_result['status']:<35}║")
    print(f"║  A7 : RAG={a7_result['output']['rag_updated']}                              ║")
    print(f"║  ChromaDB incidents : {count} documents          ║")
    print("╚══════════════════════════════════════════════╝")


if __name__ == "__main__":
    asyncio.run(test_chain())