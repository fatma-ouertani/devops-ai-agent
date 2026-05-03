"""
AIDA Knowledge Base Seeder
Injecte ~50 documents de référence dans ChromaDB.

Collections créées :
  aida_knowledge_base  — stratégies K8s, best practices, guide AIDA
  incidents_history    — patterns d'incidents avec causes + fixes kubectl

Usage :
  python -m backend.scripts.seed_knowledge_base
"""
import asyncio
import hashlib
import sys
import chromadb

CHROMA_HOST = "localhost"
CHROMA_PORT = 8001

# ── Documents : stratégies de déploiement ─────────────────────────────────────

STRATEGY_DOCS = [
    {
        "title": "Stratégie CANARY — définition et fonctionnement",
        "content": """Stratégie de déploiement CANARY — Principe et fonctionnement

La stratégie CANARY déploie progressivement une nouvelle version à un sous-ensemble d'utilisateurs,
en augmentant le pourcentage de trafic par paliers si aucune anomalie n'est détectée.

Fonctionnement étape par étape :
1. La nouvelle version est déployée sur 5% des pods (les "canaries")
2. Le monitoring surveille error_rate, latence P95, CPU, mémoire pendant 5-10 minutes
3. Si les métriques sont stables → bascule à 25%, puis 50%, puis 100%
4. Si une anomalie est détectée à n'importe quelle étape → rollback immédiat sur les 5%

Avantages :
- Test en production réelle avec impact limité (max 5% d'utilisateurs exposés au risque)
- Rollback rapide et chirurgical — seuls les pods canaries sont affectés
- Idéal pour valider les performances sous trafic réel

Inconvénients :
- Plus lent qu'un Rolling Update (plusieurs paliers nécessaires)
- Nécessite un système de routage du trafic (Istio, Nginx, AWS ALB)
- Moins adapté si l'urgence est élevée

Quand AIDA choisit CANARY :
- Score de risque entre 40 et 70/100 (risque modéré)
- Score d'urgence inférieur à 40/100 (pas de pression temporelle)
- Framework : tous frameworks web (FastAPI, Django, Express, Spring)

Exemple de commande Kubernetes :
  kubectl set image deployment/app container=app:v2
  kubectl rollout status deployment/app --timeout=300s
""",
        "metadata": {"category": "strategy", "strategy": "CANARY", "type": "explanation"},
    },
    {
        "title": "Stratégie BLUE_GREEN — définition et fonctionnement",
        "content": """Stratégie de déploiement BLUE/GREEN — Principe et fonctionnement

La stratégie Blue/Green maintient deux environnements de production identiques en parallèle.
Le basculement entre les deux est instantané via un changement de routage.

Fonctionnement :
- BLUE = environnement actuel recevant 100% du trafic de production
- GREEN = nouvel environnement avec la nouvelle version, entièrement déployé et testé
- Basculement : le load balancer redirige 100% du trafic de Blue vers Green en quelques secondes
- Rollback : si problème sur Green, on rebascule vers Blue immédiatement (2-3 secondes)

Avantages :
- Rollback instantané et sans perte de données (Blue reste intact pendant le déploiement Green)
- Zéro downtime garanti — le basculement est atomique
- Parfait pour les déploiements en urgence où la réversibilité est critique

Inconvénients :
- Coût doublé en infrastructure pendant la période de transition (deux environnements actifs)
- Plus complexe à orchestrer — nécessite de maintenir deux stacks synchronisées
- Les connexions persistantes (WebSocket, sessions longues) peuvent être coupées au basculement

Quand AIDA choisit BLUE_GREEN :
- Score d'urgence supérieur à 70/100 (déploiement en urgence, rollback critique)
- Environnement de production avec SLA strict
- Applications stateless ou capables de gérer le basculement proprement

Commandes Kubernetes pour Blue/Green :
  # Déployer Green
  kubectl apply -f deployment-green.yaml
  # Vérifier que Green est healthy
  kubectl rollout status deployment/app-green
  # Basculer le Service de Blue vers Green
  kubectl patch service app -p '{"spec":{"selector":{"version":"green"}}}'
  # Rollback si nécessaire
  kubectl patch service app -p '{"spec":{"selector":{"version":"blue"}}}'
""",
        "metadata": {"category": "strategy", "strategy": "BLUE_GREEN", "type": "explanation"},
    },
    {
        "title": "Stratégie ROLLING UPDATE — définition et fonctionnement",
        "content": """Stratégie de déploiement ROLLING UPDATE — Principe et fonctionnement

La stratégie Rolling Update remplace progressivement les pods de l'ancienne version par des pods
de la nouvelle version, en garantissant qu'un minimum de pods reste disponible à tout moment.

Fonctionnement :
- Kubernetes termine un pod de l'ancienne version et en démarre un nouveau simultanément
- Le paramètre maxSurge contrôle combien de pods supplémentaires peuvent exister (ex: 25%)
- Le paramètre maxUnavailable contrôle combien de pods peuvent être indisponibles (ex: 25%)
- Le processus continue jusqu'à ce que tous les pods soient mis à jour

Avantages :
- Aucune infrastructure supplémentaire nécessaire (contrairement à Blue/Green)
- Mise à jour continue sans interruption de service
- Stratégie par défaut Kubernetes — la plus simple à configurer

Inconvénients :
- Rollback plus lent que Blue/Green (nécessite de re-deployer l'ancienne version)
- Pendant la transition, deux versions coexistent → peut causer des problèmes de compatibilité API
- Moins adapté aux applications avec état persistant (databases, sessions)

Quand AIDA choisit ROLLING :
- Scores de risque et d'urgence équilibrés (40-60/100 chacun)
- Application stateless standard
- Pas de contrainte de rollback instantané

Configuration Kubernetes recommandée :
  strategy:
    type: RollingUpdate
    rollingUpdate:
      maxSurge: 25%
      maxUnavailable: 25%
""",
        "metadata": {"category": "strategy", "strategy": "ROLLING", "type": "explanation"},
    },
    {
        "title": "Guide de sélection de stratégie — matrice risque/urgence",
        "content": """Guide de sélection de stratégie de déploiement — Matrice décisionnelle

AIDA choisit la stratégie de déploiement selon deux scores calculés automatiquement :
- Score de RISQUE (0-100) : évalue la complexité, les dépendances, l'historique d'incidents
- Score d'URGENCE (0-100) : évalue la pression temporelle (hotfix, SLA, demande client)

Matrice de décision :

  Urgence / Risque  |  Faible (0-39)   |  Modéré (40-69)  |  Élevé (70-100)
  ------------------|------------------|------------------|------------------
  Faible (0-39)     |  ROLLING         |  CANARY          |  CANARY + review
  Modéré (40-69)    |  ROLLING         |  CANARY          |  BLUE_GREEN
  Élevé (70-100)    |  BLUE_GREEN      |  BLUE_GREEN      |  BLUE_GREEN + HITL

Règles supplémentaires appliquées par AIDA :
- Vendredi après 17h → urgence artificielle +20 (déploiements risqués en fin de semaine)
- Premier déploiement d'un framework → risque +15 (pas d'historique)
- Incident récent sur le même service → risque +25
- Score de compliance élevé → CANARY forcé (traçabilité nécessaire)
- Score d'urgence > 90 avec risque > 70 → BLUE_GREEN + approbation humaine obligatoire

Exemples concrets :
- "déploie en urgence" → urgence 85, risque standard 60 → BLUE_GREEN
- "déploie la nouvelle version" → urgence 15, risque 60 → CANARY
- "hotfix critique production" → urgence 95, risque 70 → BLUE_GREEN + HITL
""",
        "metadata": {"category": "strategy", "type": "decision_guide"},
    },
    {
        "title": "Comparaison CANARY vs BLUE_GREEN vs ROLLING — quand choisir quoi",
        "content": """Comparaison des trois stratégies de déploiement Kubernetes

CANARY vs BLUE_GREEN vs ROLLING — tableau comparatif

Critère              | ROLLING        | CANARY          | BLUE_GREEN
---------------------|----------------|-----------------|------------------
Vitesse déploiement  | Rapide         | Lent (paliers)  | Moyen
Rollback             | Lent (redeploy)| Rapide (5%)     | Instantané (2-3s)
Coût infrastructure  | Normal         | +5-10%          | +100% temporaire
Risque exposition    | 100% trafic    | 5-10% trafic    | 0% (basculement)
Complexité setup     | Faible         | Moyenne         | Élevée
Détection erreurs    | Après coup     | En temps réel   | En pre-prod
Idéal pour           | Updates mineures| Nouvelles features| Hotfix urgents

Recommandations selon le contexte projet :
- Microservices fréquemment déployés → ROLLING (rapidité, simplicité)
- Applications B2C avec beaucoup d'utilisateurs → CANARY (test progressif)
- APIs critiques avec SLA strict → BLUE_GREEN (rollback instantané)
- Migrations de base de données → BLUE_GREEN (isolation des environnements)
- Déploiements de nuit en batch → ROLLING (infra simple, supervision réduite)
""",
        "metadata": {"category": "strategy", "type": "comparison"},
    },
]

# ── Documents : incidents Kubernetes avec causes + fixes ──────────────────────

INCIDENT_DOCS = [
    {
        "title": "Incident OOMKilled — Out of Memory Killed",
        "content": """Incident Kubernetes : OOMKilled (Out of Memory Killed)

Symptôme : Le pod est terminé brutalement par le kernel Linux avec le message OOMKilled.
Le pod redémarre en boucle si restartPolicy=Always (le comportement par défaut).

Causes principales :
1. Memory limit trop bas dans le manifest Kubernetes (resources.limits.memory)
2. Memory leak dans l'application (objets non libérés, connexions non fermées)
3. Pic de trafic inattendu faisant monter la consommation mémoire
4. JVM mal configurée (heap size non limité, dépasse le container limit)

Diagnostic :
  kubectl describe pod <pod-name> | grep -A5 "OOM|Memory|Limits"
  kubectl top pod <pod-name>
  kubectl logs <pod-name> --previous

Fix immédiat (augmenter la memory limit) :
  kubectl patch deployment <deployment-name> -p '{"spec":{"template":{"spec":{"containers":[{"name":"<container>","resources":{"limits":{"memory":"1Gi"},"requests":{"memory":"512Mi"}}}]}}}}'

Fix durable (dans le manifest YAML) :
  resources:
    requests:
      memory: "512Mi"
    limits:
      memory: "1Gi"

Fix pour JVM (ajouter variable d'environnement) :
  env:
  - name: JAVA_OPTS
    value: "-Xmx800m -Xms256m"

Prévention :
- Activer le Vertical Pod Autoscaler (VPA) pour recommandations automatiques
- Configurer des alertes Grafana sur memory_usage > 80% de la limit
- Effectuer des tests de charge avant déploiement en production

Sévérité : HIGH — cause des interruptions de service si tous les pods sont OOM simultanément
""",
        "metadata": {"category": "incident", "incident_type": "OOMKilled", "auto_fixable": "true"},
    },
    {
        "title": "Incident CrashLoopBackOff — Pod en boucle de redémarrage",
        "content": """Incident Kubernetes : CrashLoopBackOff

Symptôme : Le pod démarre, crashe immédiatement, puis Kubernetes attend de plus en plus longtemps
avant de le redémarrer (backoff exponentiel : 10s, 20s, 40s, 80s, 160s, 300s max).

Causes possibles (par fréquence) :
1. Erreur de configuration — variable d'environnement manquante, Secret introuvable
2. Erreur de démarrage applicatif — exception au boot, port déjà utilisé
3. Liveness probe trop agressive — tue le pod avant qu'il ait fini de démarrer
4. Dépendance externe indisponible — base de données, cache Redis, service externe
5. OOMKilled au démarrage — memory limit trop bas pour l'initialisation
6. Image corrompue ou incompatible avec l'architecture du node

Diagnostic rapide :
  kubectl logs <pod-name> --previous     # Logs du crash précédent
  kubectl describe pod <pod-name>        # Events, dernière raison de sortie
  kubectl get events --sort-by='.lastTimestamp' | grep <pod-name>

Fixes selon la cause :
- Config manquante : kubectl edit configmap <name> ou kubectl edit secret <name>
- Liveness probe trop agressive :
    livenessProbe:
      initialDelaySeconds: 60    # Augmenter de 30 à 60s
      failureThreshold: 5        # Augmenter de 3 à 5
- Dépendance externe : vérifier la connectivité avec kubectl exec -it <pod> -- curl <service>
- Image corrompue : kubectl set image deployment/<name> container=image:previous-tag

Sévérité : HIGH — service indisponible tant que le pod crashe
""",
        "metadata": {"category": "incident", "incident_type": "CrashLoopBackOff", "auto_fixable": "false"},
    },
    {
        "title": "Incident ProbeFailure — Liveness ou Readiness probe échouent",
        "content": """Incident Kubernetes : ProbeFailure (Liveness/Readiness)

Deux types de probes Kubernetes :
- LIVENESS probe : vérifie si l'application est vivante. Si échec → Kubernetes redémarre le pod
- READINESS probe : vérifie si l'application peut recevoir du trafic. Si échec → pod retiré du Service

Symptômes :
- Liveness failure : le pod redémarre en boucle même si l'application tourne
- Readiness failure : le pod reste dans l'état "Running" mais ne reçoit aucun trafic, ENDPOINTS vides

Causes fréquentes :
1. initialDelaySeconds trop court — l'app n'a pas fini de démarrer
2. periodSeconds trop fréquent combiné à failureThreshold trop bas
3. Endpoint de santé retourne 500 à cause d'une dépendance indisponible
4. Timeout trop court — l'app répond mais plus lentement que prévu sous charge

Diagnostic :
  kubectl describe pod <name> | grep -A20 "Liveness|Readiness"
  kubectl get endpoints <service-name>   # Vérifier si le pod est dans les endpoints

Fix recommandé (timing plus permissif) :
  livenessProbe:
    httpGet:
      path: /health
      port: 8080
    initialDelaySeconds: 60
    periodSeconds: 15
    timeoutSeconds: 5
    failureThreshold: 3
  readinessProbe:
    httpGet:
      path: /ready
      port: 8080
    initialDelaySeconds: 30
    periodSeconds: 10
    timeoutSeconds: 3
    failureThreshold: 5

Sévérité : MEDIUM pour readiness, HIGH pour liveness si en boucle
""",
        "metadata": {"category": "incident", "incident_type": "ProbeFailure", "auto_fixable": "true"},
    },
    {
        "title": "Incident ImagePullBackOff — Impossible de télécharger l'image Docker",
        "content": """Incident Kubernetes : ImagePullBackOff / ErrImagePull

Symptôme : Le pod reste en état Pending ou ErrImagePull, puis ImagePullBackOff.
L'image Docker ne peut pas être téléchargée depuis le registry.

Causes :
1. Tag d'image inexistant — faute de frappe dans le tag, image pas encore pushée
2. Registry privé — credentials manquants ou expirés dans le Secret imagePullSecrets
3. Registry inaccessible — problème réseau, firewall, registry en maintenance
4. Quota de pull dépassé — Docker Hub limite les pulls anonymes (100/6h)
5. Image name incorrect — faute de frappe dans le nom du repository

Diagnostic :
  kubectl describe pod <pod-name> | grep -A5 "Events|Image"
  # Chercher : "Failed to pull image" avec le message d'erreur exact

Fix pour tag incorrect :
  kubectl set image deployment/<name> container=registry/image:correct-tag

Fix pour credentials registry privé :
  # Créer le secret d'authentification
  kubectl create secret docker-registry regcred \
    --docker-server=ghcr.io \
    --docker-username=<username> \
    --docker-password=<token>
  # Attacher au deployment
  kubectl patch deployment <name> -p '{"spec":{"template":{"spec":{"imagePullSecrets":[{"name":"regcred"}]}}}}'

Sévérité : HIGH — pod ne démarre pas du tout
""",
        "metadata": {"category": "incident", "incident_type": "ImagePullBackOff", "auto_fixable": "false"},
    },
    {
        "title": "Incident HPA ScalingFailure — Autoscaler ne peut pas scaler",
        "content": """Incident Kubernetes : HPA ScalingFailure (Horizontal Pod Autoscaler)

Symptôme : L'HPA est configuré mais ne scale pas, ou affiche l'état "Unknown" pour les métriques.
kubectl get hpa affiche TARGETS = <unknown>/80%

Causes principales :
1. metrics-server non installé — l'HPA ne peut pas récupérer les métriques CPU/mémoire
2. Resources requests non définis — l'HPA calcule le % par rapport aux requests (obligatoire)
3. Custom metrics API indisponible — Prometheus Adapter, KEDA non configuré
4. Pod en état non-ready — l'HPA ne scale pas si les pods existants sont unhealthy

Diagnostic :
  kubectl describe hpa <hpa-name>     # Voir les events et conditions
  kubectl top pods                     # Vérifier si metrics-server répond
  kubectl get apiservices | grep metrics

Fix : installer metrics-server :
  kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml

Fix : ajouter les resources requests (obligatoire pour HPA CPU) :
  resources:
    requests:
      cpu: "100m"
      memory: "128Mi"

Sévérité : MEDIUM — pas de scaling automatique, risque de surcharge
""",
        "metadata": {"category": "incident", "incident_type": "ScalingFailure", "auto_fixable": "true"},
    },
    {
        "title": "Incident PodPending — Pod bloqué en attente de scheduling",
        "content": """Incident Kubernetes : Pod reste en état Pending

Symptôme : Le pod est créé mais reste en état "Pending" indéfiniment — jamais schedulé sur un node.

Causes et fixes :

1. Ressources insuffisantes sur tous les nodes :
   kubectl describe pod <name> | grep "Insufficient"
   Fix : ajouter des nodes ou réduire les resources requests

2. Node selector ou affinity non satisfaits :
   kubectl describe pod <name> | grep "node selector|Affinity"
   Fix : corriger les labels du node ou les règles d'affinity

3. Taints non tolérés :
   kubectl describe node <node> | grep Taint
   Fix : ajouter la toleration dans le pod spec

4. PVC non bound — le PersistentVolumeClaim attend un PV disponible :
   kubectl get pvc   # Vérifier STATUS = Pending
   Fix : créer un PV compatible ou changer la StorageClass

5. Namespace en ResourceQuota dépassé :
   kubectl describe resourcequota -n <namespace>
   Fix : libérer des ressources ou augmenter le quota

Commande de diagnostic complète :
  kubectl describe pod <name>    # Section "Events" explique la raison exacte

Sévérité : HIGH — service non disponible tant que le pod est Pending
""",
        "metadata": {"category": "incident", "incident_type": "PodPending", "auto_fixable": "false"},
    },
    {
        "title": "Incident NetworkError — Erreurs réseau entre services",
        "content": """Incident Kubernetes : NetworkError (connexion refusée, timeout, DNS)

Symptôme : Un service ne peut pas communiquer avec un autre service dans le cluster.
Erreurs typiques : connection refused, no such host, context deadline exceeded.

Causes et diagnostic :

1. DNS interne Kubernetes défaillant :
   kubectl exec -it <pod> -- nslookup <service-name>
   kubectl exec -it <pod> -- nslookup <service-name>.<namespace>.svc.cluster.local
   Fix : kubectl rollout restart deployment/coredns -n kube-system

2. Service mal configuré (port ou selector incorrect) :
   kubectl get endpoints <service-name>   # Endpoints vides = selector incorrect
   kubectl describe service <name>
   Fix : corriger le selector dans le Service pour matcher les labels des pods

3. NetworkPolicy bloquant le trafic :
   kubectl get networkpolicy -n <namespace>
   Fix : ajouter une règle d'ingress/egress dans la NetworkPolicy

4. URL de connexion incorrecte dans la configuration :
   Format correct : http://<service-name>.<namespace>.svc.cluster.local:<port>
   Fix : kubectl edit configmap <name> pour corriger l'URL

5. Redis/PostgreSQL inaccessible :
   kubectl exec -it <pod> -- nc -zv <redis-service> 6379
   Fix : vérifier que le service de base de données est en cours d'exécution

Sévérité : HIGH — peut affecter toute la chaîne applicative
""",
        "metadata": {"category": "incident", "incident_type": "NetworkError", "auto_fixable": "true"},
    },
    {
        "title": "Incident DeploymentStuck — Déploiement bloqué sans progresser",
        "content": """Incident Kubernetes : Déploiement bloqué (rollout stuck)

Symptôme : kubectl rollout status affiche "Waiting for deployment to finish" depuis plus de 10 minutes.
Les anciens pods continuent à tourner, les nouveaux pods ne deviennent pas Ready.

Causes fréquentes :
1. Nouveau pod crash immédiatement (voir CrashLoopBackOff)
2. Readiness probe fail — nouveaux pods ne passent jamais Ready
3. maxUnavailable=0 et seul pod existant est le problème
4. Rollout mis en pause manuellement

Diagnostic :
  kubectl rollout status deployment/<name>
  kubectl get pods -l app=<name>          # Voir le statut de chaque pod
  kubectl describe deployment <name>      # Voir les conditions et events

Fix — forcer l'annulation du rollout :
  kubectl rollout undo deployment/<name>

Fix — si rollout en pause :
  kubectl rollout resume deployment/<name>

Fix — annuler et revenir à une révision spécifique :
  kubectl rollout history deployment/<name>
  kubectl rollout undo deployment/<name> --to-revision=2

Sévérité : HIGH — version précédente maintenue mais nouvelle version non déployée
""",
        "metadata": {"category": "incident", "incident_type": "DeploymentStuck", "auto_fixable": "false"},
    },
    {
        "title": "Incident CPUThrottling — Limitation CPU excessive",
        "content": """Incident Kubernetes : CPU Throttling

Symptôme : L'application est lente, les latences augmentent. Dans les métriques Prometheus :
container_cpu_throttled_seconds_total est élevé (>25% du temps CPU throttlé).

Cause : Le cpu limit est trop bas par rapport à ce que l'application consomme en pic.
Kubernetes limite strictement le CPU à la valeur définie dans limits.cpu.

Diagnostic :
  kubectl top pod <name>                  # CPU usage actuel
  kubectl describe pod <name> | grep cpu  # Voir requests et limits configurés

Fix — augmenter le CPU limit :
  kubectl patch deployment <name> -p '{"spec":{"template":{"spec":{"containers":[{"name":"<container>","resources":{"limits":{"cpu":"1000m"},"requests":{"cpu":"250m"}}}]}}}}'

Bonne pratique pour les ratios CPU :
  - requests : ce que l'application utilise normalement (ex: 250m)
  - limits : le maximum en pic, généralement 2-4x les requests (ex: 1000m)

Pour les applications Java/JVM :
  - La JVM utilise beaucoup de CPU au démarrage (JIT compilation)
  - Prévoir un limit > 2x les requests pour absorber les pics de compilation

Sévérité : MEDIUM — service dégradé mais non interrompu
""",
        "metadata": {"category": "incident", "incident_type": "CPUThrottling", "auto_fixable": "true"},
    },
    {
        "title": "Incident SecretNotFound — Secret Kubernetes manquant",
        "content": """Incident Kubernetes : Secret ou ConfigMap introuvable

Symptôme : Pod en CrashLoopBackOff avec erreur "secret not found" ou "configmap not found".
Le pod ne démarre pas car une variable d'environnement ou un volume ne peut pas être monté.

Diagnostic :
  kubectl describe pod <name> | grep -A5 "Error|Secret|Config"
  kubectl get secret -n <namespace>      # Lister les secrets disponibles
  kubectl get configmap -n <namespace>   # Lister les configmaps disponibles

Fix — créer le secret manquant :
  kubectl create secret generic <secret-name> \
    --from-literal=DATABASE_URL=postgresql://user:pass@host:5432/db \
    --from-literal=SECRET_KEY=mysecretkey

Fix — créer depuis un fichier .env :
  kubectl create secret generic <secret-name> --from-env-file=.env

Fix — créer un ConfigMap :
  kubectl create configmap <name> --from-literal=APP_ENV=production

Attention : ne jamais stocker de secrets dans les images Docker ou les ConfigMaps.
Utiliser Vault, AWS Secrets Manager, ou les Sealed Secrets pour les secrets sensibles.

Sévérité : HIGH — service ne démarre pas
""",
        "metadata": {"category": "incident", "incident_type": "SecretNotFound", "auto_fixable": "false"},
    },
    {
        "title": "Incident RBAC Forbidden — Permissions insuffisantes",
        "content": """Incident Kubernetes : RBAC Forbidden (403)

Symptôme : Le pod ou un processus reçoit une erreur 403 Forbidden en tentant d'accéder
à l'API Kubernetes (kubectl, operators, controllers).

Causes :
1. ServiceAccount sans Role/ClusterRole associé
2. Role existant mais RoleBinding manquant
3. Action non autorisée dans le Role (verbe manquant : get, list, watch, create, update, delete)
4. Namespace incorrect dans le RoleBinding

Diagnostic :
  kubectl auth can-i <verb> <resource> --as=system:serviceaccount:<namespace>:<sa-name>
  # Exemple : kubectl auth can-i list pods --as=system:serviceaccount:default:aida-sa

Fix — créer un Role et le lier au ServiceAccount :
  kubectl create role aida-role \
    --verb=get,list,watch,create,update \
    --resource=pods,deployments,services
  kubectl create rolebinding aida-rolebinding \
    --role=aida-role \
    --serviceaccount=default:aida-sa

Sévérité : MEDIUM à HIGH selon l'opération bloquée
""",
        "metadata": {"category": "incident", "incident_type": "RBACForbidden", "auto_fixable": "false"},
    },
    {
        "title": "Incident NodeNotReady — Node Kubernetes indisponible",
        "content": """Incident Kubernetes : Node en état NotReady

Symptôme : kubectl get nodes affiche un node en état "NotReady".
Les pods schedulés sur ce node peuvent passer en état "Unknown" ou être évincés.

Causes :
1. Kubelet arrêté ou crashé sur le node
2. Manque de ressources (disk pressure, memory pressure, PID pressure)
3. Problème réseau — node isolé du control plane
4. Node en cours de maintenance (drain manuel)

Diagnostic :
  kubectl describe node <node-name>    # Section Conditions et Events
  kubectl get pods --field-selector=spec.nodeName=<node-name>  # Pods affectés

Actions immédiates :
  # Cordonner le node (arrêter les nouveaux schedulings)
  kubectl cordon <node-name>
  # Drainer les pods du node (les déplacer ailleurs)
  kubectl drain <node-name> --ignore-daemonsets --delete-emptydir-data
  # Après réparation du node, le remettre en service
  kubectl uncordon <node-name>

Sévérité : CRITICAL si c'est le seul node, HIGH sinon
""",
        "metadata": {"category": "incident", "incident_type": "NodeNotReady", "auto_fixable": "false"},
    },
]

# ── Documents : best practices et runbooks ────────────────────────────────────

BESTPRACTICE_DOCS = [
    {
        "title": "Checklist pré-déploiement — validation avant tout déploiement",
        "content": """Checklist pré-déploiement Kubernetes — À vérifier avant tout déploiement

1. TESTS PASSÉS
   - Tests unitaires : 100% passing
   - Tests d'intégration : passing sur environnement staging
   - Tests de sécurité : SAST (Semgrep/SonarQube) sans vulnérabilité critique
   - Build Docker : image construite et pushée dans le registry

2. CONFIGURATION
   - Variables d'environnement définies dans les Secrets/ConfigMaps
   - Health check endpoints (/health, /ready) fonctionnels
   - Resources requests ET limits définis (CPU et mémoire)
   - Liveness et Readiness probes configurées avec des délais suffisants

3. ROLLBACK
   - Tag de l'image précédente noté pour rollback rapide
   - Backup de la base de données si migration incluse
   - Procédure de rollback testée et documentée

4. TIMING
   - Éviter les déploiements : vendredi 17h-23h, veilles de jours fériés
   - Éviter les déploiements pendant les pics de trafic connus
   - Préférer : mardi-jeudi matin, avec toute l'équipe disponible

5. MONITORING
   - Dashboard Grafana ouvert et prêt
   - Alertes Slack/PagerDuty actives
   - Seuils d'alerte définis (error_rate > 1%, latence P95 > 500ms)
""",
        "metadata": {"category": "best_practice", "type": "checklist", "phase": "pre_deployment"},
    },
    {
        "title": "Validation post-déploiement — vérifications après mise en production",
        "content": """Validation post-déploiement Kubernetes

Après chaque déploiement, vérifier ces points dans les 15 minutes suivantes :

ÉTAT DES PODS (immédiat, 0-2 min)
  kubectl get pods -l app=<name> -w
  — Tous les pods doivent être en état "Running" (pas CrashLoopBackOff, Pending, OOMKilled)
  kubectl rollout status deployment/<name>
  — "successfully rolled out"

MÉTRIQUES APPLICATIVES (2-10 min)
  - Error rate : doit rester < 1% (alerte si > 1%)
  - Latence P95 : doit rester comparable à l'avant-déploiement (±20%)
  - Throughput RPS : doit rester stable

LOGS APPLICATIFS (0-10 min)
  kubectl logs -l app=<name> --tail=100 --since=10m
  — Chercher : ERROR, Exception, FATAL, panic, fatal

ROLLBACK SI PROBLÈME
  Si error_rate > 5% pendant plus de 2 minutes :
    kubectl rollout undo deployment/<name>
""",
        "metadata": {"category": "best_practice", "type": "checklist", "phase": "post_deployment"},
    },
    {
        "title": "Procédure de rollback Kubernetes — étapes complètes",
        "content": """Procédure de rollback Kubernetes — Guide complet

ROLLBACK RAPIDE (< 2 minutes) — utiliser si l'application est en production et dégradée

Étape 1 : Rollback immédiat à la version précédente
  kubectl rollout undo deployment/<deployment-name>
  # Kubernetes revient automatiquement à la revision N-1

Étape 2 : Surveiller le rollback
  kubectl rollout status deployment/<name>
  kubectl get pods -w

Étape 3 : Vérifier que l'ancienne version fonctionne
  kubectl get pods -l app=<name>    # Tous Running
  curl https://api.example.com/health    # HTTP 200

ROLLBACK VERS UNE VERSION SPÉCIFIQUE
  kubectl rollout history deployment/<name>
  kubectl rollout undo deployment/<name> --to-revision=3

ROLLBACK BLUE/GREEN
  kubectl patch service <service-name> -p '{"spec":{"selector":{"version":"blue"}}}'

ROLLBACK AVEC MIGRATION DE BASE DE DONNÉES
  Si le déploiement incluait une migration de BDD, rollback applicatif ne suffit pas.
  Django : kubectl exec -it <pod> -- python manage.py migrate <app> <previous_migration>
  Alembic : kubectl exec -it <pod> -- alembic downgrade -1
""",
        "metadata": {"category": "best_practice", "type": "runbook", "phase": "rollback"},
    },
    {
        "title": "Configuration des health probes Kubernetes — guide complet",
        "content": """Configuration des Health Probes Kubernetes

Kubernetes dispose de trois types de probes pour surveiller l'état des conteneurs :

LIVENESS PROBE — "Est-ce que l'application est vivante ?"
- Si fail : Kubernetes redémarre le conteneur
- Ne pas utiliser pour les dépendances externes (Redis down ne veut pas dire que l'app est morte)
- Endpoint recommandé : /health ou /healthz — doit retourner 200 même si Redis est down

  livenessProbe:
    httpGet:
      path: /health
      port: 8080
    initialDelaySeconds: 60    # Temps de démarrage de l'app
    periodSeconds: 15          # Vérification toutes les 15s
    timeoutSeconds: 5
    failureThreshold: 3        # 3 échecs consécutifs → restart

READINESS PROBE — "L'application peut-elle recevoir du trafic ?"
- Si fail : le pod est retiré des Endpoints du Service (plus de trafic)
- Peut vérifier les dépendances (DB connectée, cache chaud)

  readinessProbe:
    httpGet:
      path: /ready
      port: 8080
    initialDelaySeconds: 30
    periodSeconds: 10
    failureThreshold: 5

STARTUP PROBE — "L'application a-t-elle fini de démarrer ?"
- Désactive liveness/readiness pendant le démarrage
- Idéal pour les applications lentes à démarrer (JVM, grandes migrations)

  startupProbe:
    httpGet:
      path: /health
      port: 8080
    failureThreshold: 30       # 30 × 10s = 5 minutes max pour démarrer
    periodSeconds: 10
""",
        "metadata": {"category": "best_practice", "type": "configuration", "topic": "health_probes"},
    },
    {
        "title": "Configuration HPA — Horizontal Pod Autoscaler",
        "content": """Horizontal Pod Autoscaler (HPA) — Configuration et bonnes pratiques

L'HPA augmente ou réduit automatiquement le nombre de pods selon les métriques définies.

PRÉREQUIS OBLIGATOIRES :
1. metrics-server installé dans le cluster
2. resources.requests.cpu défini dans le pod

CONFIGURATION MINIMALE (scale sur CPU) :
  apiVersion: autoscaling/v2
  kind: HorizontalPodAutoscaler
  metadata:
    name: app-hpa
  spec:
    scaleTargetRef:
      apiVersion: apps/v1
      kind: Deployment
      name: app
    minReplicas: 2       # Jamais en dessous de 2 pour la haute disponibilité
    maxReplicas: 10
    metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: 70    # Scale up si CPU moyen > 70%

BONNES PRATIQUES :
- minReplicas ≥ 2 en production (haute disponibilité)
- Définir un PodDisruptionBudget pour garantir la disponibilité pendant le scaling
- Tester le comportement sous charge avant la mise en production

Vérifier l'état de l'HPA :
  kubectl get hpa app-hpa
  # TARGETS doit afficher les métriques actuelles / seuil
""",
        "metadata": {"category": "best_practice", "type": "configuration", "topic": "hpa"},
    },
    {
        "title": "Règles de déploiement en production — risques et précautions",
        "content": """Règles de déploiement en production — ce qu'il ne faut jamais faire

RÈGLES ABSOLUES (NEVER DO) :

1. Ne jamais déployer le vendredi soir après 17h
   Si un problème survient, l'équipe n'est pas disponible le week-end.
   Exception : hotfix critique avec astreinte confirmée.

2. Ne jamais déployer sans tests passants
   Les bugs en production coûtent 10x plus cher à corriger.
   Vérifier : CI/CD green, tests unitaires + intégration passing.

3. Ne jamais déployer plusieurs changements simultanément
   Impossible de savoir quelle modification a causé le problème.
   Règle : un déploiement = un changement cohérent.

4. Ne jamais déployer pendant un pic de trafic
   Les erreurs pendant le déploiement sont amplifiées par le trafic.

5. Ne jamais déployer sans plan de rollback
   Les choses tournent mal. Toujours. Préparer : tag de l'image précédente, commande de rollback testée.

BONNES PRATIQUES PRO :
- Toujours déployer d'abord en staging, valider 30 minutes, puis production
- Utiliser des feature flags pour les nouvelles fonctionnalités
- Garder un changelog à jour pour faciliter les post-mortems
- Faire un bilan post-déploiement si incident : 5-Why Analysis

AIDA SCORE DE RISQUE ÉLEVÉ DANS CES CAS :
- Vendredi après 17h → +20 au score de risque
- Premier déploiement d'un framework → +15
- Incident dans les 48h → +25
- Score compliance élevé → stratégie CANARY forcée
""",
        "metadata": {"category": "best_practice", "type": "rules", "topic": "production_rules"},
    },
    {
        "title": "Resources requests et limits Kubernetes — configuration optimale",
        "content": """Resources Requests et Limits Kubernetes — Guide de configuration

DIFFÉRENCE FONDAMENTALE :
- requests : garantie minimale de ressources (utilisé pour le scheduling)
- limits : plafond maximum (CPU throttling ou OOMKilled si dépassé)

RÈGLE D'OR :
  Toujours définir les deux. Sans requests, le scheduler peut surcharger un node.
  Sans limits, un bug de fuite mémoire peut faire crasher tout le node.

RATIOS RECOMMANDÉS PAR TYPE D'APPLICATION :

Applications Python/Node.js (FastAPI, Django, Express) :
  resources:
    requests:
      cpu: "100m"        # 0.1 vCPU en base
      memory: "128Mi"    # 128MB en base
    limits:
      cpu: "500m"        # 0.5 vCPU en pic (5x requests)
      memory: "512Mi"    # 512MB en pic (4x requests)

Applications Java/Kotlin (Spring Boot) :
  resources:
    requests:
      cpu: "250m"
      memory: "512Mi"
    limits:
      cpu: "1000m"
      memory: "1Gi"

Applications Go :
  resources:
    requests:
      cpu: "50m"
      memory: "64Mi"
    limits:
      cpu: "200m"
      memory: "256Mi"

COMMANDE POUR RECOMMANDATIONS :
  kubectl top pod <name>    # Consommation réelle actuelle
  # Ajuster les requests à ~70% de la consommation moyenne observée
  # Ajuster les limits à ~150% du pic observé
""",
        "metadata": {"category": "best_practice", "type": "configuration", "topic": "resources"},
    },
    {
        "title": "Pipeline CI/CD Kubernetes — structure recommandée",
        "content": """Pipeline CI/CD Kubernetes — Structure et bonnes pratiques

STRUCTURE RECOMMANDÉE D'UN PIPELINE CI/CD :

Stage 1 : BUILD (déclenché sur chaque push)
  - Compilation et tests unitaires
  - Analyse statique de code (Semgrep, SonarQube)
  - Scan de vulnérabilités de l'image Docker (Trivy)
  - Build et push de l'image Docker avec tag unique (commit SHA)

Stage 2 : TEST (déclenché sur merge request)
  - Tests d'intégration sur environnement éphémère
  - Tests de performance (k6, JMeter)
  - Tests de sécurité dynamique (DAST)

Stage 3 : STAGING (déclenché sur merge dans main)
  - Déploiement automatique sur staging
  - Smoke tests automatiques
  - Validation manuelle par le QA

Stage 4 : PRODUCTION (déclenché manuellement ou via tag)
  - Approbation humaine obligatoire
  - Déploiement avec stratégie CANARY ou BLUE_GREEN
  - Monitoring pendant 15 minutes post-déploiement
  - Rollback automatique si métriques dégradées

EXEMPLE GitHub Actions (structure minimale) :
  on:
    push:
      branches: [main]
  jobs:
    build:
      steps:
        - uses: actions/checkout@v4
        - run: docker build -t $IMAGE:$SHA .
        - run: docker push $IMAGE:$SHA
    deploy-staging:
      needs: build
      steps:
        - run: kubectl set image deployment/app app=$IMAGE:$SHA
    deploy-prod:
      needs: deploy-staging
      environment: production    # Approval gate
""",
        "metadata": {"category": "best_practice", "type": "cicd", "topic": "pipeline"},
    },
    {
        "title": "Post-mortem d'incident — template et méthodologie 5-Why",
        "content": """Post-mortem d'incident — Méthodologie et template

Un post-mortem bien rédigé évite que le même incident se reproduise.
Principe : blame-free, focus sur les systèmes et processus, pas sur les personnes.

STRUCTURE D'UN BON POST-MORTEM :

1. RÉSUMÉ EXÉCUTIF (2-3 phrases)
   - Quoi : nature de l'incident
   - Impact : durée, utilisateurs affectés, SLA impacté
   - Résolution : comment l'incident a été résolu

2. TIMELINE DÉTAILLÉE
   - HH:MM : premier symptôme détecté
   - HH:MM : alerte déclenchée
   - HH:MM : cause racine identifiée
   - HH:MM : fix appliqué et service restauré

3. ANALYSE 5-WHY (cause racine)
   Pourquoi 1 : Le service a été indisponible → parce que le pod a crashé
   Pourquoi 2 : Le pod a crashé → parce qu'il a manqué de mémoire (OOMKilled)
   Pourquoi 3 : Mémoire insuffisante → parce que la limit était à 256Mi
   Pourquoi 4 : Limit trop basse → parce qu'elle n'avait pas été revue depuis 6 mois
   Pourquoi 5 : Pas de revue → parce qu'il n'y a pas de processus de revue des configs

4. ACTIONS CORRECTIVES
   - Action 1 : augmenter la memory limit à 1Gi (immédiat)
   - Action 2 : ajouter alerte Grafana memory > 80% (J+2)
   - Action 3 : processus de revue trimestrielle des ressources (J+30)

MÉTRIQUES DE SUIVI :
   MTTR (Mean Time To Recovery) : durée totale de l'incident
   MTTD (Mean Time To Detect) : temps entre le problème et la détection
""",
        "metadata": {"category": "best_practice", "type": "postmortem", "topic": "incident_management"},
    },
]

# ── Documents : connaissance spécifique à AIDA ────────────────────────────────

AIDA_DOCS = [
    {
        "title": "AIDA — Comment sont calculés les scores de risque et d'urgence",
        "content": """AIDA — Calcul des scores de risque et d'urgence

SCORE DE RISQUE (0-100) — Évalue la complexité et le danger du déploiement

Facteurs qui augmentent le risque :
+ 20 : Première fois que ce framework est déployé (pas d'historique)
+ 25 : Incident sur ce service dans les 48 dernières heures
+ 15 : Déploiement en vendredi soir (faible disponibilité de l'équipe)
+ 10 : Migration de base de données incluse
+ 10 : Changement d'infrastructure (nouveau namespace, nouveaux volumes)
- 10 : Déploiement identique réussi dans les 7 derniers jours (habitude établie)

SCORE D'URGENCE (0-100) — Évalue la pression temporelle

Facteurs qui augmentent l'urgence :
+ 50 : Mots-clés "urgence", "hotfix", "critique", "prod en feu"
+ 30 : Mots-clés "rapide", "vite", "immédiatement", "maintenant"
+ 20 : Mots-clés "ASAP", "prioritaire", "bloquer"
+ 20 : Heure de déploiement (18h-22h = après les heures de bureau)
+ 15 : Environnement production explicitement mentionné

DÉCISION FINALE :
Risque < 40 + Urgence < 40 → ROLLING (déploiement standard)
Risque 40-70 + Urgence < 70 → CANARY (test progressif)
Urgence > 70 OU Risque > 70 → BLUE_GREEN (rollback rapide)
Urgence > 90 ET Risque > 70 → BLUE_GREEN + approbation humaine

Exemples :
- "déploie en urgence" → urgence 80/100 → BLUE_GREEN
- "déploie la nouvelle version" → urgence 15, risque 60 → CANARY
""",
        "metadata": {"category": "aida", "type": "scoring", "topic": "decision_logic"},
    },
    {
        "title": "AIDA — Pipeline d'agents A1 à A8",
        "content": """AIDA — Pipeline complet des agents DevOps

AIDA orchestre 8 agents spécialisés en séquence pour chaque déploiement :

A0 — Orchestrateur
  Rôle : coordonne tous les agents, gère les dépendances et le DAG

A1 — Planner
  Rôle : analyse la requête, détermine la stratégie et le plan d'exécution
  LLM : qwen3:8b (raisonnement multilingue)
  Sortie : DAG des tâches, stratégie choisie, scores risque et urgence

A2 — Infrastructure
  Rôle : génère les fichiers Terraform pour l'infrastructure cloud
  LLM : qwen2.5-coder:7b (génération de code infrastructure)
  Sortie : main.tf, variables.tf, outputs.tf

A3 — CI/CD
  Rôle : génère les pipelines GitHub Actions / GitLab CI
  Sortie : .github/workflows/deploy.yml

A4 — Deployment
  Rôle : génère les manifests Kubernetes (Deployment, Service, HPA)
  Sortie : deployment.yaml, service.yaml, hpa.yaml

A5 — Monitor
  Rôle : configure le monitoring Grafana/Prometheus, surveille les métriques post-déploiement

A6 — Debug
  Rôle : analyse les incidents avec la méthode 5W, cherche dans le RAG, propose des fixes
  LLM : deepseek-r1:14b (raisonnement complexe chain-of-thought)

A7 — Feedback
  Rôle : enrichit la base de connaissances après chaque incident résolu

A8 — Security
  Rôle : scanne les vulnérabilités (Trivy), vérifie les RBAC et les secrets
""",
        "metadata": {"category": "aida", "type": "architecture", "topic": "agents"},
    },
    {
        "title": "AIDA — Mémoire épisodique et recherche sémantique",
        "content": """AIDA — Système de mémoire épisodique et recherche sémantique

AIDA dispose de deux couches de mémoire complémentaires :

MÉMOIRE ÉPISODIQUE — PostgreSQL (table aida_memory)
  Stocke chaque déploiement avec : requête, stratégie, scores, explication, résultat
  Utilisée pour : statistiques, rapports, historique structuré

MÉMOIRE SÉMANTIQUE — ChromaDB (collection aida_episodic_memory)
  Stocke les mêmes données sous forme de texte vectorisé (embeddings multilingues)
  Utilisée pour : retrouver des déploiements similaires par sens (pas par mots exacts)
  Exemple : "déploie comme pour le client Dupont" retrouve le bon déploiement
  Exemple : "on avait eu ce problème en mars" retrouve l'incident similaire

BASE DE CONNAISSANCES — ChromaDB (collections aida_knowledge_base, incidents_history)
  Contient : documentation Kubernetes, patterns d'incidents, best practices
  Enrichie automatiquement par A7 après chaque incident résolu
  Utilisée par A6 pour le RAG (Retrieval Augmented Generation)

CHAÎNAGE CONVERSATIONNEL
  Chaque question posée à AIDA dans la même session conserve le contexte
  des échanges précédents via l'historique Redis (TTL 24h).

ENRICHISSEMENT CONTINU
  Après chaque déploiement : épisode sauvegardé dans PostgreSQL + ChromaDB
  Après chaque incident résolu : pattern ajouté dans incidents_history
""",
        "metadata": {"category": "aida", "type": "memory", "topic": "architecture"},
    },
]


# ── C4 — Chunking ─────────────────────────────────────────────────────────────

def chunk_text(text: str, chunk_size: int = 400, overlap: int = 80) -> list:
    """
    Découpe un texte en chunks de ~chunk_size caractères, avec chevauchement.
    Coupe aux frontières de paragraphes (double newline) pour préserver le sens.
    """
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    if not paragraphs:
        return [text]

    chunks = []
    current_parts = []
    current_len = 0

    for para in paragraphs:
        para_len = len(para)
        if not current_parts or current_len + para_len + 2 <= chunk_size:
            current_parts.append(para)
            current_len += para_len + 2
        else:
            chunks.append("\n\n".join(current_parts))
            # Garder les derniers paragraphes qui tiennent dans l'overlap
            overlap_parts = []
            overlap_len = 0
            for p in reversed(current_parts):
                if overlap_len + len(p) + 2 <= overlap:
                    overlap_parts.insert(0, p)
                    overlap_len += len(p) + 2
                else:
                    break
            current_parts = overlap_parts + [para]
            current_len = sum(len(p) + 2 for p in current_parts)

    if current_parts:
        chunks.append("\n\n".join(current_parts))

    return chunks if chunks else [text]


# ── Seeder principal ───────────────────────────────────────────────────────────

def _doc_id(title: str, chunk_idx: int = 0) -> str:
    """ID déterministe basé sur titre + index de chunk — évite les doublons si relancé."""
    key = f"{title}__chunk{chunk_idx}"
    return "kb_" + hashlib.md5(key.encode()).hexdigest()[:16]


def reset_collections(client):
    """Supprime les collections existantes pour forcer la recréation avec le bon embedding."""
    for name in ("aida_knowledge_base", "incidents_history"):
        try:
            client.delete_collection(name=name)
            print(f"  Collection '{name}' supprimee (reset embedding model)")
        except Exception:
            pass


def seed_collection(client, collection_name: str, docs: list, label: str):
    """Injecte les documents chunkés dans une collection ChromaDB avec embedding multilingue."""
    from backend.rag.chromadb_client import get_multilingual_ef

    ef = get_multilingual_ef()
    kwargs = {
        "name": collection_name,
        "metadata": {"description": f"AIDA {label} knowledge base"},
    }
    if ef is not None:
        kwargs["embedding_function"] = ef
    coll = client.get_or_create_collection(**kwargs)

    ids, documents, metadatas = [], [], []
    total_chunks = 0

    for doc in docs:
        full_text = f"{doc['title']}\n\n{doc['content']}"
        chunks = chunk_text(full_text, chunk_size=400, overlap=80)
        total_chunks += len(chunks)

        for i, chunk in enumerate(chunks):
            doc_id = _doc_id(doc["title"], i)
            ids.append(doc_id)
            documents.append(chunk)
            meta = {k: str(v) for k, v in doc.get("metadata", {}).items()}
            meta["title"] = doc["title"]
            meta["chunk_index"] = str(i)
            meta["total_chunks"] = str(len(chunks))
            metadatas.append(meta)

    coll.upsert(ids=ids, documents=documents, metadatas=metadatas)
    print(f"  {label}: {len(docs)} docs -> {total_chunks} chunks injectes")
    return total_chunks


def main():
    print("AIDA Knowledge Base Seeder (C4 - chunking + embedding multilingue)")
    print(f"Connexion a ChromaDB sur {CHROMA_HOST}:{CHROMA_PORT}...")

    try:
        client = chromadb.HttpClient(host=CHROMA_HOST, port=CHROMA_PORT)
        client.heartbeat()
        print("ChromaDB connecte.")
    except Exception as e:
        print(f"ERREUR : ChromaDB inaccessible - {e}")
        print("Lance ChromaDB avec : docker run -p 8001:8000 chromadb/chroma")
        sys.exit(1)

    print("\nReset des collections (changement d'embedding model)...")
    reset_collections(client)

    print("\nInjection aida_knowledge_base...")
    all_docs = STRATEGY_DOCS + BESTPRACTICE_DOCS + AIDA_DOCS
    n1 = seed_collection(client, "aida_knowledge_base", all_docs, "strategies and best practices")

    print("\nInjection incidents_history...")
    n2 = seed_collection(client, "incidents_history", INCIDENT_DOCS, "incident patterns")

    print(f"\nTotal : {n1 + n2} chunks dans ChromaDB")
    print("Embedding multilingue paraphrase-multilingual-MiniLM-L12-v2 actif.")
    print("\nRequetes qui fonctionnent maintenant :")
    print("  - 'comment marche blue green ?' -> explication complete")
    print("  - 'pourquoi CANARY ?' -> matrice risque/urgence")
    print("  - 'on a un OOMKilled' -> cause racine + fix kubectl")
    print("  - 'quels sont nos incidents frequents ?' -> patterns historiques")


if __name__ == "__main__":
    main()
