"""
AIDA — Script de peuplement RAG
Peuple ChromaDB avec des exemples réels pour A2, A3, A6
"""
import asyncio
import sys
sys.path.insert(0, r'C:\Users\Best Pc\aida')

from backend.rag.chromadb_client import add_to_rag

# ── Templates CI/CD pour A3 ───────────────────────────────────────────────────
CICD_TEMPLATES = [
    {
        "id": "cicd_django_001",
        "doc": """Django GitHub Actions pipeline with PostgreSQL service, pytest, collectstatic, gunicorn deploy.
Framework: django. Language: python. Database: postgresql.
Steps: checkout, setup-python 3.11, pip install requirements.txt, pytest --coverage, collectstatic, docker build, kubectl apply.""",
        "meta": {"framework": "django", "language": "python", "type": "cicd"}
    },
    {
        "id": "cicd_fastapi_001",
        "doc": """FastAPI GitHub Actions pipeline with uvicorn, pytest, httpx testing.
Framework: fastapi. Language: python.
Steps: checkout, setup-python 3.11, pip install, pytest -v, docker build uvicorn image, push ghcr.io.""",
        "meta": {"framework": "fastapi", "language": "python", "type": "cicd"}
    },
    {
        "id": "cicd_flask_001",
        "doc": """Flask GitHub Actions pipeline with gunicorn, pytest, flask-testing.
Framework: flask. Language: python.
Steps: checkout, pip install flask gunicorn pytest, pytest tests/, docker build, kubectl rollout.""",
        "meta": {"framework": "flask", "language": "python", "type": "cicd"}
    },
    {
        "id": "cicd_express_001",
        "doc": """Node.js Express GitHub Actions pipeline with npm ci, jest testing, ESLint, npm audit.
Framework: express. Language: javascript.
Steps: checkout, setup-node 20, npm ci, npm run lint, npm test --coverage, docker build node:20-alpine.""",
        "meta": {"framework": "express", "language": "javascript", "type": "cicd"}
    },
    {
        "id": "cicd_nextjs_001",
        "doc": """Next.js GitHub Actions pipeline with npm build, jest, next lint.
Framework: nextjs. Language: typescript.
Steps: checkout, setup-node 20, npm ci, next lint, npm test, npm run build, docker build.""",
        "meta": {"framework": "nextjs", "language": "typescript", "type": "cicd"}
    },
    {
        "id": "cicd_nestjs_001",
        "doc": """NestJS GitHub Actions pipeline with npm build, jest unit tests, e2e tests.
Framework: nestjs. Language: typescript.
Steps: checkout, setup-node 20, npm ci, npm run lint, npm run test:cov, npm run build.""",
        "meta": {"framework": "nestjs", "language": "typescript", "type": "cicd"}
    },
    {
        "id": "cicd_django_bluegreen_001",
        "doc": """Django Blue-Green deployment pipeline. Zero-downtime deployment with health checks.
Framework: django. Strategy: BLUE_GREEN.
Steps: build image, deploy to green, health check green, switch traffic, cleanup blue.""",
        "meta": {"framework": "django", "strategy": "BLUE_GREEN", "type": "cicd"}
    },
    {
        "id": "cicd_express_canary_001",
        "doc": """Express.js Canary deployment pipeline. 5% traffic to canary, gradual promotion.
Framework: express. Strategy: CANARY.
Steps: deploy canary 1 replica, monitor error rate, increase to 50%, full rollout.""",
        "meta": {"framework": "express", "strategy": "CANARY", "type": "cicd"}
    },
]

# ── Templates Terraform pour A2 ───────────────────────────────────────────────
TERRAFORM_TEMPLATES = [
    {
        "id": "tf_django_k8s_001",
        "doc": """Terraform Kubernetes infrastructure for Django application.
Framework: django. Port: 8000. Database: postgresql.
Resources: kubernetes_namespace, kubernetes_deployment, kubernetes_service, kubernetes_horizontal_pod_autoscaler.
Container port: 8000. Replicas: 2. Health check: /. PostgreSQL sidecar.""",
        "meta": {"framework": "django", "port": "8000", "type": "terraform"}
    },
    {
        "id": "tf_express_k8s_001",
        "doc": """Terraform Kubernetes infrastructure for Node.js Express application.
Framework: express. Port: 3000. Database: postgresql.
Resources: kubernetes_namespace, kubernetes_deployment liveness probe /health port 3000.
Container port: 3000. Replicas: 2. node:20-alpine image.""",
        "meta": {"framework": "express", "port": "3000", "type": "terraform"}
    },
    {
        "id": "tf_fastapi_k8s_001",
        "doc": """Terraform Kubernetes infrastructure for FastAPI application.
Framework: fastapi. Port: 8000.
Resources: kubernetes_deployment with uvicorn CMD, readiness probe /docs, liveness probe /health.
Container port: 8000. Replicas: 2.""",
        "meta": {"framework": "fastapi", "port": "8000", "type": "terraform"}
    },
    {
        "id": "tf_flask_k8s_001",
        "doc": """Terraform Kubernetes infrastructure for Flask application.
Framework: flask. Port: 5000.
Resources: kubernetes_deployment gunicorn, liveness probe port 5000.
Container port: 5000. Replicas: 2.""",
        "meta": {"framework": "flask", "port": "5000", "type": "terraform"}
    },
    {
        "id": "tf_bluegreen_001",
        "doc": """Terraform Blue-Green deployment infrastructure on Kubernetes.
Strategy: BLUE_GREEN. Two deployments: blue (current) and green (new).
Resources: deployment-blue, deployment-green, service with selector switch.
Zero-downtime switch by updating service selector from blue to green.""",
        "meta": {"strategy": "BLUE_GREEN", "type": "terraform"}
    },
    {
        "id": "tf_canary_001",
        "doc": """Terraform Canary deployment on Kubernetes. 5% traffic canary.
Strategy: CANARY. Main deployment 19 replicas + canary 1 replica.
Gradual traffic shift using replica ratio. Monitor error rate before promoting.""",
        "meta": {"strategy": "CANARY", "type": "terraform"}
    },
    {
        "id": "tf_rolling_001",
        "doc": """Terraform Rolling update deployment on Kubernetes.
Strategy: ROLLING. maxSurge: 1, maxUnavailable: 0. Progressive pod-by-pod update.
Resources: single deployment with rolling update strategy, HPA min 2 max 10.""",
        "meta": {"strategy": "ROLLING", "type": "terraform"}
    },
    {
        "id": "tf_postgresql_001",
        "doc": """Terraform PostgreSQL deployment on Kubernetes.
Database: postgresql. Image: postgres:15.
Resources: kubernetes_deployment postgres, PersistentVolumeClaim 10Gi, kubernetes_service ClusterIP port 5432.
Environment: POSTGRES_DB, POSTGRES_USER, POSTGRES_PASSWORD from secrets.""",
        "meta": {"database": "postgresql", "type": "terraform"}
    },
]

# ── Incidents pour A6 ─────────────────────────────────────────────────────────
INCIDENTS_DATA = [
    {
        "id": "incident_crashloop_001",
        "doc": """CrashLoopBackOff incident resolved. Pod keeps restarting.
Incident: CrashLoopBackOff. Service: web-app.
Root cause: Missing environment variable DATABASE_URL. Container exits with code 1.
Fix: kubectl set env deployment/app DATABASE_URL=postgresql://... -n staging.
Prevention: Always validate required env vars in Dockerfile ENTRYPOINT.""",
        "meta": {"incident_type": "CrashLoopBackOff", "severity": "critical"}
    },
    {
        "id": "incident_imagepull_001",
        "doc": """ImagePullBackOff incident resolved. Cannot pull Docker image.
Incident: ImagePullBackOff. Service: web-app.
Root cause: Image not built in minikube context. imagePullPolicy: Never but image absent.
Fix: eval $(minikube docker-env) && docker build -t app:local .
Prevention: Always build image inside minikube eval context before kubectl apply.""",
        "meta": {"incident_type": "ImagePullBackOff", "severity": "critical"}
    },
    {
        "id": "incident_oomkilled_001",
        "doc": """OOMKilled incident resolved. Pod killed due to memory limit exceeded.
Incident: OOMKilled. Service: web-app.
Root cause: Memory limit 128Mi too low for Django with PostgreSQL connections.
Fix: kubectl set resources deployment/app --limits=memory=512Mi -n staging.
Prevention: Set memory requests=256Mi limits=512Mi for Python web apps.""",
        "meta": {"incident_type": "OOMKilled", "severity": "high"}
    },
    {
        "id": "incident_highrestarts_001",
        "doc": """HIGH_RESTARTS incident resolved. Pod restarting frequently.
Incident: HIGH_RESTARTS. Service: lithium.
Root cause: Django collectstatic failing, gunicorn timeout too low.
Fix: kubectl describe pod -l app=lithium. Add --timeout 120 to gunicorn CMD.
Prevention: Add || true to collectstatic, increase gunicorn timeout to 120s.""",
        "meta": {"incident_type": "HIGH_RESTARTS", "severity": "high"}
    },
    {
        "id": "incident_pending_001",
        "doc": """PodPending incident resolved. Pod stuck in Pending state.
Incident: PodPending. Service: web-app.
Root cause: Insufficient resources on minikube node. CPU/memory requests too high.
Fix: kubectl describe pod to check Events. Reduce requests cpu=100m memory=128Mi.
Prevention: Keep requests low in development, scale in production.""",
        "meta": {"incident_type": "PodPending", "severity": "medium"}
    },
    {
        "id": "incident_timeout_001",
        "doc": """Deployment timeout incident resolved. kubectl apply timeout after 720s.
Incident: DeploymentTimeout. Service: web-app.
Root cause: Docker build taking too long inside minikube. Large node_modules.
Fix: Add .dockerignore for node_modules. Use multi-stage build.
Prevention: Always add .dockerignore, use --omit=dev for npm ci.""",
        "meta": {"incident_type": "DeploymentTimeout", "severity": "high"}
    },
    {
        "id": "incident_postgres_notready_001",
        "doc": """PostgreSQL not ready incident resolved. App cannot connect to database.
Incident: PostgreSQL NotReady. Service: postgres.
Root cause: App starts before PostgreSQL is ready. No readiness check.
Fix: Add initContainers with pg_isready check. Use kubectl wait --for=condition=ready pod.
Prevention: Always add PostgreSQL readiness probe and init container wait.""",
        "meta": {"incident_type": "PostgreSQLNotReady", "severity": "high"}
    },
    {
        "id": "incident_django_db_001",
        "doc": """Django database connection error in Kubernetes.
Incident: DatabaseConnectionError. Framework: django.
Root cause: DATABASE_URL uses localhost instead of postgres service name.
Fix: Set DATABASE_URL=postgresql://postgres:password@postgres:5432/db (use service name not localhost).
Prevention: Always use Kubernetes service DNS name in DATABASE_URL.""",
        "meta": {"incident_type": "DatabaseConnectionError", "framework": "django", "severity": "high"}
    },
]

async def seed_all():
    print("🌱 Peuplement des collections RAG...")
    
    # Peupler cicd_templates
    print("\n📋 Peuplement cicd_templates...")
    for item in CICD_TEMPLATES:
        await add_to_rag("cicd_templates", item["doc"], item["meta"], item["id"])
        print(f"  ✅ {item['id']}")
    
    # Peupler terraform_templates
    print("\n🏗️ Peuplement terraform_templates...")
    for item in TERRAFORM_TEMPLATES:
        await add_to_rag("terraform_templates", item["doc"], item["meta"], item["id"])
        print(f"  ✅ {item['id']}")
    
    # Peupler incidents
    print("\n🔍 Peuplement incidents...")
    for item in INCIDENTS_DATA:
        await add_to_rag("incidents", item["doc"], item["meta"], item["id"])
        print(f"  ✅ {item['id']}")
    
    print("\n✅ Peuplement terminé !")
    print(f"  cicd_templates: {len(CICD_TEMPLATES)} documents")
    print(f"  terraform_templates: {len(TERRAFORM_TEMPLATES)} documents")
    print(f"  incidents: {len(INCIDENTS_DATA)} documents")

if __name__ == "__main__":
    asyncio.run(seed_all())
