"""
AIDA — Téléchargement des vraies données RAG depuis les sources officielles

Sources :
1. terraform_examples  → github.com/hashicorp/terraform-provider-kubernetes
2. cicd_templates      → github.com/actions/starter-workflows
3. k8s_manifests       → github.com/kubernetes/examples
4. incidents_history   → 30 incidents réalistes créés manuellement
"""
import httpx
import asyncio
import sys
import os

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")

HEADERS = {
    "Accept": "application/vnd.github.v3+json",
    "User-Agent": "AIDA-RAG-Fetcher"
}
if GITHUB_TOKEN:
    HEADERS["Authorization"] = f"token {GITHUB_TOKEN}"

TERRAFORM_SOURCES = [
    {
        "repo": "hashicorp/terraform-provider-kubernetes",
        "path": "examples",
        "extensions": [".tf"],
        "description": "Exemples officiels HashiCorp Kubernetes provider"
    },
    {
        "repo": "hashicorp/learn-terraform-provision-eks-cluster",
        "path": "",
        "extensions": [".tf"],
        "description": "Terraform EKS cluster officiel HashiCorp"
    },
]

CICD_SOURCES = [
    {
        "repo": "actions/starter-workflows",
        "path": "ci",
        "extensions": [".yml", ".yaml"],
        "description": "GitHub Actions starter workflows officiels"
    },
    {
        "repo": "actions/starter-workflows",
        "path": "deployments",
        "extensions": [".yml", ".yaml"],
        "description": "GitHub Actions deployment workflows"
    },
]

K8S_SOURCES = [
    {
        "repo": "kubernetes/examples",
        "path": "",
        "extensions": [".yaml", ".yml"],
        "description": "Exemples officiels Kubernetes"
    },
    {
        "repo": "kubernetes-sigs/kustomize",
        "path": "examples",
        "extensions": [".yaml", ".yml"],
        "description": "Kustomize exemples officiels"
    },
]

INCIDENTS = [
    {
        "id": "inc-001",
        "text": """Incident OOMKilled Flask staging
Symptôme: pods en CrashLoopBackOff, logs Killed
kubectl describe pod: OOMKilled, memory limit 256Mi dépassé
Cause: Flask + SQLAlchemy charge 400Mi en production
Fix: memory limit 256Mi → 768Mi
kubectl patch deployment flask-app -p '{"spec":{"template":{"spec":{"containers":[{"name":"flask-app","resources":{"limits":{"memory":"768Mi"}}}]}}}}'
Résultat: stable après redémarrage
Leçon: Flask avec ORM = minimum 512Mi""",
        "meta": {"type": "OOMKilled", "framework": "flask", "severity": "high"}
    },
    {
        "id": "inc-002",
        "text": """Incident CrashLoopBackOff Express — DATABASE_URL manquante
Symptôme: pod redémarre toutes les 30 secondes
kubectl logs --previous: Error DATABASE_URL is not defined
Cause: secret Kubernetes non créé avant déploiement
Fix: kubectl create secret generic db-secret --from-literal=DATABASE_URL=postgresql://user:pass@host/db
kubectl rollout restart deployment/express-app
Résultat: démarrage correct après injection du secret""",
        "meta": {"type": "CrashLoopBackOff", "framework": "express", "severity": "medium"}
    },
    {
        "id": "inc-003",
        "text": """Incident ImagePullBackOff — mauvais SHA dans manifest
Symptôme: pod en ImagePullBackOff, jamais démarré
kubectl describe pod: manifest unknown, tag introuvable
Cause: SHA dans le manifest Kubernetes ne correspond pas à l'image poussée
Fix: docker images | grep app pour trouver le bon SHA
kubectl set image deployment/app app=ghcr.io/user/app:correct-sha
Résultat: image téléchargée, pod démarré en 45 secondes
Leçon: utiliser digest SHA plutôt que tag latest en production""",
        "meta": {"type": "ImagePullBackOff", "severity": "high"}
    },
    {
        "id": "inc-004",
        "text": """Incident CPU 100% Django — requête SQL N+1
Symptôme: latence P95 > 5 secondes, alertes Prometheus CPU
kubectl top pods: django-app CPU 980m/1000m
Cause: requête N+1 dans vue liste produits
Fix: products = Product.objects.select_related('category').prefetch_related('tags').all()
Résultat: latence P95 réduite de 5200ms à 180ms, CPU revenu à 12%
Leçon: Django Debug Toolbar en staging détecte les N+1""",
        "meta": {"type": "HighCPU", "framework": "django", "severity": "high"}
    },
    {
        "id": "inc-005",
        "text": """Incident PostgreSQL connection pool épuisé
Symptôme: erreurs FATAL too many connections, app bloquée
Cause: pool_size=5 insuffisant pour 10 workers Gunicorn
Fix: engine = create_async_engine(url, pool_size=20, max_overflow=10, pool_timeout=30)
Installation PgBouncer comme connection pooler en amont
Résultat: connexions stables sous charge
Leçon: pool_size = nb_workers * 2 minimum""",
        "meta": {"type": "DatabaseError", "severity": "critical"}
    },
    {
        "id": "inc-006",
        "text": """Incident OOMKilled Node.js Express — memory leak upload
Symptôme: mémoire croît jusqu'à 512Mi puis pod killed
Cause: fs.createReadStream jamais fermé après upload fichier
Fix: stream.on('end', () => stream.destroy())
kubectl set resources deployment express --limits=memory=512Mi
Résultat: mémoire stable à 180Mi après correction du leak
Leçon: clinic.js pour détecter les memory leaks Node.js""",
        "meta": {"type": "OOMKilled", "framework": "express", "severity": "high"}
    },
    {
        "id": "inc-007",
        "text": """Incident readinessProbe échec — app démarre trop lentement
Symptôme: pod en Running mais trafic non routé
Cause: initialDelaySeconds=5 trop court, Django prend 25s pour démarrer
Fix: initialDelaySeconds: 5 → 45, periodSeconds: 10, failureThreshold: 5
Résultat: pod passe en Ready après 50 secondes, stable
Leçon: mesurer le temps de démarrage réel en staging avant de définir les probes""",
        "meta": {"type": "ProbeFailure", "framework": "django", "severity": "medium"}
    },
    {
        "id": "inc-008",
        "text": """Incident HPA ne scale pas — métriques CPU non disponibles
Symptôme: trafic élevé mais replicas restent à 2
kubectl describe hpa: unknown/70% pour la métrique CPU
Cause: metrics-server non installé dans le cluster Kubernetes
Fix: kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
Résultat: HPA commence à scaler après 2 minutes
Leçon: vérifier metrics-server avant tout déploiement HPA""",
        "meta": {"type": "ScalingFailure", "severity": "high"}
    },
    {
        "id": "inc-009",
        "text": """Incident Trivy CRITICAL CVE bloque déploiement — Flask 2.0.1
Symptôme: pipeline CI/CD bloqué par A8 Security, CVE-2023-30861 détectée
CVSS Score: 7.5 HIGH — cookie session manipulation
Cause: Flask 2.0.1 vulnérable, fix disponible dans Flask 2.3.2
Fix: mise à jour requirements.txt Flask==2.3.2, rebuild image Docker
Résultat: déploiement autorisé après correction
Leçon: maintenir les dépendances à jour, activer Dependabot""",
        "meta": {"type": "SecurityCVE", "framework": "flask", "severity": "critical"}
    },
    {
        "id": "inc-010",
        "text": """Incident Deployment bloqué — OPA policy violation
Symptôme: kubectl apply refusé par OPA Gatekeeper
Erreur: denied by policy no-latest-tag image tag latest not allowed in production
Cause: manifest utilise image:latest au lieu d'un SHA spécifique
Fix: remplacer image:latest par image@sha256:abc123
Résultat: déploiement accepté après correction du tag
Leçon: toujours utiliser des SHA en production, jamais latest""",
        "meta": {"type": "PolicyViolation", "severity": "medium"}
    },
    {
        "id": "inc-011",
        "text": """Incident FastAPI 502 Bad Gateway après déploiement
Symptôme: Nginx retourne 502 sur toutes les routes
Logs Nginx: upstream connect() failed 111 Connection refused
Cause: FastAPI écoute sur 127.0.0.1:8000 au lieu de 0.0.0.0:8000
Fix: uvicorn main:app --host 0.0.0.0 --port 8000 dans le Dockerfile CMD
Résultat: toutes les routes accessibles après correction
Leçon: toujours bind sur 0.0.0.0 dans les containers""",
        "meta": {"type": "NetworkError", "framework": "fastapi", "severity": "critical"}
    },
    {
        "id": "inc-012",
        "text": """Incident PodDisruptionBudget bloque rolling update
Symptôme: rolling update bloqué depuis 30 minutes
kubectl rollout status: Waiting for deployment to finish
Cause: PDB minAvailable=100% empêche la terminaison des anciens pods
Fix: kubectl patch pdb app-pdb -p '{"spec":{"minAvailable":"50%"}}'
Résultat: update complété en 5 minutes
Leçon: PDB minAvailable ne doit pas dépasser 50% pour permettre les updates""",
        "meta": {"type": "DeploymentBlocked", "severity": "medium"}
    },
    {
        "id": "inc-013",
        "text": """Incident Secret GitLab détecté dans code source — Bandit
Symptôme: pipeline bloqué phase SAST, Bandit détecte token hardcodé
Fichier: config.py ligne 42 GITLAB_TOKEN = glpat-xxx
Cause: développeur a hardcodé le token pendant le debug
Fix: supprimer le token du code, ajouter dans Vault
Rotation immédiate du token GitLab compromis
Résultat: pipeline PASS après correction, token révoqué""",
        "meta": {"type": "SecretLeak", "severity": "critical"}
    },
    {
        "id": "inc-014",
        "text": """Incident Kubernetes pod en Pending — insufficient CPU
Symptôme: nouveaux pods restent en Pending lors du scale-out
kubectl describe pod: 0/3 nodes are available insufficient cpu
Cause: requests CPU trop élevées 2000m, cluster saturé
Fix: réduire requests de 2000m à 200m, limits de 4000m à 1000m
Résultat: pods schedulés en 30 secondes
Leçon: requests = utilisation normale, limits = pic maximum""",
        "meta": {"type": "SchedulingFailure", "severity": "high"}
    },
    {
        "id": "inc-015",
        "text": """Incident Canary deployment error rate 15% détecté
Symptôme: canary pod génère 15% d'erreurs HTTP 500 après 2 minutes
Prometheus alerte: error_rate track=canary > 0.05
Cause: nouvelle version incompatible avec schema PostgreSQL non migré
Fix: rollback canary, kubectl delete deployment app-canary
Migration base: alembic upgrade head puis redéploiement canary
Résultat: error rate revenu à 0.1%, canary promu
Leçon: toujours vérifier les migrations DB avant déploiement canary""",
        "meta": {"type": "CanaryFailure", "framework": "flask", "severity": "high"}
    },
    {
        "id": "inc-016",
        "text": """Incident Falco alerte post-déploiement — shell spawned in container
Symptôme: alerte Falco critique 10 minutes après déploiement production
Rule triggered: Terminal shell in container
Cause: image Docker compromise, backdoor dans la dépendance numpy
Fix: rollback immédiat, rebuild avec numpy 1.26.0, nouveau scan Trivy
Résultat: alerte Falco disparue après rollback
Leçon: Falco détecte les comportements post-déploiement que Trivy ne voit pas""",
        "meta": {"type": "RuntimeSecurity", "severity": "critical"}
    },
    {
        "id": "inc-017",
        "text": """Incident Nginx ingress 413 Request Entity Too Large
Symptôme: uploads fichiers > 1MB échouent avec 413
Logs Nginx: client intended to send too large body
Cause: annotation proxy-body-size non configurée sur l'ingress
Fix: kubectl annotate ingress app-ingress nginx.ingress.kubernetes.io/proxy-body-size=50m
Résultat: uploads jusqu'à 50MB fonctionnent
Leçon: toujours configurer proxy-body-size pour les apps avec upload""",
        "meta": {"type": "ConfigurationError", "severity": "medium"}
    },
    {
        "id": "inc-018",
        "text": """Incident Django ALLOWED_HOSTS 400 Bad Request en production
Symptôme: toutes les requêtes retournent 400 après déploiement production
Django logs: Invalid HTTP_HOST header DisallowedHost
Cause: ALLOWED_HOSTS=['localhost'] dans les settings, pas le domaine prod
Fix: ALLOWED_HOSTS=['localhost', 'api.myapp.com'] via variable d'environnement
Résultat: toutes les requêtes passent
Leçon: configurer ALLOWED_HOSTS via variable d'environnement""",
        "meta": {"type": "ConfigurationError", "framework": "django", "severity": "high"}
    },
    {
        "id": "inc-019",
        "text": """Incident Redis connection refused après restart container
Symptôme: app retourne 500 sur toutes les routes nécessitant le cache
Logs: redis.exceptions.ConnectionRefusedError localhost:6379
Cause: app se connecte à localhost:6379 au lieu du service Redis Kubernetes
Fix: REDIS_URL=redis://redis-service:6379 dans les variables d'environnement
Résultat: connexion Redis rétablie
Leçon: dans Kubernetes, les services s'adressent par nom DNS""",
        "meta": {"type": "NetworkError", "severity": "high"}
    },
    {
        "id": "inc-020",
        "text": """Incident Blue-Green switch ancienne version toujours servie
Symptôme: après switch Blue-Green, utilisateurs voient toujours l'ancienne version
kubectl get service: selector pointe encore vers blue, pas green
Fix: kubectl patch service app-svc -p '{"spec":{"selector":{"version":"green"}}}'
Vérifier que les pods green sont Ready avant le patch
Résultat: trafic basculé vers green en 2 secondes
Leçon: vérifier le selector du Service APRÈS le patch""",
        "meta": {"type": "DeploymentError", "severity": "high"}
    },
    {
        "id": "inc-021",
        "text": """Incident Flask SQLAlchemy DetachedInstanceError en production
Symptôme: erreurs 500 intermittentes en production uniquement
Logs: sqlalchemy.orm.exc.DetachedInstanceError
Cause: accès à un attribut lazy-loaded en dehors de la session SQLAlchemy
Fix: utiliser joinedload() pour les relations
users = db.query(User).options(joinedload(User.orders)).all()
Résultat: 0 erreur DetachedInstanceError depuis
Leçon: toujours utiliser eager loading pour les relations dans les APIs REST""",
        "meta": {"type": "DatabaseError", "framework": "flask", "severity": "medium"}
    },
    {
        "id": "inc-022",
        "text": """Incident Liveness probe loop — app redémarre en boucle
Symptôme: pod redémarre toutes les 3 minutes en production
Cause: endpoint /health fait une requête DB à chaque check, DB lente = timeout
Fix: endpoint /health retourne uniquement status ok sans requête DB
Créer /health/deep pour les checks avec DB non utilisé par la probe
Résultat: aucun redémarrage depuis
Leçon: liveness probe = check minimal et rapide, pas de dépendances externes""",
        "meta": {"type": "ProbeFailure", "severity": "high"}
    },
    {
        "id": "inc-023",
        "text": """Incident Terraform state lock — apply bloqué
Symptôme: terraform apply bloqué sur Acquiring state lock
Erreur: Error locking state Lock Info Operation apply
Cause: précédent apply tué brutalement, lock non libéré dans S3
Fix: terraform force-unlock LOCK_ID
Vérifier qu'aucun autre apply tourne en parallèle
Résultat: state déverrouillé, apply complété
Leçon: toujours utiliser backend S3 avec DynamoDB locking pour Terraform en équipe""",
        "meta": {"type": "TerraformError", "severity": "medium"}
    },
    {
        "id": "inc-024",
        "text": """Incident Kubernetes namespace quota dépassé
Symptôme: nouveaux pods refusés, déploiement bloqué
kubectl describe namespace: ResourceQuota exceeded pods 20/20
Cause: quota namespace trop restrictif pour la charge actuelle
Fix: kubectl patch resourcequota app-quota -p '{"spec":{"hard":{"pods":"50"}}}'
Résultat: déploiement accepté
Leçon: monitorer les quotas dans Grafana, alerter à 80% du quota""",
        "meta": {"type": "QuotaExceeded", "severity": "high"}
    },
    {
        "id": "inc-025",
        "text": """Incident Express ECONNRESET — connexions HTTP coupées aléatoirement
Symptôme: erreurs ECONNRESET intermittentes, 1% des requêtes
Cause: keep-alive timeout Kubernetes 4 minutes < keep-alive timeout Node.js 5 minutes
Fix: server.keepAliveTimeout = 60000, server.headersTimeout = 65000
Résultat: 0 ECONNRESET depuis la correction
Leçon: aligner les timeouts keep-alive Node.js sur ceux du load balancer""",
        "meta": {"type": "NetworkError", "framework": "express", "severity": "medium"}
    },
    {
        "id": "inc-026",
        "text": """Incident Dark Launch — app ne répond pas sur port-forward
Symptôme: kubectl port-forward fonctionne mais curl retourne Connection refused
Cause: app Flask écoute sur port 8000 mais containerPort déclaré 5000
Fix: corriger le containerPort dans le manifest containerPort: 8000
Résultat: port-forward fonctionnel après correction
Leçon: toujours aligner containerPort du manifest avec le port réel de l'app""",
        "meta": {"type": "ConfigurationError", "framework": "flask", "severity": "low"}
    },
    {
        "id": "inc-027",
        "text": """Incident Semgrep secret AWS dans Dockerfile
Symptôme: pipeline SAST bloqué, Semgrep détecte AWS credentials
Fichier: Dockerfile ligne 8 ENV AWS_SECRET_KEY=xxx
Cause: clé AWS hardcodée pour le build, mauvaise pratique
Fix: supprimer du Dockerfile, utiliser AWS IAM role pour le pod Kubernetes
Rotation immédiate de la clé AWS compromise
Résultat: pipeline PASS, pod utilise maintenant le ServiceAccount avec IAM role""",
        "meta": {"type": "SecretLeak", "severity": "critical"}
    },
    {
        "id": "inc-028",
        "text": """Incident HPA scale-down trop agressif — latence spike
Symptôme: après période creuse, HPA réduit à 2 replicas, trafic reprend, spike latence
Cause: stabilizationWindowSeconds=0, scale-down immédiat
Fix: behavior.scaleDown.stabilizationWindowSeconds: 300
Résultat: scale-down plus prudent, aucun spike latence depuis
Leçon: stabilizationWindowSeconds minimum 300s pour scale-down en production""",
        "meta": {"type": "ScalingFailure", "severity": "medium"}
    },
    {
        "id": "inc-029",
        "text": """Incident Django migrations en production — table locked
Symptôme: migration bloquée, app retourne 500 pendant 8 minutes
Cause: migration ALTER TABLE sur grande table 10M rows verrouille la table
Fix: utiliser django-pg-zero-downtime-migrations pour les grandes migrations
Ou migration en 3 étapes: add nullable column, populate, add NOT NULL constraint
Résultat: migration complétée sans downtime
Leçon: grandes migrations = zero-downtime strategy obligatoire en production""",
        "meta": {"type": "DatabaseError", "framework": "django", "severity": "critical"}
    },
    {
        "id": "inc-030",
        "text": """Incident Checkov IaC policy — port 22 SSH public exposé
Symptôme: pipeline A8 bloqué, Checkov détecte violation politique
Rule: CKV_K8S_9 Do not expose SSH port 22 publicly
Cause: règle SSH laissée par erreur dans le terraform de dev
Fix: supprimer la règle ingress SSH ou la restreindre à l'IP du bastion
Résultat: Checkov PASS après correction
Leçon: Checkov dans le pipeline CI empêche les mauvaises configs d'arriver en prod""",
        "meta": {"type": "IaCViolation", "severity": "high"}
    },
]


# ─────────────────────────────────────────────────────────────────────────────
# FONCTIONS GITHUB
# ─────────────────────────────────────────────────────────────────────────────

async def get_github_files(client: httpx.AsyncClient, repo: str, path: str, extensions: list) -> list:
    """Récupère récursivement les fichiers d'un repo GitHub."""
    files = []
    url = f"https://api.github.com/repos/{repo}/contents/{path}"

    try:
        resp = await client.get(url, headers=HEADERS, timeout=15.0)
        if resp.status_code == 403:
            print(f"  ⚠ Rate limit GitHub. Ajoutez GITHUB_TOKEN dans .env pour 5000 req/heure")
            return []
        if resp.status_code != 200:
            print(f"  ⚠ {repo}/{path} → {resp.status_code}")
            return []

        items = resp.json()
        if not isinstance(items, list):
            items = [items]

        for item in items:
            if item["type"] == "file":
                if any(item["name"].endswith(ext) for ext in extensions):
                    files.append({
                        "name": item["name"],
                        "path": item["path"],
                        "download_url": item.get("download_url", ""),
                        "repo": repo
                    })
            elif item["type"] == "dir" and not item["name"].startswith("."):
                sub_files = await get_github_files(client, repo, item["path"], extensions)
                files.extend(sub_files)
                await asyncio.sleep(0.3)

    except Exception as e:
        print(f"  ⚠ Erreur {repo}/{path}: {e}")

    return files


async def download_file_content(client: httpx.AsyncClient, url: str) -> str:
    """Télécharge le contenu d'un fichier."""
    try:
        resp = await client.get(url, timeout=10.0)
        if resp.status_code == 200:
            return resp.text
    except Exception:
        pass
    return ""


# ─────────────────────────────────────────────────────────────────────────────
# FONCTIONS CHROMADB v2
# ─────────────────────────────────────────────────────────────────────────────

CHROMA_BASE = "http://localhost:8001/api/v2/tenants/default_tenant/databases/default_database"


async def create_collection(client: httpx.AsyncClient, name: str) -> str:
    """
    Crée une collection ChromaDB v2 et retourne son UUID.
    URL correcte : /api/v2/tenants/default_tenant/databases/default_database/collections
    """
    try:
        # Essayer de créer
        resp = await client.post(
            f"{CHROMA_BASE}/collections",
            json={"name": name},
            timeout=10.0
        )
        if resp.status_code == 200:
            data = resp.json()
            coll_id = data.get("id", name)
            print(f"  ✓ Collection '{name}' créée (id: {coll_id[:8]}...)")
            return coll_id

        # Si elle existe déjà (409) — récupérer l'ID
        if resp.status_code == 409 or "already exists" in resp.text:
            resp2 = await client.get(
                f"{CHROMA_BASE}/collections/{name}",
                timeout=10.0
            )
            if resp2.status_code == 200:
                coll_id = resp2.json().get("id", name)
                print(f"  ✓ Collection '{name}' existante (id: {coll_id[:8]}...)")
                return coll_id

        print(f"  ⚠ Collection '{name}': {resp.status_code} — {resp.text[:80]}")
        return name

    except Exception as e:
        print(f"  ❌ Erreur collection '{name}': {e}")
        return name


async def add_batch(client: httpx.AsyncClient, collection_id: str,
                    ids: list, texts: list, metas: list) -> bool:
    """Ajoute un batch de documents en ChromaDB v2."""
    try:
        resp = await client.post(
            f"{CHROMA_BASE}/collections/{collection_id}/add",
            json={"ids": ids, "documents": texts, "metadatas": metas},
            timeout=60.0
        )
        if resp.status_code == 200:
            return True
        if resp.status_code == 409 or "already exists" in resp.text:
            return True
        print(f"  ⚠ Batch {resp.status_code}: {resp.text[:100]}")
        return False
    except Exception as e:
        print(f"  ⚠ Erreur batch: {e}")
        return False


# ─────────────────────────────────────────────────────────────────────────────
# PIPELINE PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────

async def main():
    print("\n╔══════════════════════════════════════════════════════╗")
    print("║   AIDA — Téléchargement et indexation RAG           ║")
    print("╚══════════════════════════════════════════════════════╝\n")

    async with httpx.AsyncClient() as client:

        # ── ChromaDB v2 ───────────────────────────────────────────────────
        print("▶ Connexion ChromaDB API v2...")
        try:
            resp = await client.get(
                f"{CHROMA_BASE}/collections",
                timeout=5.0
            )
            if resp.status_code == 200:
                print(f"  ✓ ChromaDB API v2 prête\n")
            else:
                print(f"  ❌ {resp.status_code}: {resp.text}")
                sys.exit(1)
        except Exception as e:
            print(f"  ❌ ChromaDB non accessible: {e}")
            sys.exit(1)

        if not GITHUB_TOKEN:
            print("⚠  Pas de GITHUB_TOKEN — rate limit 60 req/heure")
            print("   export GITHUB_TOKEN=votre_token\n")
        else:
            print(f"  ✓ GitHub token configuré\n")

        # ══════════════════════════════════════════════════════════════════
        # COLLECTION 1 — terraform_examples
        # ══════════════════════════════════════════════════════════════════
        print("▶ [1/4] terraform_examples — HashiCorp officiel...")
        tf_coll_id = await create_collection(client, "terraform_examples")

        tf_ids, tf_texts, tf_metas = [], [], []

        for source in TERRAFORM_SOURCES:
            print(f"  Scan {source['repo']}/{source['path']}...")
            files = await get_github_files(
                client, source["repo"], source["path"], source["extensions"]
            )
            print(f"  Trouvé {len(files)} fichiers .tf")

            for i, f in enumerate(files[:60]):
                content = await download_file_content(client, f["download_url"])
                if content and len(content) > 100:
                    doc_id = f"tf-{source['repo'].replace('/','_')}-{i}"
                    tf_ids.append(doc_id)
                    tf_texts.append(f"# Source: {source['repo']}/{f['path']}\n{content[:3000]}")
                    tf_metas.append({
                        "source": source["repo"],
                        "file": f["name"],
                        "path": f["path"],
                        "type": "terraform"
                    })
                    await asyncio.sleep(0.1)

        for i in range(0, len(tf_ids), 20):
            ok = await add_batch(client, tf_coll_id,
                                 tf_ids[i:i+20], tf_texts[i:i+20], tf_metas[i:i+20])
            if ok:
                print(f"  ✓ Batch {i//20+1} indexé ({len(tf_ids[i:i+20])} docs)")

        print(f"  → terraform_examples: {len(tf_ids)} documents indexés")

        # ══════════════════════════════════════════════════════════════════
        # COLLECTION 2 — cicd_templates
        # ══════════════════════════════════════════════════════════════════
        print("\n▶ [2/4] cicd_templates — GitHub Actions officiel...")
        ci_coll_id = await create_collection(client, "cicd_templates")

        ci_ids, ci_texts, ci_metas = [], [], []

        for source in CICD_SOURCES:
            print(f"  Scan {source['repo']}/{source['path']}...")
            files = await get_github_files(
                client, source["repo"], source["path"], source["extensions"]
            )
            print(f"  Trouvé {len(files)} fichiers YAML")

            for i, f in enumerate(files):
                content = await download_file_content(client, f["download_url"])
                if content and len(content) > 50:
                    doc_id = f"ci-{source['path']}-{i}"
                    ci_ids.append(doc_id)
                    ci_texts.append(f"# Source: {source['repo']}/{f['path']}\n{content[:3000]}")
                    ci_metas.append({
                        "source": source["repo"],
                        "file": f["name"],
                        "type": "github_actions"
                    })
                    await asyncio.sleep(0.1)

        for i in range(0, len(ci_ids), 20):
            ok = await add_batch(client, ci_coll_id,
                                 ci_ids[i:i+20], ci_texts[i:i+20], ci_metas[i:i+20])
            if ok:
                print(f"  ✓ Batch {i//20+1} indexé ({len(ci_ids[i:i+20])} docs)")

        print(f"  → cicd_templates: {len(ci_ids)} documents indexés")

        # ══════════════════════════════════════════════════════════════════
        # COLLECTION 3 — k8s_manifests
        # ══════════════════════════════════════════════════════════════════
        print("\n▶ [3/4] k8s_manifests — Kubernetes officiel...")
        k8s_coll_id = await create_collection(client, "k8s_manifests")

        k8s_ids, k8s_texts, k8s_metas = [], [], []

        for source in K8S_SOURCES:
            print(f"  Scan {source['repo']}/{source['path']}...")
            files = await get_github_files(
                client, source["repo"], source["path"], source["extensions"]
            )
            print(f"  Trouvé {len(files)} fichiers YAML")

            for i, f in enumerate(files[:80]):
                content = await download_file_content(client, f["download_url"])
                if content and len(content) > 50:
                    doc_id = f"k8s-{i}"
                    k8s_ids.append(doc_id)
                    k8s_texts.append(f"# Source: {source['repo']}/{f['path']}\n{content[:3000]}")
                    k8s_metas.append({
                        "source": source["repo"],
                        "file": f["name"],
                        "type": "kubernetes_manifest"
                    })
                    await asyncio.sleep(0.1)

        for i in range(0, len(k8s_ids), 20):
            ok = await add_batch(client, k8s_coll_id,
                                 k8s_ids[i:i+20], k8s_texts[i:i+20], k8s_metas[i:i+20])
            if ok:
                print(f"  ✓ Batch {i//20+1} indexé ({len(k8s_ids[i:i+20])} docs)")

        print(f"  → k8s_manifests: {len(k8s_ids)} documents indexés")

        # ══════════════════════════════════════════════════════════════════
        # COLLECTION 4 — incidents_history
        # ══════════════════════════════════════════════════════════════════
        print("\n▶ [4/4] incidents_history — 30 incidents réalistes...")
        inc_coll_id = await create_collection(client, "incidents_history")

        inc_ids = [inc["id"] for inc in INCIDENTS]
        inc_texts = [inc["text"] for inc in INCIDENTS]
        inc_metas = [inc["meta"] for inc in INCIDENTS]

        for i in range(0, len(inc_ids), 10):
            ok = await add_batch(client, inc_coll_id,
                                 inc_ids[i:i+10], inc_texts[i:i+10], inc_metas[i:i+10])
            if ok:
                print(f"  ✓ Incidents {i+1} à {min(i+10, len(inc_ids))} indexés")

        print(f"  → incidents_history: {len(INCIDENTS)} incidents indexés")

        print(f"""
╔══════════════════════════════════════════════════════╗
║                  RAG alimenté !                     ║
╠══════════════════════════════════════════════════════╣
║  terraform_examples : {len(tf_ids):3d} fichiers .tf            ║
║  cicd_templates     : {len(ci_ids):3d} pipelines YAML          ║
║  k8s_manifests      : {len(k8s_ids):3d} manifests YAML         ║
║  incidents_history  :  30 incidents réalistes       ║
╚══════════════════════════════════════════════════════╝
""")


if __name__ == "__main__":
    asyncio.run(main())