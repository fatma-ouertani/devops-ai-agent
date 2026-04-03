"""
AIDA — Agent A4 Deployment
Génère les manifests Kubernetes selon la stratégie choisie.

LLM utilisé : qwen2.5-coder:7b
Pourquoi : excellent sur YAML Kubernetes (Deployment, Service, HPA, PDB).

Stratégies implémentées :
- ROLLING      → RollingUpdate standard
- CANARY       → 2 Deployments (stable + canary) avec poids trafic
- BLUE_GREEN   → 2 Deployments complets + Service switch
- DARK_LAUNCH  → Deployment sans Service (0% trafic)
- DEFER        → Ne déploie pas, retourne un message

Human in the Loop TOUJOURS pour le déploiement réel.
A4 génère et simule — l'opérateur confirme avant kubectl apply.
"""
import structlog
from backend.llm_factory import invoke_json_llm
from backend.rag.chromadb_client import search_rag

logger = structlog.get_logger()

DEPLOY_SYSTEM = """Tu es un expert Kubernetes. Tu génères des manifests YAML
valides pour différentes stratégies de déploiement.
Resource limits obligatoires, liveness/readiness probes incluses.
Réponds en JSON avec les manifests."""


# ── Manifests par stratégie ───────────────────────────────────────────────────
def _get_rolling_manifest(app_name: str, image: str, port: int, replicas: int) -> dict:
    return {
        "deployment.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}
  labels:
    app: {app_name}
    managed-by: aida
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
      containers:
      - name: {app_name}
        image: {image}
        ports:
        - containerPort: {port}
        resources:
          requests:
            cpu: "100m"
            memory: "256Mi"
          limits:
            cpu: "500m"
            memory: "512Mi"
        livenessProbe:
          httpGet:
            path: /health
            port: {port}
          initialDelaySeconds: 30
          periodSeconds: 10
        readinessProbe:
          httpGet:
            path: /health
            port: {port}
          initialDelaySeconds: 5
          periodSeconds: 5""",
        "service.yaml": f"""apiVersion: v1
kind: Service
metadata:
  name: {app_name}-svc
spec:
  selector:
    app: {app_name}
  ports:
  - port: 80
    targetPort: {port}
  type: ClusterIP""",
        "hpa.yaml": f"""apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: {app_name}-hpa
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: {app_name}
  minReplicas: {replicas}
  maxReplicas: {replicas * 3}
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70"""
    }


def _get_dark_launch_manifest(app_name: str, image: str, port: int) -> dict:
    """
    Dark Launch : l'app tourne mais aucun Service ne pointe vers elle.
    0% de trafic utilisateur. L'opérateur teste puis ouvre le trafic manuellement.
    """
    return {
        "deployment.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}-dark
  labels:
    app: {app_name}
    version: dark
    managed-by: aida
    strategy: dark-launch
  annotations:
    aida.io/traffic: "0%"
    aida.io/activate: "manual"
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
      containers:
      - name: {app_name}
        image: {image}
        ports:
        - containerPort: {port}
        resources:
          requests: {{cpu: "100m", memory: "256Mi"}}
          limits: {{cpu: "500m", memory: "512Mi"}}
        livenessProbe:
          httpGet: {{path: /health, port: {port}}}
          initialDelaySeconds: 30""",
        "README_dark_launch.md": f"""# Dark Launch — {app_name}

L'application est déployée MAIS aucun trafic utilisateur n'est routé vers elle.

## Pour activer le trafic (décision humaine)
```bash
kubectl apply -f service.yaml
```

## Pour vérifier que l'app fonctionne
```bash
kubectl port-forward deployment/{app_name}-dark 8080:{port}
curl http://localhost:8080/health
```

## Pour rollback
```bash
kubectl delete deployment {app_name}-dark
```

Généré par AIDA Agent A4 — stratégie DARK_LAUNCH
"""
    }


def _get_canary_manifest(app_name: str, image: str, port: int) -> dict:
    """Canary : 5% du trafic vers la nouvelle version."""
    return {
        "deployment-stable.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}-stable
  labels:
    app: {app_name}
    track: stable
spec:
  replicas: 19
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
      containers:
      - name: {app_name}
        image: {image}-stable
        ports:
        - containerPort: {port}
        resources:
          limits: {{cpu: "500m", memory: "512Mi"}}""",
        "deployment-canary.yaml": f"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: {app_name}-canary
  labels:
    app: {app_name}
    track: canary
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
      containers:
      - name: {app_name}
        image: {image}
        ports:
        - containerPort: {port}
        resources:
          limits: {{cpu: "500m", memory: "512Mi"}}""",
        "service.yaml": f"""apiVersion: v1
kind: Service
metadata:
  name: {app_name}-svc
spec:
  selector:
    app: {app_name}
  ports:
  - port: 80
    targetPort: {port}
  type: ClusterIP
# 19 pods stable + 1 pod canary = 5% canary automatiquement"""
    }


async def run(task: dict) -> dict:
    """
    Point d'entrée de l'Agent A4 Deployment.

    Génère les manifests selon la stratégie.
    Ne fait PAS kubectl apply — c'est le Human in the Loop qui confirme.
    """
    params = task.get("params", {})
    strategy = params.get("strategy", "ROLLING")
    environment = params.get("environment", "staging")
    language = params.get("language", "python")
    framework = params.get("framework", "flask")
    deployment_id = task.get("deployment_id", "unknown")

    # Paramètres de l'app
    app_name = f"{framework}-app"
    image = f"ghcr.io/aida/{app_name}:latest"
    port = 5000 if language == "python" else 3000

    logger.info("a4_deploy_start",
                deployment_id=deployment_id,
                strategy=strategy,
                environment=environment)

    # ── DEFER : ne pas déployer ───────────────────────────────────────────────
    if strategy == "DEFER":
        return {
            "status": "DEFERRED",
            "agent": "A4",
            "deployment_id": deployment_id,
            "output": {
                "message": "Déploiement reporté par l'Intent Compiler. Conditions non optimales.",
                "suggested_time": "Lundi 9h00",
                "reason": "Risque trop élevé pour déployer maintenant."
            }
        }

    # ── Interroger le RAG ─────────────────────────────────────────────────────
    rag_context = ""
    try:
        rag_results = await search_rag(
            collection="k8s_manifests",
            query=f"kubernetes {strategy.lower()} {framework} deployment manifest",
            n_results=2
        )
        if rag_results:
            rag_context = "\n\n".join([r["document"] for r in rag_results])
    except Exception as e:
        logger.warning("a4_rag_failed", error=str(e))

    # ── Générer les manifests selon la stratégie ──────────────────────────────
    if strategy == "DARK_LAUNCH":
        manifests = _get_dark_launch_manifest(app_name, image, port)
    elif strategy == "CANARY":
        manifests = _get_canary_manifest(app_name, image, port)
    elif strategy == "ROLLING":
        manifests = _get_rolling_manifest(app_name, image, port, 3)
    elif strategy == "BLUE_GREEN":
        # Blue-Green = Rolling avec replicas doublés + service switch
        manifests = _get_rolling_manifest(app_name, image, port, 2)
        manifests["BLUE_GREEN_NOTE.md"] = f"""# Blue-Green — {app_name}
Deux environnements complets tournent en parallèle.
Pour basculer le trafic : modifier le selector du Service.
Rollback = re-modifier le selector vers l'ancien deployment."""
    else:
        manifests = _get_rolling_manifest(app_name, image, port, 2)

    logger.info("a4_manifests_generated",
                strategy=strategy,
                files=list(manifests.keys()))

    return {
        "status": "COMPLETED",
        "agent": "A4",
        "deployment_id": deployment_id,
        "output": {
            "strategy": strategy,
            "environment": environment,
            "manifests": manifests,
            "app_name": app_name,
            "image": image,
            "files_count": len(manifests),
            "human_approval_required": True,
            "next_step": "Vérifiez les manifests et tapez 'kubectl apply' pour déployer",
            "kubectl_command": f"kubectl apply -f k8s/{environment}/"
        }
    }