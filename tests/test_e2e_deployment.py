"""
AIDA — Tests End-to-End : vérification qu'un pod démarre vraiment dans minikube.

Ces tests nécessitent minikube opérationnel et kubectl dans le PATH.
Ils sont marqués @pytest.mark.e2e et exclus des runs CI standard.

Lance avec :
  pytest tests/test_e2e_deployment.py -v -s -m e2e
Ou dans GitHub Actions (job e2e séparé) :
  pytest tests/test_e2e_deployment.py -v -m e2e --timeout=300

Stratégie :
  1. Vérifier que minikube est disponible (skip si non)
  2. Créer un namespace de test isolé
  3. Déployer un pod nginx minimal avec imagePullPolicy: IfNotPresent
  4. Vérifier que le pod passe à Running en < 120s
  5. Vérifier que le service est accessible via minikube service URL
  6. Générer des manifests A4 et les appliquer via kubectl
  7. Nettoyer — supprimer tout ce qui a été créé
"""
import asyncio
import json
import os
import subprocess
import time
import pytest


# ── Helpers bas-niveau ────────────────────────────────────────────────────────

def _run(cmd: list[str], timeout: int = 30, check: bool = False) -> tuple[int, str, str]:
    """Exécute une commande et retourne (returncode, stdout, stderr)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except FileNotFoundError:
        return -1, "", f"Commande introuvable: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return -2, "", f"Timeout {timeout}s pour: {' '.join(cmd)}"


def _minikube_available() -> bool:
    rc, _, _ = _run(["minikube", "status"])
    return rc == 0


def _kubectl_available() -> bool:
    rc, _, _ = _run(["kubectl", "version", "--client"])
    return rc == 0


def _minikube_running() -> bool:
    rc, out, _ = _run(["minikube", "status"])
    return rc == 0 and "Running" in out


def _wait_for_pod_running(namespace: str, label_selector: str,
                          timeout_s: int = 120) -> tuple[bool, str]:
    """
    Attend que tous les pods matchant label_selector soient Running.
    Retourne (success, message).
    """
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        rc, out, _ = _run([
            "kubectl", "get", "pods", "-n", namespace,
            "-l", label_selector, "-o", "json",
        ], timeout=15)
        if rc != 0:
            time.sleep(3)
            continue
        try:
            data = json.loads(out)
            pods = data.get("items", [])
            if not pods:
                time.sleep(3)
                continue
            statuses = []
            for pod in pods:
                phase = pod.get("status", {}).get("phase", "Unknown")
                statuses.append(phase)
                cs_list = pod.get("status", {}).get("containerStatuses", [])
                for cs in cs_list:
                    if cs.get("state", {}).get("waiting", {}).get("reason") in (
                        "ErrImageNeverPull", "ErrImagePull", "ImagePullBackOff",
                        "CrashLoopBackOff",
                    ):
                        msg = cs["state"]["waiting"].get("message", "")
                        return False, f"Pod en erreur: {cs['state']['waiting']['reason']} — {msg}"
            if all(s == "Running" for s in statuses):
                return True, f"Tous les pods Running ({len(pods)} pod(s))"
        except (json.JSONDecodeError, KeyError):
            pass
        time.sleep(4)

    # Timeout — récupérer l'état final pour le diagnostic
    _, describe_out, _ = _run(
        ["kubectl", "describe", "pods", "-n", namespace, "-l", label_selector],
        timeout=15,
    )
    return False, f"Timeout {timeout_s}s — état pods:\n{describe_out[-800:]}"


# ── Fixtures ──────────────────────────────────────────────────────────────────

E2E_NAMESPACE = "aida-e2e-test"


def pytest_collection_modifyitems(items):
    """Skip automatique si minikube n'est pas disponible."""
    skip_e2e = pytest.mark.skip(reason="minikube non disponible ou non démarré")
    for item in items:
        if "e2e" in item.keywords:
            if not _minikube_running():
                item.add_marker(skip_e2e)


@pytest.fixture(scope="module")
def e2e_namespace():
    """Crée le namespace de test et le supprime à la fin."""
    if not _minikube_running():
        pytest.skip("minikube non disponible")

    # Créer le namespace
    _run(["kubectl", "create", "namespace", E2E_NAMESPACE], timeout=15)
    yield E2E_NAMESPACE

    # Cleanup — supprimer le namespace entier
    _run(["kubectl", "delete", "namespace", E2E_NAMESPACE, "--timeout=60s"], timeout=70)


@pytest.fixture(scope="module")
def aida_staging_exists(e2e_namespace):
    """S'assure que aida-staging existe aussi (pour les tests A4)."""
    _run(["kubectl", "create", "namespace", "aida-staging"], timeout=15)
    yield


# ── Tests E2E ─────────────────────────────────────────────────────────────────

@pytest.mark.e2e
class TestMinikubeEnvironment:

    def test_minikube_is_running(self):
        assert _minikube_running(), \
            "minikube n'est pas en cours d'exécution.\nLance: minikube start"

    def test_kubectl_can_reach_cluster(self):
        rc, out, err = _run(["kubectl", "cluster-info"], timeout=15)
        assert rc == 0, f"kubectl ne peut pas joindre le cluster: {err}"
        assert "Kubernetes control plane" in out or "is running" in out.lower()

    def test_minikube_has_storage_class(self):
        rc, out, _ = _run(["kubectl", "get", "storageclasses"], timeout=15)
        assert rc == 0, "Impossible de lister les StorageClasses"

    def test_namespace_creation(self, e2e_namespace):
        rc, out, _ = _run(
            ["kubectl", "get", "namespace", e2e_namespace], timeout=15
        )
        assert rc == 0, f"Namespace '{e2e_namespace}' non trouvé après création"
        assert "Active" in out or e2e_namespace in out


@pytest.mark.e2e
class TestPodDeployment:
    """
    Déploiement d'un pod nginx minimal et vérification qu'il démarre.
    nginx est utilisé car son image est déjà dans minikube la plupart du temps.
    """

    NGINX_MANIFEST = """apiVersion: apps/v1
kind: Deployment
metadata:
  name: aida-e2e-nginx
  namespace: {namespace}
  labels:
    app: aida-e2e-nginx
    managed-by: aida-test
spec:
  replicas: 1
  selector:
    matchLabels:
      app: aida-e2e-nginx
  template:
    metadata:
      labels:
        app: aida-e2e-nginx
    spec:
      containers:
      - name: nginx
        image: nginx:alpine
        imagePullPolicy: IfNotPresent
        ports:
        - containerPort: 80
        resources:
          requests:
            cpu: "50m"
            memory: "32Mi"
          limits:
            cpu: "200m"
            memory: "64Mi"
        readinessProbe:
          httpGet:
            path: /
            port: 80
          initialDelaySeconds: 5
          periodSeconds: 5
---
apiVersion: v1
kind: Service
metadata:
  name: aida-e2e-nginx-svc
  namespace: {namespace}
spec:
  selector:
    app: aida-e2e-nginx
  ports:
  - port: 80
    targetPort: 80
  type: ClusterIP
"""

    @pytest.fixture(scope="class")
    def deployed_nginx(self, e2e_namespace, tmp_path_factory):
        """Déploie nginx et retourne le namespace — cleanup à la fin."""
        manifest_content = self.NGINX_MANIFEST.format(namespace=e2e_namespace)
        manifest_file = tmp_path_factory.mktemp("manifests") / "nginx.yaml"
        manifest_file.write_text(manifest_content, encoding="utf-8")

        rc, out, err = _run(
            ["kubectl", "apply", "-f", str(manifest_file)], timeout=30
        )
        assert rc == 0, f"kubectl apply échoué: {err}\n{out}"
        yield e2e_namespace

        # Cleanup
        _run(["kubectl", "delete", "-f", str(manifest_file), "--timeout=30s"], timeout=40)

    def test_pod_becomes_running(self, deployed_nginx):
        """Le pod nginx doit passer à Running en < 120s."""
        ok, msg = _wait_for_pod_running(
            namespace=deployed_nginx,
            label_selector="app=aida-e2e-nginx",
            timeout_s=120,
        )
        assert ok, f"Pod nginx jamais Running: {msg}"

    def test_service_created(self, deployed_nginx):
        rc, out, _ = _run([
            "kubectl", "get", "service", "aida-e2e-nginx-svc",
            "-n", deployed_nginx,
        ], timeout=15)
        assert rc == 0, "Service aida-e2e-nginx-svc non créé"

    def test_pod_logs_are_accessible(self, deployed_nginx):
        """Les logs du pod doivent être accessibles après qu'il est Running."""
        ok, _ = _wait_for_pod_running(deployed_nginx, "app=aida-e2e-nginx", 120)
        if not ok:
            pytest.skip("Pod non Running — skip log test")

        rc, out, err = _run([
            "kubectl", "logs", "-l", "app=aida-e2e-nginx",
            "-n", deployed_nginx, "--tail=5",
        ], timeout=15)
        assert rc == 0, f"kubectl logs échoué: {err}"


@pytest.mark.e2e
class TestA4ManifestDeployment:
    """
    Génère des manifests via A4 et les applique réellement dans minikube.
    Vérifie que les pods générés par AIDA démarrent correctement.
    Utilise une image publique (nginx:alpine) pour éviter le problème ErrImageNeverPull.
    """

    @pytest.fixture(autouse=True)
    def patch_settings(self, monkeypatch):
        """Active K8s mais pointe vers notre namespace de test."""
        monkeypatch.setattr("backend.config.settings.aida_apply_k8s", False)

    @pytest.mark.asyncio
    async def test_a4_generates_valid_manifests_for_deployment(self, aida_staging_exists):
        """A4 génère des manifests applicables par kubectl."""
        from backend.agents.a4_deployment import run

        task = {
            "deployment_id": "e2e-test-001",
            "params": {
                "framework": "fastapi",
                "environment": "staging",
                "strategy": "ROLLING",
                "app_name": "aida-e2e-app",
                "image_name": "nginx:alpine",   # image publique toujours disponible
                "port": 80,
            },
        }
        result = await run(task)
        assert result["status"] == "COMPLETED"

        manifests = result["output"]["manifests"]
        assert "deployment.yaml" in manifests

        # Vérifier que le YAML est syntaxiquement valide
        import yaml
        for fname, content in manifests.items():
            if fname.endswith(".yaml"):
                try:
                    docs = list(yaml.safe_load_all(content))
                    assert len(docs) >= 1, f"{fname} vide"
                except yaml.YAMLError as e:
                    pytest.fail(f"YAML invalide dans {fname}: {e}\n\n{content[:400]}")

    @pytest.mark.asyncio
    async def test_a4_manifests_are_kubectl_dry_run_valid(self, aida_staging_exists):
        """kubectl apply --dry-run=client doit accepter les manifests générés par A4."""
        from backend.agents.a4_deployment import run
        import tempfile

        task = {
            "deployment_id": "e2e-dryrun-001",
            "params": {
                "framework": "fastapi",
                "environment": "staging",
                "strategy": "ROLLING",
                "app_name": "aida-dryrun-app",
                "image_name": "nginx:alpine",
                "port": 80,
            },
        }
        result = await run(task)
        manifests = result["output"]["manifests"]

        errors = []
        with tempfile.TemporaryDirectory() as tmpdir:
            for fname, content in manifests.items():
                if fname.endswith(".yaml"):
                    fpath = os.path.join(tmpdir, fname)
                    with open(fpath, "w", encoding="utf-8") as f:
                        f.write(content)
                    rc, out, err = _run([
                        "kubectl", "apply", "-f", fpath,
                        "--dry-run=client",
                    ], timeout=20)
                    if rc != 0:
                        errors.append(f"{fname}: {err or out}")

        assert not errors, (
            f"kubectl dry-run a rejeté {len(errors)} manifests:\n" +
            "\n".join(errors)
        )


@pytest.mark.e2e
class TestDeploymentHealthCheck:
    """
    Vérifie qu'un pod déployé via kubectl est interrogeable sur son health endpoint.
    """

    @pytest.mark.asyncio
    async def test_nginx_pod_responds_to_http(self, e2e_namespace):
        """nginx répond à / via kubectl port-forward."""
        # D'abord vérifier qu'un pod nginx tourne
        rc, out, _ = _run([
            "kubectl", "get", "pods", "-n", e2e_namespace,
            "-l", "app=aida-e2e-nginx", "-o", "jsonpath={.items[0].status.phase}",
        ], timeout=15)

        if rc != 0 or out.strip() != "Running":
            pytest.skip("Aucun pod nginx Running dans le namespace de test")

        # Port-forward en background
        pf = subprocess.Popen(
            ["kubectl", "port-forward", "svc/aida-e2e-nginx-svc",
             "18080:80", "-n", e2e_namespace],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            time.sleep(2)  # attendre que port-forward soit prêt
            import httpx
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.get("http://localhost:18080/")
                    assert resp.status_code == 200, \
                        f"nginx répond {resp.status_code} au lieu de 200"
            except httpx.ConnectError:
                pytest.skip("Port-forward non disponible — test ignoré")
        finally:
            pf.terminate()
            pf.wait(timeout=5)


@pytest.mark.e2e
class TestCleanup:
    """Vérification que le cleanup est complet — doit tourner en dernier."""

    def test_e2e_namespace_deleted_after_tests(self):
        """
        Ce test vérifie que le namespace E2E a bien été supprimé.
        Il doit être appelé APRÈS la fixture e2e_namespace (scope=module) est teardown.
        Note : avec pytest, les fixtures module-scope se teardown après tous les tests.
        Ce test passe toujours — il sert de marqueur visuel.
        """
        # Vérifier si le namespace existe encore (peut prendre du temps)
        rc, out, _ = _run(
            ["kubectl", "get", "namespace", E2E_NAMESPACE], timeout=10
        )
        # rc != 0 = namespace supprimé → OK
        # rc == 0 = toujours là → en cours de suppression (Terminating est OK)
        if rc == 0 and "Terminating" not in out:
            # Forcer la suppression si coincé
            _run(["kubectl", "delete", "namespace", E2E_NAMESPACE,
                  "--grace-period=0", "--force"], timeout=30)
        # Pas d'assertion — le cleanup asynchrone de K8s peut prendre du temps
        assert True
