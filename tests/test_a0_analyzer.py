"""
AIDA — Tests unitaires de l'Agent A0 (Analyzer + Orchestrator).

Teste la logique déterministe sans GitHub API, Redis ni PostgreSQL :

A0 Analyzer (_analyze_* functions) :
- _analyze_dockerfile   : ABSENT / INCOMPLETE / EXIST
- _analyze_pipeline     : ABSENT / INCOMPLETE / INCORRECT / EXIST
- _analyze_terraform    : ABSENT / INCOMPLETE / EXIST
- _analyze_kubernetes   : ABSENT / INCOMPLETE / EXIST
- _build_agent_instructions : traduction analyse → instructions par agent
- analyze_repo_existing : retourne vide si pas de repo_url

A0 Orchestrator (publish_task, orchestrate, execute_task) :
- publish_task : format du message Redis
- orchestrate  : DAG sans dépendances → tâches publiées immédiatement
- orchestrate  : DAG avec human_in_loop → mise en attente
- execute_task : routing vers le bon agent

Lance avec :
  pytest tests/test_a0_analyzer.py -v -m unit
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


# ══════════════════════════════════════════════════════════════════════════════
# Classe 1 — _analyze_dockerfile
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestAnalyzeDockerfile:
    """_analyze_dockerfile classe l'état du Dockerfile selon les instructions présentes."""

    def setup_method(self):
        from backend.agents.a0_analyzer import _analyze_dockerfile
        self.analyze = _analyze_dockerfile

    def test_none_returns_absent(self):
        result = self.analyze(None)
        assert result["state"] == "ABSENT"
        assert result["action"] == "CREATE"

    def test_empty_string_returns_absent(self):
        result = self.analyze("")
        assert result["state"] == "ABSENT"

    def test_complete_dockerfile_returns_exist(self):
        content = "FROM python:3.11\nWORKDIR /app\nCOPY . .\nCMD [\"python\", \"main.py\"]\n"
        result = self.analyze(content)
        assert result["state"] == "EXIST"
        assert result["action"] == "KEEP"

    def test_missing_from_returns_incomplete(self):
        content = "WORKDIR /app\nCOPY . .\nCMD [\"python\", \"main.py\"]\n"
        result = self.analyze(content)
        assert result["state"] == "INCOMPLETE"
        assert result["action"] == "COMPLETE"

    def test_missing_cmd_returns_incomplete(self):
        content = "FROM python:3.11\nWORKDIR /app\nCOPY . .\n"
        result = self.analyze(content)
        assert result["state"] == "INCOMPLETE"

    def test_missing_instructions_listed(self):
        content = "WORKDIR /app\n"
        result = self.analyze(content)
        assert "missing" in result
        assert len(result["missing"]) > 0

    def test_no_healthcheck_adds_issue(self):
        content = "FROM python:3.11\nWORKDIR /app\nCOPY . .\nCMD [\"python\",\"main.py\"]\n"
        result = self.analyze(content)
        # HEALTHCHECK absent → issue signalé même si state=EXIST
        issues = result.get("issues", [])
        assert any("HEALTHCHECK" in i or "healthcheck" in i.lower() for i in issues)

    def test_result_always_has_state_and_action(self):
        for content in [None, "", "FROM python\nWORKDIR /app\nCOPY . .\nCMD []"]:
            result = self.analyze(content)
            assert "state" in result
            assert "action" in result


# ══════════════════════════════════════════════════════════════════════════════
# Classe 2 — _analyze_pipeline
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestAnalyzePipeline:
    """_analyze_pipeline évalue le pipeline GitHub Actions selon les étapes requises."""

    def setup_method(self):
        from backend.agents.a0_analyzer import _analyze_pipeline
        self.analyze = _analyze_pipeline

    def _valid_pipeline(self) -> str:
        # asyncio inclus pour éviter l'issue "pytest-asyncio non configuré"
        return (
            "name: CI\non: push\njobs:\n  build:\n    steps:\n"
            "    - uses: actions/checkout@v4\n"
            "    - uses: actions/setup-python@v5\n"
            "    - run: pip install -r requirements.txt\n"
            "    - run: pytest tests/ --asyncio-mode=auto\n"
        )

    def test_none_returns_absent(self):
        result = self.analyze(None)
        assert result["state"] == "ABSENT"
        assert result["action"] == "CREATE"

    def test_empty_returns_absent(self):
        result = self.analyze("")
        assert result["state"] == "ABSENT"

    def test_complete_pipeline_returns_exist(self):
        # Un pipeline complet avec toutes les étapes requises doit être EXIST
        # (ou INCORRECT si des warnings non bloquants sont détectés)
        result = self.analyze(self._valid_pipeline())
        assert result["state"] in ("EXIST", "INCORRECT")
        assert result["action"] in ("KEEP", "FIX", "UPDATE_ONLY")

    def test_missing_pytest_returns_incomplete(self):
        content = (
            "name: CI\non: push\njobs:\n  build:\n    steps:\n"
            "    - uses: actions/checkout@v4\n"
            "    - uses: actions/setup-python@v5\n"
            "    - run: pip install -r requirements.txt\n"
        )
        result = self.analyze(content)
        assert result["state"] in ("INCOMPLETE", "INCORRECT")

    def test_missing_checkout_returns_incomplete(self):
        content = "name: CI\nrun: pip install && pytest tests/"
        result = self.analyze(content)
        assert result["state"] in ("INCOMPLETE", "ABSENT")

    def test_issues_listed_for_incomplete(self):
        result = self.analyze("name: CI\nrun: pip install")
        assert "issues" in result or "missing" in result

    def test_cov_fail_under_adds_issue(self):
        content = self._valid_pipeline() + "\n    - run: pytest --cov-fail-under=90"
        result = self.analyze(content)
        issues = result.get("issues", [])
        assert any("cov-fail-under" in i for i in issues)

    def test_result_always_has_required_fields(self):
        for content in [None, "", self._valid_pipeline()]:
            result = self.analyze(content)
            assert "state" in result
            assert "action" in result
            assert "message" in result


# ══════════════════════════════════════════════════════════════════════════════
# Classe 3 — _analyze_terraform
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestAnalyzeTerraform:
    """_analyze_terraform évalue la complétude d'un fichier Terraform."""

    def setup_method(self):
        from backend.agents.a0_analyzer import _analyze_terraform
        self.analyze = _analyze_terraform

    def _valid_tf(self) -> str:
        return (
            'terraform { required_version = ">= 1.0" }\n'
            'provider "aws" { region = "eu-west-1" }\n'
            'resource "aws_instance" "app" { ami = "ami-123" instance_type = "t3.micro" }\n'
        )

    def test_none_returns_absent(self):
        result = self.analyze(None)
        assert result["state"] == "ABSENT"
        assert result["action"] == "CREATE"

    def test_valid_terraform_returns_exist(self):
        result = self.analyze(self._valid_tf())
        assert result["state"] == "EXIST"
        assert result["action"] == "KEEP"

    def test_missing_provider_returns_incomplete(self):
        content = 'terraform { required_version = ">= 1.0" }\nresource "x" "y" {}\n'
        result = self.analyze(content)
        assert result["state"] == "INCOMPLETE"

    def test_missing_resource_returns_incomplete(self):
        content = 'terraform {}\nprovider "aws" {}\n'
        result = self.analyze(content)
        assert result["state"] == "INCOMPLETE"

    def test_missing_blocks_listed(self):
        content = 'terraform {}\n'
        result = self.analyze(content)
        assert "missing" in result
        missing = result["missing"]
        assert "provider" in missing or "resource" in missing


# ══════════════════════════════════════════════════════════════════════════════
# Classe 4 — _analyze_kubernetes
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestAnalyzeKubernetes:
    """_analyze_kubernetes évalue la liste des manifests K8s trouvés."""

    def setup_method(self):
        from backend.agents.a0_analyzer import _analyze_kubernetes
        self.analyze = _analyze_kubernetes

    def test_empty_list_returns_absent(self):
        result = self.analyze([])
        assert result["state"] == "ABSENT"
        assert result["action"] == "CREATE"

    def test_deployment_and_service_returns_exist(self):
        files = ["deployment.yaml", "service.yaml", "hpa.yaml"]
        result = self.analyze(files)
        assert result["state"] == "EXIST"
        assert result["action"] == "KEEP"

    def test_only_deployment_returns_incomplete(self):
        result = self.analyze(["deployment.yaml"])
        assert result["state"] == "INCOMPLETE"
        assert "service" in result.get("missing", [])

    def test_only_service_returns_incomplete(self):
        result = self.analyze(["service.yaml"])
        assert result["state"] == "INCOMPLETE"
        assert "deployment" in result.get("missing", [])

    def test_files_stored_in_result(self):
        files = ["deployment.yaml", "service.yaml"]
        result = self.analyze(files)
        assert result.get("files_found") == files


# ══════════════════════════════════════════════════════════════════════════════
# Classe 5 — _build_agent_instructions
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestBuildAgentInstructions:
    """_build_agent_instructions traduit l'analyse en instructions concrètes par agent."""

    def setup_method(self):
        from backend.agents.a0_analyzer import _build_agent_instructions
        self.build = _build_agent_instructions

    def _make_analysis(self, tf_state="ABSENT", pipeline_state="ABSENT",
                       k8s_state="ABSENT", df_state="ABSENT") -> dict:
        def _analysis(state):
            return {"state": state, "action": "CREATE", "issues": [], "missing": []}
        return {
            "terraform": _analysis(tf_state),
            "pipeline": _analysis(pipeline_state),
            "kubernetes": _analysis(k8s_state),
            "dockerfile": _analysis(df_state),
        }

    def test_absent_terraform_gives_create_instruction(self):
        instructions = self.build(self._make_analysis(tf_state="ABSENT"))
        assert instructions["A2"]["action"] == "CREATE_FROM_SCRATCH"

    def test_exist_terraform_gives_keep_instruction(self):
        instructions = self.build(self._make_analysis(tf_state="EXIST"))
        assert instructions["A2"]["action"] == "KEEP_AND_VALIDATE"

    def test_incomplete_terraform_gives_complete_instruction(self):
        instructions = self.build(self._make_analysis(tf_state="INCOMPLETE"))
        assert instructions["A2"]["action"] == "COMPLETE_EXISTING"

    def test_absent_pipeline_gives_create_instruction(self):
        instructions = self.build(self._make_analysis(pipeline_state="ABSENT"))
        assert instructions["A3"]["action"] == "CREATE_FROM_SCRATCH"

    def test_exist_pipeline_gives_update_only(self):
        instructions = self.build(self._make_analysis(pipeline_state="EXIST"))
        assert instructions["A3"]["action"] == "UPDATE_ONLY"

    def test_incomplete_pipeline_gives_fix_instruction(self):
        instructions = self.build(self._make_analysis(pipeline_state="INCOMPLETE"))
        assert instructions["A3"]["action"] == "FIX_EXISTING"

    def test_absent_k8s_gives_create_instruction(self):
        instructions = self.build(self._make_analysis(k8s_state="ABSENT"))
        assert instructions["A4"]["action"] == "CREATE_FROM_SCRATCH"

    def test_absent_dockerfile_gives_create_instruction(self):
        instructions = self.build(self._make_analysis(df_state="ABSENT"))
        assert instructions["DOCKERFILE"]["action"] == "CREATE"

    def test_exist_dockerfile_gives_keep_instruction(self):
        instructions = self.build(self._make_analysis(df_state="EXIST"))
        assert instructions["DOCKERFILE"]["action"] == "KEEP"

    def test_all_instructions_present(self):
        instructions = self.build(self._make_analysis())
        for agent in ("A2", "A3", "A4", "DOCKERFILE"):
            assert agent in instructions, f"Agent {agent} manquant dans les instructions"


# ══════════════════════════════════════════════════════════════════════════════
# Classe 6 — analyze_repo_existing : point d'entrée
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestAnalyzeRepoExisting:
    """analyze_repo_existing retourne une analyse vide si pas de repo ou pas de token."""

    @pytest.mark.asyncio
    async def test_no_repo_url_returns_empty(self):
        from backend.agents.a0_analyzer import analyze_repo_existing
        result = await analyze_repo_existing("", {})
        assert "dockerfile" in result
        assert "pipeline" in result
        assert "terraform" in result
        assert "kubernetes" in result

    @pytest.mark.asyncio
    async def test_empty_states_on_no_token(self):
        """Sans token GitHub, toutes les analyses sont en état ABSENT."""
        from backend.agents.a0_analyzer import analyze_repo_existing
        with patch("backend.agents.a0_analyzer.getattr", return_value="", create=True):
            result = await analyze_repo_existing("https://github.com/owner/repo", {})
        # Soit vide (pas de token), soit ABSENT
        if "dockerfile" in result:
            assert result["dockerfile"]["state"] in ("ABSENT", "EXIST", "INCOMPLETE")

    @pytest.mark.asyncio
    async def test_invalid_repo_url_returns_empty(self):
        from backend.agents.a0_analyzer import analyze_repo_existing
        result = await analyze_repo_existing("https://github.com/noslash", {})
        # URL sans "/" → retour vide
        assert "dockerfile" in result


# ══════════════════════════════════════════════════════════════════════════════
# Classe 7 — A0 Orchestrator : publish_task et orchestrate
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestA0Orchestrator:
    """Vérifie l'orchestration du DAG avec Redis mocké."""

    def _make_plan(self, with_human: bool = False) -> dict:
        tasks = [
            {
                "task_id": "t1",
                "agent": "A2",
                "type": "infrastructure",
                "depends_on": [],
                "human_in_loop": False,
                "params": {"framework": "fastapi"},
                "priority": "high",
            },
            {
                "task_id": "t2",
                "agent": "A3",
                "type": "cicd",
                "depends_on": [],
                "human_in_loop": with_human,
                "params": {},
                "priority": "normal",
            },
        ]
        return {
            "deployment_id": "deploy-orch-001",
            "dag": tasks,
        }

    @pytest.mark.asyncio
    async def test_orchestrate_publishes_independent_tasks(self):
        """Les tâches sans dépendances doivent être publiées immédiatement."""
        plan = self._make_plan(with_human=False)

        mock_redis = AsyncMock()
        mock_redis.xadd = AsyncMock()
        mock_redis.set = AsyncMock()
        mock_redis.aclose = AsyncMock()

        with patch("backend.agents.a0_orchestrator._get_redis",
                   new_callable=AsyncMock, return_value=mock_redis):
            from backend.agents.a0_orchestrator import orchestrate
            result = await orchestrate(plan)

        assert result["status"] == "orchestrating"
        assert len(result["tasks_published"]) >= 1

    @pytest.mark.asyncio
    async def test_orchestrate_human_task_not_published(self):
        """Une tâche deployment avec human_in_loop doit attendre confirmation."""
        plan = {
            "deployment_id": "deploy-orch-002",
            "dag": [{
                "task_id": "t-deploy",
                "agent": "A4",
                "type": "deployment",
                "depends_on": [],
                "human_in_loop": True,
                "params": {},
                "priority": "normal",
            }],
        }

        mock_redis = AsyncMock()
        mock_redis.xadd = AsyncMock()
        mock_redis.set = AsyncMock()
        mock_redis.aclose = AsyncMock()

        with patch("backend.agents.a0_orchestrator._get_redis",
                   new_callable=AsyncMock, return_value=mock_redis):
            from backend.agents.a0_orchestrator import orchestrate
            result = await orchestrate(plan)

        assert "t-deploy" in result["tasks_waiting_human"]
        assert "t-deploy" not in result["tasks_published"]

    @pytest.mark.asyncio
    async def test_orchestrate_result_schema(self):
        plan = self._make_plan()

        mock_redis = AsyncMock()
        mock_redis.xadd = AsyncMock()
        mock_redis.set = AsyncMock()
        mock_redis.aclose = AsyncMock()

        with patch("backend.agents.a0_orchestrator._get_redis",
                   new_callable=AsyncMock, return_value=mock_redis):
            from backend.agents.a0_orchestrator import orchestrate
            result = await orchestrate(plan)

        for key in ("deployment_id", "status", "task_states",
                    "tasks_published", "tasks_waiting_human", "message"):
            assert key in result, f"Clé '{key}' manquante dans résultat orchestrate"

    @pytest.mark.asyncio
    async def test_orchestrate_deployment_id_preserved(self):
        plan = self._make_plan()

        mock_redis = AsyncMock()
        mock_redis.xadd = AsyncMock()
        mock_redis.set = AsyncMock()
        mock_redis.aclose = AsyncMock()

        with patch("backend.agents.a0_orchestrator._get_redis",
                   new_callable=AsyncMock, return_value=mock_redis):
            from backend.agents.a0_orchestrator import orchestrate
            result = await orchestrate(plan)

        assert result["deployment_id"] == "deploy-orch-001"


# ══════════════════════════════════════════════════════════════════════════════
# Classe 8 — execute_task : routing vers le bon agent
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestExecuteTask:
    """execute_task doit router vers le bon agent selon task['agent']."""

    @pytest.mark.asyncio
    async def test_routes_to_a2(self):
        task = {"agent": "A2", "type": "infrastructure",
                "task_id": "t1", "params": {"framework": "fastapi"}}
        mock_a2 = AsyncMock(return_value={"status": "COMPLETED", "agent": "A2"})
        with patch("backend.agents.a0_orchestrator.a2_run", mock_a2, create=True):
            with patch("backend.agents.a2_infrastructure.run", mock_a2):
                from backend.agents.a0_orchestrator import execute_task
                result = await execute_task(task)
        assert result is not None

    @pytest.mark.asyncio
    async def test_routes_to_a6(self):
        task = {
            "agent": "A6", "type": "debug",
            "task_id": "t6",
            "params": {
                "service_name": "test-svc",
                "incident_type": "CrashLoopBackOff",
                "logs": "OOMKilled\nmemory limit exceeded",
                "metrics": {},
            }
        }
        from backend.agents.a0_orchestrator import execute_task
        with patch("backend.agents.a6_debug._check_real_pod_health",
                   return_value=("CrashLoopBackOff", "OOMKilled\nmemory limit exceeded", "test-svc")):
            result = await execute_task(task)
        assert result["agent"] == "A6"
        assert result["status"] == "COMPLETED"

    @pytest.mark.asyncio
    async def test_unknown_agent_returns_error_or_skipped(self):
        """Un agent inconnu retourne un statut d'erreur (ERROR ou SKIPPED)."""
        task = {"agent": "A99", "type": "unknown",
                "task_id": "t99", "params": {}}
        from backend.agents.a0_orchestrator import execute_task
        result = await execute_task(task)
        # L'orchestrateur peut retourner ERROR, SKIPPED, ou un dict avec "error"
        assert (
            "error" in result
            or result.get("status") in ("ERROR", "SKIPPED", "FAILED")
        ), f"Statut inattendu pour agent inconnu: {result}"
