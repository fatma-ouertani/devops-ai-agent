"""
AIDA — Tests A6 Debug avec vrai LLM (Ollama requis).

Ces tests vérifient que l'Agent A6 produit des réponses cohérentes
quand deepseek-r1 est disponible via Ollama.

Marqués @pytest.mark.llm — exclus du CI standard.
Nécessitent : Ollama démarré + modèle deepseek-r1 téléchargé.

Lance avec :
  pytest tests/test_a6_llm.py -v -m llm -s

En CI, ces tests sont skippés automatiquement si Ollama est inaccessible.
"""
import asyncio
import os
import pytest
import httpx


# ── Détection d'Ollama ────────────────────────────────────────────────────────

def _ollama_available() -> bool:
    """Vérifie si Ollama répond sur le port configuré."""
    try:
        ollama_host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
        resp = httpx.get(f"{ollama_host}/api/tags", timeout=3.0)
        return resp.status_code == 200
    except Exception:
        return False


def _deepseek_available() -> bool:
    """Vérifie si le modèle deepseek-r1 est téléchargé dans Ollama."""
    try:
        ollama_host = os.getenv("OLLAMA_HOST", "http://localhost:11434")
        resp = httpx.get(f"{ollama_host}/api/tags", timeout=3.0)
        if resp.status_code != 200:
            return False
        models = [m["name"] for m in resp.json().get("models", [])]
        return any("deepseek" in m.lower() or "r1" in m.lower() for m in models)
    except Exception:
        return False


skip_if_no_ollama = pytest.mark.skipif(
    not _ollama_available(),
    reason="Ollama non disponible sur localhost:11434 — lancez 'ollama serve' d'abord"
)

skip_if_no_deepseek = pytest.mark.skipif(
    not _deepseek_available(),
    reason="Modèle deepseek-r1 non disponible — lancez 'ollama pull deepseek-r1:1.5b'"
)


# ══════════════════════════════════════════════════════════════════════════════
# Classe 1 — Fast-path bypass : LLM non nécessaire
# Ces tests passent SANS Ollama car le fast-path évite le LLM.
# Marqués llm pour être dans la même suite, mais ils tournent offline.
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.llm
class TestA6FastPathBypassesLLM:
    """
    Vérifie que le fast-path évite d'appeler Ollama pour les causes connues.
    Ces tests fonctionnent sans LLM — le fast-path résout tout seul.
    """

    @pytest.mark.asyncio
    async def test_oomkilled_fast_path_no_llm_call(self):
        """OOMKilled → fast-path → pas d'appel LLM."""
        from unittest.mock import AsyncMock, patch
        from backend.agents.a6_debug import run

        task = {
            "deployment_id": "llm-test-001",
            "params": {
                "service_name": "api",
                "incident_type": "CrashLoopBackOff",
                "logs": "OOMKilled\nOut of memory: Kill process 1234\nmemory limit exceeded",
                "metrics": {},
            }
        }
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("CrashLoopBackOff",
                                 "OOMKilled\nOut of memory: Kill process 1234",
                                 "api")):
            with patch("backend.agents.a6_debug.invoke_llm_stream") as mock_llm:
                result = await run(task)
                mock_llm.assert_not_called()

        assert result["status"] == "COMPLETED"
        assert result["output"]["incident_type"] == "OOMKilled"

    @pytest.mark.asyncio
    async def test_missing_envvar_fast_path_no_llm(self):
        """MissingEnvVar → fast-path → pas d'appel LLM."""
        from unittest.mock import AsyncMock, patch
        from backend.agents.a6_debug import run

        task = {
            "deployment_id": "llm-test-002",
            "params": {
                "service_name": "app",
                "incident_type": "CrashLoopBackOff",
                "logs": "KeyError: 'DATABASE_URL'\nEnvironment variable DATABASE_URL not set",
                "metrics": {},
            }
        }
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("CrashLoopBackOff",
                                 "KeyError: 'DATABASE_URL'",
                                 "app")):
            with patch("backend.agents.a6_debug.invoke_llm_stream") as mock_llm:
                result = await run(task)
                mock_llm.assert_not_called()

        assert result["output"]["incident_type"] == "MissingEnvVar"

    @pytest.mark.asyncio
    async def test_django_misconfigured_fast_path_no_llm(self):
        """DjangoMisconfigured → fast-path → pas d'appel LLM."""
        from unittest.mock import patch
        from backend.agents.a6_debug import run

        task = {
            "deployment_id": "llm-test-003",
            "params": {
                "service_name": "django-app",
                "incident_type": "CrashLoopBackOff",
                "logs": "django.core.exceptions.ImproperlyConfigured\nSECRET_KEY not set",
                "metrics": {},
            }
        }
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("CrashLoopBackOff",
                                 "django.core.exceptions.ImproperlyConfigured\nSECRET_KEY not set",
                                 "django-app")):
            with patch("backend.agents.a6_debug.invoke_llm_stream") as mock_llm:
                result = await run(task)
                mock_llm.assert_not_called()

        assert result["output"]["incident_type"] == "DjangoMisconfigured"

    @pytest.mark.asyncio
    async def test_fast_path_result_is_auto_fixable(self):
        """Les incidents fast-path connus doivent être auto-fixables."""
        from unittest.mock import patch
        from backend.agents.a6_debug import run

        task = {
            "deployment_id": "llm-test-004",
            "params": {
                "service_name": "api",
                "incident_type": "CrashLoopBackOff",
                "logs": "OOMKilled\nmemory limit exceeded",
                "metrics": {},
            }
        }
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("CrashLoopBackOff", "OOMKilled\nmemory limit exceeded", "api")):
            result = await run(task)

        output = result["output"]
        assert output.get("is_auto_fixable") is True
        assert "fix_command" in output
        assert "fix_risk" in output

    @pytest.mark.asyncio
    async def test_fast_path_confidence_above_threshold(self):
        """La confiance du fast-path doit être ≥ 0.8."""
        from unittest.mock import patch
        from backend.agents.a6_debug import run

        task = {
            "deployment_id": "llm-test-005",
            "params": {
                "service_name": "api",
                "incident_type": "CrashLoopBackOff",
                "logs": "ModuleNotFoundError: No module named 'uvicorn'",
                "metrics": {},
            }
        }
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("CrashLoopBackOff",
                                 "ModuleNotFoundError: No module named 'uvicorn'",
                                 "api")):
            result = await run(task)

        assert result["output"].get("confidence", 0) >= 0.8


# ══════════════════════════════════════════════════════════════════════════════
# Classe 2 — Tests avec vrai LLM (Ollama requis)
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.llm
@skip_if_no_ollama
@skip_if_no_deepseek
class TestA6WithRealLLM:
    """
    Tests avec vrai appel Ollama.
    Skippés automatiquement si Ollama est indisponible.
    Timeout = 120s par test (deepseek-r1:1.5b génère ~2-5 tokens/s).
    """

    @pytest.mark.asyncio
    @pytest.mark.timeout(120)
    async def test_unknown_incident_calls_llm_and_returns_completed(self):
        """
        Incident inconnu → fast-path renvoie None → LLM appelé → status COMPLETED.
        Vérifie que la réponse LLM arrive, même si elle est vide (fallback).
        """
        from unittest.mock import patch
        from backend.agents.a6_debug import run

        task = {
            "deployment_id": "llm-real-001",
            "params": {
                "service_name": "mystery-app",
                "incident_type": "CrashLoopBackOff",
                # Logs sans pattern reconnu par le fast-path → LLM requis
                "logs": (
                    "Traceback (most recent call last):\n"
                    "  File '/app/main.py', line 47, in <module>\n"
                    "    config = load_yaml_config('/etc/app/config.yaml')\n"
                    "FileNotFoundError: /etc/app/config.yaml\n"
                    "System halted."
                ),
                "metrics": {"cpu_usage": 0.0, "memory_usage": 50.0},
            }
        }
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("CrashLoopBackOff",
                                 "FileNotFoundError: /etc/app/config.yaml", "mystery-app")):
            result = await run(task)

        assert result["status"] == "COMPLETED"
        assert result["agent"] == "A6"

    @pytest.mark.asyncio
    @pytest.mark.timeout(120)
    async def test_llm_output_has_required_keys(self):
        """La sortie du chemin LLM doit contenir les mêmes clés que le fast-path."""
        from unittest.mock import patch
        from backend.agents.a6_debug import run

        task = {
            "deployment_id": "llm-real-002",
            "params": {
                "service_name": "backend",
                "incident_type": "CrashLoopBackOff",
                "logs": (
                    "RuntimeError: CUDA out of memory — "
                    "GPU allocation failed for tensor of size [1024, 512]\n"
                    "Process terminated."
                ),
                "metrics": {},
            }
        }
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("CrashLoopBackOff",
                                 "RuntimeError: CUDA out of memory", "backend")):
            result = await run(task)

        output = result["output"]
        required = ["incident_type", "root_cause", "analysis_5w", "fix_command",
                    "fix_risk", "is_auto_fixable", "confidence"]
        for key in required:
            assert key in output, f"Clé '{key}' manquante dans output A6 LLM"

    @pytest.mark.asyncio
    @pytest.mark.timeout(120)
    async def test_no_incident_type_triggers_general_analysis(self):
        """
        Quand incident_type est vide (Unknown) → A6 fait une analyse générale.
        """
        from unittest.mock import patch
        from backend.agents.a6_debug import run

        task = {
            "deployment_id": "llm-real-003",
            "params": {
                "service_name": "app",
                "incident_type": "Unknown",
                "logs": "Starting server on port 8080\nAll systems nominal",
                "metrics": {"cpu_usage": 5.0, "memory_usage": 150.0},
            }
        }
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("NoIncident", "", "")):
            result = await run(task)

        assert result["status"] == "COMPLETED"

    @pytest.mark.asyncio
    @pytest.mark.timeout(60)
    async def test_a6_llm_analysis_5w_structure(self):
        """
        La section analysis_5w doit contenir who/what/when/where/why
        (fast-path garanti, LLM non requis ici — mais test dans suite llm
        pour documentation du format attendu).
        """
        from unittest.mock import patch
        from backend.agents.a6_debug import run

        task = {
            "deployment_id": "llm-real-004",
            "params": {
                "service_name": "db-app",
                "incident_type": "CrashLoopBackOff",
                "logs": "connection refused\ncould not connect to server: Connection refused",
                "metrics": {},
            }
        }
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("CrashLoopBackOff",
                                 "connection refused\ncould not connect to server",
                                 "db-app")):
            result = await run(task)

        analysis_5w = result["output"].get("analysis_5w", {})
        for dimension in ("who", "what", "when", "where", "why"):
            assert dimension in analysis_5w, f"Dimension '{dimension}' manquante dans analysis_5w"


# ══════════════════════════════════════════════════════════════════════════════
# Classe 3 — Précision et rappel des réponses A6 (avec LLM)
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.llm
@skip_if_no_ollama
@skip_if_no_deepseek
class TestA6LLMPrecisionRecall:
    """
    Évalue la précision du chemin LLM sur des cas ambigus que le fast-path
    ne peut pas résoudre (retourne None).

    Ces tests mesurent si le LLM retourne une réponse cohérente et non vide.
    Un seuil strict (incident_type exact) n'est pas imposé ici — le LLM
    est autorisé à avoir une réponse différente mais structurellement valide.
    """

    _AMBIGUOUS_CASES = [
        {
            "name": "config_file_missing",
            "logs": (
                "FileNotFoundError: [Errno 2] No such file or directory: "
                "'/etc/app/config.yaml'\n"
                "Application cannot start without configuration."
            ),
            "incident_type": "CrashLoopBackOff",
        },
        {
            "name": "ssl_certificate_expired",
            "logs": (
                "SSL: CERTIFICATE_VERIFY_FAILED certificate verify failed: "
                "certificate has expired (_ssl.c:1123)\n"
                "Connexion sécurisée impossible."
            ),
            "incident_type": "CrashLoopBackOff",
        },
        {
            "name": "port_already_in_use",
            "logs": (
                "OSError: [Errno 98] Address already in use\n"
                "uvicorn: Failed to bind to port 8080"
            ),
            "incident_type": "CrashLoopBackOff",
        },
    ]

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_llm_returns_nonempty_incident_type_for_ambiguous(self):
        """
        Le LLM doit retourner un incident_type non vide pour des logs ambigus.
        """
        from unittest.mock import patch
        from backend.agents.a6_debug import run

        results = []
        for case in self._AMBIGUOUS_CASES:
            task = {
                "deployment_id": f"precision-{case['name']}",
                "params": {
                    "service_name": "test-svc",
                    "incident_type": case["incident_type"],
                    "logs": case["logs"],
                    "metrics": {},
                },
            }
            with patch("backend.agents.a6_debug._check_real_pod_health",
                       return_value=(case["incident_type"], case["logs"], "test-svc")):
                result = await run(task)

            incident = result["output"].get("incident_type", "")
            has_type = bool(incident) and incident != "Unknown"
            results.append(has_type)
            print(f"\n  [{case['name']}] → incident_type={incident!r} ({'OK' if has_type else 'VIDE'})")

        # Au moins 2/3 des cas ambigus doivent avoir un incident_type non vide
        success_rate = sum(results) / len(results)
        assert success_rate >= 0.6, (
            f"LLM retourne un incident_type vide trop souvent "
            f"({success_rate:.0%} < 60%) — vérifiez le modèle"
        )

    @pytest.mark.asyncio
    @pytest.mark.timeout(180)
    async def test_llm_always_returns_fix_command(self):
        """
        Le LLM doit toujours retourner un fix_command, même si vide.
        Vérifie que le champ est présent dans l'output (pas forcément utile).
        """
        from unittest.mock import patch
        from backend.agents.a6_debug import run

        for case in self._AMBIGUOUS_CASES[:2]:  # 2 cas suffisent
            task = {
                "deployment_id": f"fix-cmd-{case['name']}",
                "params": {
                    "service_name": "test-svc",
                    "incident_type": case["incident_type"],
                    "logs": case["logs"],
                    "metrics": {},
                },
            }
            with patch("backend.agents.a6_debug._check_real_pod_health",
                       return_value=(case["incident_type"], case["logs"], "test-svc")):
                result = await run(task)

            assert "fix_command" in result["output"], (
                f"fix_command manquant pour le cas '{case['name']}'"
            )

    @pytest.mark.asyncio
    @pytest.mark.timeout(60)
    async def test_llm_analysis_latency_under_5_minutes(self):
        """
        deepseek-r1:1.5b doit répondre en moins de 5 minutes même à froid.
        Test de régression si le modèle ralentit ou si Ollama est surchargé.
        """
        import time
        from unittest.mock import patch
        from backend.agents.a6_debug import run

        task = {
            "deployment_id": "latency-test-001",
            "params": {
                "service_name": "perf-app",
                "incident_type": "CrashLoopBackOff",
                "logs": (
                    "RuntimeError: Failed to initialize GPU context\n"
                    "CUDA driver version is insufficient for CUDA runtime version"
                ),
                "metrics": {},
            }
        }
        start = time.time()
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("CrashLoopBackOff",
                                 "RuntimeError: Failed to initialize GPU context",
                                 "perf-app")):
            result = await run(task)
        elapsed = time.time() - start

        assert result["status"] == "COMPLETED"
        assert elapsed < 300, (
            f"A6 LLM a pris {elapsed:.1f}s > 5 minutes — "
            f"vérifiez la charge Ollama ou utilisez un modèle plus léger"
        )
        print(f"\n  Latence LLM A6 : {elapsed:.1f}s")
