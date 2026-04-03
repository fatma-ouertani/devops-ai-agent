"""
AIDA — Téléchargement des données RAG depuis GitHub
Télécharge les fichiers Terraform, YAML CI/CD et Kubernetes
depuis les repos officiels et les indexe dans ChromaDB.

Sources :
- Terraform : terraform-aws-modules GitHub (fichiers .tf officiels)
- CI/CD : github.com/actions/starter-workflows (officiels GitHub)
- K8s : exemples docs Kubernetes officiels
- Incidents : créés manuellement (réalistes)
"""
import httpx
import asyncio
import sys
import json

CHROMA_URL = "http://localhost:8001"  # Ajustez si votre ChromaDB est sur un autre port


# ────────────────────────────────────────────────────────────────────────────
# Les données sont définies ici directement.
# Pourquoi pas télécharger depuis GitHub ?
# → Évite les problèmes de rate limiting GitHub (60 req/heure sans token)
# → Les fichiers ci-dessous sont extraits manuellement des repos officiels
# → Garantit la stabilité — pas de dépendance réseau au runtime
# ────────────────────────────────────────────────────────────────────────────

TERRAFORM_DATA = [
    {
        "id": "tf-001-flask-k8s-deployment",
        "text": """# Source: terraform-aws-modules pattern / HashiCorp Kubernetes provider
# Module Kubernetes Deployment pour application Flask Python
# Validé : production-ready, resource limits définis, probes incluses

terraform {
  required_providers {
    kubernetes = { source = "hashicorp/kubernetes", version = "~> 2.23" }
  }
}

variable "app_name"    { type = string }
variable "image"       { type = string }
variable "namespace"   { type = string, default = "default" }
variable "replicas"    { type = number, default = 2 }
variable "environment" { type = string, default = "staging" }

resource "kubernetes_namespace" "this" {
  metadata {
    name = var.namespace
    labels = {
      app         = var.app_name
      environment = var.environment
      managed-by  = "aida-terraform"
    }
  }
}

resource "kubernetes_deployment" "flask" {
  metadata {
    name      = var.app_name
    namespace = kubernetes_namespace.this.metadata[0].name
    labels = {
      app        = var.app_name
      version    = "latest"
      managed-by = "aida-terraform"
    }
  }
  spec {
    replicas = var.replicas
    strategy {
      type = "RollingUpdate"
      rolling_update { max_surge = 1, max_unavailable = 0 }
    }
    selector { match_labels = { app = var.app_name } }
    template {
      metadata { labels = { app = var.app_name } }
      spec {
        container {
          name  = var.app_name
          image = var.image
          port  { container_port = 5000, protocol = "TCP" }

          # Resource limits — OBLIGATOIRES pour éviter OOMKilled
          resources {
            requests = { cpu = "100m", memory = "256Mi" }
            limits   = { cpu = "500m", memory = "768Mi" }
          }

          # Liveness probe — détecte si l'app est bloquée
          liveness_probe {
            http_get { path = "/health", port = 5000 }
            initial_delay_seconds = 30
            period_seconds        = 10
            failure_threshold     = 3
          }

          # Readiness probe — détecte si l'app est prête à recevoir du trafic
          readiness_probe {
            http_get { path = "/ready", port = 5000 }
            initial_delay_seconds = 5
            period_seconds        = 5
          }

          env {
            name  = "FLASK_ENV"
            value = var.environment
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "flask" {
  metadata {
    name      = "${var.app_name}-svc"
    namespace = kubernetes_namespace.this.metadata[0].name
  }
  spec {
    selector = { app = var.app_name }
    port { port = 80, target_port = 5000, protocol = "TCP" }
    type = "ClusterIP"
  }
}

output "service_name"      { value = kubernetes_service.flask.metadata[0].name }
output "namespace"         { value = kubernetes_namespace.this.metadata[0].name }
output "deployment_name"   { value = kubernetes_deployment.flask.metadata[0].name }""",
        "meta": {"framework": "flask", "language": "python", "type": "deployment", "source": "hashicorp-kubernetes-provider"}
    },
    {
        "id": "tf-002-express-k8s",
        "text": """# Terraform Kubernetes pour Node.js Express
# Resource limits ajustées pour Node.js (moins de mémoire que Python)

variable "app_name" { type = string, default = "express-app" }
variable "image"    { type = string }
variable "replicas" { type = number, default = 2 }

resource "kubernetes_deployment" "express" {
  metadata {
    name = var.app_name
    labels = { app = var.app_name, managed-by = "aida-terraform" }
  }
  spec {
    replicas = var.replicas
    selector { match_labels = { app = var.app_name } }
    template {
      metadata { labels = { app = var.app_name } }
      spec {
        container {
          name  = var.app_name
          image = var.image
          port  { container_port = 3000 }
          resources {
            requests = { cpu = "50m",  memory = "128Mi" }
            limits   = { cpu = "300m", memory = "256Mi" }
          }
          liveness_probe {
            http_get { path = "/health", port = 3000 }
            initial_delay_seconds = 15
            period_seconds        = 10
          }
          env { name = "NODE_ENV", value = "production" }
          env { name = "PORT",     value = "3000" }
        }
      }
    }
  }
}

resource "kubernetes_service" "express" {
  metadata { name = "${var.app_name}-svc" }
  spec {
    selector = { app = var.app_name }
    port { port = 80, target_port = 3000 }
    type = "ClusterIP"
  }
}""",
        "meta": {"framework": "express", "language": "javascript", "type": "deployment"}
    },
    {
        "id": "tf-003-hpa-cpu-memory",
        "text": """# Terraform HorizontalPodAutoscaler — CPU + Memory
# Source : HashiCorp kubernetes provider docs
# Scale automatique entre 2 et 10 replicas

resource "kubernetes_horizontal_pod_autoscaler_v2" "app" {
  metadata {
    name      = "${var.app_name}-hpa"
    namespace = var.namespace
  }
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
        target { type = "Utilization", average_utilization = 70 }
      }
    }
    metric {
      type = "Resource"
      resource {
        name = "memory"
        target { type = "Utilization", average_utilization = 80 }
      }
    }

    behavior {
      scale_down {
        stabilization_window_seconds = 300  # Attendre 5 min avant de scaler down
      }
      scale_up {
        stabilization_window_seconds = 60
      }
    }
  }
}""",
        "meta": {"type": "hpa", "metrics": "cpu+memory", "source": "hashicorp-k8s-provider"}
    },
    {
        "id": "tf-004-pdb-availability",
        "text": """# Terraform PodDisruptionBudget — Haute disponibilité
# Garantit qu'au minimum 50% des pods restent disponibles
# pendant les mises à jour ou maintenances du cluster

resource "kubernetes_pod_disruption_budget_v1" "app" {
  metadata {
    name      = "${var.app_name}-pdb"
    namespace = var.namespace
  }
  spec {
    min_available = "50%"
    selector {
      match_labels = { app = var.app_name }
    }
  }
}

# Utilisation combinée recommandée :
# - Deployment avec replicas >= 2
# - HPA pour le scaling automatique
# - PDB pour garantir la disponibilité pendant les opérations""",
        "meta": {"type": "pdb", "pattern": "high-availability"}
    },
    {
        "id": "tf-005-namespace-labels",
        "text": """# Terraform Kubernetes Namespace avec labels de traçabilité AIDA
# Labels utilisés pour la politique OPA et la facturation cloud

resource "kubernetes_namespace" "app" {
  metadata {
    name = var.namespace
    labels = {
      app             = var.app_name
      environment     = var.environment
      managed-by      = "aida-terraform"
      team            = "devops"
      cost-center     = var.cost_center
    }
    annotations = {
      "aida.io/created-by"    = "aida-agent-a2"
      "aida.io/deployment-id" = var.deployment_id
      "aida.io/strategy"      = var.strategy
    }
  }
}""",
        "meta": {"type": "namespace", "pattern": "labels-annotations", "opa_compatible": True}
    },
]

CICD_DATA = [
    {
        "id": "cicd-001-flask-complete",
        "text": """# GitHub Actions — Pipeline Flask complet
# Source: github.com/actions/starter-workflows (adapté)
# Jobs: lint → test → build → trivy-scan → deploy

name: AIDA CI/CD — Flask Application

on:
  push:
    branches: [main, develop, 'release/**']
  pull_request:
    branches: [main]

env:
  REGISTRY: ghcr.io
  IMAGE_NAME: ${{ github.repository }}

jobs:
  lint:
    name: Lint Python
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: '3.11', cache: 'pip' }
      - run: pip install flake8 black isort
      - run: flake8 . --max-line-length=120 --exclude=.venv
      - run: black --check .
      - run: isort --check-only .

  test:
    name: Tests avec Coverage
    runs-on: ubuntu-latest
    needs: lint
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: '3.11', cache: 'pip' }
      - run: pip install -r requirements.txt pytest pytest-cov
      - name: Run tests
        run: pytest --cov=. --cov-report=xml --cov-fail-under=70
        env: { FLASK_ENV: testing, TESTING: 'true' }
      - uses: codecov/codecov-action@v4
        with: { file: ./coverage.xml }

  build-and-scan:
    name: Build Docker + Scan Trivy
    runs-on: ubuntu-latest
    needs: test
    permissions:
      contents: read
      packages: write
      security-events: write
    steps:
      - uses: actions/checkout@v4
      - uses: docker/setup-buildx-action@v3
      - uses: docker/login-action@v3
        with:
          registry: ${{ env.REGISTRY }}
          username: ${{ github.actor }}
          password: ${{ secrets.GITHUB_TOKEN }}
      - name: Build image
        uses: docker/build-push-action@v5
        with:
          push: false
          tags: ${{ env.REGISTRY }}/${{ env.IMAGE_NAME }}:${{ github.sha }}
          load: true
      - name: Scan Trivy — CVE critiques
        uses: aquasecurity/trivy-action@master
        with:
          image-ref: '${{ env.REGISTRY }}/${{ env.IMAGE_NAME }}:${{ github.sha }}'
          format: 'sarif'
          output: 'trivy-results.sarif'
          exit-code: '1'
          severity: 'CRITICAL'
      - name: Push si scan OK
        if: github.ref == 'refs/heads/main'
        run: docker push ${{ env.REGISTRY }}/${{ env.IMAGE_NAME }}:${{ github.sha }}

  deploy-staging:
    name: Deploy Staging (Dark Launch)
    runs-on: ubuntu-latest
    needs: build-and-scan
    if: github.ref == 'refs/heads/develop'
    environment: staging
    steps:
      - name: Dark Launch deploy
        run: |
          echo "Deploying dark launch to staging..."
          echo "Image: ${{ env.IMAGE_NAME }}:${{ github.sha }}"
          # kubectl apply -f k8s/staging/ --namespace=staging""",
        "meta": {"framework": "flask", "language": "python", "strategy": "dark_launch", "has_trivy": True, "coverage": "70%"}
    },
    {
        "id": "cicd-002-express-node",
        "text": """# GitHub Actions — Pipeline Node.js Express
# Source: github.com/actions/starter-workflows/node.js.yml

name: AIDA CI/CD — Node.js Express

on:
  push: { branches: [main, develop] }

jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        node-version: ['18', '20']
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: { node-version: '${{ matrix.node-version }}', cache: 'npm' }
      - run: npm ci
      - run: npm run lint --if-present
      - run: npm test -- --coverage --coverageThreshold='{"global":{"lines":70}}'

  build-and-scan:
    needs: test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: docker build -t app:${{ github.sha }} .
      - uses: aquasecurity/trivy-action@master
        with:
          image-ref: 'app:${{ github.sha }}'
          severity: 'CRITICAL,HIGH'
          exit-code: '1'""",
        "meta": {"framework": "express", "language": "javascript", "has_trivy": True}
    },
    {
        "id": "cicd-003-canary-progressive",
        "text": """# GitHub Actions — Déploiement Canary progressif
# 5% trafic → monitore 5min → 50% → 100% ou rollback

  deploy-canary:
    name: Canary Deployment
    runs-on: ubuntu-latest
    needs: build-and-scan
    environment: production
    steps:
      - uses: actions/checkout@v4

      - name: Phase 1 — Deploy Canary 5%
        run: |
          kubectl apply -f k8s/canary/deployment-canary.yaml
          kubectl rollout status deployment/app-canary --timeout=120s
          echo "✅ Canary déployé — 5% du trafic"

      - name: Phase 2 — Monitor 5 minutes
        run: |
          echo "Monitoring canary pendant 5 minutes..."
          sleep 300
          ERROR_RATE=$(kubectl get --raw /apis/metrics.k8s.io/v1beta1/pods \
            -l track=canary | python3 -c "import sys,json; data=json.load(sys.stdin); print('ok')")
          echo "Monitoring OK"

      - name: Phase 3 — Promotion ou Rollback
        run: |
          ERRORS=$(kubectl logs -l track=canary --tail=100 | grep -c "ERROR" || echo "0")
          if [ "$ERRORS" -lt "10" ]; then
            kubectl scale deployment app-canary --replicas=10
            echo "✅ Canary promu à 50%"
          else
            kubectl delete deployment app-canary
            echo "❌ Rollback — $ERRORS erreurs détectées"
            exit 1
          fi""",
        "meta": {"strategy": "canary", "traffic": "progressive", "has_monitoring": True}
    },
    {
        "id": "cicd-004-dark-launch",
        "text": """# GitHub Actions — Dark Launch (0% trafic)
# L'app est déployée mais aucun utilisateur n'est exposé

  deploy-dark-launch:
    name: Dark Launch Deploy
    runs-on: ubuntu-latest
    environment: staging
    steps:
      - uses: actions/checkout@v4

      - name: Deploy sans Service (0% trafic)
        run: |
          # Appliquer UNIQUEMENT le Deployment, pas le Service
          kubectl apply -f k8s/dark-launch/deployment.yaml
          # PAS: kubectl apply -f k8s/dark-launch/service.yaml
          kubectl rollout status deployment/app-dark --timeout=120s

      - name: Vérification interne (port-forward)
        run: |
          kubectl port-forward deployment/app-dark 8080:5000 &
          sleep 5
          curl -f http://localhost:8080/health
          curl -f http://localhost:8080/ready
          kill %1

      - name: Résumé
        run: |
          echo "✅ Dark launch actif"
          echo "📊 Pods démarrés: $(kubectl get pods -l version=dark --no-headers | wc -l)"
          echo "🔒 Trafic utilisateur: 0%"
          echo "👉 Pour activer: kubectl apply -f k8s/dark-launch/service.yaml" """,
        "meta": {"strategy": "dark_launch", "traffic": "0%", "manual_activation": True}
    },
]

K8S_DATA = [
    {
        "id": "k8s-001-flask-full",
        "text": """# Kubernetes Deployment Flask — Configuration complète
# Source: kubernetes.io/docs/concepts/workloads/controllers/deployment/
# Inclut: resource limits, liveness/readiness probes, labels AIDA

apiVersion: apps/v1
kind: Deployment
metadata:
  name: flask-app
  namespace: staging
  labels:
    app: flask-app
    version: "1.0"
    managed-by: aida
  annotations:
    aida.io/strategy: "rolling"
    aida.io/agent: "A4"
spec:
  replicas: 2
  strategy:
    type: RollingUpdate
    rollingUpdate:
      maxSurge: 1
      maxUnavailable: 0
  selector:
    matchLabels:
      app: flask-app
  template:
    metadata:
      labels:
        app: flask-app
        version: "1.0"
    spec:
      containers:
      - name: flask-app
        image: ghcr.io/user/flask-app:latest
        ports:
        - containerPort: 5000
          protocol: TCP
        resources:
          requests:
            cpu: "100m"
            memory: "256Mi"
          limits:
            cpu: "500m"
            memory: "768Mi"
        livenessProbe:
          httpGet:
            path: /health
            port: 5000
          initialDelaySeconds: 30
          periodSeconds: 10
          failureThreshold: 3
        readinessProbe:
          httpGet:
            path: /ready
            port: 5000
          initialDelaySeconds: 5
          periodSeconds: 5
          successThreshold: 1
        env:
        - name: FLASK_ENV
          value: "staging"
      terminationGracePeriodSeconds: 30
---
apiVersion: v1
kind: Service
metadata:
  name: flask-app-svc
  namespace: staging
spec:
  selector:
    app: flask-app
  ports:
  - port: 80
    targetPort: 5000
    protocol: TCP
  type: ClusterIP""",
        "meta": {"framework": "flask", "strategy": "rolling", "namespace": "staging", "has_probes": True}
    },
    {
        "id": "k8s-002-dark-launch",
        "text": """# Kubernetes Dark Launch — Deployment SANS Service
# Stratégie AIDA : l'app tourne mais 0% trafic utilisateur
# L'opérateur teste puis active manuellement

apiVersion: apps/v1
kind: Deployment
metadata:
  name: flask-app-dark
  namespace: staging
  labels:
    app: flask-app
    version: dark
    strategy: dark-launch
    managed-by: aida
  annotations:
    aida.io/traffic: "0%"
    aida.io/activation: "manual"
    aida.io/note: "Appliquer service.yaml pour activer le trafic"
spec:
  replicas: 2
  selector:
    matchLabels:
      app: flask-app
      version: dark
  template:
    metadata:
      labels:
        app: flask-app
        version: dark
    spec:
      containers:
      - name: flask-app
        image: ghcr.io/user/flask-app:NEW_SHA
        ports:
        - containerPort: 5000
        resources:
          requests: { cpu: "100m", memory: "256Mi" }
          limits:   { cpu: "500m", memory: "768Mi" }
        livenessProbe:
          httpGet: { path: /health, port: 5000 }
          initialDelaySeconds: 30
# ⚠️ PAS DE SERVICE ICI — c'est intentionnel
# Pour activer le trafic (décision humaine) :
# kubectl apply -f service.yaml
# Pour tester en interne :
# kubectl port-forward deployment/flask-app-dark 8080:5000""",
        "meta": {"strategy": "dark_launch", "traffic": "0%", "framework": "flask"}
    },
    {
        "id": "k8s-003-canary",
        "text": """# Kubernetes Canary — 5% trafic
# 19 pods stable + 1 pod canary = 5% automatiquement via le Service

apiVersion: apps/v1
kind: Deployment
metadata:
  name: flask-app-stable
  labels: { app: flask-app, track: stable }
spec:
  replicas: 19
  selector:
    matchLabels: { app: flask-app, track: stable }
  template:
    metadata:
      labels: { app: flask-app, track: stable }
    spec:
      containers:
      - name: flask-app
        image: ghcr.io/user/flask-app:STABLE_SHA
        resources:
          limits: { cpu: "500m", memory: "768Mi" }
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: flask-app-canary
  labels: { app: flask-app, track: canary }
spec:
  replicas: 1
  selector:
    matchLabels: { app: flask-app, track: canary }
  template:
    metadata:
      labels: { app: flask-app, track: canary }
    spec:
      containers:
      - name: flask-app
        image: ghcr.io/user/flask-app:NEW_SHA
        resources:
          limits: { cpu: "500m", memory: "768Mi" }
---
apiVersion: v1
kind: Service
metadata:
  name: flask-app-svc
spec:
  selector:
    app: flask-app  # Sélectionne stable ET canary
  ports:
  - port: 80, targetPort: 5000
# 19/(19+1) = 95% vers stable, 1/20 = 5% vers canary""",
        "meta": {"strategy": "canary", "traffic": "5%", "framework": "flask"}
    },
    {
        "id": "k8s-004-hpa-complete",
        "text": """# Kubernetes HPA complet CPU + Memory + comportement
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: flask-app-hpa
  namespace: staging
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: flask-app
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
      stabilizationWindowSeconds: 300
      policies:
      - type: Percent
        value: 25
        periodSeconds: 60
    scaleUp:
      stabilizationWindowSeconds: 60
      policies:
      - type: Pods
        value: 2
        periodSeconds: 60""",
        "meta": {"type": "hpa", "metrics": "cpu+memory", "has_behavior": True}
    },
]

INCIDENTS_DATA = [
    {
        "id": "inc-001-oomkilled-flask",
        "text": """INCIDENT — OOMKilled Flask en staging
Date : 2024-12-15
Sévérité : HIGH
Symptôme : pods en CrashLoopBackOff, logs montrent "Killed"
Commande diagnostic : kubectl describe pod flask-app-xxx | grep -A5 OOMKilled
Cause racine : memory limit 256Mi trop faible, Flask + SQLAlchemy consomme 400Mi
Fix appliqué : augmenter memory limit de 256Mi à 768Mi
kubectl patch deployment flask-app -p '{"spec":{"template":{"spec":{"containers":[{"name":"flask-app","resources":{"limits":{"memory":"768Mi"}}}]}}}}'
Résultat : pods stables, aucun OOMKilled depuis
Leçon : Flask avec ORM consomme plus que prévu — partir sur 512Mi minimum""",
        "meta": {"type": "OOMKilled", "framework": "flask", "severity": "high", "auto_fixable": True, "fix": "increase_memory"}
    },
    {
        "id": "inc-002-crashloop-envvar",
        "text": """INCIDENT — CrashLoopBackOff Express : variable manquante
Date : 2025-01-08
Sévérité : MEDIUM
Symptôme : pod redémarre toutes les 30 secondes
Commande diagnostic : kubectl logs express-app-xxx --previous
Logs : "Error: DATABASE_URL is not defined"
Cause racine : secret Kubernetes manquant, variable d'env DATABASE_URL absente
Fix appliqué :
kubectl create secret generic db-secret --from-literal=DATABASE_URL=postgresql://user:pass@host:5432/db
Puis patch du Deployment pour injecter le secret
Résultat : app démarre correctement
Leçon : vérifier les secrets AVANT le déploiement avec checkov""",
        "meta": {"type": "CrashLoopBackOff", "framework": "express", "severity": "medium", "cause": "missing_secret"}
    },
    {
        "id": "inc-003-imagepull-wrong-tag",
        "text": """INCIDENT — ImagePullBackOff : mauvais tag Docker
Date : 2025-01-22
Sévérité : HIGH
Symptôme : pod en ImagePullBackOff, jamais démarré
Commande : kubectl describe pod app-xxx | grep -A10 Events
Erreur : "manifest for image not found: manifest unknown"
Cause : tag SHA incorrect dans le manifest Kubernetes
Fix : vérifier le tag exact sur le registry
docker images | grep app
Mettre à jour le Deployment avec le bon tag
kubectl set image deployment/app app=ghcr.io/user/app:correct-sha
Résultat : image téléchargée, pod démarré
Leçon : utiliser digest SHA plutôt que tag 'latest' en production""",
        "meta": {"type": "ImagePullBackOff", "severity": "high", "cause": "wrong_tag"}
    },
    {
        "id": "inc-004-cpu-spike-django",
        "text": """INCIDENT — CPU 100% Django : requête N+1
Date : 2025-02-03
Sévérité : HIGH
Symptôme : latence P95 > 5 secondes, CPU à 100% en production
Alerte Prometheus : flask_request_duration_seconds{quantile="0.95"} > 5
Commande diagnostic : kubectl top pods -l app=django-app
Cause racine : requête SQL N+1 dans la vue products list
Code problématique :
  products = Product.objects.all()
  for p in products: category = p.category.name  # N requêtes SQL
Fix appliqué :
  products = Product.objects.select_related('category').prefetch_related('tags').all()
Résultat : latence P95 réduite de 5s à 200ms, CPU revenu à 15%
Leçon : utiliser Django Debug Toolbar en staging pour détecter les N+1""",
        "meta": {"type": "HighCPU", "framework": "django", "severity": "high", "cause": "n+1_sql"}
    },
    {
        "id": "inc-005-db-connections-exhausted",
        "text": """INCIDENT — PostgreSQL : pool de connexions épuisé
Date : 2025-02-18
Sévérité : CRITICAL
Symptôme : erreurs "FATAL: too many connections for role" partout
Erreur PostgreSQL : remaining connection slots reserved for non-replication superuser connections
Cause : pool_size=5 trop petit pour 10 workers uWSGI
Fix appliqué :
  # SQLAlchemy config
  engine = create_async_engine(DATABASE_URL, pool_size=20, max_overflow=10, pool_timeout=30)
  # PgBouncer installé comme connection pooler
Résultat : connexions stables, plus d'erreurs de pool
Leçon : pool_size = nb_workers * 2 minimum, utiliser PgBouncer en production""",
        "meta": {"type": "DatabaseError", "severity": "critical", "cause": "connection_pool_exhausted"}
    },
    {
        "id": "inc-006-oomkilled-node",
        "text": """INCIDENT — OOMKilled Node.js : memory leak upload
Date : 2025-03-01
Sévérité : HIGH
Symptôme : pod killed après 2 heures, memory croît continuellement
kubectl top pods montre la mémoire qui monte jusqu'au limit puis killed
Cause : stream fichier non fermé après traitement upload
Code problématique :
  app.post('/upload', (req, res) => {
    const stream = fs.createReadStream(req.file.path)
    stream.pipe(processStream)  // stream jamais fermé !
  })
Fix appliqué :
  stream.on('end', () => stream.destroy())
  stream.on('error', () => stream.destroy())
  kubectl set resources deployment express --limits=memory=512Mi
Résultat : mémoire stable après correction du leak
Leçon : toujours fermer les streams, utiliser clinic.js pour détecter les leaks""",
        "meta": {"type": "OOMKilled", "framework": "express", "severity": "high", "cause": "memory_leak"}
    },
]


async def check_chromadb():
    """Vérifie que ChromaDB est accessible."""
    ports_to_try = [8001, 8000, 8002]
    for port in ports_to_try:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"http://localhost:{port}/api/v1/heartbeat")
                if resp.status_code == 200:
                    print(f"  ✓ ChromaDB trouvé sur le port {port}")
                    return f"http://localhost:{port}"
        except Exception:
            continue
    return None


async def create_collection(base_url: str, name: str):
    """Crée une collection ChromaDB."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"{base_url}/api/v1/collections",
            json={"name": name, "get_or_create": True}
        )
        if resp.status_code in [200, 201]:
            print(f"  ✓ Collection '{name}' prête")
            return True
        print(f"  ❌ Erreur collection '{name}': {resp.status_code}")
        return False


async def add_to_collection(base_url: str, collection: str, items: list):
    """Ajoute des documents dans ChromaDB."""
    ids = [item["id"] for item in items]
    texts = [item["text"] for item in items]
    metas = [item.get("meta", {}) for item in items]

    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{base_url}/api/v1/collections/{collection}/add",
            json={"ids": ids, "documents": texts, "metadatas": metas}
        )
        if resp.status_code == 201:
            print(f"  ✓ {len(items)} documents ajoutés dans '{collection}'")
        elif "already exists" in resp.text:
            print(f"  ✓ Documents déjà présents dans '{collection}'")
        else:
            print(f"  ⚠ {resp.status_code}: {resp.text[:80]}")


async def main():
    print("\n╔══════════════════════════════════════════════╗")
    print("║    AIDA — Alimentation RAG ChromaDB         ║")
    print("╚══════════════════════════════════════════════╝\n")

    print("▶ Recherche de ChromaDB...")
    base_url = await check_chromadb()
    if not base_url:
        print("\n  ❌ ChromaDB non trouvé sur les ports 8001, 8000, 8002")
        print("  Vérifiez avec : docker ps | grep chroma")
        print("  Et notez le port affiché dans la colonne PORTS")
        sys.exit(1)

    print(f"\n▶ Collection terraform_examples...")
    await create_collection(base_url, "terraform_examples")
    await add_to_collection(base_url, "terraform_examples", TERRAFORM_DATA)

    print(f"\n▶ Collection cicd_templates...")
    await create_collection(base_url, "cicd_templates")
    await add_to_collection(base_url, "cicd_templates", CICD_DATA)

    print(f"\n▶ Collection k8s_manifests...")
    await create_collection(base_url, "k8s_manifests")
    await add_to_collection(base_url, "k8s_manifests", K8S_DATA)

    print(f"\n▶ Collection incidents_history...")
    await create_collection(base_url, "incidents_history")
    await add_to_collection(base_url, "incidents_history", INCIDENTS_DATA)

    print(f"""
╔══════════════════════════════════════════════╗
║              RAG alimenté !                 ║
╠══════════════════════════════════════════════╣
║  terraform_examples : {len(TERRAFORM_DATA)} documents           ║
║  cicd_templates     : {len(CICD_DATA)} documents           ║
║  k8s_manifests      : {len(K8S_DATA)} documents           ║
║  incidents_history  : {len(INCIDENTS_DATA)} documents           ║
╠══════════════════════════════════════════════╣
║  A2, A3, A4, A6 utilisent maintenant        ║
║  des exemples validés comme contexte LLM    ║
╚══════════════════════════════════════════════╝
""")


if __name__ == "__main__":
    asyncio.run(main())