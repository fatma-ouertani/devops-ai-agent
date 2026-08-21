"""
AIDA — Tests unitaires de l'Agent A5 Monitoring.

Teste la logique déterministe d'A5 sans Prometheus, Grafana ni Redis :
- _safe_float        : conversion sécurisée NaN/Inf/None → 0.0
- _sanitize_metrics  : nettoyage d'un dict de métriques
- detect_anomalies   : règles Python pures sur les seuils
- _build_grafana_dashboard : structure des panels Grafana
- run_opa_check      : politiques OPA (via a8_security)
- run()              : schéma de sortie, mocks Prometheus + Grafana

Lance avec :
  pytest tests/test_a5_monitoring.py -v -m unit
"""
import math
import pytest
from unittest.mock import AsyncMock, patch, MagicMock


# ══════════════════════════════════════════════════════════════════════════════
# Classe 1 — _safe_float : conversion robuste vers float
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestSafeFloat:
    """Vérifie que _safe_float ne laisse jamais passer NaN, Inf ou None."""

    def setup_method(self):
        from backend.agents.a5_monitoring import _safe_float
        self.safe = _safe_float

    def test_none_returns_zero(self):
        assert self.safe(None) == 0.0

    def test_nan_returns_zero(self):
        assert self.safe(float("nan")) == 0.0

    def test_positive_inf_returns_zero(self):
        assert self.safe(float("inf")) == 0.0

    def test_negative_inf_returns_zero(self):
        assert self.safe(float("-inf")) == 0.0

    def test_valid_float_returned(self):
        assert self.safe(3.14) == 3.14

    def test_zero_returned(self):
        assert self.safe(0) == 0.0

    def test_string_number_converted(self):
        assert self.safe("1.5") == 1.5

    def test_invalid_string_returns_zero(self):
        assert self.safe("not_a_number") == 0.0

    def test_math_nan_returns_zero(self):
        assert self.safe(math.nan) == 0.0

    def test_integer_converted(self):
        assert self.safe(42) == 42.0


# ══════════════════════════════════════════════════════════════════════════════
# Classe 2 — _sanitize_metrics : nettoyage complet d'un dict
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestSanitizeMetrics:
    """_sanitize_metrics doit garantir qu'aucun NaN ne passe dans le JSON de sortie."""

    def setup_method(self):
        from backend.agents.a5_monitoring import _sanitize_metrics
        self.sanitize = _sanitize_metrics

    def test_nan_values_replaced(self):
        raw = {"error_rate": float("nan"), "cpu_usage": 42.0}
        clean = self.sanitize(raw)
        assert clean["error_rate"] == 0.0
        assert clean["cpu_usage"] == 42.0

    def test_inf_values_replaced(self):
        raw = {"latency_p95": float("inf"), "memory_usage": 200.0}
        clean = self.sanitize(raw)
        assert clean["latency_p95"] == 0.0

    def test_none_values_replaced(self):
        raw = {"error_rate": None, "request_rate": 5.0}
        clean = self.sanitize(raw)
        assert clean["error_rate"] == 0.0

    def test_valid_dict_unchanged(self):
        raw = {"error_rate": 0.02, "cpu_usage": 55.0, "memory_usage": 300.0}
        clean = self.sanitize(raw)
        assert clean == raw

    def test_output_is_json_serializable(self):
        import json
        raw = {"a": float("nan"), "b": 1.0, "c": None}
        clean = self.sanitize(raw)
        # Ne doit pas lever ValueError: NaN is not JSON compliant
        serialized = json.dumps(clean)
        assert "NaN" not in serialized
        assert "Infinity" not in serialized


# ══════════════════════════════════════════════════════════════════════════════
# Classe 3 — detect_anomalies : règles de détection sur seuils
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestDetectAnomalies:
    """Vérifie que detect_anomalies retourne les bonnes alertes selon les seuils."""

    def setup_method(self):
        from backend.agents.a5_monitoring import detect_anomalies
        self.detect = detect_anomalies

    def _base_metrics(self, **overrides) -> dict:
        base = {
            "error_rate": 0.0,
            "latency_p95": 0.5,
            "cpu_usage": 30.0,
            "memory_usage": 200.0,
        }
        base.update(overrides)
        return base

    def test_no_anomaly_when_all_normal(self):
        anomalies = self.detect(self._base_metrics(), "my-svc")
        assert anomalies == []

    def test_high_error_rate_detected(self):
        metrics = self._base_metrics(error_rate=0.08)
        anomalies = self.detect(metrics, "my-svc")
        types = [a["type"] for a in anomalies]
        assert "HIGH_ERROR_RATE" in types

    def test_error_rate_above_10pct_is_critical(self):
        metrics = self._base_metrics(error_rate=0.15)
        anomalies = self.detect(metrics, "my-svc")
        err = next(a for a in anomalies if a["type"] == "HIGH_ERROR_RATE")
        assert err["severity"] == "critical"

    def test_error_rate_between_5_and_10_is_high(self):
        metrics = self._base_metrics(error_rate=0.07)
        anomalies = self.detect(metrics, "my-svc")
        err = next(a for a in anomalies if a["type"] == "HIGH_ERROR_RATE")
        assert err["severity"] == "high"

    def test_high_latency_detected(self):
        metrics = self._base_metrics(latency_p95=3.0)
        anomalies = self.detect(metrics, "my-svc")
        types = [a["type"] for a in anomalies]
        assert "HIGH_LATENCY" in types

    def test_latency_above_5s_is_critical(self):
        metrics = self._base_metrics(latency_p95=6.0)
        anomalies = self.detect(metrics, "my-svc")
        lat = next(a for a in anomalies if a["type"] == "HIGH_LATENCY")
        assert lat["severity"] == "critical"

    def test_high_cpu_detected(self):
        metrics = self._base_metrics(cpu_usage=90.0)
        anomalies = self.detect(metrics, "my-svc")
        types = [a["type"] for a in anomalies]
        assert "HIGH_CPU" in types

    def test_cpu_below_80_no_alert(self):
        metrics = self._base_metrics(cpu_usage=75.0)
        anomalies = self.detect(metrics, "my-svc")
        types = [a["type"] for a in anomalies]
        assert "HIGH_CPU" not in types

    def test_high_memory_detected(self):
        metrics = self._base_metrics(memory_usage=900.0)
        anomalies = self.detect(metrics, "my-svc")
        types = [a["type"] for a in anomalies]
        assert "HIGH_MEMORY" in types

    def test_memory_above_1gb_is_high_severity(self):
        metrics = self._base_metrics(memory_usage=1200.0)
        anomalies = self.detect(metrics, "my-svc")
        mem = next(a for a in anomalies if a["type"] == "HIGH_MEMORY")
        assert mem["severity"] == "high"

    def test_multiple_anomalies_returned(self):
        metrics = self._base_metrics(error_rate=0.12, cpu_usage=95.0)
        anomalies = self.detect(metrics, "my-svc")
        types = [a["type"] for a in anomalies]
        assert "HIGH_ERROR_RATE" in types
        assert "HIGH_CPU" in types

    def test_anomaly_contains_service_name(self):
        metrics = self._base_metrics(error_rate=0.1)
        anomalies = self.detect(metrics, "critical-service")
        assert all(a["service"] == "critical-service" for a in anomalies)

    def test_anomaly_contains_threshold(self):
        metrics = self._base_metrics(error_rate=0.08)
        anomalies = self.detect(metrics, "svc")
        err = next(a for a in anomalies if a["type"] == "HIGH_ERROR_RATE")
        assert "threshold" in err
        assert err["threshold"] == 0.05

    def test_nan_metrics_do_not_trigger_anomaly(self):
        # _safe_float doit sanitiser avant detect_anomalies
        from backend.agents.a5_monitoring import _sanitize_metrics
        raw = {"error_rate": float("nan"), "cpu_usage": float("nan")}
        metrics = _sanitize_metrics(raw)
        anomalies = self.detect(metrics, "svc")
        assert anomalies == []


# ══════════════════════════════════════════════════════════════════════════════
# Classe 4 — _build_grafana_dashboard : structure JSON du dashboard
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestBuildGrafanaDashboard:
    """Vérifie que le dashboard Grafana généré a la bonne structure."""

    def setup_method(self):
        from backend.agents.a5_monitoring import _build_grafana_dashboard
        self.build = _build_grafana_dashboard

    def test_has_dashboard_key(self):
        result = self.build("myapp", "fastapi")
        assert "dashboard" in result

    def test_six_panels_generated(self):
        result = self.build("myapp", "flask")
        panels = result["dashboard"]["panels"]
        assert len(panels) == 6

    def test_title_contains_service_name(self):
        result = self.build("my-service", "django")
        assert "my-service" in result["dashboard"]["title"]

    def test_tags_include_aida_and_service(self):
        result = self.build("api", "fastapi")
        tags = result["dashboard"]["tags"]
        assert "aida" in tags
        assert "api" in tags

    def test_refresh_interval_set(self):
        result = self.build("api", "fastapi")
        assert result["dashboard"]["refresh"] == "30s"

    def test_each_panel_has_required_fields(self):
        result = self.build("api", "fastapi")
        for panel in result["dashboard"]["panels"]:
            assert "id" in panel
            assert "title" in panel
            assert "type" in panel
            assert "targets" in panel

    def test_overwrite_is_true(self):
        result = self.build("api", "fastapi")
        assert result["overwrite"] is True

    def test_folder_id_is_zero(self):
        result = self.build("api", "fastapi")
        assert result["folderId"] == 0


# ══════════════════════════════════════════════════════════════════════════════
# Classe 5 — run() : schéma de sortie avec Prometheus + Grafana mockés
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestA5RunOutputSchema:
    """Vérifie que run() retourne le bon schéma même quand Prometheus est indisponible."""

    @pytest.mark.asyncio
    async def test_run_returns_completed(self):
        task = {
            "deployment_id": "test-deploy-001",
            "params": {"framework": "fastapi", "environment": "staging"},
        }
        with patch("backend.agents.a5_monitoring.collect_metrics",
                   new_callable=AsyncMock,
                   return_value={"error_rate": 0.0, "latency_p95": 0.5,
                                 "cpu_usage": 30.0, "memory_usage": 200.0}):
            with patch("backend.agents.a5_monitoring.create_grafana_dashboard",
                       new_callable=AsyncMock,
                       return_value={"success": False, "message": "Grafana non disponible"}):
                from backend.agents.a5_monitoring import run
                result = await run(task)

        assert result["status"] == "COMPLETED"
        assert result["agent"] == "A5"

    @pytest.mark.asyncio
    async def test_run_output_has_required_keys(self):
        task = {
            "deployment_id": "test-deploy-002",
            "params": {"framework": "flask", "environment": "staging"},
        }
        with patch("backend.agents.a5_monitoring.collect_metrics",
                   new_callable=AsyncMock,
                   return_value={"error_rate": 0.0, "latency_p95": 0.0,
                                 "cpu_usage": 0.0, "memory_usage": 0.0}):
            with patch("backend.agents.a5_monitoring.create_grafana_dashboard",
                       new_callable=AsyncMock,
                       return_value={"success": False}):
                from backend.agents.a5_monitoring import run
                result = await run(task)

        output = result["output"]
        for key in ("metrics", "anomalies_count", "anomalies", "dashboard", "message"):
            assert key in output, f"Clé '{key}' manquante dans output"

    @pytest.mark.asyncio
    async def test_run_detects_anomaly_when_cpu_high(self):
        task = {
            "deployment_id": "test-deploy-003",
            "params": {"framework": "fastapi", "environment": "staging"},
        }
        with patch("backend.agents.a5_monitoring.collect_metrics",
                   new_callable=AsyncMock,
                   return_value={"error_rate": 0.0, "latency_p95": 0.5,
                                 "cpu_usage": 95.0, "memory_usage": 200.0}):
            with patch("backend.agents.a5_monitoring.analyze_anomalies_with_llm",
                       new_callable=AsyncMock,
                       return_value={"analysis": "CPU critique", "actions": [], "trigger_a6": False}):
                with patch("backend.agents.a5_monitoring.create_grafana_dashboard",
                           new_callable=AsyncMock,
                           return_value={"success": False}):
                    from backend.agents.a5_monitoring import run
                    result = await run(task)

        assert result["output"]["anomalies_count"] >= 1

    @pytest.mark.asyncio
    async def test_metrics_sanitized_in_output(self):
        """Les métriques NaN/Inf ne doivent pas sortir dans l'output."""
        import json
        task = {
            "deployment_id": "test-deploy-004",
            "params": {"framework": "fastapi", "environment": "staging"},
        }
        with patch("backend.agents.a5_monitoring.collect_metrics",
                   new_callable=AsyncMock,
                   return_value={"error_rate": float("nan"), "cpu_usage": float("inf")}):
            with patch("backend.agents.a5_monitoring.create_grafana_dashboard",
                       new_callable=AsyncMock,
                       return_value={"success": False}):
                from backend.agents.a5_monitoring import run
                result = await run(task)

        # L'output doit être sérialisable sans ValueError: NaN is not JSON compliant
        serialized = json.dumps(result)
        assert "NaN" not in serialized
        assert "Infinity" not in serialized
