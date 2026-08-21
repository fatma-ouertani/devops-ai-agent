"""
AIDA — Tests pytest avec assertions réelles pour A2, A3, A4, A6.
Tous les tests sont déterministes et ne nécessitent pas Ollama ni K8s.
"""
import json
import pytest


# ═══════════════════════════════════════════════════════════════════════════════
# A2 — Infrastructure Terraform
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestA2Infrastructure:

    @pytest.mark.asyncio
    async def test_generates_terraform_files(self, base_task, mock_llm):
        from backend.agents.a2_infrastructure import run
        result = await run(base_task)

        assert result["status"] == "COMPLETED", f"Status inattendu: {result['status']}"
        assert "files" in result["output"], "Champ 'files' absent de l'output"
        files = result["output"]["files"]
        assert len(files) > 0, "Aucun fichier Terraform généré"

    @pytest.mark.asyncio
    async def test_main_tf_has_required_blocks(self, base_task, mock_llm):
        from backend.agents.a2_infrastructure import run
        result = await run(base_task)

        files = result["output"]["files"]
        assert "main.tf" in files, "main.tf absent — fichier obligatoire"
        content = files["main.tf"].lower()
        assert "resource" in content, "Aucun bloc 'resource' dans main.tf"
        assert "provider" in content or "terraform" in content, \
            "Bloc 'provider' ou 'terraform' absent"

    @pytest.mark.asyncio
    async def test_variables_tf_generated(self, base_task, mock_llm):
        from backend.agents.a2_infrastructure import run
        result = await run(base_task)

        files = result["output"]["files"]
        has_vars = any("variable" in name or "var" in name for name in files)
        assert has_vars, f"Aucun fichier variables.tf — fichiers: {list(files.keys())}"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("framework,expected_resource", [
        ("fastapi",  "kubernetes"),
        ("flask",    "kubernetes"),
        ("django",   "kubernetes"),
    ])
    async def test_framework_specific_resources(self, deployment_id, mock_llm,
                                                framework, expected_resource):
        from backend.agents.a2_infrastructure import run
        task = {
            "deployment_id": deployment_id,
            "params": {"language": "python", "framework": framework,
                       "environment": "staging", "strategy": "ROLLING"},
        }
        result = await run(task)
        assert result["status"] == "COMPLETED"
        all_content = " ".join(result["output"]["files"].values()).lower()
        assert expected_resource in all_content, \
            f"'{expected_resource}' absent pour framework={framework}"

    @pytest.mark.asyncio
    async def test_output_schema(self, base_task, mock_llm):
        from backend.agents.a2_infrastructure import run
        result = await run(base_task)

        output = result["output"]
        required_fields = ["files", "framework", "human_approval_required"]
        for field in required_fields:
            assert field in output, f"Champ requis '{field}' absent de l'output"
        assert isinstance(output["human_approval_required"], bool)


# ═══════════════════════════════════════════════════════════════════════════════
# A3 — CI/CD GitHub Actions
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestA3CICD:

    @pytest.mark.asyncio
    async def test_generates_yaml_pipeline(self, base_task, mock_llm):
        from backend.agents.a3_cicd import run
        result = await run(base_task, repo_url=None)

        assert result["status"] == "COMPLETED"
        assert "pipeline_yaml" in result["output"]
        yaml = result["output"]["pipeline_yaml"]
        assert len(yaml) > 50, f"Pipeline YAML trop court ({len(yaml)} chars)"

    @pytest.mark.asyncio
    async def test_pipeline_has_required_stages(self, base_task, mock_llm):
        from backend.agents.a3_cicd import run
        result = await run(base_task, repo_url=None)

        yaml_lower = result["output"]["pipeline_yaml"].lower()
        # Un pipeline CI/CD doit avoir au minimum un job de build ou test
        has_build = any(kw in yaml_lower for kw in ["build", "test", "deploy", "lint", "jobs"])
        assert has_build, "Pipeline YAML ne contient aucun job (build/test/deploy)"

    @pytest.mark.asyncio
    async def test_pipeline_is_valid_yaml_structure(self, base_task, mock_llm):
        import yaml
        from backend.agents.a3_cicd import run
        result = await run(base_task, repo_url=None)

        pipeline_yaml = result["output"]["pipeline_yaml"]
        # Doit être parseable comme YAML
        try:
            parsed = yaml.safe_load(pipeline_yaml)
            assert parsed is not None, "YAML parsé comme None"
        except yaml.YAMLError as e:
            pytest.fail(f"Pipeline YAML invalide: {e}\n\nContenu:\n{pipeline_yaml[:500]}")

    @pytest.mark.asyncio
    async def test_output_schema(self, base_task, mock_llm):
        from backend.agents.a3_cicd import run
        result = await run(base_task, repo_url=None)

        output = result["output"]
        assert "pipeline_yaml" in output
        assert "framework" in output
        assert "strategy" in output
        assert result["agent"] == "A3"


# ═══════════════════════════════════════════════════════════════════════════════
# A4 — Deployment Kubernetes (génération manifests, sans K8s réel)
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestA4DeploymentManifests:
    """Tests de génération de manifests K8s — aucun appel kubectl."""

    @pytest.fixture(autouse=True)
    def disable_k8s(self, monkeypatch):
        """Force AIDA_APPLY_K8S=False pour tous les tests de cette classe."""
        monkeypatch.setattr("backend.config.settings.aida_apply_k8s", False)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("strategy", ["ROLLING", "CANARY", "BLUE_GREEN", "DARK_LAUNCH"])
    async def test_all_strategies_generate_manifests(self, deployment_id, strategy):
        from backend.agents.a4_deployment import run
        task = {
            "deployment_id": deployment_id,
            "params": {
                "framework": "fastapi", "environment": "staging",
                "strategy": strategy, "app_name": "test-app",
                "port": 8000,
            },
        }
        result = await run(task)
        assert result["status"] == "COMPLETED", \
            f"Stratégie {strategy} échouée: {result.get('output', {}).get('message', '')}"
        manifests = result["output"]["manifests"]
        assert len(manifests) > 0, f"Aucun manifest généré pour {strategy}"

    @pytest.mark.asyncio
    async def test_rolling_deployment_yaml_structure(self, deployment_id):
        from backend.agents.a4_deployment import run
        task = {
            "deployment_id": deployment_id,
            "params": {
                "framework": "fastapi", "environment": "staging",
                "strategy": "ROLLING", "app_name": "myapp",
            },
        }
        result = await run(task)
        manifests = result["output"]["manifests"]

        assert "deployment.yaml" in manifests, "deployment.yaml absent"
        deploy = manifests["deployment.yaml"]
        assert "kind: Deployment" in deploy, "kind: Deployment absent"
        assert "apiVersion: apps/v1" in deploy, "apiVersion absent"
        assert "aida-staging" in deploy, "namespace aida-staging absent"
        assert "livenessProbe" in deploy, "livenessProbe absent"
        assert "readinessProbe" in deploy, "readinessProbe absent"
        assert "resources:" in deploy, "resource limits absents"

    @pytest.mark.asyncio
    async def test_rolling_has_service_and_hpa(self, deployment_id):
        from backend.agents.a4_deployment import run
        task = {
            "deployment_id": deployment_id,
            "params": {"framework": "fastapi", "environment": "staging",
                       "strategy": "ROLLING", "app_name": "myapp"},
        }
        result = await run(task)
        manifests = result["output"]["manifests"]

        assert "service.yaml" in manifests, "service.yaml absent"
        assert "hpa.yaml" in manifests, "hpa.yaml absent"
        svc = manifests["service.yaml"]
        assert "kind: Service" in svc
        assert "selector:" in svc

    @pytest.mark.asyncio
    async def test_canary_has_stable_and_canary_deployments(self, deployment_id):
        from backend.agents.a4_deployment import run
        task = {
            "deployment_id": deployment_id,
            "params": {"framework": "fastapi", "environment": "staging",
                       "strategy": "CANARY", "app_name": "myapp"},
        }
        result = await run(task)
        manifests = result["output"]["manifests"]

        deploy_files = [k for k in manifests if "deployment" in k.lower() or "deploy" in k.lower()]
        assert len(deploy_files) >= 2, \
            f"CANARY doit avoir stable + canary, trouvé: {deploy_files}"
        all_content = " ".join(manifests.values())
        assert "stable" in all_content.lower() or "canary" in all_content.lower(), \
            "Labels stable/canary absents dans les manifests CANARY"

    @pytest.mark.asyncio
    async def test_blue_green_has_both_colors(self, deployment_id):
        from backend.agents.a4_deployment import run
        task = {
            "deployment_id": deployment_id,
            "params": {"framework": "fastapi", "environment": "staging",
                       "strategy": "BLUE_GREEN", "app_name": "myapp"},
        }
        result = await run(task)
        manifests = result["output"]["manifests"]
        all_content = " ".join(manifests.values())
        assert "blue" in all_content.lower(), "Déploiement 'blue' absent"
        assert "green" in all_content.lower(), "Déploiement 'green' absent"

    @pytest.mark.asyncio
    async def test_port_mapping_respected(self, deployment_id):
        from backend.agents.a4_deployment import run
        task = {
            "deployment_id": deployment_id,
            "params": {"framework": "fastapi", "environment": "staging",
                       "strategy": "ROLLING", "app_name": "myapp", "port": 8080},
        }
        result = await run(task)
        manifests = result["output"]["manifests"]
        all_content = " ".join(manifests.values())
        assert "8080" in all_content, "Port 8080 absent des manifests"

    @pytest.mark.asyncio
    async def test_namespace_is_aida_staging(self, deployment_id):
        from backend.agents.a4_deployment import run
        task = {
            "deployment_id": deployment_id,
            "params": {"framework": "flask", "environment": "staging",
                       "strategy": "ROLLING", "app_name": "myapp"},
        }
        result = await run(task)
        manifests = result["output"]["manifests"]
        deploy = manifests.get("deployment.yaml", "")
        assert "namespace: aida-staging" in deploy, \
            "namespace aida-staging non déclaré dans le Deployment"

    @pytest.mark.asyncio
    async def test_output_schema(self, deployment_id):
        from backend.agents.a4_deployment import run
        task = {
            "deployment_id": deployment_id,
            "params": {"framework": "fastapi", "environment": "staging",
                       "strategy": "ROLLING"},
        }
        result = await run(task)
        required = ["manifests", "strategy", "environment", "app_name"]
        for field in required:
            assert field in result["output"], f"Champ '{field}' absent de l'output"


# ═══════════════════════════════════════════════════════════════════════════════
# A6 — Fast-path diagnostics (sans LLM ni K8s)
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestA6FastPath:
    """
    Tests du fast-path de A6 (_fast_diagnose_crash).
    Déterministes — aucun appel LLM, aucun appel kubectl.
    """

    def test_oomkilled_detected(self):
        from backend.agents.a6_debug import _fast_diagnose_crash
        logs = "OOMKilled\nMemory limit exceeded: 256Mi\nKilled process 1 (python)"
        result = _fast_diagnose_crash(logs, "myapp")

        assert result is not None, "Fast-path doit détecter OOMKilled"
        assert result["incident_type"] == "OOMKilled"
        assert result["is_auto_fixable"] is True
        assert result["fix_risk"] < 0.7, "OOMKilled doit être auto-fixable (risk < 0.7)"
        assert "memory" in result["fix_description"].lower() or \
               "512" in result["fix_command"], \
            "Fix doit mentionner la mémoire"

    def test_missing_env_var_detected(self):
        from backend.agents.a6_debug import _fast_diagnose_crash
        logs = "KeyError: 'DATABASE_URL'\nEnvironment variable DATABASE_URL not set"
        result = _fast_diagnose_crash(logs, "myapp")

        assert result is not None
        assert result["incident_type"] == "MissingEnvVar"
        assert "DATABASE_URL" in result["fix_command"]
        assert result["confidence"] >= 0.9

    def test_db_connection_refused_detected(self):
        from backend.agents.a6_debug import _fast_diagnose_crash
        logs = "connection refused\ncould not connect to server: Connection refused\npsycopg2.OperationalError"
        result = _fast_diagnose_crash(logs, "myapp")

        assert result is not None
        assert result["incident_type"] == "DBConnectionRefused"
        assert result["is_auto_fixable"] is True
        assert "rollout restart" in result["fix_command"]

    def test_import_error_uvicorn_auto_fixable(self):
        from backend.agents.a6_debug import _fast_diagnose_crash
        logs = "ModuleNotFoundError: No module named 'uvicorn'"
        result = _fast_diagnose_crash(logs, "myapp")

        assert result is not None
        assert result["incident_type"] == "ImportError"
        assert result["is_auto_fixable"] is True, "uvicorn ImportError doit être auto-fixable"
        assert result["fix_risk"] < 0.7

    def test_import_error_custom_module_needs_human(self):
        from backend.agents.a6_debug import _fast_diagnose_crash
        logs = "ModuleNotFoundError: No module named 'mycompany_sdk'"
        result = _fast_diagnose_crash(logs, "myapp")

        assert result is not None
        assert result["incident_type"] == "ImportError"
        assert result["is_auto_fixable"] is False, \
            "Module custom non-fixable automatiquement — rebuild image nécessaire"
        assert result["fix_risk"] >= 0.7

    def test_django_misconfigured_detected(self):
        from backend.agents.a6_debug import _fast_diagnose_crash
        logs = "django.core.exceptions.ImproperlyConfigured\nSECRET_KEY not set"
        result = _fast_diagnose_crash(logs, "mydjango")

        assert result is not None
        assert result["incident_type"] == "DjangoMisconfigured"
        assert "SECRET_KEY" in result["fix_command"]

    def test_probe_failure_detected(self):
        from backend.agents.a6_debug import _fast_diagnose_crash
        logs = "liveness probe failed: HTTP probe failed\nreadiness probe failed"
        result = _fast_diagnose_crash(logs, "myapp")

        assert result is not None
        assert result["incident_type"] == "ProbeFailure"
        assert result["is_auto_fixable"] is True

    def test_unknown_logs_returns_none(self):
        from backend.agents.a6_debug import _fast_diagnose_crash
        logs = "Application started successfully on port 8000"
        result = _fast_diagnose_crash(logs, "myapp")

        assert result is None, \
            "Fast-path doit retourner None pour les logs sans pattern connu"

    def test_fix_risk_threshold(self):
        """Vérification que tous les fast-path respectent le seuil 0.7."""
        from backend.agents.a6_debug import _fast_diagnose_crash, _AUTO_FIX_THRESHOLD

        test_cases = [
            ("OOMKilled\nMemory limit exceeded", False),           # risk < 0.7
            ("DATABASE_URL not set", False),                        # risk < 0.7
            ("connection refused to server", False),                # risk < 0.7
            ("No module named 'uvicorn'", False),                   # risk < 0.7
            ("No module named 'mycompany_sdk'", True),              # risk >= 0.7
        ]
        for logs, expect_human in test_cases:
            result = _fast_diagnose_crash(logs, "app")
            if result:
                actual_human = result.get("needs_human_approval", False)
                assert actual_human == expect_human, (
                    f"logs='{logs[:40]}' → needs_human={actual_human}, "
                    f"attendu={expect_human}, fix_risk={result.get('fix_risk')}"
                )

    @pytest.mark.asyncio
    async def test_a6_run_oomkilled_returns_completed(
        self, a6_task_factory, mock_kubectl_unavailable, mock_rag_empty
    ):
        """Run complet de A6 sur OOMKilled — kubectl absent → fast-path logs du task."""
        from backend.agents.a6_debug import run

        task = a6_task_factory(
            incident_type="CrashLoopBackOff",
            logs="OOMKilled\nMemory limit exceeded: 256Mi\nKilled process 1",
            memory_usage=260.0,
        )
        result = await run(task)

        assert result["status"] in ("COMPLETED", "WAITING_HUMAN")
        assert result["agent"] == "A6"
        output = result["output"]
        assert "incident_type" in output
        assert "root_cause" in output
        assert "fix_command" in output
        assert "confidence" in output
        assert 0.0 <= output["confidence"] <= 1.0

    @pytest.mark.asyncio
    async def test_a6_run_image_pull_returns_waiting_human(
        self, a6_task_factory, mock_kubectl_unavailable, mock_rag_empty
    ):
        """ImagePullBackOff → WAITING_HUMAN car fix_risk=0.9."""
        from backend.agents.a6_debug import run

        task = a6_task_factory(
            incident_type="CrashLoopBackOff",
            logs="ErrImageNeverPull: image fastapi-app:local not found in minikube\nimagepullbackoff",
        )
        result = await run(task)

        assert result["status"] == "WAITING_HUMAN", \
            f"ImagePullBackOff doit retourner WAITING_HUMAN, obtenu: {result['status']}"

    @pytest.mark.asyncio
    async def test_a6_output_always_has_required_fields(
        self, a6_task_factory, mock_kubectl_unavailable, mock_rag_empty
    ):
        """Quelle que soit l'entrée, A6 retourne toujours le schéma complet."""
        from backend.agents.a6_debug import run

        task = a6_task_factory(
            incident_type="CrashLoopBackOff",
            logs="DATABASE_URL not set\nKeyError: 'DATABASE_URL'",
        )
        result = await run(task)

        required_output_fields = [
            "incident_type", "root_cause", "fix_command",
            "fix_description", "is_auto_fixable", "severity", "confidence",
        ]
        for field in required_output_fields:
            assert field in result["output"], \
                f"Champ requis '{field}' absent de l'output A6"


# ═══════════════════════════════════════════════════════════════════════════════
# A6 — Avec RAG (integration, nécessite ChromaDB)
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.integration
class TestA6WithRAG:

    @pytest.mark.asyncio
    async def test_rag_enriches_analysis(
        self, a6_task_factory, mock_kubectl_unavailable, mock_rag_with_results
    ):
        from backend.agents.a6_debug import run

        task = a6_task_factory(
            incident_type="CrashLoopBackOff",
            logs="OOMKilled\nMemory limit exceeded",
        )
        result = await run(task)
        assert result["status"] in ("COMPLETED", "WAITING_HUMAN")
        # Avec mock_rag_with_results, similar_incident_found peut être True
        # selon si le fast-path a été déclenché ou non
        assert "output" in result
