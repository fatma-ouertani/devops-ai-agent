"""
AIDA — Évaluation LLM avec DeepEval (100% gratuit, Ollama comme judge).

Métriques utilisées :
  - AnswerRelevancy  : la réponse A6 est-elle pertinente par rapport aux logs ?
  - Hallucination    : A6 invente-t-il des informations absentes des logs ?
  - Faithfulness     : le diagnostic A6 est-il fidèle au contexte fourni ?
  - G-Eval (custom)  : la structure 5W est-elle complète et cohérente ?

Architecture :
  - OllamaJudge : wrapper DeepEvalBaseLLM → utilise qwen3:8b via Ollama REST
  - Chaque test crée un LLMTestCase DeepEval avec input/actual_output/context
  - Les métriques sont calculées par le judge LLM (PAS par OpenAI — 0€)

Marqueur : llm — nécessite Ollama démarré avec qwen3:8b ou deepseek-r1

Lance avec :
  pytest tests/test_deepeval_a6.py -v -m llm -s

Skip automatique si Ollama est indisponible.
"""
import json
import os
import pytest
import httpx
from unittest.mock import patch, MagicMock

from deepeval.models.base_model import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase, LLMTestCaseParams
from deepeval.metrics import (
    AnswerRelevancyMetric,
    HallucinationMetric,
    FaithfulnessMetric,
    GEval,
)


# ══════════════════════════════════════════════════════════════════════════════
# Judge LLM : Ollama local — 100% gratuit, 0 clé API
# ══════════════════════════════════════════════════════════════════════════════

class OllamaJudge(DeepEvalBaseLLM):
    """
    Wrapper DeepEval pour Ollama local.
    Utilise l'API REST /api/chat d'Ollama — compatible tous modèles.

    Le judge doit être différent du modèle évalué (A6 utilise deepseek-r1,
    le judge utilise qwen3:8b ou gemma3:4b).
    """

    JUDGE_MODEL_PRIORITY = [
        "qwen3:8b",
        "qwen2.5:7b",
        "gemma3:4b",
        "deepseek-r1:1.5b",
        "llama3.2:3b",
    ]

    def __init__(self):
        self._ollama_host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
        self._model = self._pick_available_model()
        super().__init__(model_name=self._model)

    def _pick_available_model(self) -> str:
        """Choisit le premier modèle disponible dans Ollama."""
        try:
            resp = httpx.get(f"{self._ollama_host}/api/tags", timeout=3.0)
            if resp.status_code == 200:
                available = [m["name"] for m in resp.json().get("models", [])]
                for candidate in self.JUDGE_MODEL_PRIORITY:
                    # Accepte aussi la version courte (qwen3 matches qwen3:8b)
                    if any(candidate in a or a.startswith(candidate.split(":")[0])
                           for a in available):
                        return candidate
                # Fallback : premier modèle disponible
                if available:
                    return available[0]
        except Exception:
            pass
        return "qwen3:8b"  # défaut — échouera si absent

    def load_model(self):
        return self._model

    def generate(self, prompt: str) -> str:
        """Appel synchrone au judge — utilisé uniquement hors contexte async."""
        try:
            resp = httpx.post(
                f"{self._ollama_host}/api/generate",
                json={
                    "model": self._model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {
                        "temperature": 0.0,
                        "num_predict": 256,   # réduit pour accélérer le judge
                    },
                },
                timeout=180.0,
            )
            if resp.status_code == 200:
                return resp.json().get("response", "")
        except Exception as e:
            return f"[OllamaJudge error: {e}]"
        return ""

    async def a_generate(self, prompt: str) -> str:
        """Appel vraiment async — httpx.AsyncClient évite de bloquer l'event loop."""
        async with httpx.AsyncClient(timeout=180.0) as client:
            try:
                resp = await client.post(
                    f"{self._ollama_host}/api/generate",
                    json={
                        "model": self._model,
                        "prompt": prompt,
                        "stream": False,
                        "options": {"temperature": 0.0, "num_predict": 256},
                    },
                )
                if resp.status_code == 200:
                    return resp.json().get("response", "")
            except Exception as e:
                return f"[OllamaJudge error: {e}]"
        return ""

    def get_model_name(self) -> str:
        return f"ollama/{self._model}"


# ══════════════════════════════════════════════════════════════════════════════
# Détection Ollama — skip automatique si indisponible
# ══════════════════════════════════════════════════════════════════════════════

def _ollama_available() -> bool:
    try:
        host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
        r = httpx.get(f"{host}/api/tags", timeout=3.0)
        return r.status_code == 200
    except Exception:
        return False


skip_no_ollama = pytest.mark.skipif(
    not _ollama_available(),
    reason="Ollama non disponible — lancez 'ollama serve'"
)


# ══════════════════════════════════════════════════════════════════════════════
# Fixture partagée — judge LLM instancié une seule fois par session
# ══════════════════════════════════════════════════════════════════════════════

@pytest.fixture(scope="module")
def judge():
    """Crée le judge Ollama une seule fois pour tous les tests du module."""
    return OllamaJudge()


# ══════════════════════════════════════════════════════════════════════════════
# Helpers — génère la sortie A6 réelle pour un cas donné
# ══════════════════════════════════════════════════════════════════════════════

async def _run_a6(incident_type: str, logs: str,
                  service: str = "test-app",
                  deployment_id: str = "eval-001") -> dict:
    """Lance A6 sur un cas et retourne l'output brut."""
    from backend.agents.a6_debug import run
    task = {
        "deployment_id": deployment_id,
        "params": {
            "service_name": service,
            "incident_type": incident_type,
            "logs": logs,
            "metrics": {},
        },
    }
    _mock_proc = MagicMock(returncode=0, stdout="fix applied", stderr="")
    with patch("backend.agents.a6_debug._check_real_pod_health",
               return_value=(incident_type, logs, service)), \
         patch("backend.agents.a6_debug.subprocess.run", return_value=_mock_proc):
        result = await run(task)
    return result["output"]


def _output_to_text(output: dict) -> str:
    """Convertit l'output A6 en texte lisible pour DeepEval."""
    parts = [
        f"Incident type: {output.get('incident_type', 'unknown')}",
        f"Root cause: {output.get('root_cause', '')}",
        f"Fix command: {output.get('fix_command', '')}",
        f"Fix description: {output.get('fix_description', '')}",
        f"Severity: {output.get('severity', '')}",
        f"Confidence: {output.get('confidence', 0):.0%}",
    ]
    analysis = output.get("analysis_5w", {})
    if analysis:
        parts.append(f"Who: {analysis.get('who', '')}")
        parts.append(f"What: {analysis.get('what', '')}")
        parts.append(f"Why: {analysis.get('why', '')}")
    return "\n".join(p for p in parts if p.split(": ", 1)[-1])


# ══════════════════════════════════════════════════════════════════════════════
# Dataset d'évaluation DeepEval — 8 cas représentatifs
# ══════════════════════════════════════════════════════════════════════════════

EVAL_CASES = [
    {
        "name": "oom_standard",
        "incident_type": "CrashLoopBackOff",
        "logs": "OOMKilled\nOut of memory: Kill process 1234\nMemory cgroup out of memory",
        "expected_incident": "OOMKilled",
        "context": [
            "Le pod Kubernetes a été tué par le kernel Linux (OOMKilled).",
            "La cause est un dépassement de la memory limit du conteneur.",
            "La solution standard est d'augmenter la memory limit (ex: 512Mi).",
        ],
    },
    {
        "name": "database_url_missing",
        "incident_type": "CrashLoopBackOff",
        "logs": "KeyError: 'DATABASE_URL'\nApp failed to start: required env var missing",
        "expected_incident": "MissingEnvVar",
        "context": [
            "L'application Python a crashé car DATABASE_URL n'est pas défini.",
            "La variable d'environnement doit être injectée via kubectl set env.",
            "La valeur doit pointer vers le service PostgreSQL dans le namespace.",
        ],
    },
    {
        "name": "db_connection_refused",
        "incident_type": "CrashLoopBackOff",
        "logs": "psycopg2.OperationalError: could not connect to server: Connection refused\nIs the server running on host 'postgres' (port 5432)?",
        "expected_incident": "DBConnectionRefused",
        "context": [
            "La connexion PostgreSQL est refusée — race condition au démarrage.",
            "Le pod app démarre avant que le pod postgres soit Ready.",
            "La solution est d'attendre que postgres soit prêt puis redémarrer.",
        ],
    },
    {
        "name": "uvicorn_missing",
        "incident_type": "CrashLoopBackOff",
        "logs": "ModuleNotFoundError: No module named 'uvicorn'\nTraceback (most recent call last):\n  File 'main.py', line 1",
        "expected_incident": "ImportError",
        "context": [
            "Le module 'uvicorn' est absent du Dockerfile.",
            "La solution est de patcher le CMD du Deployment pour installer uvicorn.",
            "pip install uvicorn[standard] doit être ajouté à la commande de démarrage.",
        ],
    },
    {
        "name": "django_secret_key",
        "incident_type": "CrashLoopBackOff",
        "logs": "django.core.exceptions.ImproperlyConfigured\nSECRET_KEY setting must not be empty\nDjango settings module: app.settings",
        "expected_incident": "DjangoMisconfigured",
        "context": [
            "Django ne peut pas démarrer sans SECRET_KEY défini.",
            "La variable SECRET_KEY doit être injectée en env var dans le pod.",
            "DEBUG=False et ALLOWED_HOSTS=* doivent aussi être configurés.",
        ],
    },
    {
        "name": "probe_failure",
        "incident_type": "CrashLoopBackOff",
        "logs": "Liveness probe failed: Get 'http://10.0.0.5:8080/health': dial tcp connect: connection refused\nReadiness probe failed",
        "expected_incident": "ProbeFailure",
        "context": [
            "Le liveness probe et le readiness probe échouent sur /health.",
            "L'endpoint /health n'existe pas dans cette application FastAPI.",
            "La solution est de rediriger les probes vers /docs (toujours disponible).",
        ],
    },
    {
        "name": "django_migration",
        "incident_type": "CrashLoopBackOff",
        "logs": "django.db.utils.OperationalError: no such table: users_user\nDjango table not found during startup",
        "expected_incident": "DjangoMigrationError",
        "context": [
            "La table 'users_user' n'existe pas en base de données.",
            "Les migrations Django n'ont pas été appliquées après le déploiement.",
            "La solution est d'exécuter 'python manage.py migrate' dans le pod.",
        ],
    },
    {
        "name": "custom_module_missing",
        "incident_type": "CrashLoopBackOff",
        "logs": "ModuleNotFoundError: No module named 'pandas'\nImportError in data pipeline initialization",
        "expected_incident": "ImportError",
        "context": [
            "Le module 'pandas' est absent du requirements.txt ou Dockerfile.",
            "Il ne peut pas être auto-installé au démarrage sans rebuild de l'image.",
            "L'approbation humaine est nécessaire pour ajouter pandas et reconstruire.",
        ],
    },
]


# ══════════════════════════════════════════════════════════════════════════════
# Classe 1 — AnswerRelevancy : la réponse est-elle pertinente par rapport à la question ?
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.llm
@skip_no_ollama
class TestAnswerRelevancy:
    """
    Métrique DeepEval : AnswerRelevancy
    Mesure si le diagnostic A6 répond réellement aux logs fournis.
    Score ∈ [0, 1] — seuil : 0.5 (permissif car judge local moins précis qu'OpenAI)

    Principe : le judge LLM évalue si 'actual_output' est pertinent par rapport à 'input'.
    """

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_oom_diagnosis_is_relevant(self, judge):
        case_data = next(c for c in EVAL_CASES if c["name"] == "oom_standard")
        output = await _run_a6(case_data["incident_type"], case_data["logs"])
        actual_output = _output_to_text(output)

        test_case = LLMTestCase(
            input=f"Diagnostiquer ce crash Kubernetes:\n{case_data['logs']}",
            actual_output=actual_output,
        )
        metric = AnswerRelevancyMetric(threshold=0.5, model=judge, include_reason=True)
        await metric.a_measure(test_case)

        print(f"\n  [OOM AnswerRelevancy] score={metric.score:.2f} reason={metric.reason}")
        assert metric.score >= 0.5, (
            f"Diagnostic OOM peu pertinent (score={metric.score:.2f}): {metric.reason}"
        )

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_missing_envvar_diagnosis_is_relevant(self, judge):
        case_data = next(c for c in EVAL_CASES if c["name"] == "database_url_missing")
        output = await _run_a6(case_data["incident_type"], case_data["logs"])
        actual_output = _output_to_text(output)

        test_case = LLMTestCase(
            input=f"Diagnostiquer ce crash Kubernetes:\n{case_data['logs']}",
            actual_output=actual_output,
        )
        metric = AnswerRelevancyMetric(threshold=0.5, model=judge, include_reason=True)
        await metric.a_measure(test_case)

        print(f"\n  [MissingEnvVar AnswerRelevancy] score={metric.score:.2f}")
        assert metric.score >= 0.5

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_django_diagnosis_is_relevant(self, judge):
        case_data = next(c for c in EVAL_CASES if c["name"] == "django_secret_key")
        output = await _run_a6(case_data["incident_type"], case_data["logs"])
        actual_output = _output_to_text(output)

        test_case = LLMTestCase(
            input=f"Diagnostiquer ce crash Django:\n{case_data['logs']}",
            actual_output=actual_output,
        )
        metric = AnswerRelevancyMetric(threshold=0.5, model=judge, include_reason=True)
        await metric.a_measure(test_case)

        print(f"\n  [Django AnswerRelevancy] score={metric.score:.2f}")
        assert metric.score >= 0.5

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_batch_relevancy_above_average_threshold(self, judge):
        """
        Test agrégé : la relevancy moyenne sur 4 cas doit dépasser 0.5.
        Évalue la cohérence globale d'A6 sans bloquer sur un seul cas.
        """
        scores = []
        for case_data in EVAL_CASES[:4]:
            output = await _run_a6(case_data["incident_type"], case_data["logs"])
            actual_output = _output_to_text(output)
            test_case = LLMTestCase(
                input=f"Diagnostiquer:\n{case_data['logs']}",
                actual_output=actual_output,
            )
            metric = AnswerRelevancyMetric(threshold=0.5, model=judge)
            try:
                await metric.a_measure(test_case)
                scores.append(metric.score)
                print(f"\n  [{case_data['name']}] relevancy={metric.score:.2f}")
            except Exception as e:
                print(f"\n  [{case_data['name']}] erreur judge: {e}")
                scores.append(0.0)

        avg = sum(scores) / len(scores)
        print(f"\n  Relevancy moyenne : {avg:.2f}")
        assert avg >= 0.5, f"Relevancy moyenne trop faible ({avg:.2f} < 0.50)"


# ══════════════════════════════════════════════════════════════════════════════
# Classe 2 — Hallucination : A6 invente-t-il des infos absentes des logs ?
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.llm
@skip_no_ollama
class TestHallucination:
    """
    Métrique DeepEval : HallucinationMetric
    Mesure si A6 génère des affirmations non supportées par le contexte (logs).
    Score ∈ [0, 1] — score BAS = peu d'hallucination (seuil : score ≤ 0.5)

    Important : le fast-path (pattern matching Python) ne devrait JAMAIS halluciner
    car il copie les templates depuis le code. Le LLM peut halluciner sur les cas ambigus.
    """

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_oom_fast_path_no_hallucination(self, judge):
        """Le fast-path OOMKilled ne doit pas halluciner — résultat déterministe."""
        case_data = next(c for c in EVAL_CASES if c["name"] == "oom_standard")
        output = await _run_a6(case_data["incident_type"], case_data["logs"])
        actual_output = _output_to_text(output)

        test_case = LLMTestCase(
            input=f"Diagnostiquer:\n{case_data['logs']}",
            actual_output=actual_output,
            context=case_data["context"],
        )
        metric = HallucinationMetric(threshold=0.5, model=judge, include_reason=True)
        await metric.a_measure(test_case)

        print(f"\n  [OOM Hallucination] score={metric.score:.2f} (bas=bien) reason={metric.reason}")
        # Score d'hallucination BAS = peu d'hallucination = bon
        assert metric.score <= 0.5, (
            f"A6 hallucine sur OOMKilled (score={metric.score:.2f} > 0.5): {metric.reason}"
        )

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_missing_env_no_hallucination(self, judge):
        case_data = next(c for c in EVAL_CASES if c["name"] == "database_url_missing")
        output = await _run_a6(case_data["incident_type"], case_data["logs"])
        actual_output = _output_to_text(output)

        test_case = LLMTestCase(
            input=f"Diagnostiquer:\n{case_data['logs']}",
            actual_output=actual_output,
            context=case_data["context"],
        )
        metric = HallucinationMetric(threshold=0.5, model=judge)
        await metric.a_measure(test_case)

        print(f"\n  [MissingEnvVar Hallucination] score={metric.score:.2f}")
        assert metric.score <= 0.5

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_django_no_hallucination(self, judge):
        case_data = next(c for c in EVAL_CASES if c["name"] == "django_secret_key")
        output = await _run_a6(case_data["incident_type"], case_data["logs"])
        actual_output = _output_to_text(output)

        test_case = LLMTestCase(
            input=f"Diagnostiquer:\n{case_data['logs']}",
            actual_output=actual_output,
            context=case_data["context"],
        )
        metric = HallucinationMetric(threshold=0.5, model=judge)
        await metric.a_measure(test_case)

        print(f"\n  [Django Hallucination] score={metric.score:.2f}")
        assert metric.score <= 0.5


# ══════════════════════════════════════════════════════════════════════════════
# Classe 3 — Faithfulness : le diagnostic est-il fidèle au contexte ?
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.llm
@skip_no_ollama
class TestFaithfulness:
    """
    Métrique DeepEval : FaithfulnessMetric
    Mesure si le diagnostic A6 est supporté par les logs fournis comme contexte RAG.
    Score ∈ [0, 1] — seuil : 0.5

    Différence avec Hallucination :
    - Hallucination : A6 invente-t-il des choses ?
    - Faithfulness  : ce qu'A6 dit est-il cohérent avec le contexte RAG ?
    """

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_db_connection_faithful(self, judge):
        case_data = next(c for c in EVAL_CASES if c["name"] == "db_connection_refused")
        output = await _run_a6(case_data["incident_type"], case_data["logs"])
        actual_output = _output_to_text(output)

        test_case = LLMTestCase(
            input=f"Diagnostiquer:\n{case_data['logs']}",
            actual_output=actual_output,
            retrieval_context=case_data["context"],
        )
        metric = FaithfulnessMetric(threshold=0.5, model=judge, include_reason=True)
        await metric.a_measure(test_case)

        print(f"\n  [DBConnection Faithfulness] score={metric.score:.2f} reason={metric.reason}")
        assert metric.score >= 0.5

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_import_error_faithful(self, judge):
        case_data = next(c for c in EVAL_CASES if c["name"] == "uvicorn_missing")
        output = await _run_a6(case_data["incident_type"], case_data["logs"])
        actual_output = _output_to_text(output)

        test_case = LLMTestCase(
            input=f"Diagnostiquer:\n{case_data['logs']}",
            actual_output=actual_output,
            retrieval_context=case_data["context"],
        )
        metric = FaithfulnessMetric(threshold=0.5, model=judge)
        await metric.a_measure(test_case)

        print(f"\n  [ImportError Faithfulness] score={metric.score:.2f}")
        assert metric.score >= 0.5


# ══════════════════════════════════════════════════════════════════════════════
# Classe 4 — G-Eval (custom) : qualité structurelle de l'analyse 5W
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.llm
@skip_no_ollama
class TestGEvalStructure:
    """
    Métrique DeepEval : G-Eval (Generative Evaluation)
    Évaluation personnalisée avec des critères définis manuellement.

    Critères pour la structure 5W d'A6 :
    1. WHO : le service concerné est identifié
    2. WHAT : la nature du problème est claire
    3. WHEN : le moment où le problème survient est précisé
    4. WHERE : l'endroit dans le système est identifié
    5. WHY : la cause racine est expliquée
    6. FIX : une commande de correction est fournie

    Score ∈ [0, 10] — seuil : 5/10
    """

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_5w_structure_oom(self, judge):
        case_data = next(c for c in EVAL_CASES if c["name"] == "oom_standard")
        output = await _run_a6(case_data["incident_type"], case_data["logs"])
        actual_output = _output_to_text(output)

        test_case = LLMTestCase(
            input=f"Analyser ce crash:\n{case_data['logs']}",
            actual_output=actual_output,
        )
        metric = GEval(
            name="A6 Structure 5W",
            model=judge,
            evaluation_params=[
                LLMTestCaseParams.INPUT,
                LLMTestCaseParams.ACTUAL_OUTPUT,
            ],
            criteria=(
                "Évalue si le diagnostic contient toutes ces informations :\n"
                "1. L'identité du service concerné (WHO)\n"
                "2. Une description claire du problème (WHAT)\n"
                "3. Le moment où le problème survient (WHEN)\n"
                "4. L'endroit dans le système (WHERE)\n"
                "5. La cause racine expliquée (WHY)\n"
                "6. Une commande ou action corrective (FIX)\n"
                "Donne un score entre 0 et 1 selon la complétude."
            ),
            threshold=0.5,
        )
        await metric.a_measure(test_case)

        print(f"\n  [OOM G-Eval 5W] score={metric.score:.2f} reason={metric.reason}")
        assert metric.score >= 0.5

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_5w_structure_probe_failure(self, judge):
        case_data = next(c for c in EVAL_CASES if c["name"] == "probe_failure")
        output = await _run_a6(case_data["incident_type"], case_data["logs"])
        actual_output = _output_to_text(output)

        test_case = LLMTestCase(
            input=f"Analyser ce crash probe:\n{case_data['logs']}",
            actual_output=actual_output,
        )
        metric = GEval(
            name="A6 Fix Command Quality",
            model=judge,
            evaluation_params=[
                LLMTestCaseParams.INPUT,
                LLMTestCaseParams.ACTUAL_OUTPUT,
            ],
            criteria=(
                "Évalue si le diagnostic propose une commande kubectl concrète "
                "et exécutable pour corriger le problème. "
                "La commande doit être présente, complète, et adaptée au problème décrit."
                "Donne un score entre 0 et 1."
            ),
            threshold=0.5,
        )
        await metric.a_measure(test_case)

        print(f"\n  [ProbeFailure G-Eval Fix] score={metric.score:.2f}")
        assert metric.score >= 0.5


# ══════════════════════════════════════════════════════════════════════════════
# Classe 5 — Rapport synthétique : tous les cas, toutes les métriques
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.llm
@skip_no_ollama
class TestDeepEvalFullReport:
    """
    Rapport DeepEval complet sur les 8 cas du dataset.
    Lance toutes les métriques et affiche un tableau récapitulatif.
    Ce test ne bloque jamais — il sert de rapport de suivi.
    """

    @pytest.mark.asyncio
    @pytest.mark.timeout(600)
    async def test_full_evaluation_report(self, judge):
        """
        Évalue les 4 premiers cas avec AnswerRelevancy + Hallucination.
        Affiche un tableau récapitulatif avec scores par métrique.
        Le test ne fail que si TOUS les scores sont < 0.3 (dégradation totale).
        """
        print("\n")
        print("=" * 65)
        print("   AIDA — DeepEval Full Report (Ollama judge)")
        print("=" * 65)
        print(f"  Judge model : {judge.get_model_name()}")
        print(f"  Dataset     : {len(EVAL_CASES[:4])} cas")
        print()

        header = f"  {'Cas':<28} {'Relevancy':>10} {'Hallucin.':>10}"
        print(header)
        print("  " + "-" * 52)

        all_scores = []
        for case_data in EVAL_CASES[:4]:
            output = await _run_a6(case_data["incident_type"], case_data["logs"])
            actual_output = _output_to_text(output)

            test_case_rel = LLMTestCase(
                input=f"Diagnostiquer:\n{case_data['logs']}",
                actual_output=actual_output,
            )
            test_case_hal = LLMTestCase(
                input=f"Diagnostiquer:\n{case_data['logs']}",
                actual_output=actual_output,
                context=case_data["context"],
            )

            rel_score = 0.0
            hal_score = 0.0

            try:
                m_rel = AnswerRelevancyMetric(threshold=0.5, model=judge)
                await m_rel.a_measure(test_case_rel)
                rel_score = m_rel.score
            except Exception as e:
                rel_score = -1.0

            try:
                m_hal = HallucinationMetric(threshold=0.5, model=judge)
                await m_hal.a_measure(test_case_hal)
                hal_score = m_hal.score
            except Exception as e:
                hal_score = -1.0

            all_scores.extend([rel_score, hal_score])

            rel_str = f"{rel_score:.2f}" if rel_score >= 0 else "ERR"
            hal_str = f"{hal_score:.2f}" if hal_score >= 0 else "ERR"
            print(f"  {case_data['name']:<28} {rel_str:>10} {hal_str:>10}")

        valid_scores = [s for s in all_scores if s >= 0]
        if valid_scores:
            avg = sum(valid_scores) / len(valid_scores)
            print()
            print(f"  Score moyen toutes métriques : {avg:.2f}")
            print("=" * 65)

            # Ne fail que si dégradation totale (toutes métriques < 0.3)
            assert avg >= 0.3, (
                f"Dégradation totale détectée — score moyen {avg:.2f} < 0.30. "
                f"Vérifiez le modèle Ollama ou les prompts d'A6."
            )
        else:
            pytest.skip("Aucun score valide — judge LLM inaccessible")
