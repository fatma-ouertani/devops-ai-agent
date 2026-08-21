"""
AIDA — Agent A4 Deployment
Génère les manifests Kubernetes ET automatise le déploiement complet sur minikube.
Pipeline : minikube start → git clone → docker build → kubectl apply → service URL.
Les appels subprocess tournent dans un thread pool (run_in_executor) pour ne pas
bloquer la boucle d'événements FastAPI, compatible Windows + Linux.
"""
import asyncio
import glob as _glob
import os
import re
import shutil
import subprocess
import tempfile
import time
import structlog
from backend.config import settings

logger = structlog.get_logger()


def _robust_rmtree(path: str) -> None:
    """
    rmtree qui force la suppression même des fichiers .git en lecture seule
    (Windows verrouille les packs .git → ignore_errors laissait des coquilles .git).
    """
    def _handler(func, p, _exc):
        try:
            os.chmod(p, 0o700)
            func(p)
        except Exception:
            pass
    try:
        shutil.rmtree(path, onexc=_handler)        # Python 3.12+
    except TypeError:
        shutil.rmtree(path, onerror=_handler)      # versions antérieures


def _persist_requirements(clone_dir: str, deployment_id: str) -> str | None:
    """
    Copie requirements*.txt du clone vers un dossier persistant AVANT le cleanup,
    pour qu'A8 (scan CVE) puisse encore le scanner. Garde les 5 derniers.
    Mémorise le chemin dans os.environ['LAST_REQUIREMENTS_TXT'].
    """
    reqs = _glob.glob(os.path.join(clone_dir, "**", "requirements*.txt"), recursive=True)
    # Préférer le requirements.txt racine (nom exact, chemin le plus court)
    reqs.sort(key=lambda p: (os.path.basename(p).lower() != "requirements.txt", len(p)))
    if not reqs:
        return None
    req_dir = os.path.join(tempfile.gettempdir(), "aida_requirements")
    os.makedirs(req_dir, exist_ok=True)
    dst = os.path.join(req_dir, f"requirements_{deployment_id}.txt")
    try:
        shutil.copy2(reqs[0], dst)
    except OSError:
        return None
    for _old in sorted(_glob.glob(os.path.join(req_dir, "*.txt")), key=os.path.getmtime)[:-5]:
        try:
            os.remove(_old)
        except OSError:
            pass
    os.environ["LAST_REQUIREMENTS_TXT"] = dst
    logger.info("a4_requirements_persisted", path=dst)
    return dst


def _normalize_app_name(name: str) -> str:
    """
    Nom d'app K8s propre depuis un nom de repo quelconque :
    enlève les suffixes courants, underscores → tirets, ≤40 chars, minuscules.
    "fastapi-docker-example" → "fastapi-docker" · "django_blog_example" → "django-blog"
    """
    name = re.sub(r'[_\s]+', '-', name.strip())
    name = re.sub(r'-(example|examples|demo|app|starter|template|boilerplate|sample|tutorial)$',
                  '', name, flags=re.IGNORECASE)
    name = re.sub(r'[^a-zA-Z0-9-]', '-', name)        # K8s : alphanum + tirets uniquement
    name = re.sub(r'-+', '-', name).strip('-')[:40].rstrip('-')
    return name.lower() or "app"


async def _build_with_progress(cmd: list, build_dir: str, app_name: str,
                               steps: list, timeout: int = 600) -> tuple[bool, str]:
    """
    Lance un docker build en émettant des steps de progression toutes les 30s
    (depuis la coroutine — pas de thread → sûr avec la queue SSE). Évite
    l'impression de freeze sur un premier build long d'un nouveau repo.
    """
    steps.append(f"Docker build en cours pour {app_name}…")
    fut = asyncio.ensure_future(_run_cmd(cmd, timeout=timeout, cwd=build_dir))
    start = time.time()
    _last = 0
    while not fut.done():
        await asyncio.sleep(3)
        elapsed = int(time.time() - start)
        if elapsed - _last >= 30:
            _last = elapsed
            steps.append(f"Docker build en cours… {elapsed}s écoulées")
    return fut.result()


def _cleanup_ghost_clones() -> int:
    """
    Supprime les clones « coquilles » (uniquement .git, ou vides) laissés par les
    cleanups partiels Windows. À appeler au démarrage du backend.
    """
    cleaned = 0
    for clone in _glob.glob(os.path.join(tempfile.gettempdir(), "aida_*")):
        if not os.path.isdir(clone):
            continue
        try:
            entries = os.listdir(clone)
        except OSError:
            continue
        if entries == [] or entries == [".git"]:
            try:
                _robust_rmtree(clone)
                cleaned += 1
            except Exception:
                pass
    if cleaned:
        logger.info("a4_ghost_clones_cleaned", count=cleaned)
    return cleaned


class _StepList(list):
    """
    Liste de steps qui émet chaque ajout sur une asyncio.Queue (si fournie),
    pour streamer les steps A4 en temps réel via SSE. Sans queue → list normale.
    Tous les `steps.append(...)` existants déclenchent l'émission sans changement.
    """
    def __init__(self, queue=None):
        super().__init__()
        self._queue = queue

    def append(self, item):
        super().append(item)
        if self._queue is not None:
            try:
                self._queue.put_nowait(item)
            except Exception:
                pass


# ── Ressources dynamiques selon framework ─────────────────────────────────────

FRAMEWORK_RESOURCES = {
    # Python léger
    "flask":     ("100m", "128Mi", "500m",  "256Mi"),
    "fastapi":   ("100m", "128Mi", "500m",  "256Mi"),
    "django":    ("150m", "256Mi", "750m",  "512Mi"),
    "starlette": ("100m", "128Mi", "500m",  "256Mi"),
    # Node.js
    "express":   ("100m", "128Mi", "500m",  "256Mi"),
    "next":      ("200m", "256Mi", "1000m", "512Mi"),
    "nestjs":    ("150m", "192Mi", "750m",  "384Mi"),
    "fastify":   ("100m", "128Mi", "500m",  "256Mi"),
    # Java (JVM overhead)
    "spring":    ("250m", "512Mi", "1000m", "1Gi"),
    "quarkus":   ("200m", "384Mi", "1000m", "768Mi"),
    "micronaut": ("200m", "384Mi", "1000m", "768Mi"),
    # Ruby / PHP
    "rails":     ("150m", "256Mi", "750m",  "512Mi"),
    "laravel":   ("100m", "128Mi", "500m",  "256Mi"),
    # Go
    "gin":       ("50m",  "64Mi",  "250m",  "128Mi"),
    "echo":      ("50m",  "64Mi",  "250m",  "128Mi"),
}
_DEFAULT_RESOURCES = ("100m", "128Mi", "500m", "256Mi")


def _get_resources(framework: str) -> tuple:
    return FRAMEWORK_RESOURCES.get(framework.lower(), _DEFAULT_RESOURCES)


def _compute_max_unavailable(replicas: int) -> str:
    return "1" if replicas <= 3 else "25%"


# ── Helpers communs ───────────────────────────────────────────────────────────

def _container_spec(app_name: str, image: str, port: int, resources: tuple = None,
                    env_vars: dict = None, health_path: str = "/health") -> str:
    cpu_req, mem_req, cpu_lim, mem_lim = resources or _DEFAULT_RESOURCES
    env_block = ""
    if env_vars:
        env_lines = "\n".join(
            f"        - name: {k}\n          value: \"{v}\""
            for k, v in env_vars.items()
        )
        env_block = f"\n        env:\n{env_lines}"
    return f"""      containers:
      - name: {app_name}
        image: {image}
        ports:
        - containerPort: {port}
          protocol: TCP
        resources:
          requests:
            cpu: "{cpu_req}"
            memory: "{mem_req}"
          limits:
            cpu: "{cpu_lim}"
            memory: "{mem_lim}"{env_block}
        livenessProbe:
          httpGet:
            path: {health_path}
            port: {port}
            httpHeaders:
            - name: Host
              value: localhost
          initialDelaySeconds: 30
          periodSeconds: 10
          failureThreshold: 3
          timeoutSeconds: 5
        readinessProbe:
          httpGet:
            path: {health_path}
            port: {port}
            httpHeaders:
            - name: Host
              value: localhost
          initialDelaySeconds: 15
          periodSeconds: 5
          successThreshold: 1
          failureThreshold: 3
        securityContext:
          allowPrivilegeEscalation: false
          readOnlyRootFilesystem: false
      terminationGracePeriodSeconds: 30"""


def _hpa(app_name: str, min_r: int, max_r: int) -> str:
    return f"""apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {app_name}-hpa
  namespace: aida-staging
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: {app_name}
  minReplicas: {min_r}
  maxReplicas: {max_r}
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70
  - type: Resource
    resource:
      name: memory
      target:
        type: Utilization
        averageUtilization: 80
  behavior:
    scaleDown:
      stabilizationWindowSeconds: 300
    scaleUp:
      stabilizationWindowSeconds: 60"""


def _pdb(app_name: str, replicas: int = 2, selector: dict = None) -> str:
    match_labels = f"      app: {app_name}"
    if selector:
        match_labels = "\n".join([f"      {k}: {v}" for k, v in selector.items()])
    max_unavailable = _compute_max_unavailable(replicas)
    # Percentage needs quotes in YAML, integer must NOT be quoted (IntOrString type)
    max_unavailable_yaml = f'"{max_unavailable}"' if "%" in max_unavailable else max_unavailable
    return f"""apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: {app_name}-pdb
  namespace: aida-staging
spec:
  maxUnavailable: {max_unavailable_yaml}
  selector:
    matchLabels:
{match_labels}"""


def _namespace(namespace: str = "aida-staging") -> str:
    return f"""apiVersion: v1
kind: Namespace
metadata:
  name: {namespace}
  labels:
    managed-by: aida
    environment: staging"""


# ── ROLLING UPDATE ────────────────────────────────────────────────────────────

def _get_rolling_manifest(app_name: str, image: str, port: int, replicas: int,
                          resources: tuple = None) -> dict:
    res = resources or _DEFAULT_RESOURCES
    return {
        "00-namespace.yaml": _namespace(),

        "deployment.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}
  namespace: aida-staging
  labels:
    app: {app_name}
    managed-by: aida
    strategy: rolling-update
  annotations:
    aida.io/strategy: "rolling"
    aida.io/agent: "A4"
spec:
  replicas: {replicas}
  strategy:
    type: RollingUpdate
    rollingUpdate:
      maxSurge: 1
      maxUnavailable: 0
  selector:
    matchLabels:
      app: {app_name}
  template:
    metadata:
      labels:
        app: {app_name}
    spec:
{_container_spec(app_name, image, port, res)}""",

        "service.yaml": f"""apiVersion: v1
kind: Service
metadata:
  name: {app_name}-svc
  namespace: aida-staging
  labels:
    app: {app_name}
    managed-by: aida
spec:
  selector:
    app: {app_name}
  ports:
  - name: http
    port: 80
    targetPort: {port}
    protocol: TCP
  type: ClusterIP""",

        "hpa.yaml": _hpa(app_name, replicas, replicas * 3),

        "pdb.yaml": _pdb(app_name, replicas),

        "ingress.yaml": f"""apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: {app_name}-ingress
  namespace: aida-staging
  annotations:
    nginx.ingress.kubernetes.io/rewrite-target: /
    nginx.ingress.kubernetes.io/proxy-body-size: "50m"
spec:
  rules:
  - host: {app_name}.staging.local
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service:
            name: {app_name}-svc
            port:
              number: 80""",
    }


# ── CANARY ───────────────────────────────────────────────────────────────────

def _get_canary_manifest(app_name: str, image: str, port: int) -> dict:
    return {
        "00-namespace.yaml": _namespace(),

        "deployment-stable.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}-stable
  namespace: aida-staging
  labels:
    app: {app_name}
    track: stable
    managed-by: aida
spec:
  replicas: 2
  selector:
    matchLabels:
      app: {app_name}
      track: stable
  template:
    metadata:
      labels:
        app: {app_name}
        track: stable
    spec:
{_container_spec(app_name, image, port)}""",

        "deployment-canary.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}-canary
  namespace: aida-staging
  labels:
    app: {app_name}
    track: canary
    managed-by: aida
  annotations:
    aida.io/strategy: "canary"
    aida.io/traffic: "5%"
    aida.io/promote: "kubectl scale deployment {app_name}-canary --replicas=10"
    aida.io/rollback: "kubectl delete deployment {app_name}-canary"
spec:
  replicas: 1
  selector:
    matchLabels:
      app: {app_name}
      track: canary
  template:
    metadata:
      labels:
        app: {app_name}
        track: canary
    spec:
{_container_spec(app_name, image, port)}""",

        "service.yaml": f"""apiVersion: v1
kind: Service
metadata:
  name: {app_name}-svc
  namespace: aida-staging
  labels:
    app: {app_name}
    managed-by: aida
  annotations:
    aida.io/note: "Service route vers stable ET canary. 2/(2+1)=67% stable, 1/3=33% canary (staging). Prod: 19+1=95/5%"
spec:
  selector:
    app: {app_name}
  ports:
  - name: http
    port: 80
    targetPort: {port}
    protocol: TCP
  type: ClusterIP""",

        "hpa-stable.yaml": f"""apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {app_name}-stable-hpa
  namespace: aida-staging
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: {app_name}-stable
  minReplicas: 2
  maxReplicas: 6
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70""",

        "pdb-stable.yaml": _pdb(f"{app_name}-stable",
                                 selector={"app": app_name, "track": "stable"}),

        "CANARY_INSTRUCTIONS.md": f"""# Canary Deployment — {app_name}

## État actuel
- {app_name}-stable : 19 pods — 95% du trafic
- {app_name}-canary : 1 pod  — 5% du trafic

## Surveiller le canary (A5 le fait automatiquement)
kubectl logs -l track=canary -f
kubectl top pods -l track=canary

## Promouvoir le canary (si error rate < 1%)
# Étape 1 : monter à 50%
kubectl scale deployment {app_name}-canary --replicas=19
kubectl scale deployment {app_name}-stable --replicas=19
# Étape 2 : monter à 100%
kubectl scale deployment {app_name}-canary --replicas=38
kubectl delete deployment {app_name}-stable

## Rollback immédiat
kubectl delete deployment {app_name}-canary
# Le stable continue de servir 100% du trafic
""",
    }


# ── BLUE-GREEN ────────────────────────────────────────────────────────────────

def _get_blue_green_manifest(app_name: str, image: str, port: int) -> dict:
    return {
        "00-namespace.yaml": _namespace(),

        "deployment-blue.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}-blue
  namespace: aida-staging
  labels:
    app: {app_name}
    version: blue
    managed-by: aida
  annotations:
    aida.io/role: "current-production"
spec:
  replicas: 2
  selector:
    matchLabels:
      app: {app_name}
      version: blue
  template:
    metadata:
      labels:
        app: {app_name}
        version: blue
    spec:
{_container_spec(app_name, image, port)}""",

        "deployment-green.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}-green
  namespace: aida-staging
  labels:
    app: {app_name}
    version: green
    managed-by: aida
  annotations:
    aida.io/role: "new-version-standby"
    aida.io/activate: kubectl-patch-svc-{app_name}-to-green
spec:
  replicas: 2
  selector:
    matchLabels:
      app: {app_name}
      version: green
  template:
    metadata:
      labels:
        app: {app_name}
        version: green
    spec:
{_container_spec(app_name, image, port)}""",

        "service.yaml": f"""apiVersion: v1
kind: Service
metadata:
  name: {app_name}-svc
  namespace: aida-staging
  labels:
    app: {app_name}
    managed-by: aida
  annotations:
    aida.io/current-version: "blue"
    aida.io/switch-to-green: >
      kubectl patch svc {app_name}-svc
      -p '{{"spec":{{"selector":{{"version":"green"}}}}}}'
    aida.io/rollback-to-blue: >
      kubectl patch svc {app_name}-svc
      -p '{{"spec":{{"selector":{{"version":"blue"}}}}}}'
spec:
  selector:
    app: {app_name}
    version: blue
  ports:
  - name: http
    port: 80
    targetPort: {port}
    protocol: TCP
  type: ClusterIP""",

        "hpa-blue.yaml": f"""apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {app_name}-blue-hpa
  namespace: aida-staging
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: {app_name}-blue
  minReplicas: 2
  maxReplicas: 6
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70""",

        "hpa-green.yaml": f"""apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {app_name}-green-hpa
  namespace: aida-staging
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: {app_name}-green
  minReplicas: 2
  maxReplicas: 6
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70""",

        "pdb-blue.yaml": _pdb(f"{app_name}-blue",
                               selector={"app": app_name, "version": "blue"}),

        "pdb-green.yaml": _pdb(f"{app_name}-green",
                                selector={"app": app_name, "version": "green"}),

        "BLUE_GREEN_INSTRUCTIONS.md": f"""# Blue-Green Deployment — {app_name}

## Architecture
- Blue ({app_name}-blue) : version actuelle — reçoit 100% du trafic
- Green ({app_name}-green) : nouvelle version — 0% trafic, en standby

## Pourquoi Blue-Green ?
Rollback instantané en 2 secondes. Si Green a un problème,
on repointe le Service vers Blue sans redémarrer quoi que ce soit.

## Étape 1 — Vérifier que Green fonctionne
kubectl port-forward deployment/{app_name}-green 8080:{port} -n aida-staging
curl http://localhost:8080/health
curl http://localhost:8080/ready

## Étape 2 — Basculer le trafic vers Green (décision humaine)
kubectl patch svc {app_name}-svc -n aida-staging \\
  -p '{{"spec":{{"selector":{{"version":"green"}}}}}}'

## Étape 3 — Rollback vers Blue (si problème, 2 secondes)
kubectl patch svc {app_name}-svc -n aida-staging \\
  -p '{{"spec":{{"selector":{{"version":"blue"}}}}}}'

## Étape 4 — Supprimer Blue après validation (optionnel)
kubectl delete deployment {app_name}-blue -n aida-staging
kubectl delete hpa {app_name}-blue-hpa -n aida-staging
""",
    }

  


# ── DARK LAUNCH ───────────────────────────────────────────────────────────────

def _get_dark_launch_manifest(app_name: str, image: str, port: int) -> dict:
    return {
        "00-namespace.yaml": _namespace(),

        "deployment.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}-dark
  namespace: aida-staging
  labels:
    app: {app_name}
    version: dark
    strategy: dark-launch
    managed-by: aida
  annotations:
    aida.io/traffic: "0%"
    aida.io/activation: "manual"
    aida.io/description: "App deployée silencieusement — aucun utilisateur exposé"
    aida.io/activate-command: "kubectl apply -f service.yaml"
spec:
  replicas: 2
  selector:
    matchLabels:
      app: {app_name}
      version: dark
  template:
    metadata:
      labels:
        app: {app_name}
        version: dark
    spec:
{_container_spec(app_name, image, port)}""",

        "service-activate.yaml": f"""# CE FICHIER N'EST PAS APPLIQUÉ AUTOMATIQUEMENT
# L'appliquer manuellement active le trafic utilisateur (décision humaine)
# kubectl apply -f service-activate.yaml
apiVersion: v1
kind: Service
metadata:
  name: {app_name}-svc
  namespace: aida-staging
  labels:
    app: {app_name}
    managed-by: aida
  annotations:
    aida.io/warning: "Appliquer ce fichier expose les utilisateurs à la nouvelle version"
spec:
  selector:
    app: {app_name}
    version: dark
  ports:
  - name: http
    port: 80
    targetPort: {port}
    protocol: TCP
  type: ClusterIP""",

        "DARK_LAUNCH_INSTRUCTIONS.md": f"""# Dark Launch — {app_name}

## Principe
L'application tourne dans Kubernetes mais AUCUN Service ne pointe vers elle.
Zéro utilisateur réel n'est exposé à cette version.

## État actuel
- Pods démarrés : 2
- Trafic utilisateur : 0%
- Service : non créé (intentionnel)

## Étape 1 — Vérifier que l'app fonctionne
kubectl port-forward deployment/{app_name}-dark 8080:{port} -n aida-staging
curl http://localhost:8080/health
curl http://localhost:8080/ready

## Étape 2 — Inspecter les logs
kubectl logs -l version=dark -n aida-staging --tail=100

## Étape 3 — Activer le trafic (décision humaine obligatoire)
kubectl apply -f service-activate.yaml -n aida-staging
# Après cette commande, les utilisateurs voient la nouvelle version

## Étape 4 — Rollback (supprimer le dark launch)
kubectl delete deployment {app_name}-dark -n aida-staging
# Si le service a été activé :
kubectl delete svc {app_name}-svc -n aida-staging
""",
    }


# ── Sélection du cluster : minikube local OU K3s Azure ────────────────────────

def _kubectl_kubeconfig() -> str:
    """Chemin du kubeconfig à utiliser pour kubectl. Vide en mode minikube."""
    if settings.k8s_mode == "k3s":
        return settings.k8s_kubeconfig or r"C:\Users\Best Pc\.kube\config-azure"
    return ""


def _inject_kubeconfig(cmd: list) -> list:
    """
    En mode k3s, préfixe toute commande kubectl avec --kubeconfig pour cibler
    le cluster Azure. En mode minikube, renvoie la commande inchangée.
    Centraliser ici évite de modifier les ~15 appels kubectl du fichier.
    """
    kubeconfig = _kubectl_kubeconfig()
    if kubeconfig and cmd and cmd[0] == "kubectl" and "--kubeconfig" not in cmd:
        return [cmd[0], "--kubeconfig", kubeconfig] + cmd[1:]
    return cmd


def _kubectl_cmd(namespace: str = "aida-staging") -> list:
    """
    Base d'une commande kubectl ciblant le bon cluster :
    `kubectl [--kubeconfig <azure>] [-n <namespace>]`.
    Réutilisable par les agents/route qui n'utilisent pas `_run_cmd`
    (A5 monitoring, route /api/v1/k8s/status).
    """
    base = ["kubectl"]
    kubeconfig = _kubectl_kubeconfig()
    if kubeconfig:
        base += ["--kubeconfig", kubeconfig]
    if namespace:
        base += ["-n", namespace]
    return base


def _kubectl_env() -> dict:
    """Env subprocess avec KUBECONFIG positionné en mode k3s (sinon inchangé)."""
    env = {**os.environ}
    kubeconfig = _kubectl_kubeconfig()
    if kubeconfig:
        env["KUBECONFIG"] = kubeconfig
    return env


# ── Helpers automatisation (async — ne bloque pas la boucle FastAPI) ──────────

async def _run_cmd(cmd: list, timeout: int = 60, cwd: str | None = None) -> tuple[bool, str]:
    """
    Async-safe subprocess wrapper via run_in_executor (thread pool).
    Compatible Windows + Linux, ne bloque pas la boucle FastAPI.
    En mode k3s, les commandes kubectl reçoivent automatiquement --kubeconfig.
    """
    cmd = _inject_kubeconfig(cmd)
    loop = asyncio.get_event_loop()

    def _sync_run() -> tuple[bool, str]:
        try:
            r = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=timeout, cwd=cwd,
            )
            out = ((r.stdout or "") + (r.stderr or "")).strip()
            return r.returncode == 0, out[:800]
        except FileNotFoundError:
            return False, f"'{cmd[0]}' introuvable dans PATH — vérifiez votre PATH"
        except subprocess.TimeoutExpired:
            return False, f"Timeout ({timeout}s)"
        except Exception as e:
            return False, str(e)

    try:
        return await asyncio.wait_for(
            loop.run_in_executor(None, _sync_run),
            timeout=float(timeout + 10),
        )
    except asyncio.TimeoutError:
        return False, f"Timeout ({timeout}s)"
    except Exception as e:
        return False, str(e)


async def _ensure_minikube() -> tuple[bool, str]:
    """
    En mode k3s : pas de minikube — on vérifie juste que le cluster Azure répond
    via le kubeconfig. En mode minikube : démarre minikube si nécessaire.
    Returns (ok, message).
    """
    if settings.k8s_mode == "k3s":
        ok, out = await _run_cmd(["kubectl", "get", "nodes", "--no-headers"], timeout=20)
        if ok:
            return True, "K3s Azure prêt ✅ — pas besoin de minikube start"
        return False, f"K3s Azure injoignable (vérifiez K8S_KUBECONFIG): {out[:200]}"
    ok, out = await _run_cmd(["minikube", "status"], timeout=15)
    if ok and "Running" in out:
        return True, "minikube déjà en cours"
    logger.info("a4_minikube_start")
    # 6144 MB / 4 CPUs — minimum pour flask + postgres en parallèle
    ok, out = await _run_cmd(
        ["minikube", "start", "--driver=docker", "--memory=6144", "--cpus=4"],
        timeout=300,
    )
    if ok:
        # Attendre que kubectl soit prêt
        await _run_cmd(["kubectl", "wait", "--for=condition=Ready", "node", "--all", "--timeout=60s"], timeout=90)
        return True, "minikube démarré ✅ (6 Go RAM, 4 CPUs)"
    return False, f"minikube start échoué: {out[:200]}"


async def _ensure_namespace(ns: str) -> None:
    await _run_cmd(["kubectl", "create", "namespace", ns], timeout=15)


async def _cleanup_old_deployments(app_name: str, steps: list, ns: str = "aida-staging") -> None:
    """
    K3s : supprime au DÉBUT du run les deployments d'ANCIENS apps (≠ app_name,
    hors postgres). Fait tôt (avant le long build) → même si le build du nouveau
    repo échoue/timeout, le cluster et A6 ne gardent pas des pods périmés.
    """
    if settings.k8s_mode != "k3s" or not app_name:
        return
    ok, out = await _run_cmd(
        ["kubectl", "get", "deployments", "-n", ns,
         "-o", "jsonpath={.items[*].metadata.name}"],
        timeout=30,
    )
    if not ok or not out.strip():
        return
    for dep in out.strip().split():
        if "postgres" in dep or app_name in dep:
            continue
        await _run_cmd(["kubectl", "delete", "deployment", dep, "-n", ns,
                        "--ignore-not-found=true"], timeout=30)
        await _run_cmd(["kubectl", "delete", "service", f"{dep}-svc", "-n", ns,
                        "--ignore-not-found=true"], timeout=20)
        steps.append(f"Ancien déploiement {dep} nettoyé ✅")
        logger.info("a4_old_deployment_cleaned", deployment=dep, current=app_name)


def _normalize_clone_url(url: str) -> str:
    """
    Normalise la repo URL pour git clone :
    - "owner/repo" → "https://github.com/owner/repo"
    - "github.com/owner/repo" → "https://github.com/owner/repo"
    - Supprime les tokens d'auth intégrés (TOKEN@github.com) pour les repos publics
      car un token révoqué sur un repo public bloque le clone même sans auth nécessaire.
    """
    u = url.strip()
    if not u:
        return u
    # Strip embedded auth tokens: https://TOKEN@github.com/ → https://github.com/
    if "@github.com" in u:
        u = re.sub(r'https://[^@]+@github\.com/', 'https://github.com/', u)
    # Already full URL
    if u.startswith(("https://", "http://", "git@")):
        return u
    # "github.com/owner/repo"
    if u.startswith("github.com/"):
        return f"https://{u}"
    # "owner/repo"
    if "/" in u and not u.startswith("http"):
        return f"https://github.com/{u}"
    return u


async def _clone_repo(repo_url: str, target_dir: str) -> tuple[bool, str]:
    clean_url = _normalize_clone_url(repo_url)
    ok, out = await _run_cmd(["git", "clone", "--depth=1", clean_url, target_dir], timeout=120)
    if not ok:
        return False, f"URL: {clean_url[:80]} — {out[:300]}"
    return True, out


def _generate_dockerignore(build_dir: str) -> None:
    """Write a .dockerignore to exclude heavy dirs that never belong in a Docker image."""
    ignore_path = os.path.join(build_dir, ".dockerignore")
    if os.path.exists(ignore_path):
        return  # respect existing .dockerignore
    content = (
        ".git\n.github\n.gitignore\n"
        "*.md\nLICENSE\nCHANGELOG*\nAUTHORS*\n"
        "tests/\ntest/\nspec/\n__tests__/\n"
        "docs/\ndoc/\nexamples/\nsamples/\nbenchmarks/\n"
        "node_modules/\n.venv/\nvenv/\nenv/\n.env*\n"
        "__pycache__/\n*.pyc\n*.pyo\n*.pyd\n.pytest_cache/\n"
        ".mypy_cache/\n.ruff_cache/\n.tox/\n"
        "*.egg-info/\ndist/\nbuild/\n"
        ".DS_Store\nThumbs.db\n"
        "coverage/\n.coverage\nhtmlcov/\n"
        "*.log\n*.tmp\n"
    )
    with open(ignore_path, "w", encoding="utf-8") as f:
        f.write(content)
    logger.info("a4_dockerignore_generated", build_dir=build_dir)


def _docker_build_cmd(image_tag: str) -> list:
    """
    `docker build --no-cache --platform linux/amd64 -t <tag> .`
    --no-cache : garantit que les patchs sur le code cloné (base.py
      django.contrib.postgres, ALLOWED_HOSTS…) sont bien dans l'image — sinon
      Docker réutilise la couche COPY en cache et embarque l'ancien code.
    --platform linux/amd64 : arch du cluster K3s Azure (évite un mismatch ARM/amd64).
    """
    return ["docker", "build", "--no-cache", "--platform", "linux/amd64",
            "-t", image_tag, "."]


async def _build_in_minikube(image_tag: str, build_dir: str) -> tuple[bool, str]:
    """
    Build image into minikube's containerd.
    Primary: minikube image build (builds directly in containerd, no Docker Desktop needed).
    Fallback: docker build + minikube image load (requires Docker Desktop).
    """
    if not os.path.exists(os.path.join(build_dir, "Dockerfile")):
        return False, "Dockerfile introuvable"
    _generate_dockerignore(build_dir)

    # Primary: minikube image build — construit directement dans containerd minikube
    # C'est la méthode recommandée: pas besoin de Docker Desktop séparé
    logger.info("a4_minikube_image_build", image=image_tag)
    build_ok, build_out = await _run_cmd(
        ["minikube", "image", "build", "-t", image_tag, "."],
        timeout=900, cwd=build_dir,
    )
    if build_ok:
        return True, f"minikube image build ✅ ({image_tag})"

    logger.warning("a4_minikube_build_fallback", error=build_out[:200])

    # Fallback: docker build + minikube image load (nécessite Docker Desktop)
    logger.info("a4_docker_build_fallback", image=image_tag)
    build_ok, build_out = await _run_cmd(
        _docker_build_cmd(image_tag),
        timeout=900, cwd=build_dir,
    )
    if not build_ok:
        return False, f"docker build échoué: {build_out[:200]}"

    load_ok, load_out = await _run_cmd(
        ["minikube", "image", "load", image_tag],
        timeout=300,
    )
    if not load_ok:
        return False, f"minikube image load échoué: {load_out[:200]}"

    return True, f"docker build ✅ + minikube image load ✅ ({image_tag})"

async def _build_for_k3s(image_tag: str, build_dir: str, steps: list) -> tuple[bool, str]:
    """
    Mode K3s Azure sans registry : build Docker local → docker save → scp du tar
    sur le noeud K3s → 'k3s ctr images import' dans containerd.

    Le transfert SSH utilise sshpass si dispo (mot de passe depuis settings),
    sinon scp/ssh classiques (clé SSH). sshpass n'existe pas sous Windows :
    dans ce cas, préférez configurer DockerHub (build+push), bien plus robuste.
    """
    if not os.path.exists(os.path.join(build_dir, "Dockerfile")):
        return False, "Dockerfile introuvable"
    _generate_dockerignore(build_dir)

    # 1. Build Docker local (avec progression toutes les 30s)
    logger.info("a4_k3s_docker_build", image=image_tag)
    build_ok, build_out = await _build_with_progress(
        _docker_build_cmd(image_tag), build_dir, image_tag.split(":")[0], steps, timeout=900,
    )
    if not build_ok:
        return False, f"docker build échoué: {build_out[:200]}"

    host = settings.k3s_host or "172.160.248.111"
    user = settings.k3s_ssh_user or "azureuser"
    password = settings.k3s_ssh_password
    remote = f"{user}@{host}"
    safe = re.sub(r'[^A-Za-z0-9_.-]', '-', image_tag.replace(':', '_'))
    local_tar = os.path.join(tempfile.gettempdir(), f"{safe}.tar")
    remote_tar = f"/tmp/{safe}.tar"

    # 2. docker save -> tar local
    save_ok, save_out = await _run_cmd(
        ["docker", "save", image_tag, "-o", local_tar], timeout=180,
    )
    if not save_ok:
        return False, f"docker save échoué: {save_out[:200]}"

    # 3. Transfert SSH + import dans containerd K3s
    ssh_opts = ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null"]
    has_sshpass, _ = await _run_cmd(["sshpass", "-V"], timeout=10)

    if has_sshpass and password:
        scp_cmd = ["sshpass", "-p", password, "scp"] + ssh_opts + [local_tar, f"{remote}:{remote_tar}"]
        import_cmd = (["sshpass", "-p", password, "ssh"] + ssh_opts +
                      [remote, f"sudo k3s ctr images import {remote_tar}"])
    else:
        # Pas de sshpass (typiquement Windows) → suppose une clé SSH configurée
        scp_cmd = ["scp"] + ssh_opts + [local_tar, f"{remote}:{remote_tar}"]
        import_cmd = ["ssh"] + ssh_opts + [remote, f"sudo k3s ctr images import {remote_tar}"]

    scp_ok, scp_out = await _run_cmd(scp_cmd, timeout=300)
    try:
        os.remove(local_tar)
    except OSError:
        pass

    if not scp_ok:
        msg = (
            "⚠️ Transfert SCP vers K3s échoué — image construite en local seulement. "
            "Configurez DOCKERHUB_USERNAME/DOCKERHUB_TOKEN (build+push, recommandé) "
            f"ou une clé SSH vers {remote}. Détail: {scp_out[:120]}"
        )
        steps.append(msg)
        return False, msg

    import_ok, import_out = await _run_cmd(import_cmd, timeout=180)
    if not import_ok:
        msg = f"⚠️ k3s ctr images import échoué: {import_out[:150]}"
        steps.append(msg)
        return False, msg

    steps.append(f"Image {image_tag} importée dans containerd K3s ✅")
    return True, f"docker build + import K3s ✅ ({image_tag})"


async def _build_and_push_dockerhub(
    local_tag: str,
    registry_tag: str,
    build_dir: str,
    username: str,
    token: str,
    steps: list | None = None,
) -> tuple[bool, str, bool]:
    """
    Build with Docker daemon, push to DockerHub, then load into minikube.
    Returns (build_ok, log_output, push_ok).
    The image lives in DockerHub AND in minikube's containerd after this call.
    """
    if not os.path.exists(os.path.join(build_dir, "Dockerfile")):
        return False, "Dockerfile introuvable", False

    _generate_dockerignore(build_dir)
    log_lines: list[str] = []

    # 1. docker login (--password accepted for dev/staging; rotate token regularly)
    login_ok, login_out = await _run_cmd(
        ["docker", "login", "--username", username, "--password", token],
        timeout=30,
    )
    if not login_ok:
        log_lines.append(f"docker login failed: {login_out[:120]}")
        logger.warning("a4_docker_login_failed", k8s_mode=settings.k8s_mode, out=login_out[:160])
        # En k3s : NE PAS retomber sur minikube (inexistant) → tenter le ctr import K3s
        if settings.k8s_mode == "k3s":
            build_ok, build_out = await _build_for_k3s(local_tag, build_dir, steps if steps is not None else [])
        else:
            build_ok, build_out = await _build_in_minikube(local_tag, build_dir)
        return build_ok, "\n".join(log_lines) + "\n" + build_out, False

    # 2. docker build -t registry_tag (avec progression toutes les 30s si steps fourni)
    if steps is not None:
        build_ok, build_out = await _build_with_progress(
            _docker_build_cmd(registry_tag), build_dir, registry_tag.split("/")[-1].split(":")[0],
            steps, timeout=900,
        )
    else:
        build_ok, build_out = await _run_cmd(
            _docker_build_cmd(registry_tag), timeout=900, cwd=build_dir,
        )
    log_lines.append(build_out[:200])
    if not build_ok:
        return False, "\n".join(log_lines), False

    # 3. docker push (tag unique par déploiement)
    push_ok, push_out = await _run_cmd(
        ["docker", "push", registry_tag],
        timeout=300,
    )
    log_lines.append(push_out[:200])

    # 3b. tag + push :latest — tag stable pour le scan CVE (A8) et "dernière version"
    _latest_tag = registry_tag.rsplit(":", 1)[0] + ":latest"
    await _run_cmd(["docker", "tag", registry_tag, _latest_tag], timeout=30)
    await _run_cmd(["docker", "push", _latest_tag], timeout=300)

    # 4. minikube image load — uniquement en mode minikube (inutile/erreur en k3s)
    if settings.k8s_mode != "k3s":
        await _run_cmd(["minikube", "image", "load", registry_tag], timeout=180)

    # Mémoriser le tag pour A8 (scan Trivy) — :latest est stable entre déploiements
    if push_ok:
        os.environ["LAST_DEPLOYED_IMAGE"] = _latest_tag

    logger.info("a4_dockerhub_push", tag=registry_tag, latest=_latest_tag, ok=push_ok)
    return build_ok, "\n".join(log_lines), push_ok


def _patch_for_registry(manifests: dict, old_image: str, registry_image: str) -> dict:
    """
    Replace image with DockerHub tag and set imagePullPolicy.
    En k3s : Always (le noeud re-tire toujours la dernière image poussée).
    En minikube : IfNotPresent (le tag unique suffit, évite un pull réseau).
    """
    pull_policy = "Always" if settings.k8s_mode == "k3s" else "IfNotPresent"
    patched = {}
    for fname, content in manifests.items():
        content = re.sub(
            r'image:\s*' + re.escape(old_image) + r'[^\n]*',
            f'image: {registry_image}',
            content,
        )
        # Remove Never pull policy (image is on DockerHub now)
        content = content.replace("imagePullPolicy: Never\n", f"imagePullPolicy: {pull_policy}\n")
        # Si imagePullPolicy absent — l'ajouter après l'image
        if "imagePullPolicy" not in content:
            content = re.sub(
                r'(        image: ' + re.escape(registry_image) + r')',
                r'\1\n        imagePullPolicy: ' + pull_policy,
                content,
            )
        patched[fname] = content
    return patched


def _patch_for_local(manifests: dict, old_image: str, new_image: str) -> dict:
    """Replace any GHCR image variant with local tag, set imagePullPolicy: Never, drop imagePullSecrets."""
    patched = {}
    for fname, content in manifests.items():
        # Replace exact match AND variants with appended tags/suffixes (e.g. :v1, -stable)
        content = re.sub(
            r'(image: )' + re.escape(old_image) + r'[^\n]*',
            r'\g<1>' + new_image,
            content,
        )
        content = re.sub(
            r'(        image: ' + re.escape(new_image) + r')\n',
            r'\1\n        imagePullPolicy: Never\n',
            content,
        )
        content = re.sub(r'\n      imagePullSecrets:\n      - name: \S+', '', content)
        patched[fname] = content
    return patched


def _patch_services_nodeport(manifests: dict) -> dict:
    """
    Mode K3s : expose les Services en NodePort pour les rendre accessibles via
    l'IP publique Azure. En minikube on garde ClusterIP (accès par port-forward).
    """
    patched = {}
    for fname, content in manifests.items():
        if "kind: Service" in content and "type: ClusterIP" in content:
            content = content.replace("type: ClusterIP", "type: NodePort")
        patched[fname] = content
    return patched


_PG_PACKAGES = {
    "psycopg", "psycopg2", "asyncpg", "sqlalchemy", "sqlmodel",
    "django", "tortoise", "databases", "aiopg", "alembic",
}
_PG_KEYWORDS = {"database_url", "postgres", "postgresql", "pg_", "pguser", "pgpassword"}


def _needs_postgres(build_dir: str) -> bool:
    """Return True if the repo has PostgreSQL dependencies."""
    _pyproject_paths = [
        "pyproject.toml", "backend/pyproject.toml", "app/pyproject.toml",
        "src/pyproject.toml",
    ]
    for pf in _pyproject_paths:
        p = os.path.join(build_dir, *pf.split("/"))
        if os.path.exists(p):
            try:
                content = open(p, encoding="utf-8", errors="ignore").read().lower()
                if any(pkg in content for pkg in _PG_PACKAGES):
                    return True
                if any(kw in content for kw in _PG_KEYWORDS):
                    return True
            except OSError:
                pass
    _req_paths = [
        "requirements.txt", "requirements/base.txt", "requirements/production.txt",
        "requirements-dev.txt", "requirements-test.txt",
        "src/requirements.txt", "app/requirements.txt", "backend/requirements.txt",
        "requirements/requirements.txt",
    ]
    for rf in _req_paths:
        p = os.path.join(build_dir, *rf.split("/"))
        if os.path.exists(p):
            try:
                content = open(p, encoding="utf-8", errors="ignore").read().lower()
                if any(pkg in content for pkg in _PG_PACKAGES):
                    return True
                if any(kw in content for kw in _PG_KEYWORDS):
                    return True
            except OSError:
                pass
    # Scan Dockerfile for pg-related ENV / RUN lines
    for df in ["Dockerfile", "src/Dockerfile", "app/Dockerfile"]:
        p = os.path.join(build_dir, *df.split("/"))
        if os.path.exists(p):
            try:
                content = open(p, encoding="utf-8", errors="ignore").read().lower()
                if any(kw in content for kw in _PG_KEYWORDS | {"asyncpg", "psycopg"}):
                    return True
            except OSError:
                pass
    # Django always needs a DB
    if os.path.exists(os.path.join(build_dir, "manage.py")):
        return True
    return False


def _postgres_manifest(namespace: str, pg_password: str = "postgres",
                       db_name: str = "postgres") -> dict:
    """Generate a PostgreSQL Deployment + Service manifest."""
    return {
        "postgres-deployment.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: postgres
  namespace: {namespace}
  labels:
    app: postgres
    managed-by: aida
spec:
  replicas: 1
  selector:
    matchLabels:
      app: postgres
  template:
    metadata:
      labels:
        app: postgres
    spec:
      containers:
      - name: postgres
        image: postgres:16-alpine
        imagePullPolicy: IfNotPresent
        ports:
        - containerPort: 5432
        env:
        - name: POSTGRES_USER
          value: "postgres"
        - name: POSTGRES_PASSWORD
          value: "{pg_password}"
        - name: POSTGRES_DB
          value: "{db_name}"
        resources:
          requests:
            cpu: "100m"
            memory: "128Mi"
          limits:
            cpu: "500m"
            memory: "256Mi"
        readinessProbe:
          exec:
            command: ["pg_isready", "-U", "postgres"]
          initialDelaySeconds: 5
          periodSeconds: 5
      terminationGracePeriodSeconds: 30""",

        "postgres-service.yaml": f"""apiVersion: v1
kind: Service
metadata:
  name: postgres
  namespace: {namespace}
  labels:
    app: postgres
    managed-by: aida
spec:
  selector:
    app: postgres
  ports:
  - name: postgres
    port: 5432
    targetPort: 5432
  type: ClusterIP""",
    }


# Env vars injectées dans TOUT déploiement (rolling, blue/green, canary, dark).
# ALLOWED_HOSTS="*" : indispensable pour que l'app réponde au Host header de
# l'IP publique Azure (NodePort). Django refuse les requêtes hors ALLOWED_HOSTS.
_DEFAULT_APP_ENV = {
    "ALLOWED_HOSTS": "*",
    "DJANGO_ALLOWED_HOSTS": "*",
}


def _build_pg_env(pg_password: str = "postgres", db_name: str = "postgres",
                  framework: str = "") -> dict:
    """
    Env vars PostgreSQL injectées dans le conteneur app.
    Couvre les conventions courantes (POSTGRES_*, DB_*, PG*) pour que les
    entrypoints (psql/nc) visent le SERVICE K8s `postgres:5432` et pas le
    socket Unix local (cause de "Postgres is unavailable").
    DATABASE_URL : `postgresql+asyncpg://` pour FastAPI/Starlette, sinon
    `postgres://` (sans "ql") — forme Heroku/dj-database-url attendue par Django/
    Wagtail (bakerydemo teste `startswith("postgres://")` ; "postgresql://" échoue
    et django.contrib.postgres n'est jamais activé). Les deux formes parsent.
    """
    _short = f"postgres://postgres:{pg_password}@postgres:5432/{db_name}"     # Django/Wagtail
    _sync = f"postgresql://postgres:{pg_password}@postgres:5432/{db_name}"    # SQLAlchemy sync explicite
    _async = f"postgresql+asyncpg://postgres:{pg_password}@postgres:5432/{db_name}"
    _is_async = (framework or "").lower() in ("fastapi", "starlette")
    return {
        # POSTGRES_*
        "POSTGRES_HOST": "postgres",
        "POSTGRES_SERVER": "postgres",
        "POSTGRES_PORT": "5432",
        "POSTGRES_USER": "postgres",
        "POSTGRES_PASSWORD": pg_password,
        "POSTGRES_DB": db_name,
        # DB_* (Django/divers)
        "DB_HOST": "postgres",
        "DB_PORT": "5432",
        "DB_NAME": db_name,
        "DB_USER": "postgres",
        "DB_PASSWORD": pg_password,
        # PG* (libpq / psql / nc dans les entrypoints)
        "PGHOST": "postgres",
        "PGPORT": "5432",
        "PGUSER": "postgres",
        "PGPASSWORD": pg_password,
        "PGDATABASE": db_name,
        # URLs — DATABASE_URL: async pour FastAPI, sinon postgres:// (Django/Wagtail)
        "DATABASE_URL": _async if _is_async else _short,
        "SYNC_DATABASE_URL": _sync,
        "ASYNC_DATABASE_URL": _async,
        "DATABASE_URL_TEST": _short.replace(f"/{db_name}", f"/{db_name}_test"),
    }


def _detect_django_settings_module(clone_dir: str) -> str:
    """
    Choisit le module de settings Django pour les apps à settings multiples
    (ex. Wagtail bakerydemo). On PRÉFÈRE production, MAIS seulement si elle (ou sa
    base.py) inclut `django.contrib.postgres` — sinon Django plante au SystemCheck
    « django.contrib.postgres must be in INSTALLED_APPS ». Dans ce cas on retombe
    sur dev (qui l'inclut), puis base. Vide si rien trouvé.
    """
    import glob as _glob
    candidates = (_glob.glob(os.path.join(clone_dir, "**", "settings", "*.py"), recursive=True)
                  + _glob.glob(os.path.join(clone_dir, "**", "settings.py"), recursive=True))
    candidates = [f for f in candidates
                  if (os.sep + ".git") not in f and not f.endswith("__init__.py")]
    if not candidates:
        return ""

    def _module(path: str) -> str:
        rel = os.path.relpath(path, clone_dir)
        return rel.replace(os.sep, ".")[:-3]  # retire ".py"

    def _has_postgres(path: str) -> bool:
        # Contenu du fichier + base.py du même dossier (cas 'from .base import *')
        texts = []
        for p in (path, os.path.join(os.path.dirname(path), "base.py")):
            if os.path.exists(p):
                try:
                    texts.append(open(p, encoding="utf-8", errors="ignore").read())
                except OSError:
                    pass
        return any("django.contrib.postgres" in t for t in texts)

    def _pick(keys):
        return next((f for f in candidates
                     if any(k in os.path.basename(f).lower() for k in keys)), None)

    prod = _pick(("production", "prod"))
    dev = _pick(("dev", "develop", "local"))
    base = _pick(("base",))

    if prod:
        if _has_postgres(prod):
            return _module(prod)
        # production sans django.contrib.postgres → dev (qui l'inclut), sinon base
        if dev:
            return _module(dev)
        if base:
            return _module(base)
        return _module(prod)
    if dev:
        return _module(dev)
    if base:
        return _module(base)
    _single = next((f for f in candidates if os.path.basename(f) == "settings.py"), None)
    return _module(_single) if _single else ""


# initContainer qui attend que le service postgres réponde avant de démarrer l'app
_PG_INIT_CONTAINER = (
    "      initContainers:\n"
    "      - name: wait-for-postgres\n"
    "        image: busybox:1.35\n"
    "        command: ['sh', '-c', 'until nc -z postgres 5432; do echo waiting for postgres; sleep 2; done']\n"
)


def _build_migrate_init(image: str, env_vars: dict | None) -> str:
    """
    initContainer `django-migrate` : MÊME image + MÊMES env que l'app, exécute
    `manage.py migrate` (+ load_initial_data) AVANT uWSGI → le schéma existe au
    démarrage de l'app. L'image (`image:`) est identique à celle du conteneur app,
    donc `_patch_for_registry/local` la remplace aussi par le tag final.
    Pas d'imagePullPolicy ici : ajoutée ensuite par le patch image (évite un doublon).
    """
    env_yaml = ""
    if env_vars:
        env_lines = "\n".join(
            f'        - name: {k}\n          value: "{v}"' for k, v in env_vars.items()
        )
        env_yaml = "\n        env:\n" + env_lines
    return (
        "      - name: django-migrate\n"
        f"        image: {image}\n"
        "        command:\n"
        "        - sh\n"
        "        - -c\n"
        "        - |\n"
        "          python manage.py migrate --noinput 2>&1\n"
        "          python manage.py load_initial_data 2>/dev/null || true\n"
        '          echo "MIGRATIONS DONE"\n'
        + env_yaml + "\n"
    )


def _inject_postgres_init(manifests: dict, image: str = "", env_vars: dict | None = None,
                          is_django: bool = False) -> dict:
    """
    Ajoute aux Deployments app (pas postgres) :
      - initContainer wait-for-postgres (toujours)
      - initContainer django-migrate (si app Django) — même image + env que l'app
    """
    init_block = _PG_INIT_CONTAINER
    if is_django and image:
        init_block = _PG_INIT_CONTAINER + _build_migrate_init(image, env_vars)
    patched = {}
    for fname, content in manifests.items():
        if (fname.endswith(".yaml") and "kind: Deployment" in content
                and "initContainers:" not in content and "postgres" not in fname.lower()):
            content = content.replace("      containers:\n",
                                      init_block + "      containers:\n", 1)
        patched[fname] = content
    return patched


def _inject_env_in_manifests(manifests: dict, env_vars: dict,
                              health_path: str = "/health") -> dict:
    """
    Post-process deployment YAMLs:
    - inject env vars into every container spec
    - fix livenessProbe/readinessProbe path
    Does NOT modify non-deployment manifests (namespace, service, hpa, pdb).
    """
    patched = {}
    env_yaml = "\n".join(
        f"        - name: {k}\n          value: \"{v}\""
        for k, v in env_vars.items()
    )
    for fname, content in manifests.items():
        if fname.endswith(".yaml") and "kind: Deployment" in content:
            if env_vars and "        env:" not in content:
                # Inject env vars directly after the first "image:" line (container level,
                # 8-space indent). Never inject after imagePullSecrets — that block is at
                # pod spec level (6-space) and placing env: there creates invalid K8s YAML
                # which kubectl apply silently rejects.
                content = re.sub(
                    r'(        image: [^\n]+\n)',
                    rf'\1        env:\n{env_yaml}\n',
                    content,
                    count=1,
                )
            # Fix health probe path
            if health_path != "/health":
                content = content.replace("path: /health", f"path: {health_path}")
        patched[fname] = content
    return patched


_HEALTH_PREFERENCE = ["/health", "/healthz", "/api/health", "/healthcheck", "/ping",
                      "/livez", "/readyz", "/status"]


def _find_health_route(build_dir: str) -> str:
    """
    Cherche une route health RÉELLEMENT déclarée dans le code source
    (Django `path('health/'...)`, FastAPI/Flask `@app.get("/health")`).
    Retourne le 1er chemin trouvé par ordre de préférence, sinon "".
    """
    _skip = {".git", "node_modules", ".venv", "venv", "env", "__pycache__",
             "site-packages", "migrations", "tests", "test"}
    found: set[str] = set()
    scanned = 0
    for root, dirs, files in os.walk(build_dir):
        dirs[:] = [d for d in dirs if d not in _skip]
        for fn in files:
            if not fn.endswith(".py") or scanned > 500:
                continue
            scanned += 1
            try:
                txt = open(os.path.join(root, fn), encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            for cand in _HEALTH_PREFERENCE:
                name = cand.lstrip("/")
                # Chaînes EXACTEMENT quotées (avec délimiteur fermant) → évite que
                # '/health' matche par préfixe une route '/healthz'.
                needles = (
                    f"'{cand}'", f'"{cand}"',          # FastAPI/Flask "/health"
                    f"'{name}'", f'"{name}"',          # Django path('health', ...)
                    f"'{name}/'", f'"{name}/"',        # Django path('health/', ...)
                )
                if any(n in txt for n in needles):
                    found.add(cand)
    for cand in _HEALTH_PREFERENCE:
        if cand in found:
            return cand
    return ""


def _repo_mentions(build_dir: str, keyword: str) -> bool:
    """True si requirements*.txt / pyproject.toml / Pipfile mentionnent `keyword`."""
    import glob as _glob
    paths = (_glob.glob(os.path.join(build_dir, "**", "requirements*.txt"), recursive=True)
             + [os.path.join(build_dir, f) for f in ("pyproject.toml", "Pipfile", "setup.py")])
    for p in paths:
        if os.path.exists(p):
            try:
                if keyword.lower() in open(p, encoding="utf-8", errors="ignore").read().lower():
                    return True
            except OSError:
                pass
    return False


def _detect_health_path(build_dir: str, framework: str) -> str:
    """
    Chemin de probe le plus sûr pour cette app. On NE suppose PLUS que /health
    existe (sinon probe 404/500 → restarts). Ordre :
      1. route health réellement déclarée dans le code
      2. Wagtail / Django → "/" (home, pas de /health par défaut)
      3. FastAPI/Starlette → /docs (toujours présent)
      4. fallback "/" (répond 2xx/3xx sur la plupart des apps web)
    """
    fw = (framework or "").lower()
    explicit = _find_health_route(build_dir)
    if explicit:
        return explicit
    is_django = fw == "django" or os.path.exists(os.path.join(build_dir, "manage.py"))
    if _repo_mentions(build_dir, "wagtail") or is_django:
        return "/"
    if fw in ("fastapi", "starlette"):
        return "/docs"
    return "/"


_PORT_DEFAULTS = {
    "django": 8000, "fastapi": 8000, "starlette": 8000, "flask": 5000,
    "express": 3000, "next": 3000, "nestjs": 3000, "fastify": 3000,
    "spring": 8080, "quarkus": 8080, "micronaut": 8080, "rails": 3000,
    "laravel": 8000, "gin": 8080, "echo": 8080,
}


def _detect_app_port(build_dir: str, framework: str) -> int:
    """
    Détecte le VRAI port d'écoute de l'app en lisant le Dockerfile :
    EXPOSE en priorité, puis le port dans CMD/ENTRYPOINT (--port / --bind host:port).
    Repli sur le port par défaut du framework. Évite les restarts quand l'app
    écoute sur un port ≠ du défaut (ex. FastAPI sur 5000 au lieu de 8000).
    """
    dockerfile = os.path.join(build_dir, "Dockerfile")
    if os.path.exists(dockerfile):
        try:
            content = open(dockerfile, encoding="utf-8", errors="ignore").read()
        except OSError:
            content = ""
        m = re.search(r'(?im)^\s*EXPOSE\s+(\d{2,5})', content)
        if m:
            return int(m.group(1))
        # CMD ["uvicorn", ..., "--port", "5000"] / gunicorn --bind 0.0.0.0:5000
        m = re.search(r'(?:--port[ =]+|--bind[^\n]*?:)(\d{4,5})', content)
        if m:
            return int(m.group(1))
    return _PORT_DEFAULTS.get((framework or "").lower(), 8000)


def _patch_app_port(manifests: dict, old_port: int, new_port: int) -> dict:
    """Remplace le port applicatif (containerPort, targetPort, port des probes) dans les YAML."""
    if old_port == new_port:
        return manifests
    patched = {}
    for fname, content in manifests.items():
        content = content.replace(f"containerPort: {old_port}", f"containerPort: {new_port}")
        content = content.replace(f"targetPort: {old_port}", f"targetPort: {new_port}")
        # Probes httpGet "port: <old>" (indenté) — ne touche pas le service "port: 80"
        content = re.sub(rf'(\n\s+)port: {old_port}\b', rf'\g<1>port: {new_port}', content)
        patched[fname] = content
    return patched


def _patch_dockerfile_entrypoint(build_dir: str, steps: list | None = None) -> bool:
    """
    Corrige les entrypoints des repos clonés sous Windows.
    Cause #1 de « exec /code/docker-entrypoint.sh: no such file or directory » :
    git sous Windows met des fins de ligne CRLF → le shebang devient '#!/bin/sh\\r'
    que le kernel ne trouve pas (le fichier EXISTE pourtant). chmod seul ne suffit pas.
      1. CRLF→LF sur tous les *.sh
      2. chmod +x sur les *.sh
      3. ajoute 'RUN ... chmod +x *.sh' avant l'ENTRYPOINT du Dockerfile (si absent)
    """
    patched = False
    for root, _dirs, files in os.walk(build_dir):
        if (os.sep + ".git") in root:
            continue
        for fn in files:
            if not fn.endswith(".sh"):
                continue
            p = os.path.join(root, fn)
            try:
                with open(p, "rb") as f:
                    data = f.read()
                if b"\r\n" in data:
                    with open(p, "wb") as f:
                        f.write(data.replace(b"\r\n", b"\n"))
                    patched = True
                os.chmod(p, 0o755)
            except OSError:
                pass

    dockerfile = os.path.join(build_dir, "Dockerfile")
    if os.path.exists(dockerfile):
        try:
            content = open(dockerfile, encoding="utf-8", errors="ignore").read()
        except OSError:
            content = ""
        if "entrypoint" in content.lower() and "chmod +x" not in content.lower():
            new = re.sub(
                r'(?im)^(\s*ENTRYPOINT\b[^\n]*)$',
                'RUN find . -name "*.sh" -exec chmod +x {} + 2>/dev/null || true\n\\g<1>',
                content, count=1,
            )
            if new != content:
                try:
                    with open(dockerfile, "w", encoding="utf-8") as f:
                        f.write(new)
                    patched = True
                except OSError:
                    pass

    if patched and steps is not None:
        steps.append("Entrypoint corrigé (CRLF→LF + chmod +x) ✅")
    logger.info("a4_entrypoint_patch", build_dir=build_dir, patched=patched)
    return patched


def _find_dockerfile(clone_dir: str) -> str | None:
    """Search for Dockerfile in root and common subdirectories. Returns dir or None."""
    search_dirs = [
        clone_dir,
        os.path.join(clone_dir, "backend"),
        os.path.join(clone_dir, "app"),
        os.path.join(clone_dir, "src"),
        os.path.join(clone_dir, "api"),
        os.path.join(clone_dir, "server"),
        os.path.join(clone_dir, "service"),
        os.path.join(clone_dir, "frontend"),
    ]
    for d in search_dirs:
        if os.path.isdir(d) and os.path.exists(os.path.join(d, "Dockerfile")):
            return d
    return None


def _detect_framework_from_repo(build_dir: str) -> str:
    """Detect the actual framework by inspecting the cloned repo structure."""
    # Django: always has manage.py at root
    if os.path.exists(os.path.join(build_dir, "manage.py")):
        return "django"
    # Check requirements.txt / pyproject.toml for Python frameworks
    for req_file in ["requirements.txt", "requirements/base.txt", "requirements/production.txt"]:
        p = os.path.join(build_dir, req_file)
        if os.path.exists(p):
            try:
                content = open(p).read().lower()
                if "fastapi" in content:
                    return "fastapi"
                if "flask" in content:
                    return "flask"
                if "django" in content:
                    return "django"
                if "starlette" in content:
                    return "starlette"
            except OSError:
                pass
    if os.path.exists(os.path.join(build_dir, "pyproject.toml")):
        try:
            content = open(os.path.join(build_dir, "pyproject.toml")).read().lower()
            for fw in ("fastapi", "flask", "django", "starlette"):
                if fw in content:
                    return fw
        except OSError:
            pass
    # Node.js
    if os.path.exists(os.path.join(build_dir, "package.json")):
        try:
            import json as _json
            pkg = _json.load(open(os.path.join(build_dir, "package.json")))
            deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            if "next" in deps:
                return "next"
            if "nestjs" in str(deps) or "@nestjs" in str(deps):
                return "nestjs"
            return "express"
        except Exception:
            return "express"
    # Go
    if os.path.exists(os.path.join(build_dir, "go.mod")):
        return "gin"
    return "fastapi"


_ALLOWED_HOSTS_RE = re.compile(
    r'(?m)^([ \t]*)ALLOWED_HOSTS[ \t]*=[ \t]*(?:\[[^\]]*\]|\([^)]*\)|[^\n]*)'
)
_SETTINGS_SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env",
    "__pycache__", "site-packages", ".tox", "dist", "build",
}


def _patch_django_settings(clone_dir: str, steps: list) -> None:
    """
    Ajoute `django.contrib.postgres` à INSTALLED_APPS de TOUT settings Django qui
    ne l'a pas. Évite le SystemCheck « django.contrib.postgres must be in
    INSTALLED_APPS » des apps Wagtail (bakerydemo) qui utilisent la recherche
    PostgreSQL — souvent défini dans dev.py mais pas dans base.py/production.py.
    Inséré en 1er élément de la liste → toujours du Python valide (mono/multi-ligne).
    """
    import glob as _glob
    files = (_glob.glob(os.path.join(clone_dir, "**", "settings*.py"), recursive=True)
             + _glob.glob(os.path.join(clone_dir, "**", "settings", "*.py"), recursive=True))
    seen: set[str] = set()
    patched: list[str] = []
    for fp in files:
        ap = os.path.abspath(fp)
        if ap in seen or (os.sep + ".git") in fp or fp.endswith("__init__.py"):
            continue
        seen.add(ap)
        try:
            content = open(fp, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        if "INSTALLED_APPS" not in content or "django.contrib.postgres" in content:
            continue
        new = re.sub(r'(INSTALLED_APPS\s*=\s*\[)',
                     r"\1\n    'django.contrib.postgres',",
                     content, count=1)
        if new != content:
            try:
                with open(fp, "w", encoding="utf-8") as f:
                    f.write(new)
                # Relit le fichier sur disque pour CONFIRMER que le patch est persisté
                _written = open(fp, encoding="utf-8", errors="ignore").read()
                logger.info("a4_django_patch",
                            file=os.path.relpath(fp, clone_dir),
                            before="django.contrib.postgres" in content,
                            after="django.contrib.postgres" in _written)
                patched.append(os.path.basename(fp))
            except OSError:
                pass
    if patched:
        steps.append(f"django.contrib.postgres ajouté dans {', '.join(patched[:4])} ✅")
    logger.info("a4_django_postgres_patch", files=patched)


def _patch_django_allowed_hosts(build_dir: str) -> list[str]:
    """
    Force `ALLOWED_HOSTS = ["*"]` dans tout settings.py Django du repo cloné,
    AVANT le docker build. Plus fiable qu'une variable d'env : marche même quand
    settings.py code ALLOWED_HOSTS en dur sans lire os.environ.

    - Préserve l'indentation (assignations dans un bloc `if DEBUG:` p.ex.).
    - Ne touche que les fichiers .py contenant déjà ALLOWED_HOSTS → no-op sur
      les apps non-Django (FastAPI, Node, Go…).
    """
    patched: list[str] = []
    for root, dirs, files in os.walk(build_dir):
        dirs[:] = [d for d in dirs if d not in _SETTINGS_SKIP_DIRS]
        for fname in files:
            if not fname.endswith(".py"):
                continue
            fpath = os.path.join(root, fname)
            try:
                content = open(fpath, encoding="utf-8", errors="ignore").read()
            except OSError:
                continue
            if "ALLOWED_HOSTS" not in content:
                continue
            new_content, n = _ALLOWED_HOSTS_RE.subn(r'\1ALLOWED_HOSTS = ["*"]', content)
            if n == 0:
                continue
            try:
                with open(fpath, "w", encoding="utf-8") as f:
                    f.write(new_content)
                patched.append(os.path.relpath(fpath, build_dir))
            except OSError:
                pass
    return patched


def _find_django_wsgi(build_dir: str) -> str:
    """Find the Django WSGI module path (e.g. 'config.wsgi' or 'myproject.wsgi')."""
    for root, _dirs, files in os.walk(build_dir):
        for fname in files:
            if fname == "wsgi.py":
                rel = os.path.relpath(os.path.join(root, fname), build_dir)
                module = rel.replace(os.sep, ".").replace(".py", "")
                return module
    return "config.wsgi"  # most common Django cookiecutter default


def _find_flask_entrypoint(build_dir: str) -> str:
    """
    Find the Flask app module:variable string for gunicorn.
    Searches common filenames and parses the file for Flask() instantiation.
    """
    candidates = [
        ("wsgi.py", "app"), ("app.py", "app"), ("application.py", "application"),
        ("run.py", "app"), ("server.py", "app"),
    ]
    for fname, default_var in candidates:
        for sub in ("", "app/", "src/"):
            fpath = os.path.join(build_dir, *((sub + fname).split("/"))) if sub else os.path.join(build_dir, fname)
            if not os.path.exists(fpath):
                continue
            module = (sub + fname).replace("/", ".").replace(".py", "").rstrip(".")
            try:
                content = open(fpath, encoding="utf-8", errors="ignore").read()
                for line in content.splitlines():
                    stripped = line.strip()
                    if "Flask(" in stripped and "=" in stripped and not stripped.startswith("#"):
                        var = stripped.split("=")[0].strip()
                        if var.isidentifier():
                            return f"{module}:{var}"
            except OSError:
                pass
            return f"{module}:{default_var}"
    # Check app/__init__.py (Flask factory pattern)
    init = os.path.join(build_dir, "app", "__init__.py")
    if os.path.exists(init):
        return "app:create_app()"
    return "app:app"


def _find_fastapi_entrypoint(build_dir: str) -> str:
    """Find 'main.py' and return the uvicorn module:app string."""
    for candidate in ["main.py", "app/main.py", "src/main.py", "api/main.py",
                      "app/__init__.py", "src/app/main.py"]:
        full = os.path.join(build_dir, *candidate.split("/"))
        if os.path.exists(full):
            module = candidate.replace("/", ".").replace(".py", "").rstrip(".")
            # __init__ → use parent package as module
            if module.endswith(".__init__"):
                module = module[:-9]
            return f"{module}:app"
    return "main:app"


def _python_install_block(build_dir: str, packages_fallback: str) -> str:
    """Return the RUN pip/poetry install lines appropriate for the repo."""
    has_uv = os.path.exists(os.path.join(build_dir, "uv.lock"))
    has_pyproject = os.path.exists(os.path.join(build_dir, "pyproject.toml"))
    has_poetry_lock = os.path.exists(os.path.join(build_dir, "poetry.lock"))
    has_req = any(
        os.path.exists(os.path.join(build_dir, f))
        for f in ["requirements.txt", "requirements/base.txt", "requirements/production.txt"]
    )
    if has_uv and has_pyproject:
        # uv workspace: copy lockfile + pyproject, then install via uv
        return (
            "COPY pyproject.toml uv.lock ./\n"
            "RUN pip install --no-cache-dir hatchling uv && "
            "uv pip install --system . && "
            f"uv pip install --system 'uvicorn[standard]'\n"
        )
    if has_poetry_lock and has_pyproject:
        return (
            "COPY pyproject.toml poetry.lock ./\n"
            "RUN pip install --no-cache-dir poetry && "
            "poetry config virtualenvs.create false && "
            f"poetry install --no-dev --no-interaction\n"
        )
    if has_pyproject and not has_req:
        # pyproject.toml present: install hatchling first (most common build backend),
        # then install the project (which reads [project.dependencies])
        return (
            "COPY pyproject.toml ./\n"
            "RUN pip install --no-cache-dir hatchling setuptools wheel\n"
            "RUN pip install --no-cache-dir .\n"
        )
    if has_req:
        return (
            "COPY requirements*.txt ./\n"
            f"RUN pip install --no-cache-dir -r requirements.txt\n"
        )
    return f"RUN pip install --no-cache-dir {packages_fallback}\n"


def _generate_dockerfile(build_dir: str, framework: str) -> None:
    """Generate a Dockerfile auto-tuned for the detected framework and repo structure."""
    _REDETECT_FW = {"unknown", "", "flask", "python-generic", "python", "generic", "javascript", "js", "node", "nodejs", "typescript", "ts"}
    _fw = _detect_framework_from_repo(build_dir) if framework.lower() in _REDETECT_FW else framework.lower()

    if _fw == "django":
        wsgi = _find_django_wsgi(build_dir)
        content = (
            "FROM python:3.11-slim\n"
            "WORKDIR /app\n"
            "RUN apt-get update && apt-get install -y --no-install-recommends curl gcc libpq-dev && rm -rf /var/lib/apt/lists/*\n"
            + _python_install_block(build_dir, "django gunicorn")
            + "RUN pip install --no-cache-dir gunicorn 2>/dev/null || true\n"
            "COPY . .\n"
            "RUN python manage.py collectstatic --noinput 2>/dev/null || true\n"
            "EXPOSE 8000\n"
            "HEALTHCHECK --interval=30s --timeout=10s --retries=3 CMD curl -f http://localhost:8000/ || exit 1\n"
            f'CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--timeout", "120", "{wsgi}"]\n'
        )
    elif _fw == "fastapi":
        entrypoint = _find_fastapi_entrypoint(build_dir)
        content = (
            "FROM python:3.11-slim\n"
            "WORKDIR /app\n"
            "RUN apt-get update && apt-get install -y --no-install-recommends curl gcc libpq-dev && rm -rf /var/lib/apt/lists/*\n"
            + _python_install_block(build_dir, "fastapi 'uvicorn[standard]'")
            + "RUN pip install --no-cache-dir 'uvicorn[standard]'\n"
            "COPY . .\n"
            "EXPOSE 8000\n"
            "HEALTHCHECK --interval=30s --timeout=5s CMD curl -f http://localhost:8000/health || curl -f http://localhost:8000/docs || exit 1\n"
            f'CMD ["python", "-m", "uvicorn", "{entrypoint}", "--host", "0.0.0.0", "--port", "8000"]\n'
        )
    elif _fw == "flask":
        flask_entry = _find_flask_entrypoint(build_dir)
        content = (
            "FROM python:3.11-slim\n"
            "WORKDIR /app\n"
            "RUN apt-get update && apt-get install -y --no-install-recommends curl gcc libpq-dev && rm -rf /var/lib/apt/lists/*\n"
            + _python_install_block(build_dir, "flask gunicorn")
            + "RUN pip install --no-cache-dir gunicorn\n"
            "COPY . .\n"
            "EXPOSE 5000\n"
            "HEALTHCHECK --interval=30s --timeout=5s CMD curl -f http://localhost:5000/ || exit 1\n"
            f'CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "2", "--timeout", "120", "{flask_entry}"]\n'
        )
    elif _fw in ("next", "nestjs"):
        content = (
            "FROM node:20-alpine\n"
            "WORKDIR /app\n"
            "COPY package*.json ./\n"
            "RUN npm ci\n"
            "COPY . .\n"
            "RUN npm run build\n"
            "EXPOSE 3000\n"
            "HEALTHCHECK --interval=30s CMD curl -f http://localhost:3000 || exit 1\n"
            'CMD ["npm", "start"]\n'
        )
    elif _fw == "express":
        content = (
            "FROM node:20-alpine\n"
            "WORKDIR /app\n"
            "RUN apk add --no-cache curl\n"
            "COPY package*.json ./\n"
            "RUN npm ci --omit=dev\n"
            "COPY . .\n"
            "EXPOSE 3000\n"
            "HEALTHCHECK --interval=30s --timeout=5s CMD curl -f http://localhost:3000/health || exit 1\n"
            'CMD ["node", "index.js"]\n'
        )
    else:
        # Generic Python fallback — installe uvicorn explicitement car CMD l'utilise
        content = (
            "FROM python:3.11-slim\n"
            "WORKDIR /app\n"
            "RUN apt-get update && apt-get install -y --no-install-recommends curl gcc libpq-dev && rm -rf /var/lib/apt/lists/*\n"
            + _python_install_block(build_dir, "'uvicorn[standard]'")
            + "RUN pip install --no-cache-dir 'uvicorn[standard]'\n"
            "COPY . .\n"
            "EXPOSE 8000\n"
            "HEALTHCHECK --interval=30s --timeout=5s CMD curl -f http://localhost:8000/ || exit 1\n"
            'CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]\n'
        )

    with open(os.path.join(build_dir, "Dockerfile"), "w", encoding="utf-8") as f:
        f.write(content)
    logger.info("a4_dockerfile_generated", framework=_fw, build_dir=build_dir)


FIXED_LOCAL_PORT = 8088  # port fixe — jamais aléatoire


def _kill_existing_portforward(local_port: int) -> None:
    """Tue tout process déjà en écoute sur local_port pour libérer le port."""
    import socket as _sock
    # Vérifier si le port est déjà libre
    try:
        with _sock.create_connection(("127.0.0.1", local_port), timeout=0.5):
            pass  # port occupé → on tue le process
    except OSError:
        return  # port libre, rien à faire

    if os.name == "nt":
        try:
            import subprocess as _sp
            result = _sp.run(
                ["netstat", "-ano"],
                capture_output=True, text=True, timeout=5
            )
            for line in result.stdout.splitlines():
                if f":{local_port}" in line and "LISTENING" in line:
                    parts = line.split()
                    pid = parts[-1]
                    _sp.run(["taskkill", "/F", "/PID", pid],
                            capture_output=True, timeout=5)
                    break
        except Exception:
            pass
    else:
        try:
            import subprocess as _sp
            _sp.run(["fuser", "-k", f"{local_port}/tcp"],
                    capture_output=True, timeout=5)
        except Exception:
            pass


async def _get_app_url(svc_name: str, ns: str) -> str:
    """Port-forward le service sur le port FIXE 8088 et retourne l'URL stable."""
    import socket, subprocess, time

    local_port = FIXED_LOCAL_PORT

    # Tester si un port-forward est déjà actif sur 8088
    try:
        with socket.create_connection(("127.0.0.1", local_port), timeout=1):
            logger.info("a4_port_forward_reuse", port=local_port)
            return f"http://127.0.0.1:{local_port}"
    except OSError:
        pass  # pas encore actif → on le (re)lance

    # Libérer le port si occupé par autre chose
    _kill_existing_portforward(local_port)

    try:
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        subprocess.Popen(
            ["kubectl", "port-forward", f"svc/{svc_name}",
             f"{local_port}:80", "-n", ns],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
        )
        # Attendre que le port soit disponible (max 10s)
        for _ in range(20):
            time.sleep(0.5)
            try:
                with socket.create_connection(("127.0.0.1", local_port), timeout=1):
                    logger.info("a4_port_forward_ready", svc=svc_name, port=local_port)
                    return f"http://127.0.0.1:{local_port}"
            except OSError:
                continue
    except Exception as e:
        logger.warning("a4_port_forward_failed", error=str(e))
    return f"http://127.0.0.1:{local_port}"  # retourner l'URL même si le forward n'est pas prêt


async def _get_k3s_service_url(svc_name: str, ns: str) -> str:
    """Mode K3s : URL = IP publique Azure + NodePort du Service (pas de port-forward)."""
    host = settings.k3s_host or "172.160.248.111"
    ok, out = await _run_cmd(
        ["kubectl", "get", "svc", svc_name, "-n", ns,
         "-o", "jsonpath={.spec.ports[0].nodePort}"],
        timeout=15,
    )
    if ok and out.strip().isdigit():
        return f"http://{host}:{out.strip()}"
    return f"http://{host}:{settings.k3s_nodeport_default}"


async def _wait_pods_ready(app_name: str, ns: str, steps: list, max_wait: int = 60) -> tuple[bool, str]:
    """
    Attente BORNÉE de la readiness via `kubectl get deploy` (readyReplicas/replicas).
    Remplace `kubectl rollout status` (jusqu'à 300s) qui bloquait le SSE 20+ min.
    Sortie jsonpath courte → pas de troncature par _run_cmd (cap 800 chars).
    Au pire : break après max_wait et on continue (les pods tournent déjà sur K3s).
    """
    def _all_ready(out: str) -> bool:
        toks = [t for t in out.strip().split(";") if t]
        if not toks:
            return False
        for tok in toks:
            try:
                _name, rt = tok.split("=", 1)
                r_str, t_str = rt.split("/", 1)
                r = int(r_str) if r_str.strip() else 0
                t = int(t_str) if t_str.strip() else 0
            except Exception:
                return False
            if t <= 0 or r < t:
                return False
        return True

    start = time.time()
    last = ""
    while time.time() - start < max_wait:
        ok, out = await _run_cmd(
            ["kubectl", "get", "deploy", "-n", ns, "-l", f"app={app_name}",
             "-o", "jsonpath={range .items[*]}{.metadata.name}={.status.readyReplicas}/{.spec.replicas};{end}"],
            timeout=15,
        )
        last = out.strip()
        if ok and _all_ready(out):
            steps.append(f"Pods Ready ✅ ({last})")
            return True, last
        await asyncio.sleep(3)
    steps.append(f"⚠️ Pods pas tous confirmés Ready après {max_wait}s ({last or 'n/a'}) — on continue (déjà sur K3s)")
    return False, last


async def _run_django_migrate(app_name: str, steps: list, ns: str = "aida-staging") -> None:
    """
    Django : applique les migrations dans le pod après déploiement (best-effort).
    Choisit le Deployment réellement présent (blue/green ou rolling simple).
    `_run_cmd` ajoute --kubeconfig automatiquement en mode k3s.
    """
    target = None
    for cand in (f"deploy/{app_name}-blue", f"deploy/{app_name}-green", f"deploy/{app_name}"):
        ok, _ = await _run_cmd(["kubectl", "get", cand, "-n", ns], timeout=15)
        if ok:
            target = cand
            break
    if not target:
        steps.append("Django migrate ignoré — aucun deployment trouvé")
        return
    _, out = await _run_cmd(
        ["kubectl", "exec", target, "-n", ns, "--",
         "sh", "-c", "python manage.py migrate --run-syncdb 2>&1 || true"],
        timeout=120,
    )
    if any(k in out for k in ("OK", "No migrations", "Applying", "Running migrations")):
        steps.append("Django migrate ✅")
    else:
        steps.append(f"Django migrate (best-effort): {out[:100]}")

    # load_initial_data — uniquement si la commande existe (ex. Wagtail bakerydemo)
    _, _check = await _run_cmd(
        ["kubectl", "exec", target, "-n", ns, "--", "sh", "-c",
         "python manage.py help load_initial_data >/dev/null 2>&1 && echo EXISTS"],
        timeout=30,
    )
    if "EXISTS" in _check:
        await _run_cmd(
            ["kubectl", "exec", target, "-n", ns, "--", "sh", "-c",
             "python manage.py load_initial_data 2>&1 | tail -3"],
            timeout=120,
        )
        steps.append("Django load_initial_data ✅")

    # Superuser admin/admin123 si aucun superuser n'existe (login /cms/ ou /admin/)
    _su_script = (
        "from django.contrib.auth import get_user_model; U=get_user_model(); "
        "U.objects.filter(is_superuser=True).exists() or "
        "U.objects.create_superuser('admin','admin@aida.com','admin123')"
    )
    _, _su_out = await _run_cmd(
        ["kubectl", "exec", target, "-n", ns, "--", "sh", "-c",
         f'python manage.py shell -c "{_su_script}" 2>&1 | tail -2'],
        timeout=60,
    )
    if "Traceback" not in _su_out and "Error" not in _su_out:
        steps.append("Superuser admin/admin123 créé ✅")
    else:
        steps.append(f"Superuser (best-effort): {_su_out[:80]}")


def _open_service_in_browser(svc_name: str, ns: str) -> None:
    """
    Lance kubectl port-forward sur le port FIXE 8088 dans une boucle persistante.
    - Windows : PowerShell caché qui relance port-forward dès qu'il meurt
    - Linux/Mac : boucle bash en arrière-plan
    URL stable : http://127.0.0.1:8088 — ne change jamais.
    """
    import webbrowser, socket, subprocess as _sp, time, tempfile, textwrap

    local_port = FIXED_LOCAL_PORT
    _kill_existing_portforward(local_port)

    try:
        if os.name == "nt":
            # Script PowerShell dans un fichier temporaire — boucle infinie
            script = textwrap.dedent(f"""\
                while ($true) {{
                    try {{
                        kubectl port-forward svc/{svc_name} {local_port}:80 -n {ns} 2>$null
                    }} catch {{}}
                    Start-Sleep -Seconds 2
                }}
            """)
            tmp = tempfile.NamedTemporaryFile(
                mode="w", suffix=".ps1", delete=False, encoding="utf-8"
            )
            tmp.write(script)
            tmp.close()
            _sp.Popen(
                ["powershell", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
                 "-File", tmp.name],
                creationflags=_sp.CREATE_NEW_PROCESS_GROUP | _sp.DETACHED_PROCESS,
                close_fds=True,
            )
        else:
            _sp.Popen(
                ["bash", "-c",
                 f"while true; do kubectl port-forward svc/{svc_name} "
                 f"{local_port}:80 -n {ns} 2>/dev/null; sleep 2; done"],
                stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
                stdin=_sp.DEVNULL, start_new_session=True,
            )

        # Attendre que le port réponde (max 12s)
        for _ in range(24):
            time.sleep(0.5)
            try:
                with socket.create_connection(("127.0.0.1", local_port), timeout=1):
                    break
            except OSError:
                continue

        webbrowser.open(f"http://127.0.0.1:{local_port}")
        logger.info("a4_browser_open", svc=svc_name, port=local_port)
    except Exception as e:
        logger.warning("a4_browser_open_failed", error=str(e))


# ── Point d'entrée ────────────────────────────────────────────────────────────

async def run(task: dict, repo_url: str = "") -> dict:
    params = task.get("params", {})
    strategy = params.get("strategy", "ROLLING")
    environment = params.get("environment", "staging")
    framework = params.get("framework", "flask")
    deployment_id = task.get("deployment_id", "unknown")
    _ns_param = params.get("namespace", "")
    namespace = _ns_param if _ns_param else "aida-staging"
    # Mode manifest: générer manifests YAML sans déployer (pas de code source disponible)
    # Mode single/dual (repo git): pipeline complet clone+build+kubectl apply
    deploy_mode = params.get("deploy_mode", "single")

    # repo_url: passed directly or from params
    repo_url = repo_url or params.get("repo_url", "")

    # app_name: explicit > derived from repo URL > framework fallback
    app_name = params.get("app_name") or ""
    if not app_name and repo_url:
        app_name = repo_url.rstrip("/").rstrip(".git").split("/")[-1]
    if not app_name or app_name in ("unknown-app", "unknown"):
        _fw = framework if framework and framework not in ("unknown", "") else "aida"
        app_name = f"{_fw}-app"
    # Normalisation K8s (suffixes, underscores, longueur) — marche sur tout repo
    app_name = _normalize_app_name(app_name)

    detected_image = params.get("image_name", "")
    if detected_image:
        image = detected_image
    elif repo_url and "github.com" in repo_url:
        parts = repo_url.rstrip("/").split("/")
        owner, repo_name = parts[-2], parts[-1]
        image = f"ghcr.io/{owner}/{repo_name}:latest"
    else:
        image = f"ghcr.io/{app_name}/app:latest"

    # Port dynamique selon le framework détecté
    PORT_MAP = {
        "flask": 5000, "fastapi": 8000, "django": 8000,
        "starlette": 8000, "express": 3000, "next": 3000,
        "nestjs": 3000, "fastify": 3000, "spring": 8080,
        "quarkus": 8080, "micronaut": 8080, "rails": 3000,
        "laravel": 8000, "gin": 8080, "echo": 8080,
    }
    port = params.get("port") or PORT_MAP.get(framework.lower(), 8000)

    # Ressources adaptées au framework (Python léger vs Java JVM lourd)
    resources = _get_resources(framework)

    logger.info("a4_deploy_start",
                deployment_id=deployment_id,
                strategy=strategy,
                environment=environment)

    if strategy == "DEFER":
        return {
            "status": "DEFERRED",
            "agent": "A4",
            "deployment_id": deployment_id,
            "output": {
                "message": "Déploiement reporté. Conditions non optimales.",
                "suggested_time": "Lundi 9h00",
                "reason": "Risque trop élevé."
            }
        }

    if strategy == "DARK_LAUNCH":
        manifests = _get_dark_launch_manifest(app_name, image, port)
    elif strategy == "CANARY":
        manifests = _get_canary_manifest(app_name, image, port)
    elif strategy == "BLUE_GREEN":
        manifests = _get_blue_green_manifest(app_name, image, port)
    else:
        replicas = 3 if environment == "production" else 2
        manifests = _get_rolling_manifest(app_name, image, port, replicas, resources)

    # Mode K3s Azure : Services en NodePort pour accès via l'IP publique
    if settings.k8s_mode == "k3s":
        manifests = _patch_services_nodeport(manifests)

    # Valider les manifests générés — vérifier les champs requis
    validation_issues = []
    for fname, content in manifests.items():
        if fname.endswith(".yaml") and "kind: Deployment" in content:
            if "resources:" not in content:
                validation_issues.append(f"{fname}: manque resources.limits/requests")
            if "livenessProbe" not in content:
                validation_issues.append(f"{fname}: manque livenessProbe")
            if "readinessProbe" not in content:
                validation_issues.append(f"{fname}: manque readinessProbe")
    if validation_issues:
        logger.warning("a4_manifest_issues", issues=validation_issues)

    logger.info("a4_manifests_generated",
                strategy=strategy,
                files=list(manifests.keys()))

    output_dir = f"output/k8s/{strategy}"
    os.makedirs(output_dir, exist_ok=True)
    for fname, content in manifests.items():
        with open(f"{output_dir}/{fname}", "w", encoding="utf-8") as f:
            f.write(content)
    logger.info("a4_manifests_saved", output_dir=output_dir)

    # ── Pipeline automatisé : minikube → docker build → kubectl apply ─────────
    # Mode manifest: pas de déploiement réel — manifests générés pour inspection/download
    # Mode git repo: pipeline complet (la seule condition qui change est deploy_mode)
    if deploy_mode == "manifest":
        kubectl_output = "Mode manifest — manifests K8s générés sans déploiement réel"
    else:
        kubectl_output = "Mode simulation — AIDA_APPLY_K8S=false"
    apply_success = False
    local_image = ""
    app_url = ""
    # Queue optionnelle (fournie par main.py) → steps émis en temps réel via SSE
    steps = _StepList(task.get("_step_queue"))
    clone_dir = None
    _image_ready = False  # True seulement si l'image est dans containerd minikube

    if settings.aida_apply_k8s and deploy_mode != "manifest":
        try:
            # 1. Ensure minikube is running
            mk_ok, mk_msg = await _ensure_minikube()
            steps.append(mk_msg)
            if not mk_ok:
                kubectl_output = mk_msg
            else:
                # 1b. Nettoyer les anciens déploiements (≠ app courant) AVANT le build
                #     → A6 et le cluster ne gardent pas de pods périmés si le build timeout
                await _cleanup_old_deployments(app_name, steps, namespace)
                # 2. Clone repo + find/generate Dockerfile + build inside minikube
                _clean_repo_url = _normalize_clone_url(repo_url) if repo_url else ""
                if _clean_repo_url and ("github.com" in _clean_repo_url or re.match(r'^[\w.-]+/[\w.-]+$', repo_url or "")):
                    clone_dir = tempfile.mkdtemp(prefix="aida_build_")
                    clone_ok, clone_out = await _clone_repo(_clean_repo_url, clone_dir)
                    if clone_ok:
                        steps.append("git clone ✅")
                        image_tag = f"{app_name}:local"

                        # Django : forcer ALLOWED_HOSTS=['*'] dans settings.py AVANT le build
                        # (l'app répond alors au Host header de l'IP publique / NodePort).
                        _patched_settings = _patch_django_allowed_hosts(clone_dir)
                        if _patched_settings:
                            steps.append(
                                f"Django ALLOWED_HOSTS=['*'] patché dans "
                                f"{', '.join(_patched_settings[:3])}"
                                + (" …" if len(_patched_settings) > 3 else "") + " ✅"
                            )
                        # Garantir django.contrib.postgres dans INSTALLED_APPS (Wagtail)
                        _patch_django_settings(clone_dir, steps)

                        # Find Dockerfile in root or common subdirs
                        build_dir = _find_dockerfile(clone_dir)
                        if build_dir is None:
                            _generate_dockerfile(clone_dir, framework)
                            build_dir = clone_dir
                            steps.append(f"Dockerfile généré ({framework})")
                        elif build_dir != clone_dir:
                            steps.append(f"Dockerfile trouvé dans {os.path.basename(build_dir)}/")

                        # Repos clonés sous Windows : corriger les entrypoint.sh
                        # (CRLF→LF + chmod) AVANT le build, sinon
                        # "exec ...docker-entrypoint.sh: no such file or directory".
                        _patch_dockerfile_entrypoint(build_dir, steps)
                        # NB : le migrate au démarrage est désormais géré par un
                        # initContainer `django-migrate` (manifest K8s), fiable même
                        # si l'image est en cache → on ne patche PLUS l'entrypoint.

                        # ── Build + optional DockerHub push ──────────────────
                        from backend.config import settings as _cfg
                        _dh_user = _cfg.dockerhub_username.strip()
                        _dh_token = _cfg.dockerhub_token.strip()
                        _pushed_to_registry = False
                        _registry_tag = ""

                        # Tag UNIQUE par déploiement — sinon DockerHub réutilise
                        # la même image (:unknown quand deployment_id absent) et
                        # le patch ALLOWED_HOSTS ne part jamais sur le cluster.
                        if deployment_id and deployment_id not in ("unknown", "unknown-app"):
                            _tag_suffix = f"{deployment_id[:8]}-{int(time.time())}"
                        else:
                            _tag_suffix = f"build-{int(time.time())}"

                        # Diagnostic : confirme quel chemin de build est pris.
                        # k3s + creds DockerHub présents → TOUJOURS le push DockerHub.
                        logger.info("a4_build_path",
                                    k8s_mode=settings.k8s_mode,
                                    dockerhub_user=_dh_user or "(vide)",
                                    has_token=bool(_dh_token),
                                    app_name=app_name)

                        if _dh_user and _dh_token:
                            _registry_tag = f"{_dh_user}/{app_name}:{_tag_suffix}"
                            build_ok, build_out, _pushed_to_registry = (
                                await _build_and_push_dockerhub(
                                    image_tag, _registry_tag, build_dir,
                                    _dh_user, _dh_token, steps,
                                )
                            )
                        elif settings.k8s_mode == "k3s":
                            build_ok, build_out = await _build_for_k3s(image_tag, build_dir, steps)
                        else:
                            build_ok, build_out = await _build_in_minikube(image_tag, build_dir)

                        # If subdirectory Dockerfile failed (e.g. needs root-level lockfiles),
                        # fall back to generating our own at the repo root.
                        if not build_ok and build_dir != clone_dir:
                            logger.warning("a4_subdir_build_failed_fallback",
                                           build_dir=build_dir, error=build_out[:200])
                            _generate_dockerfile(clone_dir, framework)
                            steps.append(f"Dockerfile natif échoué → Dockerfile généré ({framework})")
                            if _dh_user and _dh_token:
                                build_ok, build_out, _pushed_to_registry = (
                                    await _build_and_push_dockerhub(
                                        image_tag, _registry_tag, clone_dir,
                                        _dh_user, _dh_token, steps,
                                    )
                                )
                            elif settings.k8s_mode == "k3s":
                                build_ok, build_out = await _build_for_k3s(image_tag, clone_dir, steps)
                            else:
                                build_ok, build_out = await _build_in_minikube(image_tag, clone_dir)
                            build_dir = clone_dir
                        # Detect PostgreSQL dependencies and health path from cloned source
                        _pg_password = "postgres"
                        _pg_db = "postgres"
                        _pg_needed = _needs_postgres(clone_dir)
                        _health_path = _detect_health_path(clone_dir, framework)

                        # Détecter le VRAI port d'écoute (Dockerfile EXPOSE / --port) et
                        # patcher les manifests s'il diffère du défaut framework. Sinon le
                        # service pointe sur 8000 alors que l'app écoute sur 5000 → restarts.
                        _detected_port = _detect_app_port(build_dir, framework)
                        if _detected_port != port:
                            manifests = _patch_app_port(manifests, port, _detected_port)
                            steps.append(f"Port réel détecté: {_detected_port} (≠ {port}) → manifests ajustés ✅")
                            logger.info("a4_port_detected", detected=_detected_port, was=port)
                            port = _detected_port

                        # ALLOWED_HOSTS toujours présent ; on y ajoute le pg env si besoin.
                        # Une seule injection (le bloc env: ne peut être posé qu'une fois).
                        _app_env = dict(_DEFAULT_APP_ENV)
                        # Détection Django ROBUSTE : ne pas se fier au seul param `framework`
                        # (qui peut valoir "python"/"unknown" pour Wagtail/bakerydemo).
                        _dsm = _detect_django_settings_module(clone_dir)
                        _is_django = (
                            framework.lower() == "django"
                            or os.path.exists(os.path.join(clone_dir, "manage.py"))
                            or bool(_dsm)
                        )
                        # Django : settings de production (DATABASE_URL) + SECRET_KEY,
                        # sinon le module dev vise SQLite / le socket Unix → crash DB.
                        if _is_django:
                            _secret = "aida-staging-secret-key-2026-esprit"
                            _app_env["SECRET_KEY"] = _secret
                            _app_env["DJANGO_SECRET_KEY"] = _secret
                            # Wagtail (bakerydemo & co) — URL admin + nom du site
                            _wagtail_host = settings.k3s_host or "172.160.248.111"
                            _app_env["WAGTAILADMIN_BASE_URL"] = f"http://{_wagtail_host}"
                            _app_env["WAGTAIL_SITE_NAME"] = "AIDA Demo"
                            # Désactiver la redirection HTTPS en staging (accès HTTP via NodePort)
                            _app_env["SECURE_SSL_REDIRECT"] = "False"
                            _app_env["SECURE_HSTS_SECONDS"] = "0"
                            _app_env["SESSION_COOKIE_SECURE"] = "False"
                            _app_env["CSRF_COOKIE_SECURE"] = "False"
                            _app_env["SECURE_PROXY_SSL_HEADER"] = ""
                            if _dsm:
                                _app_env["DJANGO_SETTINGS_MODULE"] = _dsm
                                steps.append(f"DJANGO_SETTINGS_MODULE={_dsm} ✅")
                            steps.append(f"Django détecté → {len(_app_env)} env vars (SECRET_KEY, Wagtail, SSL off) ✅")
                        if _pg_needed:
                            _app_env.update(_build_pg_env(_pg_password, _pg_db, framework))
                            manifests.update(_postgres_manifest(namespace, _pg_password, _pg_db))
                        manifests = _inject_env_in_manifests(manifests, _app_env, _health_path)
                        # Diagnostic : confirme les vars injectées + les deployments ciblés
                        _dep_yaml = [f for f, c in manifests.items()
                                     if f.endswith(".yaml") and "kind: Deployment" in c and "postgres" not in f.lower()]
                        logger.info("a4_env_injected", is_django=_is_django,
                                    vars=list(_app_env.keys()), deployments=_dep_yaml)
                        if _pg_needed:
                            # initContainers : wait-for-postgres + (Django) django-migrate
                            # (même image + env que l'app → schéma créé avant uWSGI).
                            manifests = _inject_postgres_init(manifests, image, _app_env, _is_django)
                            steps.append("PostgreSQL détecté → postgres pod + env vars + initContainer wait-for-postgres ✅")
                            if _is_django:
                                steps.append("initContainer django-migrate ajouté ✅")
                            logger.info("a4_postgres_auto", db=_pg_db, health_path=_health_path)
                        else:
                            steps.append("env vars injectés (ALLOWED_HOSTS=*) ✅")
                        if _health_path != "/health":
                            steps.append(f"Health path ajusté → {_health_path}")

                        if build_ok:
                            _image_ready = True
                            if _pushed_to_registry:
                                steps.append(f"Image publiée sur DockerHub: {_registry_tag} ✅")
                                manifests = _patch_for_registry(manifests, image, _registry_tag)
                            else:
                                _local_where = "containerd K3s" if settings.k8s_mode == "k3s" else "minikube"
                                steps.append(f"Image locale {_local_where}: {image_tag} ✅")
                                manifests = _patch_for_local(manifests, image, image_tag)
                                local_image = image_tag
                        else:
                            steps.append(f"⛔ Build échoué: {build_out[:80]}")
                            steps.append(f"Fix: minikube image build -t {image_tag} .")
                            logger.error("a4_build_failed_skip_apply", image=image_tag, error=build_out[:200])
                        # Save all manifests — after all mutations (postgres + patch_for_local)
                        for fname, content in manifests.items():
                            with open(f"{output_dir}/{fname}", "w", encoding="utf-8") as f:
                                f.write(content)
                    else:
                        steps.append(f"git clone: {clone_out[:80]}")

                # 3. Ensure namespace exists
                await _ensure_namespace(namespace)
                steps.append(f"namespace {namespace} ✅")

                # 3b. Clean up ALL stale resources from previous runs in this namespace.
                #     AIDA owns the entire aida-staging namespace, so anything that is not
                #     the current app or postgres is safe to delete.
                #     Two passes:
                #       Pass 1 — labeled resources (fast, catches recent deploys)
                #       Pass 2 — ALL resources regardless of label (catches pre-fix deploys)
                _STALE_KINDS = [
                    ("deployments",              "jsonpath={.items[*].metadata.name}"),
                    ("services",                 "jsonpath={.items[*].metadata.name}"),
                    ("horizontalpodautoscalers", "jsonpath={.items[*].metadata.name}"),
                    ("poddisruptionbudgets",     "jsonpath={.items[*].metadata.name}"),
                ]

                def _is_stale(name: str) -> bool:
                    # Only postgres resources are permanently protected.
                    # All other resources (including strategy-specific suffixes like
                    # -blue, -green, -stable, -canary from a previous deployment
                    # strategy) are deleted so kubectl apply re-creates only what
                    # the current strategy needs.
                    return not name.startswith("postgres")

                # Pass 1 — labeled resources
                for _kind, _jp in _STALE_KINDS:
                    _ok_r, _names_out = await _run_cmd(
                        ["kubectl", "get", _kind, "-n", namespace, "-l", "managed-by=aida", "-o", _jp],
                        timeout=15,
                    )
                    if _ok_r and _names_out.strip():
                        for _rname in _names_out.strip().split():
                            if _is_stale(_rname):
                                await _run_cmd(
                                    ["kubectl", "delete", _kind, _rname, "-n", namespace, "--ignore-not-found=true"],
                                    timeout=15,
                                )

                # Pass 2 — ALL resources in namespace (catches unlabeled old deployments)
                for _kind, _jp in _STALE_KINDS:
                    _ok_r, _names_out = await _run_cmd(
                        ["kubectl", "get", _kind, "-n", namespace, "-o", _jp],
                        timeout=15,
                    )
                    if _ok_r and _names_out.strip():
                        for _rname in _names_out.strip().split():
                            if _is_stale(_rname):
                                await _run_cmd(
                                    ["kubectl", "delete", _kind, _rname, "-n", namespace, "--ignore-not-found=true"],
                                    timeout=15,
                                )

                # Pass 3 — Delete pods in terminal states (Failed, Evicted, OOMKilled)
                await _run_cmd(
                    ["kubectl", "delete", "pods", "-n", namespace,
                     "--field-selector=status.phase=Failed", "--ignore-not-found=true"],
                    timeout=15,
                )
                logger.info("a4_stale_cleanup_done", app_name=app_name, namespace=namespace)

                # 4. kubectl apply — only .yaml files (skip .md and other non-k8s files)
                # Guard: ne pas appliquer si l'image n'est pas prête (évite ErrImageNeverPull)
                _skip_apply = not _image_ready and bool(_clean_repo_url)
                if _skip_apply:
                    apply_ok = False
                    apply_out = (
                        f"⛔ Image {app_name}:local absente de containerd minikube — kubectl apply annulé.\n"
                        f"Fix: minikube image build -t {app_name}:local .\n"
                        f"Puis relancez le déploiement."
                    )
                    kubectl_output = apply_out
                    apply_success = False
                    steps.append(f"⛔ kubectl apply annulé — image {app_name}:local absente de containerd minikube")
                    logger.error("a4_apply_skipped_no_image", app_name=app_name, namespace=namespace)
                elif settings.k8s_mode != "k3s":
                    # Ensure we target the minikube cluster context (mode minikube only;
                    # en k3s, kubectl utilise déjà --kubeconfig Azure via _run_cmd)
                    await _run_cmd(["kubectl", "config", "use-context", "minikube"], timeout=10)
                if not _skip_apply:
                    yaml_files = sorted(_glob.glob(os.path.join(output_dir, "*.yaml")))
                    if yaml_files:
                        _apply_args: list[str] = []
                        for _yf in yaml_files:
                            _apply_args += ["-f", _yf]
                        apply_ok, apply_out = await _run_cmd(
                            ["kubectl", "apply", "-n", namespace] + _apply_args,
                            timeout=90,
                        )
                    else:
                        apply_ok, apply_out = False, "Aucun manifest YAML trouvé dans le répertoire"
                    kubectl_output = apply_out
                # "Partial apply": deployments were created even if HPA/PDB failed (non-zero exit)
                if not _skip_apply:
                    _apply_out_lower = apply_out.lower()
                    _partial = not apply_ok and (
                        "created" in _apply_out_lower or "configured" in _apply_out_lower
                    )
                    apply_success = apply_ok or _partial
                    if apply_ok:
                        steps.append("kubectl apply: ✅")
                        # Forcer rollout restart pour utiliser la nouvelle image
                        await _run_cmd(
                            ["kubectl", "rollout", "restart",
                             f"deployment/{app_name}-blue",
                             f"deployment/{app_name}-green",
                             "-n", namespace],
                            timeout=30,
                        )
                    elif _partial:
                        steps.append(f"kubectl apply: ⚠️ partiel — {apply_out[:100]}")
                    else:
                        steps.append(f"kubectl apply: ❌ {apply_out[:120]}")
                else:
                    _partial = False

                # 5. Get service URL (attempt even on partial apply — service may have been created)
                if apply_ok or _partial:
                    await asyncio.sleep(5)
                    svc_name = f"{app_name}-svc"

                    # K3s : le NodePort est alloué dès l'apply → fixer l'URL publique
                    # MAINTENANT, même si les pods ne sont pas encore Ready. Évite que
                    # l'UI retombe sur http://127.0.0.1 quand l'app démarre encore.
                    if settings.k8s_mode == "k3s":
                        app_url = await _get_k3s_service_url(svc_name, namespace)
                        steps.append(f"URL publique: {app_url} (NodePort K3s Azure)")

                    # Wait for postgres Ready FIRST (avoids app crash on connection refused)
                    _pg_wait_ok, _ = await _run_cmd(
                        ["kubectl", "wait", "--for=condition=Ready", "pod",
                         "-l", "app=postgres", "-n", namespace, "--timeout=20s"],
                        timeout=25,
                    )
                    if _pg_wait_ok:
                        steps.append("postgres Ready ✅")
                    # Supprimer les pods Failed
                    await _run_cmd(
                        ["kubectl", "delete", "pods", "-n", namespace,
                         "--field-selector=status.phase=Failed",
                         "--ignore-not-found=true"],
                        timeout=15,
                    )
                    if settings.k8s_mode == "k3s":
                        # K3s : attente BORNÉE (≤60s) via readyReplicas — évite
                        # `rollout status` (jusqu'à 300s ×2) qui bloquait le SSE 20+ min.
                        _wait_ok, _wait_out = await _wait_pods_ready(app_name, namespace, steps, max_wait=60)
                    else:
                        # Minikube : attendre disparition des pods Terminating puis rollout status
                        await asyncio.sleep(15)
                        for _ in range(10):
                            _check_ok, _check_out = await _run_cmd(
                                ["kubectl", "get", "pods", "-n", namespace,
                                 "-l", f"app={app_name}",
                                 "--field-selector=status.phase=Running",
                                 "--no-headers"],
                                timeout=10,
                            )
                            if "Terminating" not in _check_out:
                                break
                            await asyncio.sleep(5)
                        await asyncio.sleep(10)
                        _wait_ok, _wait_out = await _run_cmd(
                            ["kubectl", "rollout", "status",
                             f"deployment/{app_name}-blue",
                             "-n", namespace, "--timeout=300s"],
                            timeout=320,
                        )
                        if not _wait_ok:
                            _wait_ok, _wait_out = await _run_cmd(
                                ["kubectl", "rollout", "status",
                                 f"deployment/{app_name}-green",
                                 "-n", namespace, "--timeout=300s"],
                                timeout=320,
                            )
                    if _wait_ok and settings.k8s_mode == "k3s":
                        # URL déjà fixée juste après l'apply (NodePort) — on confirme juste
                        if not app_url:
                            app_url = await _get_k3s_service_url(svc_name, namespace)
                        steps.append(f"Pod Ready ✅ — application accessible sur {app_url}")
                    elif _wait_ok:
                        _open_service_in_browser(svc_name, namespace)
                        import time as _time
                        _time.sleep(3)
                        app_url = await _get_app_url(svc_name, namespace)
                        if app_url:
                            steps.append(f"URL: {app_url} ✅")
                        steps.append(
                            f"Pod Ready ✅ — navigateur ouvert sur http://127.0.0.1:{FIXED_LOCAL_PORT} "
                            f"(port fixe, stable après refresh)"
                        )
                    else:
                        # Pods still Pending/CrashLoop — retrieve the real reason
                        _, _pod_status = await _run_cmd(
                            ["kubectl", "get", "pods", "-n", namespace,
                             "-l", f"app={app_name}",
                             "--no-headers",
                             "-o", "custom-columns=NAME:.metadata.name,STATUS:.status.phase,REASON:.status.reason"],
                            timeout=15,
                        )
                        _, _pod_logs = await _run_cmd(
                            ["kubectl", "logs", "-n", namespace,
                             f"-l app={app_name}", "--tail=20",
                             "--ignore-errors"],
                            timeout=15,
                        )
                        steps.append(
                            f"⚠️ Pod pas Ready après 60s — navigateur NON ouvert (évite ERR_CONNECTION_RESET). "
                            f"État: {_pod_status[:120] or 'inconnu'}. "
                            f"Logs: {_pod_logs[:200] or 'vides — image pull ou crash au boot'}. "
                            f"Commande: kubectl logs -n {namespace} -l app={app_name} --tail=50"
                        )

                    # Django : migrations automatiques une fois les pods Ready
                    if _wait_ok and framework.lower() == "django":
                        await _run_django_migrate(app_name, steps, namespace)

        except Exception as e:
            logger.error("a4_pipeline_error", error=str(e))
            kubectl_output = str(e)
        finally:
            if clone_dir and os.path.exists(clone_dir):
                # Sauver requirements.txt pour A8 AVANT de supprimer le clone
                _persist_requirements(clone_dir, deployment_id)
                # rmtree robuste → ne laisse plus de coquille .git derrière
                _robust_rmtree(clone_dir)

    _manifest_files = [f for f in manifests.keys() if f.endswith(".yaml")]
    _manifest_mode_desc = (
        f"Mode manifest — {len(_manifest_files)} manifests K8s générés ✅ · pas de déploiement réel"
        if deploy_mode == "manifest"
        else ""
    )
    return {
        "status": "COMPLETED",
        "agent": "A4",
        "deployment_id": deployment_id,
        "output": {
            "strategy": strategy,
            "environment": environment,
            "manifests": manifests,
            "app_name": app_name,
            "framework": framework,
            "port": port,
            "k8s_cluster": (
                "K3s Azure (172.160.248.111)" if settings.k8s_mode == "k3s" else "minikube"
            ),
            "image": local_image or image,
            "local_image": local_image,
            "clone_dir": clone_dir or "",
            "files_count": len(manifests),
            "kubectl_command": f"kubectl apply -f {output_dir}/ -n {namespace}",
            "kubectl_applied": apply_success,
            "kubectl_output": kubectl_output,
            "app_url": app_url,
            "steps": steps if steps else (
                [f"✅ {f}" for f in _manifest_files] if deploy_mode == "manifest" else []
            ),
            "description": _manifest_mode_desc,
            "skipped_reason": "manifest_mode" if deploy_mode == "manifest" else "",
            "validation": {
                "valid": len(validation_issues) == 0,
                "issues": validation_issues,
            },
        }
    }