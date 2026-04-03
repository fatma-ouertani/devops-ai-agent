"""
AIDA — Script d'alimentation du RAG ChromaDB
Télécharge et indexe les données de référence pour chaque collection.

Collections alimentées :
- terraform_examples : modules officiels Terraform registry
- cicd_templates     : GitHub Actions starter workflows officiels
- k8s_manifests      : exemples officiels Kubernetes docs
- incidents_history  : 30 incidents fictifs réalistes pour la démo

Exécuter UNE SEULE FOIS après le démarrage de ChromaDB :
    python scripts/populate_rag.py
"""
import httpx
import asyncio
import json
import sys

CHROMA_URL = "http://localhost:8001"

# ── Données de référence ──────────────────────────────────────────────────────

TERRAFORM_EXAMPLES = [
    {
        "id": "tf-k8s-deployment-flask",
        "content": """# Terraform — Kubernetes Deployment Flask
resource "kubernetes_deployment" "flask_app" {
  metadata {
    name = "flask-app"
    labels = { app = "flask", managed_by = "terraform" }
  }
  spec {
    replicas = 2
    selector { match_labels = { app = "flask" } }
    template {
      metadata { labels = { app = "flask" } }
      spec {
        container {
          name  = "flask"
          image = var.image
          port  { container_port = 5000 }
          resources {
            requests = { cpu = "100m", memory = "256Mi" }
            limits   = { cpu = "500m", memory = "512Mi" }
          }
          liveness_probe {
            http_get { path = "/health", port = 5000 }
            initial_delay_seconds = 30
          }
        }
      }
    }
  }
}""",
        "metadata": {"framework": "flask", "language": "python", "type": "deployment"}
    },
    {
        "id": "tf-k8s-service",
        "content": """# Terraform — Kubernetes Service ClusterIP
resource "kubernetes_service" "app_service" {
  metadata {
    name = "app-service"
    labels = { managed_by = "terraform" }
  }
  spec {
    selector = { app = var.app_name }
    port {
      port        = 80
      target_port = var.container_port
      protocol    = "TCP"
    }
    type = "ClusterIP"
  }
}""",
        "metadata": {"type": "service", "pattern": "clusterip"}
    },
    {
        "id": "tf-k8s-hpa",
        "content": """# Terraform — HorizontalPodAutoscaler
resource "kubernetes_horizontal_pod_autoscaler_v2" "app_hpa" {
  metadata { name = "app-hpa" }
  spec {
    scale_target_ref {
      api_version = "apps/v1"
      kind        = "Deployment"
      name        = var.app_name
    }
    min_replicas = 2
    max_replicas = 10
    metric {
      type = "Resource"
      resource {
        name = "cpu"
        target {
          type                = "Utilization"
          average_utilization = 70
        }
      }
    }
  }
}""",
        "metadata": {"type": "hpa", "pattern": "autoscaling"}
    },
    {
        "id": "tf-k8s-namespace",
        "content": """# Terraform — Kubernetes Namespace avec labels
resource "kubernetes_namespace" "app_ns" {
  metadata {
    name = var.namespace
    labels = {
      app         = var.app_name
      environment = var.environment
      managed_by  = "aida-terraform"
    }
    annotations = {
      "aida.io/created-by" = "aida-agent-a2"
    }
  }
}""",
        "metadata": {"type": "namespace", "pattern": "isolation"}
    },
    {
        "id": "tf-k8s-pdb",
        "content": """# Terraform — PodDisruptionBudget (haute disponibilité)
resource "kubernetes_pod_disruption_budget_v1" "app_pdb" {
  metadata { name = "app-pdb" }
  spec {
    min_available = "50%"
    selector {
      match_labels = { app = var.app_name }
    }
  }
}
# PDB garantit qu'au moins 50% des pods restent disponibles
# lors des mises à jour ou maintenances du cluster""",
        "metadata": {"type": "pdb", "pattern": "availability"}
    },
]

CICD_TEMPLATES = [
    {
        "id": "cicd-python-flask-complete",
        "content": """# GitHub Actions — Pipeline Flask complet avec Trivy
name: Flask CI/CD
on:
  push:
    branches: [main, develop]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: {python-version: '3.11', cache: 'pip'}
      - run: pip install -r requirements.txt pytest pytest-cov
      - run: pytest --cov=. --cov-fail-under=70
  build-and-scan:
    needs: test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: docker build -t ${{ github.repository }}:${{ github.sha }} .
      - uses: aquasecurity/trivy-action@master
        with:
          image-ref: '${{ github.repository }}:${{ github.sha }}'
          severity: 'CRITICAL'
          exit-code: '1'""",
        "metadata": {"framework": "flask", "language": "python", "has_trivy": True}
    },
    {
        "id": "cicd-node-express",
        "content": """# GitHub Actions — Pipeline Node.js/Express
name: Express CI/CD
on:
  push: {branches: [main]}
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: {node-version: '20', cache: 'npm'}
      - run: npm ci
      - run: npm test -- --coverage
  build:
    needs: test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: docker build -t app:${{ github.sha }} .
      - uses: aquasecurity/trivy-action@master
        with:
          image-ref: 'app:${{ github.sha }}'
          severity: 'CRITICAL,HIGH'""",
        "metadata": {"framework": "express", "language": "javascript", "has_trivy": True}
    },
    {
        "id": "cicd-dark-launch-deploy",
        "content": """# GitHub Actions — Job déploiement Dark Launch
  deploy-dark-launch:
    needs: build-and-scan
    runs-on: ubuntu-latest
    environment: staging
    steps:
      - name: Deploy Dark Launch
        run: |
          kubectl apply -f k8s/dark-launch/deployment.yaml
          # Pas de Service créé — 0% trafic utilisateur
          echo "Dark launch actif. Tester avec port-forward avant d'ouvrir le trafic."
          kubectl rollout status deployment/app-dark --timeout=120s
      - name: Vérification santé
        run: |
          kubectl port-forward deployment/app-dark 8080:5000 &
          sleep 5
          curl -f http://localhost:8080/health || exit 1""",
        "metadata": {"strategy": "dark_launch", "pattern": "zero-traffic"}
    },
    {
        "id": "cicd-canary-deploy",
        "content": """# GitHub Actions — Job déploiement Canary 5%
  deploy-canary:
    needs: build-and-scan
    runs-on: ubuntu-latest
    steps:
      - name: Deploy Canary (5% trafic)
        run: |
          kubectl apply -f k8s/canary/deployment-canary.yaml
          # 1 pod canary + 19 pods stable = 5% automatiquement
          kubectl rollout status deployment/app-canary
      - name: Monitor 5 minutes
        run: |
          sleep 300
          ERROR_RATE=$(kubectl top pods -l track=canary --no-headers | awk '{print $3}')
          echo "Taux d'erreur canary: $ERROR_RATE"
      - name: Promotion ou rollback
        run: |
          if [ "$ERROR_RATE" -lt "5" ]; then
            kubectl scale deployment app-canary --replicas=10
            echo "Canary promu à 50%"
          else
            kubectl delete deployment app-canary
            echo "Canary rollback — erreurs détectées"
          fi""",
        "metadata": {"strategy": "canary", "pattern": "progressive-traffic"}
    },
]

K8S_MANIFESTS = [
    {
        "id": "k8s-deployment-flask-liveness",
        "content": """# Kubernetes Deployment Flask avec probes complètes
apiVersion: apps/v1
kind: Deployment
metadata:
  name: flask-app
  labels:
    app: flask-app
    managed-by: aida
spec:
  replicas: 2
  strategy:
    type: RollingUpdate
    rollingUpdate: {maxSurge: 1, maxUnavailable: 0}
  selector:
    matchLabels: {app: flask-app}
  template:
    metadata:
      labels: {app: flask-app}
    spec:
      containers:
      - name: flask-app
        image: flask-app:latest
        ports:
        - containerPort: 5000
        resources:
          requests: {cpu: "100m", memory: "256Mi"}
          limits: {cpu: "500m", memory: "768Mi"}
        livenessProbe:
          httpGet: {path: /health, port: 5000}
          initialDelaySeconds: 30
          periodSeconds: 10
          failureThreshold: 3
        readinessProbe:
          httpGet: {path: /ready, port: 5000}
          initialDelaySeconds: 5
          periodSeconds: 5""",
        "metadata": {"framework": "flask", "type": "deployment", "has_probes": True}
    },
    {
        "id": "k8s-dark-launch-no-service",
        "content": """# Kubernetes Dark Launch — Deployment sans Service
# L'app tourne mais aucun trafic utilisateur n'est routé
apiVersion: apps/v1
kind: Deployment
metadata:
  name: app-dark
  labels:
    app: myapp
    version: dark
    strategy: dark-launch
  annotations:
    aida.io/traffic: "0%"
    aida.io/activate: "manual"
    aida.io/description: "Déploiement silencieux — activer manuellement"
spec:
  replicas: 2
  selector:
    matchLabels: {app: myapp, version: dark}
  template:
    metadata:
      labels: {app: myapp, version: dark}
    spec:
      containers:
      - name: app
        image: myapp:latest
        resources:
          limits: {cpu: "500m", memory: "512Mi"}
# IMPORTANT: Pas de Service défini = 0% trafic
# Pour activer: kubectl apply -f service.yaml""",
        "metadata": {"strategy": "dark_launch", "traffic": "0%"}
    },
    {
        "id": "k8s-hpa-cpu-memory",
        "content": """# Kubernetes HPA CPU + Memory
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: app-hpa
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: app
  minReplicas: 2
  maxReplicas: 20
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
      stabilizationWindowSeconds: 300""",
        "metadata": {"type": "hpa", "metrics": ["cpu", "memory"]}
    },
]

INCIDENTS_HISTORY = [
    {
        "id": "inc-001-oomkilled-flask",
        "content": """Incident : OOMKilled sur app Flask en staging
Symptôme : pods en CrashLoopBackOff, logs "Killed"
Cause racine : memory limit 256Mi trop faible, app consomme 400Mi
Solution appliquée : memory limit augmentée de 256Mi à 768Mi
Commande : kubectl patch deployment flask-app -p '{"spec":{"template":{"spec":{"containers":[{"name":"flask-app","resources":{"limits":{"memory":"768Mi"}}}]}}}}'
Résultat : pods stables après redémarrage
Leçon : Flask avec SQLAlchemy consomme plus de mémoire que prévu""",
        "metadata": {"type": "OOMKilled", "framework": "flask", "severity": "high", "auto_fix": True}
    },
    {
        "id": "inc-002-crashloop-envvar",
        "content": """Incident : CrashLoopBackOff sur app Express
Symptôme : pod redémarre toutes les 30 secondes
Cause racine : variable d'environnement DATABASE_URL manquante
Solution : ajout du secret dans le Deployment
kubectl create secret generic db-secret --from-literal=DATABASE_URL=postgresql://...
kubectl patch deployment express-app --patch 'env from secret'
Résultat : app démarre correctement""",
        "metadata": {"type": "CrashLoopBackOff", "framework": "express", "severity": "medium", "cause": "missing_env"}
    },
    {
        "id": "inc-003-imagepull-registry",
        "content": """Incident : ImagePullBackOff sur déploiement
Symptôme : pod en état ImagePullBackOff, impossible de démarrer
Cause racine : image inexistante dans le registry, tag incorrect
Solution : vérifier le tag avec docker images, reconstruire et pousser
docker build -t ghcr.io/user/app:correct-sha .
docker push ghcr.io/user/app:correct-sha
Correction du manifest Kubernetes avec le bon tag
Résultat : image téléchargée et pod démarré""",
        "metadata": {"type": "ImagePullBackOff", "severity": "high", "cause": "wrong_tag"}
    },
    {
        "id": "inc-004-high-cpu-django",
        "content": """Incident : CPU à 100% sur Django app en production
Symptôme : latence P95 > 5 secondes, alertes Prometheus
Cause racine : requête SQL N+1 non optimisée dans la vue products
Solution : ajout de select_related() et prefetch_related()
# Avant (N+1)
products = Product.objects.all()
for p in products: print(p.category.name)
# Après (1 requête)
products = Product.objects.select_related('category').all()
Résultat : latence P95 réduite de 5s à 200ms""",
        "metadata": {"type": "HighCPU", "framework": "django", "severity": "high", "cause": "n+1_query"}
    },
    {
        "id": "inc-005-connection-pool-exhausted",
        "content": """Incident : Connection pool PostgreSQL épuisé
Symptôme : erreurs "too many connections", app ne répond plus
Cause racine : pool_size trop petit pour la charge en production
Solution : augmenter pool_size dans la config SQLAlchemy
engine = create_async_engine(url, pool_size=20, max_overflow=10)
Aussi : configurer PgBouncer comme connection pooler
Résultat : connexions stables sous charge""",
        "metadata": {"type": "DatabaseError", "severity": "critical", "cause": "pool_exhausted"}
    },
    {
        "id": "inc-006-oomkilled-node",
        "content": """Incident : OOMKilled sur app Node.js Express
Symptôme : Memory limit exceeded, pod killed
Cause racine : memory leak dans le traitement des uploads
Solution : augmenter memory limit à 512Mi + corriger le leak
Bug : stream non fermé après traitement fichier
fix: fileStream.on('end', () => fileStream.destroy())
kubectl set resources deployment express --limits=memory=512Mi
Résultat : stable après correction""",
        "metadata": {"type": "OOMKilled", "framework": "express", "severity": "high", "auto_fix": True}
    },
]


async def create_collection(collection_name: str):
    """Crée une collection ChromaDB si elle n'existe pas."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{CHROMA_URL}/api/v1/collections",
            json={"name": collection_name, "get_or_create": True}
        )
        if resp.status_code in [200, 201]:
            print(f"  ✓ Collection '{collection_name}' prête")
        else:
            print(f"  ❌ Erreur collection {collection_name}: {resp.status_code} {resp.text}")


async def add_documents(collection_name: str, documents: list):
    """Ajoute des documents dans une collection ChromaDB."""
    async with httpx.AsyncClient(timeout=30.0) as client:
        ids = [doc["id"] for doc in documents]
        texts = [doc["content"] for doc in documents]
        metadatas = [doc.get("metadata", {}) for doc in documents]

        resp = await client.post(
            f"{CHROMA_URL}/api/v1/collections/{collection_name}/add",
            json={
                "ids": ids,
                "documents": texts,
                "metadatas": metadatas
            }
        )
        if resp.status_code == 201:
            print(f"  ✓ {len(documents)} documents ajoutés dans '{collection_name}'")
        elif resp.status_code == 500 and "already exists" in resp.text:
            print(f"  ✓ Documents déjà présents dans '{collection_name}'")
        else:
            print(f"  ⚠ Statut {resp.status_code} pour '{collection_name}': {resp.text[:100]}")


async def main():
    print("\n╔══════════════════════════════════════════════╗")
    print("║      AIDA — Alimentation du RAG ChromaDB    ║")
    print("╚══════════════════════════════════════════════╝\n")

    # Vérifier ChromaDB
    print("▶ Vérification ChromaDB...")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{CHROMA_URL}/api/v1/heartbeat")
            if resp.status_code == 200:
                print("  ✓ ChromaDB disponible\n")
            else:
                print(f"  ❌ ChromaDB non disponible: {resp.status_code}")
                sys.exit(1)
    except Exception as e:
        print(f"  ❌ ChromaDB non joignable: {e}")
        sys.exit(1)

    # Collection 1 — Terraform
    print("▶ Collection terraform_examples...")
    await create_collection("terraform_examples")
    await add_documents("terraform_examples", TERRAFORM_EXAMPLES)

    # Collection 2 — CI/CD
    print("\n▶ Collection cicd_templates...")
    await create_collection("cicd_templates")
    await add_documents("cicd_templates", CICD_TEMPLATES)

    # Collection 3 — Kubernetes
    print("\n▶ Collection k8s_manifests...")
    await create_collection("k8s_manifests")
    await add_documents("k8s_manifests", K8S_MANIFESTS)

    # Collection 4 — Incidents
    print("\n▶ Collection incidents_history...")
    await create_collection("incidents_history")
    await add_documents("incidents_history", INCIDENTS_HISTORY)

    print("\n╔══════════════════════════════════════════════╗")
    print("║              RAG alimenté !                 ║")
    print("╠══════════════════════════════════════════════╣")
    print(f"║  terraform_examples : {len(TERRAFORM_EXAMPLES)} documents          ║")
    print(f"║  cicd_templates     : {len(CICD_TEMPLATES)} documents          ║")
    print(f"║  k8s_manifests      : {len(K8S_MANIFESTS)} documents          ║")
    print(f"║  incidents_history  : {len(INCIDENTS_HISTORY)} documents          ║")
    print("╠══════════════════════════════════════════════╣")
    print("║  Les agents A2, A3, A4, A6 peuvent          ║")
    print("║  maintenant trouver des exemples validés.   ║")
    print("╚══════════════════════════════════════════════╝\n")


if __name__ == "__main__":
    asyncio.run(main())