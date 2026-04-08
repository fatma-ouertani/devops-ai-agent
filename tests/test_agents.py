"""
AIDA — Test des agents A2, A3, A4
Lance chaque agent directement et affiche ce qu'il produit.
Exécution : python tests/test_agents.py
"""
import asyncio
import json

# Tâche de test commune
TEST_TASK = {
    "deployment_id": "test-001",
    "params": {
        "language": "python",
        "framework": "flask",
        "environment": "staging",
        "strategy": "BLUE_GREEN"
    }
}


async def test_a2():
    """Test Agent A2 Infrastructure — génère du Terraform."""
    print("\n" + "="*60)
    print("TEST AGENT A2 — Infrastructure Terraform")
    print("="*60)

    from backend.agents.a2_infrastructure import run
    result = await run(TEST_TASK)

    print(f"Status    : {result['status']}")
    print(f"Framework : {result['output']['framework']}")
    print(f"Human req : {result['output']['human_approval_required']}")
    print(f"\nFichiers générés :")
    for filename, content in result['output']['files'].items():
        lines = content.count('\n') + 1
        print(f"  {filename} : {lines} lignes")

    # Sauvegarder sur disque pour inspection
    import os
    os.makedirs("output/terraform", exist_ok=True)
    for filename, content in result['output']['files'].items():
        with open(f"output/terraform/{filename}", "w", encoding="utf-8") as f:
            f.write(content)
    print(f"\n✓ Fichiers sauvegardés dans output/terraform/")
    print(f"  Ouvrez VS Code → output/terraform/main.tf pour inspecter")
    return result


async def test_a3():
    """Test Agent A3 CI/CD — génère un pipeline GitHub Actions."""
    print("\n" + "="*60)
    print("TEST AGENT A3 — CI/CD GitHub Actions")
    print("="*60)

    from backend.agents.a3_cicd import run
    result = await run(TEST_TASK, repo_url=None)

    print(f"Status    : {result['status']}")
    print(f"Agent     : {result['agent']}")
    print(f"Framework : {result['output']['framework']}")
    print(f"Stratégie : {result['output']['strategy']}")
    print(f"Tentatives: {result['output']['attempts']}")
    print(f"Commité   : {result['output']['committed']}")
    print(f"\n--- Pipeline YAML généré (60 premières lignes) ---")
    yaml_content = result['output']['pipeline_yaml']
    print('\n'.join(yaml_content.split('\n')[:60]))
    return result


async def test_a4():
    """Test Agent A4 Deployment — génère les manifests Kubernetes."""
    print("\n" + "="*60)
    print("TEST AGENT A4 — Deployment Kubernetes")
    print("="*60)

    from backend.agents.a4_deployment import run
    import os

    strategies = ["ROLLING", "CANARY", "BLUE_GREEN", "DARK_LAUNCH"]

    for strategy in strategies:
        task = {**TEST_TASK}
        task["params"] = {**TEST_TASK["params"], "strategy": strategy}
        result = await run(task)

        print(f"\nStratégie {strategy}:")
        print(f"  Status  : {result['status']}")
        files = result['output'].get('manifests', {})
        print(f"  Fichiers: {list(files.keys())}")

        # Sauvegarder
        os.makedirs(f"output/k8s/{strategy}", exist_ok=True)
        for filename, content in files.items():
            with open(f"output/k8s/{strategy}/{filename}", "w", encoding="utf-8") as f:
                f.write(content)
        print(f"  ✓ Sauvegardé dans output/k8s/{strategy}/")

    return result

async def test_a6():
    """Test Agent A6 Debug — analyse un incident OOMKilled."""
    print("\n" + "="*60)
    print("TEST AGENT A6 — Debug/AIOps")
    print("="*60)

    from backend.agents.a6_debug import run

    task = {
        "deployment_id": "test-001",
        "params": {
            "service_name": "flask-app",
            "incident_type": "OOMKilled",
            "logs": """2026-04-05T10:00:00 flask-app-pod OOMKilled
2026-04-05T10:00:01 Killed process 1 (python)
2026-04-05T10:00:02 Memory limit exceeded: 256Mi
2026-04-05T10:00:03 Container flask-app exceeded memory limit""",
            "metrics": {
                "error_rate": 0.15,
                "latency_p95": 5.2,
                "cpu_usage": 45.0,
                "memory_usage": 260.0
            }
        }
    }

    result = await run(task)

    print(f"Status    : {result['status']}")
    print(f"Agent     : {result['agent']}")
    print(f"Incident  : {result['output']['incident_type']}")
    print(f"Cause     : {result['output']['root_cause']}")
    print(f"Fix       : {result['output']['fix_description']}")
    print(f"Commande  : {result['output']['fix_command']}")
    print(f"Auto fix  : {result['output']['is_auto_fixable']}")
    print(f"Confiance : {result['output']['confidence']}")
    print(f"RAG trouvé: {result['output']['similar_incident_found']}")

    # Sauvegarder le résultat
    import os, json
    os.makedirs("output/debug", exist_ok=True)
    with open("output/debug/a6_result.json", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"\n✓ Résultat sauvegardé dans output/debug/a6_result.json")
    return result





async def main():
    print("╔══════════════════════════════════════════════╗")
    print("║    AIDA — Test des agents A2, A3, A4, A5   ║")
    print("╚══════════════════════════════════════════════╝")

    results = {}

    # A2 — Infrastructure
    try:
        results["A2"] = await test_a2()
        print("\n✅ A2 : OK")
    except Exception as e:
        print(f"\n❌ A2 : ERREUR — {e}")

    # A3 — CI/CD
    try:
        results["A3"] = await test_a3()
        print("\n✅ A3 : OK")
    except Exception as e:
        print(f"\n❌ A3 : ERREUR — {e}")

    # A4 — Deployment
    try:
        results["A4"] = await test_a4()
        print("\n✅ A4 : OK")
    except Exception as e:
        print(f"\n❌ A4 : ERREUR — {e}")

        # A6 — Debug
    try:
        results["A6"] = await test_a6()
        print("\n✅ A6 : OK")
    except Exception as e:
        print(f"\n❌ A6 : ERREUR — {e}")



    print("\n╔══════════════════════════════════════════════╗")
    print("║              Résumé des tests               ║")
    print("╠══════════════════════════════════════════════╣")
    for agent, result in results.items():
        status = result.get('status', 'UNKNOWN')
        icon = "✅" if status == "COMPLETED" else "⚠️"
        print(f"║  {icon} Agent {agent} : {status:<30}   ║")
    print("╚══════════════════════════════════════════════╝")


if __name__ == "__main__":
    asyncio.run(main())