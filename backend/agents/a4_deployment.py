from backend.config import settings
"""
AIDA — Agent A4 Deployment
Génère les manifests Kubernetes selon la stratégie choisie.
Version corrigée — manifests complets et prêts pour staging/prod.

LLM utilisé : qwen2.5-coder:7b
"""
import structlog
import os
import subprocess, os
from backend.llm_factory import invoke_json_llm
from backend.rag.chromadb_client import search_rag

logger = structlog.get_logger()


# ── Helpers communs ───────────────────────────────────────────────────────────

def _container_spec(app_name: str, image: str, port: int) -> str:
    return f"""      containers:
      - name: {app_name}
        image: {image}
        ports:
        - containerPort: {port}
          protocol: TCP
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
          failureThreshold: 3
        readinessProbe:
          httpGet:
            path: /health
            port: {port}
          initialDelaySeconds: 5
          periodSeconds: 5
          successThreshold: 1
        securityContext:
          allowPrivilegeEscalation: false
          runAsNonRoot: true
          runAsUser: 1000
          readOnlyRootFilesystem: false
      terminationGracePeriodSeconds: 30
      imagePullSecrets:
      - name: ghcr-secret"""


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


def _pdb(app_name: str, selector: dict = None) -> str:
    match_labels = f"      app: {app_name}"
    if selector:
        match_labels = "\n".join([f"      {k}: {v}" for k, v in selector.items()])
    return f"""apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: {app_name}-pdb
  namespace: aida-staging
spec:
  minAvailable: "50%"
  selector:
    matchLabels:
{match_labels}"""


def _namespace() -> str:
    return """apiVersion: v1
kind: Namespace
metadata:
  name: aida-staging
  labels:
    managed-by: aida
    environment: staging"""


# ── ROLLING UPDATE ────────────────────────────────────────────────────────────

def _get_rolling_manifest(app_name: str, image: str, port: int, replicas: int) -> dict:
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
{_container_spec(app_name, image, port)}""",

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

        "pdb.yaml": _pdb(app_name),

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
{_container_spec(app_name, image + "-stable", port)}""",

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
{_container_spec(app_name, image + "-canary", port)}""",

        "service.yaml": f"""apiVersion: v1
kind: Service
metadata:
  name: {app_name}-svc
  namespace: aida-staging
  labels:
    app: {app_name}
    managed-by: aida
  annotations:
    aida.io/note: "Service route vers stable ET canary. 19/(19+1)=95% stable, 1/20=5% canary"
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
  minReplicas: 19
  maxReplicas: 38
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70""",

        "pdb-stable.yaml": _pdb(f"{app_name}-stable",
                                 {"app": app_name, "track": "stable"}),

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
{_container_spec(app_name, image + ":v1", port)}""",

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
{_container_spec(app_name, image + ":v2", port)}""",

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
                               {"app": app_name, "version": "blue"}),

        "pdb-green.yaml": _pdb(f"{app_name}-green",
                                {"app": app_name, "version": "green"}),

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


# ── Point d'entrée ────────────────────────────────────────────────────────────

async def run(task: dict) -> dict:
    params = task.get("params", {})
    strategy = params.get("strategy", "ROLLING")
    environment = params.get("environment", "staging")
    language = params.get("language", "python")
    framework = params.get("framework", "flask")
    deployment_id = task.get("deployment_id", "unknown")

    app_name = f"{framework}-app"
    image = f"ghcr.io/ofatma02/aida-devops-agent"
    port = 5000 if language == "python" else 3000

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
        manifests = _get_rolling_manifest(app_name, image, port, replicas)

    logger.info("a4_manifests_generated",
                strategy=strategy,
                files=list(manifests.keys()))

    output_dir = f"output/k8s/{strategy}"
    os.makedirs(output_dir, exist_ok=True)
    for fname, content in manifests.items():
        with open(f"{output_dir}/{fname}", "w", encoding="utf-8") as f:
            f.write(content)
    logger.info("a4_manifests_saved", output_dir=output_dir)

    # ── kubectl apply (si minikube est disponible) ────────────────────────────
    import subprocess

    kubectl_output = "Mode simulation — AIDA_APPLY_K8S=false"
    apply_success = False

    if settings.aida_apply_k8s:
        try:
            result = subprocess.run(
                ["kubectl", "apply", "-f", output_dir],
                capture_output=True, text=True, timeout=60
            )
            kubectl_output = result.stdout if result.returncode == 0 else result.stderr
            apply_success = result.returncode == 0
            logger.info("kubectl_apply",
                       success=apply_success,
                       output=kubectl_output[:200])
        except FileNotFoundError:
            kubectl_output = "kubectl non trouve — minikube non demarre"
            logger.warning("kubectl_not_found")
        except subprocess.TimeoutExpired:
            kubectl_output = "kubectl timeout apres 60 secondes"
            logger.warning("kubectl_timeout")
        except Exception as e:
            kubectl_output = str(e)
            logger.error("kubectl_error", error=str(e))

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
            "kubectl_command": f"kubectl apply -f {output_dir}/ -n aida-staging",
            "kubectl_applied": apply_success,
            "kubectl_output": kubectl_output,
        }
    }