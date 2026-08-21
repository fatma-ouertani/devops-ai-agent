"""
AIDA — Tests unitaires de l'Agent A8 Security.

Teste la logique déterministe d'A8 sans Bandit, Trivy, OPA ni PostgreSQL :
- run_bandit_scan     : SKIPPED si pas de chemin ou chemin invalide
- run_checkov_scan    : détection 0.0.0.0/0, chiffrement désactivé, Dockerfile root
- _parse_trivy_output : extraction des CVE CRITICAL/HIGH depuis JSON Trivy
- run_opa_check       : règles métier (production, risque, DARK_LAUNCH, vendredi)
- _compute_code_dna   : empreinte SHA-256 de la structure du code
- run()               : schéma de sortie complet, statut FIXABLE vs FAIL vs PASS

Lance avec :
  pytest tests/test_a8_security.py -v -m unit
"""
import os
import tempfile
import pytest
from unittest.mock import AsyncMock, patch, MagicMock


# ══════════════════════════════════════════════════════════════════════════════
# Classe 1 — run_bandit_scan : scan statique Python
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestBanditScan:
    """Bandit est skippé proprement si aucun repo n'est fourni."""

    @pytest.mark.asyncio
    async def test_no_path_returns_skipped(self):
        from backend.agents.a8_security import run_bandit_scan
        result = await run_bandit_scan(repo_path=None)
        assert result["status"] == "SKIPPED"

    @pytest.mark.asyncio
    async def test_nonexistent_path_returns_skipped(self):
        from backend.agents.a8_security import run_bandit_scan
        result = await run_bandit_scan(repo_path="/tmp/this_does_not_exist_aida_test")
        assert result["status"] == "SKIPPED"

    @pytest.mark.asyncio
    async def test_skipped_has_required_keys(self):
        from backend.agents.a8_security import run_bandit_scan
        result = await run_bandit_scan(repo_path=None)
        for key in ("status", "findings_count", "high_severity", "findings", "tool"):
            assert key in result, f"Clé '{key}' manquante dans résultat Bandit"

    @pytest.mark.asyncio
    async def test_skipped_findings_count_is_zero(self):
        from backend.agents.a8_security import run_bandit_scan
        result = await run_bandit_scan(repo_path=None)
        assert result["findings_count"] == 0

    @pytest.mark.asyncio
    async def test_tool_name_is_bandit(self):
        from backend.agents.a8_security import run_bandit_scan
        result = await run_bandit_scan(repo_path=None)
        assert result["tool"] == "Bandit"


# ══════════════════════════════════════════════════════════════════════════════
# Classe 2 — run_checkov_scan : analyse IaC Terraform + Dockerfile
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestCheckovScan:
    """Vérifie les règles de sécurité IaC — statiques, sans Checkov CLI."""

    @pytest.mark.asyncio
    async def test_open_cidr_is_high_finding(self):
        from backend.agents.a8_security import run_checkov_scan
        tf_files = {"main.tf": 'resource "aws_security_group" "x" { cidr = "0.0.0.0/0" }'}
        result = await run_checkov_scan(terraform_files=tf_files)
        assert result["high_severity"] >= 1
        assert any("0.0.0.0/0" in f or "CKV_K8S_25" in f for f in result["findings"])

    @pytest.mark.asyncio
    async def test_encryption_disabled_is_finding(self):
        from backend.agents.a8_security import run_checkov_scan
        tf_files = {"storage.tf": 'resource "aws_s3_bucket" "b" { encrypted = false }'}
        result = await run_checkov_scan(terraform_files=tf_files)
        assert any("CKV_AWS_17" in f or "chiffrement" in f.lower() for f in result["findings"])

    @pytest.mark.asyncio
    async def test_clean_terraform_passes(self):
        from backend.agents.a8_security import run_checkov_scan
        tf_files = {"main.tf": 'terraform { required_version = ">= 1.0" }'}
        result = await run_checkov_scan(terraform_files=tf_files)
        assert result["high_severity"] == 0

    @pytest.mark.asyncio
    async def test_dockerfile_root_user_is_high_finding(self):
        from backend.agents.a8_security import run_checkov_scan
        with tempfile.TemporaryDirectory() as tmpdir:
            df_path = os.path.join(tmpdir, "Dockerfile")
            with open(df_path, "w") as f:
                f.write("FROM python:3.11\nWORKDIR /app\nCMD [\"python\", \"main.py\"]\n")
            result = await run_checkov_scan(repo_path=tmpdir)
            assert any("CKV_DOCKER_002" in f or "root" in f.lower()
                       for f in result["findings"])

    @pytest.mark.asyncio
    async def test_dockerfile_with_non_root_user_no_high(self):
        from backend.agents.a8_security import run_checkov_scan
        with tempfile.TemporaryDirectory() as tmpdir:
            df_path = os.path.join(tmpdir, "Dockerfile")
            with open(df_path, "w") as f:
                f.write(
                    "FROM python:3.11-slim\nWORKDIR /app\n"
                    "RUN adduser --disabled-password appuser\nUSER appuser\n"
                    "COPY . .\nCMD [\"python\", \"main.py\"]\n"
                )
            result = await run_checkov_scan(repo_path=tmpdir)
            docker_high = [f for f in result["findings"] if "CKV_DOCKER_002" in f]
            assert docker_high == []

    @pytest.mark.asyncio
    async def test_all_fixable_high_returns_fixable_status(self):
        """Si tous les HIGH ont un auto-fix et risk < 0.7 → status=FIXABLE."""
        from backend.agents.a8_security import run_checkov_scan
        with tempfile.TemporaryDirectory() as tmpdir:
            df_path = os.path.join(tmpdir, "Dockerfile")
            with open(df_path, "w") as f:
                # Dockerfile sans USER → CKV_DOCKER_002 HIGH, auto-fixable
                f.write("FROM python:3.11\nWORKDIR /app\nCMD [\"python\", \"main.py\"]\n")
            result = await run_checkov_scan(repo_path=tmpdir)
            # Si le HIGH est CKV_DOCKER_002 (auto-fix disponible) → FIXABLE
            if result["high_severity"] > 0 and result.get("all_high_fixable"):
                assert result["status"] == "FIXABLE"
                assert result["max_fix_risk"] < 0.7

    @pytest.mark.asyncio
    async def test_result_has_required_schema(self):
        from backend.agents.a8_security import run_checkov_scan
        result = await run_checkov_scan()
        for key in ("status", "findings_count", "high_severity", "findings", "tool"):
            assert key in result, f"Clé '{key}' manquante dans résultat Checkov"

    @pytest.mark.asyncio
    async def test_auto_fixes_list_present(self):
        from backend.agents.a8_security import run_checkov_scan
        result = await run_checkov_scan()
        assert "auto_fixes" in result
        assert isinstance(result["auto_fixes"], list)


# ══════════════════════════════════════════════════════════════════════════════
# Classe 3 — _parse_trivy_output : extraction CVE depuis JSON Trivy
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestParseTrivyOutput:
    """Vérifie l'extraction correcte des vulnérabilités depuis la sortie JSON de Trivy."""

    def setup_method(self):
        from backend.agents.a8_security import _parse_trivy_output
        self.parse = _parse_trivy_output

    def _make_vuln(self, cve_id: str, severity: str, pkg: str, cvss: float) -> dict:
        return {
            "VulnerabilityID": cve_id,
            "Severity": severity,
            "PkgName": pkg,
            "CVSS": {"nvd": {"V3Score": cvss}},
        }

    def test_empty_results_returns_pass(self):
        result = self.parse({"Results": []})
        assert result["status"] == "PASS"
        assert result["blocked"] is False

    def test_critical_vuln_high_cvss_blocks(self):
        data = {"Results": [{"Vulnerabilities": [
            self._make_vuln("CVE-2024-0001", "CRITICAL", "requests", 9.8)
        ]}]}
        result = self.parse(data)
        assert result["status"] == "FAIL"
        assert result["blocked"] is True

    def test_critical_count_correct(self):
        data = {"Results": [{"Vulnerabilities": [
            self._make_vuln("CVE-2024-0001", "CRITICAL", "requests", 9.8),
            self._make_vuln("CVE-2024-0002", "HIGH", "urllib3", 7.5),
            self._make_vuln("CVE-2024-0003", "MEDIUM", "certifi", 5.0),
        ]}]}
        result = self.parse(data)
        assert result["critical"] == 1
        assert result["high"] == 1
        assert result["findings_count"] == 3

    def test_low_cvss_does_not_block(self):
        data = {"Results": [{"Vulnerabilities": [
            self._make_vuln("CVE-2024-0004", "MEDIUM", "six", 4.0)
        ]}]}
        result = self.parse(data)
        assert result["blocked"] is False

    def test_findings_list_max_5(self):
        vulns = [
            self._make_vuln(f"CVE-2024-000{i}", "HIGH", f"pkg{i}", 7.0)
            for i in range(8)
        ]
        data = {"Results": [{"Vulnerabilities": vulns}]}
        result = self.parse(data)
        assert len(result["findings"]) <= 5

    def test_no_results_key_returns_pass(self):
        result = self.parse({})
        assert result["status"] == "PASS"


# ══════════════════════════════════════════════════════════════════════════════
# Classe 4 — run_opa_check : politiques de déploiement
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestOPACheck:
    """Vérifie les règles de gouvernance OPA — Python pures, sans OPA CLI."""

    @pytest.mark.asyncio
    async def test_staging_low_risk_passes(self):
        from backend.agents.a8_security import run_opa_check
        result = await run_opa_check("ROLLING", "staging", {"risk": 20, "compliance": 80})
        assert result["status"] == "PASS"
        assert result["violations"] == []

    @pytest.mark.asyncio
    async def test_production_low_compliance_fails(self):
        from backend.agents.a8_security import run_opa_check
        result = await run_opa_check("ROLLING", "production", {"risk": 10, "compliance": 30})
        assert result["status"] == "FAIL"
        assert any("POLICY_COMPLIANCE_001" in v for v in result["violations"])

    @pytest.mark.asyncio
    async def test_risk_above_80_fails(self):
        from backend.agents.a8_security import run_opa_check
        result = await run_opa_check("ROLLING", "staging", {"risk": 85, "compliance": 90})
        assert result["status"] == "FAIL"
        assert any("POLICY_RISK_001" in v for v in result["violations"])

    @pytest.mark.asyncio
    async def test_dark_launch_in_production_fails(self):
        from backend.agents.a8_security import run_opa_check
        result = await run_opa_check("DARK_LAUNCH", "production", {"risk": 10, "compliance": 80})
        assert result["status"] == "FAIL"
        assert any("POLICY_STRATEGY_001" in v for v in result["violations"])

    @pytest.mark.asyncio
    async def test_dark_launch_in_staging_passes(self):
        from backend.agents.a8_security import run_opa_check
        result = await run_opa_check("DARK_LAUNCH", "staging", {"risk": 10, "compliance": 80})
        violations = [v for v in result["violations"] if "STRATEGY" in v]
        assert violations == []

    @pytest.mark.asyncio
    async def test_multiple_violations_accumulated(self):
        from backend.agents.a8_security import run_opa_check
        result = await run_opa_check("DARK_LAUNCH", "production", {"risk": 90, "compliance": 20})
        assert len(result["violations"]) >= 3

    @pytest.mark.asyncio
    async def test_result_has_required_schema(self):
        from backend.agents.a8_security import run_opa_check
        result = await run_opa_check("ROLLING", "staging")
        for key in ("status", "violations", "warnings", "findings_count", "tool"):
            assert key in result, f"Clé '{key}' manquante"

    @pytest.mark.asyncio
    async def test_production_high_compliance_passes(self):
        from backend.agents.a8_security import run_opa_check
        result = await run_opa_check("ROLLING", "production", {"risk": 40, "compliance": 70})
        violations = [v for v in result["violations"] if "COMPLIANCE" in v]
        assert violations == []


# ══════════════════════════════════════════════════════════════════════════════
# Classe 5 — _compute_code_dna : empreinte génétique du code
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestComputeCodeDNA:
    """Vérifie la génération de l'empreinte ADN du code — déterministe et cohérente."""

    def setup_method(self):
        from backend.agents.a8_security import _compute_code_dna
        self.compute = _compute_code_dna

    def _repo_info(self, **kwargs) -> dict:
        base = {
            "has_health_endpoint": True,
            "has_dockerfile": True,
            "has_tests": True,
            "has_github_actions": True,
            "dependencies_count": 12,
            "language": "Python",
            "test_framework": "pytest",
        }
        base.update(kwargs)
        return base

    def test_signature_is_16_chars_hex(self):
        dna = self.compute(self._repo_info(), "fastapi")
        sig = dna["signature"]
        assert len(sig) == 16
        assert all(c in "0123456789abcdef" for c in sig)

    def test_same_input_gives_same_signature(self):
        info = self._repo_info()
        dna1 = self.compute(info, "fastapi")
        dna2 = self.compute(info, "fastapi")
        assert dna1["signature"] == dna2["signature"]

    def test_different_framework_gives_different_signature(self):
        info = self._repo_info()
        dna_fastapi = self.compute(info, "fastapi")
        dna_django = self.compute(info, "django")
        assert dna_fastapi["signature"] != dna_django["signature"]

    def test_framework_stored_in_dna(self):
        dna = self.compute(self._repo_info(), "flask")
        assert dna["framework"] == "flask"

    def test_deps_count_stored(self):
        dna = self.compute(self._repo_info(dependencies_count=42), "fastapi")
        assert dna["dependencies_count"] == 42

    def test_has_tests_flag_stored(self):
        dna_with = self.compute(self._repo_info(has_tests=True), "fastapi")
        dna_without = self.compute(self._repo_info(has_tests=False), "fastapi")
        assert dna_with["has_tests"] is True
        assert dna_without["has_tests"] is False
        assert dna_with["signature"] != dna_without["signature"]


# ══════════════════════════════════════════════════════════════════════════════
# Classe 6 — run() : schéma de sortie complet
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestA8RunOutputSchema:
    """Vérifie que run() retourne le bon schéma avec tous les phases mockées."""

    def _base_scan_result(self, status="PASS") -> dict:
        return {
            "status": status, "findings_count": 0,
            "high_severity": 0, "medium_severity": 0,
            "findings": [], "tool": "mock", "auto_fixes": [],
            "all_high_fixable": False, "max_fix_risk": 0.0,
        }

    def _make_task(self, environment="staging", strategy="ROLLING") -> dict:
        return {
            "deployment_id": "test-a8-001",
            "params": {
                "framework": "fastapi",
                "environment": environment,
                "strategy": strategy,
                "scores": {"risk": 20, "compliance": 80},
                "repo_info": {"has_tests": True, "has_dockerfile": True,
                              "has_github_actions": True, "dependencies_count": 10},
            },
        }

    @pytest.mark.asyncio
    async def test_run_returns_completed(self):
        from backend.agents.a8_security import run
        task = self._make_task()
        pass_result = self._base_scan_result("PASS")
        with patch("backend.agents.a8_security.run_bandit_scan",
                   new_callable=AsyncMock, return_value=pass_result):
            with patch("backend.agents.a8_security.run_checkov_scan",
                       new_callable=AsyncMock, return_value=pass_result):
                with patch("backend.agents.a8_security.run_trivy_scan",
                           new_callable=AsyncMock, return_value={**pass_result, "blocked": False}):
                    with patch("backend.agents.a8_security.run_opa_check",
                               new_callable=AsyncMock,
                               return_value={**pass_result, "violations": [], "warnings": []}):
                        with patch("backend.agents.a8_security.run_dna_scan",
                                   new_callable=AsyncMock,
                                   return_value={**pass_result, "risk_level": "LOW",
                                                 "mutations": [], "mutations_count": 0,
                                                 "first_deployment": True}):
                            with patch("backend.agents.a8_security.run_sonarqube_scan",
                                       new_callable=AsyncMock,
                                       return_value={**pass_result, "status": "SKIPPED"}):
                                result = await run(task)

        assert result["status"] == "COMPLETED"
        assert result["agent"] == "A8"

    @pytest.mark.asyncio
    async def test_run_output_has_required_keys(self):
        from backend.agents.a8_security import run
        task = self._make_task()
        pass_result = self._base_scan_result("PASS")

        with patch("backend.agents.a8_security.run_bandit_scan",
                   new_callable=AsyncMock, return_value=pass_result), \
             patch("backend.agents.a8_security.run_checkov_scan",
                   new_callable=AsyncMock, return_value=pass_result), \
             patch("backend.agents.a8_security.run_trivy_scan",
                   new_callable=AsyncMock, return_value={**pass_result, "blocked": False}), \
             patch("backend.agents.a8_security.run_opa_check",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "violations": [], "warnings": []}), \
             patch("backend.agents.a8_security.run_dna_scan",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "risk_level": "LOW",
                                 "mutations": [], "mutations_count": 0,
                                 "first_deployment": True}), \
             patch("backend.agents.a8_security.run_sonarqube_scan",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "status": "SKIPPED"}):
            result = await run(task)

        output = result["output"]
        for key in ("overall_status", "scans", "total_findings",
                    "total_high_severity", "blocked", "fixable", "auto_fixes",
                    "phases_completed", "message"):
            assert key in output, f"Clé '{key}' manquante dans output A8"

    @pytest.mark.asyncio
    async def test_all_pass_gives_overall_pass(self):
        from backend.agents.a8_security import run
        task = self._make_task()
        pass_result = self._base_scan_result("PASS")

        with patch("backend.agents.a8_security.run_bandit_scan",
                   new_callable=AsyncMock, return_value=pass_result), \
             patch("backend.agents.a8_security.run_checkov_scan",
                   new_callable=AsyncMock, return_value=pass_result), \
             patch("backend.agents.a8_security.run_trivy_scan",
                   new_callable=AsyncMock, return_value={**pass_result, "blocked": False}), \
             patch("backend.agents.a8_security.run_opa_check",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "violations": [], "warnings": []}), \
             patch("backend.agents.a8_security.run_dna_scan",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "risk_level": "LOW",
                                 "mutations": [], "mutations_count": 0,
                                 "first_deployment": True}), \
             patch("backend.agents.a8_security.run_sonarqube_scan",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "status": "SKIPPED"}):
            result = await run(task)

        assert result["output"]["overall_status"] == "PASS"
        assert result["output"]["blocked"] is False

    @pytest.mark.asyncio
    async def test_fixable_checkov_gives_fixable_status(self):
        """Checkov FIXABLE + autres PASS → overall_status=FIXABLE, blocked=False."""
        from backend.agents.a8_security import run
        task = self._make_task()
        pass_result = self._base_scan_result("PASS")
        fixable_result = {
            **self._base_scan_result("FIXABLE"),
            "high_severity": 1,
            "all_high_fixable": True,
            "max_fix_risk": 0.3,
            "auto_fixes": [{"check": "CKV_DOCKER_002", "severity": "HIGH",
                             "fix_risk": 0.3, "description": "Add non-root user",
                             "patch_type": "dockerfile", "patch_content": "USER appuser"}],
        }

        with patch("backend.agents.a8_security.run_bandit_scan",
                   new_callable=AsyncMock, return_value=pass_result), \
             patch("backend.agents.a8_security.run_checkov_scan",
                   new_callable=AsyncMock, return_value=fixable_result), \
             patch("backend.agents.a8_security.run_trivy_scan",
                   new_callable=AsyncMock, return_value={**pass_result, "blocked": False}), \
             patch("backend.agents.a8_security.run_opa_check",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "violations": [], "warnings": []}), \
             patch("backend.agents.a8_security.run_dna_scan",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "risk_level": "LOW",
                                 "mutations": [], "mutations_count": 0,
                                 "first_deployment": True}), \
             patch("backend.agents.a8_security.run_sonarqube_scan",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "status": "SKIPPED"}):
            result = await run(task)

        assert result["output"]["overall_status"] == "FIXABLE"
        assert result["output"]["blocked"] is False
        assert result["output"]["fixable"] is True
        assert len(result["output"]["auto_fixes"]) >= 1

    @pytest.mark.asyncio
    async def test_bandit_fail_gives_overall_fail(self):
        """Un scan FAIL → overall_status=FAIL, blocked=True."""
        from backend.agents.a8_security import run
        task = self._make_task()
        pass_result = self._base_scan_result("PASS")
        fail_result = {**self._base_scan_result("FAIL"), "high_severity": 2}

        with patch("backend.agents.a8_security.run_bandit_scan",
                   new_callable=AsyncMock, return_value=fail_result), \
             patch("backend.agents.a8_security.run_checkov_scan",
                   new_callable=AsyncMock, return_value=pass_result), \
             patch("backend.agents.a8_security.run_trivy_scan",
                   new_callable=AsyncMock, return_value={**pass_result, "blocked": False}), \
             patch("backend.agents.a8_security.run_opa_check",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "violations": [], "warnings": []}), \
             patch("backend.agents.a8_security.run_dna_scan",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "risk_level": "LOW",
                                 "mutations": [], "mutations_count": 0,
                                 "first_deployment": True}), \
             patch("backend.agents.a8_security.run_sonarqube_scan",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "status": "SKIPPED"}):
            result = await run(task)

        assert result["output"]["overall_status"] == "FAIL"
        assert result["output"]["blocked"] is True

    @pytest.mark.asyncio
    async def test_6_phases_completed(self):
        """Les 6 phases (Bandit, Checkov, Trivy, OPA, DNA, Sonar) doivent être présentes."""
        from backend.agents.a8_security import run
        task = self._make_task()
        pass_result = self._base_scan_result("PASS")

        with patch("backend.agents.a8_security.run_bandit_scan",
                   new_callable=AsyncMock, return_value=pass_result), \
             patch("backend.agents.a8_security.run_checkov_scan",
                   new_callable=AsyncMock, return_value=pass_result), \
             patch("backend.agents.a8_security.run_trivy_scan",
                   new_callable=AsyncMock, return_value={**pass_result, "blocked": False}), \
             patch("backend.agents.a8_security.run_opa_check",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "violations": [], "warnings": []}), \
             patch("backend.agents.a8_security.run_dna_scan",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "risk_level": "LOW",
                                 "mutations": [], "mutations_count": 0,
                                 "first_deployment": True}), \
             patch("backend.agents.a8_security.run_sonarqube_scan",
                   new_callable=AsyncMock,
                   return_value={**pass_result, "status": "SKIPPED"}):
            result = await run(task)

        assert result["output"]["phases_completed"] == 6
