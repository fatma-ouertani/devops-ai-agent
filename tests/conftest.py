"""
AIDA — Configuration pytest partagée.
Fixtures communes, marqueurs, et helpers pour tous les tests.
"""
import asyncio
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


# ── Marqueurs personnalisés ────────────────────────────────────────────────────

def pytest_configure(config):
    config.addinivalue_line("markers", "unit: tests rapides sans dépendances externes")
    config.addinivalue_line("markers", "integration: nécessite ChromaDB/Redis (docker-compose)")
    config.addinivalue_line("markers", "e2e: nécessite minikube + kubectl opérationnel")
    config.addinivalue_line("markers", "llm: nécessite Ollama + modèles téléchargés")


# ── Fixtures tâches de base ────────────────────────────────────────────────────

@pytest.fixture
def deployment_id():
    return "test-deployment-001"


@pytest.fixture
def base_task(deployment_id):
    return {
        "deployment_id": deployment_id,
        "params": {
            "language": "python",
            "framework": "fastapi",
            "environment": "staging",
            "strategy": "ROLLING",
        },
    }


@pytest.fixture
def a6_task_factory():
    """Retourne une factory pour créer des tâches A6 avec des logs personnalisés."""
    def _make(incident_type: str, logs: str, service_name: str = "test-app",
               memory_usage: float = 150.0, error_rate: float = 0.05) -> dict:
        return {
            "deployment_id": "test-a6-001",
            "params": {
                "service_name": service_name,
                "incident_type": incident_type,
                "logs": logs,
                "metrics": {
                    "error_rate": error_rate,
                    "latency_p95": 2.0,
                    "cpu_usage": 40.0,
                    "memory_usage": memory_usage,
                },
            },
        }
    return _make


# ── Mock LLM ──────────────────────────────────────────────────────────────────

@pytest.fixture
def mock_llm():
    """
    Mock invoke_json_llm pour tous les agents — évite d'appeler Ollama en CI.
    Retourne une réponse valide par défaut selon l'agent.
    """
    default_response = {
        "incident_type": "OOMKilled",
        "root_cause": "Memory limit trop basse (256Mi) pour cette application",
        "analysis_5w": {
            "who": "test-app",
            "what": "OOMKilled — conteneur supprimé par le kernel",
            "when": "Sous charge",
            "where": "Pod Kubernetes",
            "why": "Memory limit inférieure à la consommation réelle",
        },
        "fix_command": "kubectl patch deployment/test-app -n aida-staging -p '{\"spec\":{\"template\":{\"spec\":{\"containers\":[{\"name\":\"test-app\",\"resources\":{\"limits\":{\"memory\":\"512Mi\"}}}]}}}}'",
        "fix_description": "Augmenter la memory limit à 512Mi",
        "is_auto_fixable": True,
        "severity": "high",
        "confidence": 0.92,
        "similar_incident_found": False,
    }
    with patch("backend.llm_factory.invoke_json_llm", new_callable=AsyncMock,
               return_value=default_response) as mock:
        yield mock


@pytest.fixture
def mock_kubectl_healthy():
    """Mock kubectl get pods — retourne un namespace vide (NoIncident)."""
    healthy_output = json.dumps({"items": []})
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(
            returncode=0, stdout=healthy_output, stderr=""
        )
        yield mock_run


@pytest.fixture
def mock_kubectl_unavailable():
    """Mock kubectl introuvable — simule un environnement sans K8s."""
    with patch("subprocess.run", side_effect=FileNotFoundError("kubectl not found")):
        yield


@pytest.fixture
def mock_rag_empty():
    """Mock search_rag — retourne 0 résultats (ChromaDB non disponible en CI unit)."""
    with patch("backend.rag.chromadb_client.search_rag", new_callable=AsyncMock,
               return_value=[]) as mock:
        yield mock


@pytest.fixture
def mock_rag_with_results():
    """Mock search_rag — retourne des incidents similaires."""
    results = [
        {
            "document": "OOMKilled incident sur flask-app — augmenté à 512Mi — résolu",
            "relevance": 0.87,
            "metadata": {"incident_type": "OOMKilled"},
        }
    ]
    with patch("backend.rag.chromadb_client.search_rag", new_callable=AsyncMock,
               return_value=results) as mock:
        yield mock
