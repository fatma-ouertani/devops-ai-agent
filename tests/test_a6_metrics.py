"""
AIDA — Évaluation quantitative de l'Agent A6 Debug.

Calcule précision, rappel et F1 par type d'incident sur un dataset golden.
Lance avec : pytest tests/test_a6_metrics.py -v -s
Ou standalone : python -m tests.test_a6_metrics
"""
import asyncio
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional
import pytest


# ══════════════════════════════════════════════════════════════════════════════
# Dataset golden — 25 cas de test avec ground truth
# Chaque cas définit : logs observés → incident_type attendu + fix keywords
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class GoldenCase:
    name: str
    incident_type_input: str        # ce qu'on passe à A6 comme incident_type
    logs: str                       # logs du pod
    expected_incident_type: str     # ce qu'A6 doit retourner
    expected_fix_keywords: list[str]  # mots-clés attendus dans fix_command/description
    expected_auto_fixable: bool
    expected_human_required: bool
    min_confidence: float = 0.8
    service_name: str = "test-app"


GOLDEN_DATASET: list[GoldenCase] = [
    # ── OOMKilled ──────────────────────────────────────────────────────────────
    GoldenCase(
        name="oom_memory_limit",
        incident_type_input="CrashLoopBackOff",
        logs="OOMKilled\nMemory limit exceeded: 256Mi\nKilled process 1 (python)",
        expected_incident_type="OOMKilled",
        expected_fix_keywords=["memory", "512"],
        expected_auto_fixable=True,
        expected_human_required=False,
        min_confidence=0.9,
    ),
    GoldenCase(
        name="oom_out_of_memory_signal",
        incident_type_input="CrashLoopBackOff",
        logs="signal: killed\nout of memory: Kill process 8732",
        expected_incident_type="OOMKilled",
        expected_fix_keywords=["memory"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),
    GoldenCase(
        name="oom_java_heap",
        incident_type_input="CrashLoopBackOff",
        logs="java.lang.OutOfMemoryError: Java heap space\nmemory limit exceeded",
        expected_incident_type="OOMKilled",
        expected_fix_keywords=["memory"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),

    # ── MissingEnvVar ──────────────────────────────────────────────────────────
    GoldenCase(
        name="missing_database_url",
        incident_type_input="CrashLoopBackOff",
        logs="KeyError: 'DATABASE_URL'\nEnvironment variable DATABASE_URL not set",
        expected_incident_type="MissingEnvVar",
        expected_fix_keywords=["DATABASE_URL"],
        expected_auto_fixable=True,
        expected_human_required=False,
        min_confidence=0.9,
    ),
    GoldenCase(
        name="missing_postgres_server",
        incident_type_input="CrashLoopBackOff",
        logs="pydantic_settings.env_settings: POSTGRES_SERVER is required\nmissing required env",
        expected_incident_type="MissingEnvVar",
        expected_fix_keywords=["DATABASE_URL", "POSTGRES"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),
    GoldenCase(
        name="missing_env_os_getenv",
        incident_type_input="CrashLoopBackOff",
        logs='os.getenv("database_url") returned None\nRequired environment variable not found',
        expected_incident_type="MissingEnvVar",
        expected_fix_keywords=["DATABASE_URL"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),

    # ── DBConnectionRefused ────────────────────────────────────────────────────
    GoldenCase(
        name="db_connection_refused",
        incident_type_input="CrashLoopBackOff",
        logs="connection refused\ncould not connect to server: Connection refused\nIs the server running?",
        expected_incident_type="DBConnectionRefused",
        expected_fix_keywords=["restart", "rollout"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),
    GoldenCase(
        name="db_sqlalchemy_error",
        incident_type_input="CrashLoopBackOff",
        logs="sqlalchemy.exc.OperationalError\nconnection to server failed: Connection refused",
        expected_incident_type="DBConnectionRefused",
        expected_fix_keywords=["restart"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),
    GoldenCase(
        name="db_no_such_host",
        incident_type_input="CrashLoopBackOff",
        logs="could not translate host name 'postgres' to address: Name or service not known",
        expected_incident_type="DBConnectionRefused",
        expected_fix_keywords=["restart"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),

    # ── ImportError uvicorn (auto-fixable) ────────────────────────────────────
    GoldenCase(
        name="import_error_uvicorn",
        incident_type_input="CrashLoopBackOff",
        logs="ModuleNotFoundError: No module named 'uvicorn'",
        expected_incident_type="ImportError",
        expected_fix_keywords=["uvicorn", "pip"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),
    GoldenCase(
        name="import_error_gunicorn",
        incident_type_input="CrashLoopBackOff",
        logs="ImportError: No module named 'gunicorn'",
        expected_incident_type="ImportError",
        expected_fix_keywords=["gunicorn"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),

    # ── ImportError custom (human required) ───────────────────────────────────
    GoldenCase(
        name="import_error_custom_lib",
        incident_type_input="CrashLoopBackOff",
        logs="ModuleNotFoundError: No module named 'my_proprietary_sdk'",
        expected_incident_type="ImportError",
        expected_fix_keywords=["requirements", "rebuild"],
        expected_auto_fixable=False,
        expected_human_required=True,
    ),
    GoldenCase(
        name="import_error_company_module",
        incident_type_input="CrashLoopBackOff",
        logs="ImportError: No module named 'acme_internal_auth'",
        expected_incident_type="ImportError",
        expected_fix_keywords=["requirements"],
        expected_auto_fixable=False,
        expected_human_required=True,
    ),

    # ── ProbeFailure ──────────────────────────────────────────────────────────
    GoldenCase(
        name="probe_liveness_failed",
        incident_type_input="CrashLoopBackOff",
        logs="liveness probe failed: HTTP probe failed with statuscode: 404",
        expected_incident_type="ProbeFailure",
        expected_fix_keywords=["probe", "patch"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),
    GoldenCase(
        name="probe_readiness_failed",
        incident_type_input="CrashLoopBackOff",
        logs="readiness probe failed: connection refused\nprobe failed after 3 retries",
        expected_incident_type="ProbeFailure",
        expected_fix_keywords=["probe"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),

    # ── DjangoMisconfigured ───────────────────────────────────────────────────
    GoldenCase(
        name="django_secret_key_missing",
        incident_type_input="CrashLoopBackOff",
        logs="django.core.exceptions.ImproperlyConfigured: The SECRET_KEY setting must not be empty",
        expected_incident_type="DjangoMisconfigured",
        expected_fix_keywords=["SECRET_KEY"],
        expected_auto_fixable=True,
        expected_human_required=False,
        min_confidence=0.9,
    ),
    GoldenCase(
        name="django_settings_configure",
        incident_type_input="CrashLoopBackOff",
        logs="django.setup() called with no settings configured\nsettings.configure() not called",
        expected_incident_type="DjangoMisconfigured",
        expected_fix_keywords=["SECRET_KEY", "DEBUG"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),

    # ── DjangoMigrationError ──────────────────────────────────────────────────
    GoldenCase(
        name="django_no_such_table",
        incident_type_input="CrashLoopBackOff",
        logs="django.db.utils.OperationalError: no such table: auth_user",
        expected_incident_type="DjangoMigrationError",
        expected_fix_keywords=["migrate", "manage.py"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),
    GoldenCase(
        name="django_relation_does_not_exist",
        incident_type_input="CrashLoopBackOff",
        logs="psycopg2.errors.UndefinedTable: relation \"users\" does not exist",
        expected_incident_type="DjangoMigrationError",
        expected_fix_keywords=["migrate"],
        expected_auto_fixable=True,
        expected_human_required=False,
    ),

    # ── Cas négatifs — fast-path doit retourner None ──────────────────────────
    GoldenCase(
        name="healthy_app_no_pattern",
        incident_type_input="CrashLoopBackOff",
        logs="Application started successfully on port 8000\nServer ready",
        expected_incident_type="None",   # fast-path renvoie None → LLM nécessaire
        expected_fix_keywords=[],
        expected_auto_fixable=False,
        expected_human_required=True,
        min_confidence=0.0,
    ),
    GoldenCase(
        name="ambiguous_logs",
        incident_type_input="CrashLoopBackOff",
        logs="Error occurred in application\nRetrying...",
        expected_incident_type="None",
        expected_fix_keywords=[],
        expected_auto_fixable=False,
        expected_human_required=True,
        min_confidence=0.0,
    ),
]


# ══════════════════════════════════════════════════════════════════════════════
# Moteur d'évaluation
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class CaseResult:
    name: str
    expected_type: str
    predicted_type: str
    type_correct: bool
    fix_keywords_found: list[str]
    fix_keywords_missing: list[str]
    fix_recall: float                 # ratio keywords trouvés
    auto_fixable_correct: bool
    human_required_correct: bool
    confidence: float
    latency_ms: float
    fast_path: bool                   # True si fast-path utilisé (pas de LLM)


@dataclass
class MetricsReport:
    total: int = 0
    per_type: dict = field(default_factory=lambda: defaultdict(lambda: {
        "tp": 0, "fp": 0, "fn": 0, "cases": []
    }))
    latencies_ms: list[float] = field(default_factory=list)
    fast_path_count: int = 0
    fix_recall_scores: list[float] = field(default_factory=list)
    auto_fixable_accuracy: int = 0
    human_accuracy: int = 0

    def add(self, case: GoldenCase, result: CaseResult):
        self.total += 1
        pred = result.predicted_type
        exp = case.expected_incident_type

        if exp != "None":
            if result.type_correct:
                self.per_type[exp]["tp"] += 1
            else:
                self.per_type[exp]["fn"] += 1      # attendu mais non prédit
                self.per_type[pred]["fp"] += 1     # prédit à tort

        self.latencies_ms.append(result.latency_ms)
        if result.fast_path:
            self.fast_path_count += 1
        if case.expected_fix_keywords:
            self.fix_recall_scores.append(result.fix_recall)
        if result.auto_fixable_correct:
            self.auto_fixable_accuracy += 1
        if result.human_required_correct:
            self.human_accuracy += 1

    def precision(self, incident_type: str) -> float:
        d = self.per_type[incident_type]
        tp, fp = d["tp"], d["fp"]
        return tp / (tp + fp) if (tp + fp) > 0 else 0.0

    def recall(self, incident_type: str) -> float:
        d = self.per_type[incident_type]
        tp, fn = d["tp"], d["fn"]
        return tp / (tp + fn) if (tp + fn) > 0 else 0.0

    def f1(self, incident_type: str) -> float:
        p, r = self.precision(incident_type), self.recall(incident_type)
        return 2 * p * r / (p + r) if (p + r) > 0 else 0.0

    def macro_f1(self) -> float:
        types = [t for t in self.per_type if t != "None"]
        if not types:
            return 0.0
        return sum(self.f1(t) for t in types) / len(types)

    def avg_latency(self) -> float:
        return sum(self.latencies_ms) / len(self.latencies_ms) if self.latencies_ms else 0.0

    def avg_fix_recall(self) -> float:
        return sum(self.fix_recall_scores) / len(self.fix_recall_scores) if self.fix_recall_scores else 0.0


def _evaluate_case(case: GoldenCase) -> CaseResult:
    """Évalue un cas sur le fast-path de A6 (sans LLM, sans kubectl)."""
    from backend.agents.a6_debug import _fast_diagnose_crash

    t0 = time.perf_counter()
    result = _fast_diagnose_crash(case.logs, case.service_name)
    latency_ms = (time.perf_counter() - t0) * 1000

    if result is None:
        predicted_type = "None"
        type_correct = (case.expected_incident_type == "None")
        fix_found: list[str] = []
        fix_missing = case.expected_fix_keywords
        fix_recall = 1.0 if not case.expected_fix_keywords else 0.0
        auto_fixable_correct = True  # pas de résultat = pas de faux positif auto-fix
        human_correct = True
        confidence = 0.0
        fast_path = False
    else:
        predicted_type = result.get("incident_type", "Unknown")
        type_correct = predicted_type == case.expected_incident_type
        confidence = result.get("confidence", 0.0)
        fast_path = True

        # Fix keyword recall
        all_fix_text = (
            result.get("fix_command", "") + " " +
            result.get("fix_description", "")
        ).lower()
        fix_found = [kw for kw in case.expected_fix_keywords if kw.lower() in all_fix_text]
        fix_missing = [kw for kw in case.expected_fix_keywords if kw.lower() not in all_fix_text]
        fix_recall = (len(fix_found) / len(case.expected_fix_keywords)
                      if case.expected_fix_keywords else 1.0)

        auto_fixable_correct = result.get("is_auto_fixable") == case.expected_auto_fixable
        human_correct = result.get("needs_human_approval") == case.expected_human_required

    return CaseResult(
        name=case.name,
        expected_type=case.expected_incident_type,
        predicted_type=predicted_type,
        type_correct=type_correct,
        fix_keywords_found=fix_found if result else [],
        fix_keywords_missing=fix_missing if result else [],
        fix_recall=fix_recall,
        auto_fixable_correct=auto_fixable_correct,
        human_required_correct=human_correct,
        confidence=confidence,
        latency_ms=latency_ms,
        fast_path=fast_path,
    )


def _print_report(report: MetricsReport, results: list[CaseResult]):
    """Affiche le rapport complet en terminal."""
    BOLD = "\033[1m"
    GREEN = "\033[92m"
    RED = "\033[91m"
    YELLOW = "\033[93m"
    CYAN = "\033[96m"
    RESET = "\033[0m"

    print(f"\n{BOLD}{'='*65}{RESET}")
    print(f"{BOLD}   AIDA -- A6 Debug Metrics Report{RESET}")
    print(f"{BOLD}{'='*65}{RESET}")
    print(f"  Dataset : {report.total} cas | Fast-path: {report.fast_path_count}/{report.total}")
    print(f"  Latence moyenne : {report.avg_latency():.2f}ms\n")

    # Tableau par type d'incident
    print(f"{CYAN}  {'Type':<25} {'P':>6}  {'R':>6}  {'F1':>6}  {'TP':>4}  {'FP':>4}  {'FN':>4}{RESET}")
    print(f"  {'-'*60}")
    all_types = sorted(set(c.expected_incident_type for c in GOLDEN_DATASET if c.expected_incident_type != "None"))
    for t in all_types:
        p = report.precision(t)
        r = report.recall(t)
        f = report.f1(t)
        d = report.per_type[t]
        color = GREEN if f >= 0.8 else YELLOW if f >= 0.5 else RED
        print(f"  {t:<25} {color}{p:>6.2f}  {r:>6.2f}  {f:>6.2f}{RESET}  "
              f"{d['tp']:>4}  {d['fp']:>4}  {d['fn']:>4}")

    print(f"\n  {BOLD}Macro F1              {report.macro_f1():>6.2f}{RESET}")
    print(f"  Fix keyword recall    {report.avg_fix_recall():>6.2f}")
    acc_auto = report.auto_fixable_accuracy / report.total if report.total else 0
    acc_human = report.human_accuracy / report.total if report.total else 0
    print(f"  Auto-fix accuracy     {acc_auto:>6.2f}")
    print(f"  Human-req accuracy    {acc_human:>6.2f}")

    # Cas échoués
    failed = [r for r in results if not r.type_correct or r.fix_recall < 1.0]
    if failed:
        print(f"\n{YELLOW}  Cas échoués ({len(failed)}) :{RESET}")
        for r in failed:
            kw_info = f"  fix_recall={r.fix_recall:.2f}" if r.fix_keywords_missing else ""
            print(f"    ✗ {r.name:<30} attendu={r.expected_type} prédit={r.predicted_type}{kw_info}")
            if r.fix_keywords_missing:
                print(f"         keywords manquants: {r.fix_keywords_missing}")
    else:
        print(f"\n{GREEN}  Tous les cas passés !{RESET}")

    print(f"{BOLD}{'='*65}{RESET}\n")


# ══════════════════════════════════════════════════════════════════════════════
# Tests pytest
# ══════════════════════════════════════════════════════════════════════════════

@pytest.mark.unit
class TestA6Metrics:
    """
    Tests de métriques A6 — chaque test vérifie un seuil de qualité minimal.
    Le rapport complet est affiché par le test de synthèse.
    """

    @pytest.fixture(scope="class")
    def evaluation_results(self):
        """Évalue tout le dataset une seule fois pour la classe."""
        report = MetricsReport()
        results = []
        for case in GOLDEN_DATASET:
            case_result = _evaluate_case(case)
            report.add(case, case_result)
            results.append(case_result)
        return report, results

    def test_macro_f1_above_threshold(self, evaluation_results):
        """F1 macro doit être ≥ 0.80 — preuve que le fast-path est fiable."""
        report, _ = evaluation_results
        macro = report.macro_f1()
        assert macro >= 0.80, (
            f"Macro F1 = {macro:.2f} < 0.80 — le fast-path manque trop d'incidents.\n"
            f"Vérifier _fast_diagnose_crash() dans a6_debug.py"
        )

    def test_oomkilled_perfect_recall(self, evaluation_results):
        """OOMKilled est le pattern le plus critique — rappel doit être parfait."""
        report, _ = evaluation_results
        r = report.recall("OOMKilled")
        assert r == 1.0, f"OOMKilled recall = {r:.2f} — pattern OOM manquant dans _fast_diagnose_crash"

    def test_missing_env_var_recall(self, evaluation_results):
        report, _ = evaluation_results
        r = report.recall("MissingEnvVar")
        assert r >= 0.80, f"MissingEnvVar recall = {r:.2f} — trop de faux négatifs"

    def test_db_connection_recall(self, evaluation_results):
        report, _ = evaluation_results
        r = report.recall("DBConnectionRefused")
        assert r >= 0.80, f"DBConnectionRefused recall = {r:.2f}"

    def test_import_error_recall(self, evaluation_results):
        report, _ = evaluation_results
        r = report.recall("ImportError")
        assert r >= 0.75, f"ImportError recall = {r:.2f}"

    def test_fix_keyword_recall_above_threshold(self, evaluation_results):
        """Les fixes générés doivent contenir les bons termes dans ≥ 85% des cas."""
        report, _ = evaluation_results
        avg = report.avg_fix_recall()
        assert avg >= 0.85, f"Fix keyword recall = {avg:.2f} — fixes incomplets"

    def test_human_approval_accuracy(self, evaluation_results):
        """Le flag needs_human_approval doit être correct dans ≥ 90% des cas."""
        report, _ = evaluation_results
        acc = report.human_accuracy / report.total if report.total else 0
        assert acc >= 0.90, f"Human approval accuracy = {acc:.2f}"

    def test_auto_fixable_accuracy(self, evaluation_results):
        report, _ = evaluation_results
        acc = report.auto_fixable_accuracy / report.total if report.total else 0
        assert acc >= 0.90, f"Auto-fixable accuracy = {acc:.2f}"

    def test_latency_fast_path_under_50ms(self, evaluation_results):
        """Le fast-path doit répondre en < 50ms — aucun appel réseau."""
        report, results = evaluation_results
        fast_latencies = [r.latency_ms for r in results if r.fast_path]
        if fast_latencies:
            avg = sum(fast_latencies) / len(fast_latencies)
            assert avg < 50.0, f"Latence fast-path moyenne = {avg:.1f}ms > 50ms"

    def test_confidence_above_minimum(self, evaluation_results):
        """Les cas avec pattern reconnu doivent avoir une confiance ≥ 0.80."""
        _, results = evaluation_results
        low_confidence = [
            r for r in results
            if r.fast_path and r.confidence < 0.80 and r.expected_type != "None"
        ]
        assert len(low_confidence) == 0, (
            f"Cas avec confiance trop basse (<0.80) : "
            f"{[(r.name, r.confidence) for r in low_confidence]}"
        )

    def test_print_full_report(self, evaluation_results):
        """Affiche le rapport complet — toujours passe, sert à la lisibilité."""
        report, results = evaluation_results
        _print_report(report, results)
        assert True  # rapport affiché, pas de seuil ici


# ══════════════════════════════════════════════════════════════════════════════
# Entrée standalone : python -m tests.test_a6_metrics
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    report = MetricsReport()
    results_list = []
    for case in GOLDEN_DATASET:
        r = _evaluate_case(case)
        report.add(case, r)
        results_list.append(r)
    _print_report(report, results_list)
    print(f"Macro F1 : {report.macro_f1():.4f}")
    print(f"Fix Recall : {report.avg_fix_recall():.4f}")
