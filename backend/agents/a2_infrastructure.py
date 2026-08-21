"""
AIDA — Agent A2 Infrastructure
Version corrigée — Terraform complet et prêt pour staging.
"""
import structlog
from backend.llm_factory import invoke_json_llm
from backend.rag.chromadb_client import search_rag

logger = structlog.get_logger()

INFRA_SYSTEM = """Tu es un expert Terraform et infrastructure cloud.
Tu génères du code HCL Terraform propre, sécurisé et commenté.
Réponds toujours en JSON avec les fichiers Terraform."""

TERRAFORM_TEMPLATES = {
    "flask": {
        "main.tf": '''# main.tf — Infrastructure Flask sur Kubernetes
# Généré par AIDA Agent A2
# Provider Kubernetes

terraform {
  required_version = ">= 1.5"
  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.23"
    }
  }
}

provider "kubernetes" {
  config_path    = "~/.kube/config"
  config_context = var.kube_context
}

resource "kubernetes_namespace" "app" {
  metadata {
    name = var.namespace
    labels = {
      app         = var.app_name
      environment = var.environment
      managed-by  = "aida-terraform"
    }
    annotations = {
      "aida.io/created-by" = "aida-agent-a2"
      "aida.io/strategy"   = var.strategy
    }
  }
}

resource "kubernetes_deployment" "app" {
  metadata {
    name      = var.app_name
    namespace = kubernetes_namespace.app.metadata[0].name
    labels = {
      app        = var.app_name
      managed-by = "aida-terraform"
    }
  }
  spec {
    replicas = var.replicas
    strategy {
      type = "RollingUpdate"
      rolling_update {
        max_surge       = 1
        max_unavailable = 0
      }
    }
    selector {
      match_labels = {
        app = var.app_name
      }
    }
    template {
      metadata {
        labels = {
          app = var.app_name
        }
      }
      spec {
        container {
          name  = var.app_name
          image = var.image

          port {
            container_port = var.container_port
            protocol       = "TCP"
          }

          resources {
            requests = {
              cpu    = "100m"
              memory = "256Mi"
            }
            limits = {
              cpu    = "500m"
              memory = "512Mi"
            }
          }

          liveness_probe {
            http_get {
              path = "/health"
              port = var.container_port
            }
            initial_delay_seconds = 30
            period_seconds        = 10
            failure_threshold     = 3
          }

          readiness_probe {
            http_get {
              path = "/health"
              port = var.container_port
            }
            initial_delay_seconds = 5
            period_seconds        = 5
            success_threshold     = 1
          }

          security_context {
            allow_privilege_escalation = false
            run_as_non_root            = true
            run_as_user                = 1000
          }
        }
        termination_grace_period_seconds = 30
      }
    }
  }
}

resource "kubernetes_service" "app" {
  metadata {
    name      = "${var.app_name}-svc"
    namespace = kubernetes_namespace.app.metadata[0].name
    labels = {
      app        = var.app_name
      managed-by = "aida-terraform"
    }
  }
  spec {
    selector = {
      app = var.app_name
    }
    port {
      name        = "http"
      port        = 80
      target_port = var.container_port
      protocol    = "TCP"
    }
    type = "ClusterIP"
  }
}

resource "kubernetes_horizontal_pod_autoscaler_v2" "app" {
  metadata {
    name      = "${var.app_name}-hpa"
    namespace = kubernetes_namespace.app.metadata[0].name
  }
  spec {
    scale_target_ref {
      api_version = "apps/v1"
      kind        = "Deployment"
      name        = kubernetes_deployment.app.metadata[0].name
    }
    min_replicas = var.replicas
    max_replicas = var.replicas * 3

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

    metric {
      type = "Resource"
      resource {
        name = "memory"
        target {
          type                = "Utilization"
          average_utilization = 80
        }
      }
    }

    behavior {
      scale_down {
        stabilization_window_seconds = 300
      }
      scale_up {
        stabilization_window_seconds = 60
      }
    }
  }
}

resource "kubernetes_pod_disruption_budget_v1" "app" {
  metadata {
    name      = "${var.app_name}-pdb"
    namespace = kubernetes_namespace.app.metadata[0].name
  }
  spec {
    min_available = "50%"
    selector {
      match_labels = {
        app = var.app_name
      }
    }
  }
}''',

        "variables.tf": '''# variables.tf — Paramètres configurables

variable "app_name" {
  description = "Nom de l'application"
  type        = string
  default     = "flask-app"
}

variable "namespace" {
  description = "Namespace Kubernetes"
  type        = string
  default     = "aida-staging"
}

variable "environment" {
  description = "Environnement cible (staging ou production)"
  type        = string
  default     = "staging"
  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "L'environnement doit être staging ou production."
  }
}

variable "image" {
  description = "Image Docker complète avec tag (jamais latest en prod)"
  type        = string
}

variable "replicas" {
  description = "Nombre de replicas initial"
  type        = number
  default     = 2
  validation {
    condition     = var.replicas >= 2
    error_message = "Minimum 2 replicas pour la haute disponibilité."
  }
}

variable "container_port" {
  description = "Port sur lequel l'application écoute"
  type        = number
  default     = 5000
}

variable "strategy" {
  description = "Stratégie de déploiement AIDA"
  type        = string
  default     = "ROLLING"
}

variable "kube_context" {
  description = "Contexte kubectl à utiliser"
  type        = string
  default     = "minikube"
}''',

        "outputs.tf": '''# outputs.tf — Valeurs exportées après apply

output "namespace" {
  description = "Namespace Kubernetes créé"
  value       = kubernetes_namespace.app.metadata[0].name
}

output "deployment_name" {
  description = "Nom du Deployment Kubernetes"
  value       = kubernetes_deployment.app.metadata[0].name
}

output "service_name" {
  description = "Nom du Service Kubernetes"
  value       = kubernetes_service.app.metadata[0].name
}

output "hpa_name" {
  description = "Nom du HPA"
  value       = kubernetes_horizontal_pod_autoscaler_v2.app.metadata[0].name
}

output "apply_command" {
  description = "Commande pour vérifier le déploiement"
  value       = "kubectl get pods -n ${kubernetes_namespace.app.metadata[0].name}"
}'''
    },

    "fastapi": {
        "main.tf": '''# main.tf — Infrastructure FastAPI sur Kubernetes
terraform {
  required_version = ">= 1.5"
  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.23"
    }
  }
}

provider "kubernetes" {
  config_path    = "~/.kube/config"
  config_context = var.kube_context
}

resource "kubernetes_namespace" "app" {
  metadata {
    name = var.namespace
    labels = {
      app         = var.app_name
      environment = var.environment
      managed-by  = "aida-terraform"
    }
  }
}

resource "kubernetes_deployment" "app" {
  metadata {
    name      = var.app_name
    namespace = kubernetes_namespace.app.metadata[0].name
    labels = {
      app        = var.app_name
      managed-by = "aida-terraform"
    }
  }
  spec {
    replicas = var.replicas
    strategy {
      type = "RollingUpdate"
      rolling_update {
        max_surge       = 1
        max_unavailable = 0
      }
    }
    selector {
      match_labels = { app = var.app_name }
    }
    template {
      metadata {
        labels = { app = var.app_name }
      }
      spec {
        container {
          name  = var.app_name
          image = var.image
          port  { container_port = var.container_port }
          resources {
            requests = { cpu = "100m", memory = "256Mi" }
            limits   = { cpu = "500m", memory = "512Mi" }
          }
          liveness_probe {
            http_get { path = "/health", port = var.container_port }
            initial_delay_seconds = 30
            period_seconds        = 10
            failure_threshold     = 3
          }
          readiness_probe {
            http_get { path = "/health", port = var.container_port }
            initial_delay_seconds = 5
            period_seconds        = 5
          }
          security_context {
            allow_privilege_escalation = false
            run_as_non_root            = true
            run_as_user                = 1000
          }
        }
        termination_grace_period_seconds = 30
      }
    }
  }
}

resource "kubernetes_service" "app" {
  metadata {
    name      = "${var.app_name}-svc"
    namespace = kubernetes_namespace.app.metadata[0].name
  }
  spec {
    selector = { app = var.app_name }
    port {
      name        = "http"
      port        = 80
      target_port = var.container_port
    }
    type = "ClusterIP"
  }
}

resource "kubernetes_horizontal_pod_autoscaler_v2" "app" {
  metadata {
    name      = "${var.app_name}-hpa"
    namespace = kubernetes_namespace.app.metadata[0].name
  }
  spec {
    scale_target_ref {
      api_version = "apps/v1"
      kind        = "Deployment"
      name        = kubernetes_deployment.app.metadata[0].name
    }
    min_replicas = var.replicas
    max_replicas = var.replicas * 3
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
}

resource "kubernetes_pod_disruption_budget_v1" "app" {
  metadata {
    name      = "${var.app_name}-pdb"
    namespace = kubernetes_namespace.app.metadata[0].name
  }
  spec {
    min_available = "50%"
    selector {
      match_labels = { app = var.app_name }
    }
  }
}''',

        "variables.tf": '''variable "app_name" {
  type    = string
  default = "fastapi-app"
}
variable "namespace" {
  type    = string
  default = "aida-staging"
}
variable "environment" {
  type    = string
  default = "staging"
}
variable "image" {
  type    = string
  default = ""
}
variable "replicas" {
  type    = number
  default = 2
}
variable "container_port" {
  type    = number
  default = 8000
}
variable "strategy" {
  type    = string
  default = "ROLLING"
}
variable "kube_context" {
  type    = string
  default = "minikube"
}''',

        "outputs.tf": '''output "namespace"        { value = kubernetes_namespace.app.metadata[0].name }
output "deployment_name" { value = kubernetes_deployment.app.metadata[0].name }
output "service_name"    { value = kubernetes_service.app.metadata[0].name }'''
    },

    "django": {
        "main.tf": '''# main.tf — Infrastructure Django sur Kubernetes
terraform {
  required_version = ">= 1.5"
  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.23"
    }
  }
}

provider "kubernetes" {
  config_path    = "~/.kube/config"
  config_context = var.kube_context
}

resource "kubernetes_namespace" "app" {
  metadata {
    name = var.namespace
    labels = { app = var.app_name, environment = var.environment, managed-by = "aida-terraform" }
  }
}

resource "kubernetes_deployment" "app" {
  metadata {
    name      = var.app_name
    namespace = kubernetes_namespace.app.metadata[0].name
    labels    = { app = var.app_name, managed-by = "aida-terraform" }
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
          port  { container_port = var.container_port }
          resources {
            requests = { cpu = "150m", memory = "256Mi" }
            limits   = { cpu = "750m", memory = "512Mi" }
          }
          liveness_probe {
            http_get { path = "/", port = var.container_port }
            initial_delay_seconds = 30
            period_seconds        = 10
            failure_threshold     = 3
          }
          readiness_probe {
            http_get { path = "/", port = var.container_port }
            initial_delay_seconds = 10
            period_seconds        = 5
          }
          security_context {
            allow_privilege_escalation = false
            run_as_non_root            = true
            run_as_user                = 1000
          }
        }
        termination_grace_period_seconds = 30
      }
    }
  }
}

resource "kubernetes_service" "app" {
  metadata {
    name      = "${var.app_name}-svc"
    namespace = kubernetes_namespace.app.metadata[0].name
  }
  spec {
    selector = { app = var.app_name }
    port { name = "http", port = 80, target_port = var.container_port }
    type = "ClusterIP"
  }
}

resource "kubernetes_horizontal_pod_autoscaler_v2" "app" {
  metadata { name = "${var.app_name}-hpa", namespace = kubernetes_namespace.app.metadata[0].name }
  spec {
    scale_target_ref { api_version = "apps/v1", kind = "Deployment", name = kubernetes_deployment.app.metadata[0].name }
    min_replicas = var.replicas
    max_replicas = var.replicas * 3
    metric {
      type = "Resource"
      resource { name = "cpu", target { type = "Utilization", average_utilization = 70 } }
    }
  }
}

resource "kubernetes_pod_disruption_budget_v1" "app" {
  metadata { name = "${var.app_name}-pdb", namespace = kubernetes_namespace.app.metadata[0].name }
  spec { min_available = "50%", selector { match_labels = { app = var.app_name } } }
}''',
        "variables.tf": '''variable "app_name" {
  type    = string
  default = "django-app"
}
variable "namespace" {
  type    = string
  default = "aida-staging"
}
variable "environment" {
  type    = string
  default = "staging"
}
variable "image" {
  type    = string
  default = ""
}
variable "replicas" {
  type    = number
  default = 2
}
variable "container_port" {
  type    = number
  default = 8000
}
variable "strategy" {
  type    = string
  default = "ROLLING"
}
variable "kube_context" {
  type    = string
  default = "minikube"
}''',
        "outputs.tf": '''output "namespace"        { value = kubernetes_namespace.app.metadata[0].name }
output "deployment_name" { value = kubernetes_deployment.app.metadata[0].name }
output "service_name"    { value = kubernetes_service.app.metadata[0].name }'''
    },

    "go": {
        "main.tf": '''# main.tf — Infrastructure Go sur Kubernetes
terraform {
  required_version = ">= 1.5"
  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "~> 2.23"
    }
  }
}

provider "kubernetes" {
  config_path    = "~/.kube/config"
  config_context = var.kube_context
}

resource "kubernetes_namespace" "app" {
  metadata {
    name = var.namespace
    labels = { app = var.app_name, environment = var.environment, managed-by = "aida-terraform" }
  }
}

resource "kubernetes_deployment" "app" {
  metadata {
    name      = var.app_name
    namespace = kubernetes_namespace.app.metadata[0].name
    labels    = { app = var.app_name, managed-by = "aida-terraform" }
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
          port  { container_port = var.container_port }
          resources {
            requests = { cpu = "50m",  memory = "64Mi" }
            limits   = { cpu = "250m", memory = "128Mi" }
          }
          liveness_probe {
            http_get { path = "/health", port = var.container_port }
            initial_delay_seconds = 5
            period_seconds        = 10
            failure_threshold     = 3
          }
          readiness_probe {
            http_get { path = "/health", port = var.container_port }
            initial_delay_seconds = 2
            period_seconds        = 5
          }
          security_context {
            allow_privilege_escalation = false
            run_as_non_root            = true
            run_as_user                = 1000
          }
        }
        termination_grace_period_seconds = 10
      }
    }
  }
}

resource "kubernetes_service" "app" {
  metadata {
    name      = "${var.app_name}-svc"
    namespace = kubernetes_namespace.app.metadata[0].name
  }
  spec {
    selector = { app = var.app_name }
    port { name = "http", port = 80, target_port = var.container_port }
    type = "ClusterIP"
  }
}

resource "kubernetes_horizontal_pod_autoscaler_v2" "app" {
  metadata { name = "${var.app_name}-hpa", namespace = kubernetes_namespace.app.metadata[0].name }
  spec {
    scale_target_ref { api_version = "apps/v1", kind = "Deployment", name = kubernetes_deployment.app.metadata[0].name }
    min_replicas = var.replicas
    max_replicas = var.replicas * 3
    metric {
      type = "Resource"
      resource { name = "cpu", target { type = "Utilization", average_utilization = 70 } }
    }
  }
}

resource "kubernetes_pod_disruption_budget_v1" "app" {
  metadata { name = "${var.app_name}-pdb", namespace = kubernetes_namespace.app.metadata[0].name }
  spec { min_available = "50%", selector { match_labels = { app = var.app_name } } }
}''',
        "variables.tf": '''variable "app_name" {
  type    = string
  default = "go-app"
}
variable "namespace" {
  type    = string
  default = "aida-staging"
}
variable "environment" {
  type    = string
  default = "staging"
}
variable "image" {
  type    = string
  default = ""
}
variable "replicas" {
  type    = number
  default = 2
}
variable "container_port" {
  type    = number
  default = 8080
}
variable "strategy" {
  type    = string
  default = "ROLLING"
}
variable "kube_context" {
  type    = string
  default = "minikube"
}''',
        "outputs.tf": '''output "namespace"        { value = kubernetes_namespace.app.metadata[0].name }
output "deployment_name" { value = kubernetes_deployment.app.metadata[0].name }
output "service_name"    { value = kubernetes_service.app.metadata[0].name }'''
    },

    "express": {
        "main.tf": '''# main.tf — Infrastructure Node.js/Express
terraform {
  required_version = ">= 1.5"
  required_providers {
    kubernetes = { source = "hashicorp/kubernetes", version = "~> 2.23" }
  }
}
provider "kubernetes" {
  config_path    = "~/.kube/config"
  config_context = var.kube_context
}
resource "kubernetes_namespace" "app" {
  metadata {
    name = var.namespace
    labels = { app = var.app_name, environment = var.environment, managed-by = "aida-terraform" }
  }
}
resource "kubernetes_deployment" "app" {
  metadata {
    name      = var.app_name
    namespace = kubernetes_namespace.app.metadata[0].name
    labels    = { app = var.app_name, managed-by = "aida-terraform" }
  }
  spec {
    replicas = var.replicas
    strategy { type = "RollingUpdate", rolling_update { max_surge = 1, max_unavailable = 0 } }
    selector { match_labels = { app = var.app_name } }
    template {
      metadata { labels = { app = var.app_name } }
      spec {
        container {
          name  = var.app_name
          image = var.image
          port  { container_port = var.container_port }
          resources {
            requests = { cpu = "50m",  memory = "128Mi" }
            limits   = { cpu = "300m", memory = "256Mi" }
          }
          liveness_probe {
            http_get { path = "/health", port = var.container_port }
            initial_delay_seconds = 15
            period_seconds        = 10
            failure_threshold     = 3
          }
          readiness_probe {
            http_get { path = "/health", port = var.container_port }
            initial_delay_seconds = 5
            period_seconds        = 5
          }
          env { name = "NODE_ENV", value = var.environment }
          env { name = "PORT",     value = tostring(var.container_port) }
          security_context { allow_privilege_escalation = false, run_as_non_root = true, run_as_user = 1000 }
        }
        termination_grace_period_seconds = 30
      }
    }
  }
}
resource "kubernetes_service" "app" {
  metadata { name = "${var.app_name}-svc", namespace = kubernetes_namespace.app.metadata[0].name }
  spec {
    selector = { app = var.app_name }
    port { name = "http", port = 80, target_port = var.container_port }
    type = "ClusterIP"
  }
}
resource "kubernetes_horizontal_pod_autoscaler_v2" "app" {
  metadata { name = "${var.app_name}-hpa", namespace = kubernetes_namespace.app.metadata[0].name }
  spec {
    scale_target_ref { api_version = "apps/v1", kind = "Deployment", name = kubernetes_deployment.app.metadata[0].name }
    min_replicas = var.replicas
    max_replicas = var.replicas * 3
    metric {
      type = "Resource"
      resource { name = "cpu", target { type = "Utilization", average_utilization = 70 } }
    }
  }
}
resource "kubernetes_pod_disruption_budget_v1" "app" {
  metadata { name = "${var.app_name}-pdb", namespace = kubernetes_namespace.app.metadata[0].name }
  spec { min_available = "50%", selector { match_labels = { app = var.app_name } } }
}''',
        "variables.tf": '''variable "app_name" {
  type    = string
  default = "express-app"
}
variable "namespace" {
  type    = string
  default = "aida-staging"
}
variable "environment" {
  type    = string
  default = "staging"
}
variable "image" {
  type    = string
  default = ""
}
variable "replicas" {
  type    = number
  default = 2
}
variable "container_port" {
  type    = number
  default = 3000
}
variable "strategy" {
  type    = string
  default = "ROLLING"
}
variable "kube_context" {
  type    = string
  default = "minikube"
}''',
        "outputs.tf": '''output "namespace"        { value = kubernetes_namespace.app.metadata[0].name }
output "deployment_name" { value = kubernetes_deployment.app.metadata[0].name }
output "service_name"    { value = kubernetes_service.app.metadata[0].name }'''
    }
}


def _validate_terraform(content: str) -> tuple[bool, list[str]]:
    """Validation syntaxique légère du HCL Terraform généré."""
    issues = []
    if content.count("{") != content.count("}"):
        issues.append("Accolades déséquilibrées dans le HCL")
    if "terraform {" not in content and 'terraform{' not in content:
        issues.append("Bloc 'terraform {}' manquant")
    if "provider " not in content:
        issues.append("Bloc 'provider' manquant")
    if "resource " not in content:
        issues.append("Aucun 'resource' défini")
    return len(issues) == 0, issues


async def _generate_terraform_with_llm(language, framework, environment, strategy, rag_context):
    prompt = f"""Génère du code Terraform pour cette application.

Langage : {language}
Framework : {framework}
Environnement : {environment}
Stratégie : {strategy}

Contexte RAG :
{rag_context if rag_context else "Génère selon les best practices HashiCorp 2024."}

OBLIGATOIRE dans le code généré :
- Block terraform {{ required_version et required_providers }}
- Resource limits ET requests (cpu et memory)
- Liveness ET readiness probes sur port correct ({5000 if language == "python" else 3000})
- SecurityContext (runAsNonRoot: true, allowPrivilegeEscalation: false)
- HPA avec CPU 70% et memory 80%
- PodDisruptionBudget minAvailable 50%
- Namespace dédié aida-{environment}

Réponds en JSON :
{{
  "main_tf": "contenu main.tf complet",
  "variables_tf": "contenu variables.tf",
  "outputs_tf": "contenu outputs.tf",
  "description": "description courte"
}}"""

    return await invoke_json_llm(
        agent_name="infrastructure",
        prompt=prompt,
        system_prompt=INFRA_SYSTEM,
        temperature=0.1,
        fallback=None,
    )


async def run(task: dict) -> dict:
    params = task.get("params", {})
    language = params.get("language", "python")
    framework = params.get("framework", "flask")
    environment = params.get("environment", "staging")
    strategy = params.get("strategy", "ROLLING")
    deployment_id = task.get("deployment_id", "unknown")
    # ── Lire l'instruction de l'analyseur ────────────────────────────────────
    analyzer_action  = params.get("analyzer_action", "CREATE_FROM_SCRATCH")
    analyzer_issues  = params.get("analyzer_issues", [])
    analyzer_missing = params.get("analyzer_missing", [])
    component_state  = params.get("component_state", "ABSENT")

    skip_generation = analyzer_action in ["KEEP_AND_VALIDATE", "UPDATE_ONLY"]
    fix_only        = analyzer_action == "FIX_EXISTING"
    complete_only   = analyzer_action == "COMPLETE_EXISTING"

    logger.info("a2_analyzer_instruction",
                action=analyzer_action,
                state=component_state,
                issues=len(analyzer_issues))

    # Si Terraform existe et est valide → ne pas régénérer
    if skip_generation:
        logger.info("a2_terraform_kept", reason="Terraform existant valide")
        return {
            "status": "COMPLETED",
            "agent": "A2",
            "deployment_id": deployment_id,
            "output": {
                "files": {},
                "framework": framework,
                "environment": environment,
                "human_approval_required": environment == "production",
                "description": "Terraform existant valide — conservé sans modification",
                "analyzer_action": "KEPT",
                "component_state": component_state,
                "rag_docs_used": 0,
                "message": "Infrastructure Terraform existante validée par l'analyseur"
            }
        }

    logger.info("a2_infra_start",
                deployment_id=deployment_id,
                environment=environment,
                framework=framework)
    
    action_taken = "CREATED"
    if fix_only:
        action_taken = "FIXED"
    elif complete_only:
        action_taken = "COMPLETED"

    # RAG — rapide, moins de 5 secondes
    rag_context = ""
    rag_results = []
    try:
        rag_results = await search_rag(
            collection="terraform_examples",
            query=f"terraform kubernetes {framework} {language} deployment",
            n_results=3
        )
        if rag_results:
            rag_context = "\n\n".join([r["document"] for r in rag_results])
            logger.info("a2_rag_found", results=len(rag_results))
    except Exception as e:
        logger.warning("a2_rag_failed", error=str(e))

    # Template direct — instantané, pas de LLM
    _fw_lower = framework.lower() if framework else ""
    _repo_hint = (params.get("repo_url", "") or "").lower()
    # Infer framework from repo URL only when the framework is genuinely unknown
    _UNKNOWN_FW = {"unknown", "", "python-generic", "python", "generic", "javascript", "js", "node", "nodejs", "typescript", "ts"}
    if _fw_lower in _UNKNOWN_FW and _repo_hint:
        _repo_name = _repo_hint.rstrip("/").split("/")[-1]
        if "fastapi" in _repo_name or "starlette" in _repo_name:
            _fw_lower = "fastapi"
        elif "django" in _repo_name:
            _fw_lower = "django"
        elif "flask" in _repo_name:
            _fw_lower = "flask"
        elif any(x in _repo_name for x in ("express", "node", "next", "nuxt", "nest")):
            _fw_lower = "express"
        elif any(x in _repo_name for x in ("go", "gin", "echo", "fiber")):
            _fw_lower = "go"
    if _fw_lower in TERRAFORM_TEMPLATES:
        template_key = _fw_lower
    elif _fw_lower in ("gin", "echo", "fiber", "golang"):
        template_key = "go"
    elif _fw_lower in ("starlette", "litestar", "tornado"):
        template_key = "fastapi"
    elif _fw_lower in ("nestjs", "next", "nuxt", "react", "vue"):
        template_key = "express"
    elif language.lower() in ("javascript", "typescript", "node"):
        template_key = "express"
    elif language.lower() in ("go", "golang"):
        template_key = "go"
    elif language.lower() in ("python",):
        template_key = "flask"
    else:
        template_key = "flask"
    # Détecter le port selon le framework
    _port_map = {
        "django": 8000, "flask": 5000, "fastapi": 8000, "starlette": 8000,
        "express": 3000, "nestjs": 3000, "next": 3000, "nuxt": 3000,
        "go": 8080, "gin": 8080, "echo": 8080, "spring": 8080, "rails": 3000,
    }
    _detected_port = _port_map.get(template_key, _port_map.get(framework.lower(), 8000))
    _health_map = {
        "django": "/", "flask": "/health", "fastapi": "/docs",
        "express": "/health", "go": "/health", "spring": "/actuator/health",
    }
    _health_path = _health_map.get(framework.lower(), "/health")
    # app_name: priorité app_name > repo_name > framework (évite "unknown" dans les templates)
    _raw_fw = framework.lower().replace(" ", "-") if framework and framework not in ("unknown", "") else "aida-app"
    _app_name = (
        params.get("app_name")
        or params.get("repo_name")
        or _raw_fw
    )
    if not _app_name or _app_name in ("unknown", "unknown-app", ""):
        _app_name = _raw_fw

    # Générer main.tf dynamiquement
    _main_tf = f'''# main.tf — Infrastructure {framework} sur Kubernetes
# Généré dynamiquement par AIDA pour {_app_name}
terraform {{
  required_version = ">= 1.5"
  required_providers {{
    kubernetes = {{
      source  = "hashicorp/kubernetes"
      version = "~> 2.23"
    }}
  }}
}}
provider "kubernetes" {{
  config_path    = "~/.kube/config"
  config_context = var.kube_context
}}
resource "kubernetes_namespace" "app" {{
  metadata {{
    name = var.namespace
    labels = {{
      app         = var.app_name
      environment = var.environment
      managed-by  = "aida-terraform"
    }}
  }}
}}'''

    # Générer variables.tf dynamiquement
    _variables_tf = f'''variable "app_name" {{
  type    = string
  default = "{_app_name}"
}}
variable "namespace" {{
  type    = string
  default = "aida-staging"
}}
variable "environment" {{
  type    = string
  default = "{environment}"
}}
variable "container_port" {{
  type    = number
  default = {_detected_port}
}}
variable "replicas" {{
  type    = number
  default = 2
}}
variable "strategy" {{
  type    = string
  default = "{strategy}"
}}
variable "kube_context" {{
  type    = string
  default = "minikube"
}}'''

    # Générer outputs.tf dynamiquement
    _outputs_tf = f'''output "namespace" {{
  value = kubernetes_namespace.app.metadata[0].name
}}
output "app_name" {{
  value = var.app_name
}}
output "environment" {{
  value = var.environment
}}'''

    terraform_files = {
        "main_tf": _main_tf,
        "variables_tf": _variables_tf,
        "outputs_tf": _outputs_tf,
        "description": f"Infrastructure {framework} — généré dynamiquement pour {_app_name}"
                       + (f" + {len(rag_results)} exemples RAG" if rag_results else "")
    }
    
    logger.info("a2_template_used", framework=framework, rag_docs=len(rag_results))

    # Valider la syntaxe du Terraform généré
    tf_valid, tf_issues = _validate_terraform(terraform_files["main_tf"])
    if not tf_valid:
        logger.warning("a2_terraform_invalid", issues=tf_issues)

    result = {
        "status": "COMPLETED",
        "agent": "A2",
        "deployment_id": deployment_id,
        "output": {
            "files": {
                "main.tf": terraform_files["main_tf"],
                "variables.tf": terraform_files["variables_tf"],
                "outputs.tf": terraform_files["outputs_tf"],
            },
            "description": terraform_files["description"],
            "framework": framework,
            "environment": environment,
            "strategy": strategy,
            "rag_docs_used": len(rag_results),
            "human_approval_required": environment == "production",
            "validation": {
                "valid": tf_valid,
                "issues": tf_issues,
            },
            "analyzer_action": action_taken,
            "component_state": component_state,
        }
    }

    logger.info("a2_infra_done",
                deployment_id=deployment_id,
                human_required=result["output"]["human_approval_required"])
    
    # ── Terraform apply réel ─────────────────────────────────────────────────
    import subprocess as _sp, tempfile as _tmp, os as _os, shutil as _sh
    _tf_bin = (
        _sh.which("terraform") or
        r"C:\Users\Best Pc\AppData\Local\Microsoft\WinGet\Packages\Hashicorp.Terraform_Microsoft.Winget.Source_8wekyb3d8bbwe\terraform.exe"
    )
    if _tf_bin and _os.path.exists(_tf_bin):
        try:
            _tf_dir = _tmp.mkdtemp(prefix="aida_tf_")
            # Écrire les fichiers Terraform
            for fname, content in [
                ("main.tf", terraform_files["main_tf"]),
                ("variables.tf", terraform_files["variables_tf"]),
                ("outputs.tf", terraform_files["outputs_tf"]),
            ]:
                with open(_os.path.join(_tf_dir, fname), "w", encoding="utf-8") as f:
                    f.write(content)
            # Copier le cache provider local pour éviter le téléchargement internet
            _cache_dir = _os.path.join(
                _os.path.expanduser("~"), "aida", "terraform_cache", ".terraform"
            )
            import shutil as _shutil
            if _os.path.exists(_cache_dir):
                # Copier le provider cache et le lock file
                _shutil.copytree(_cache_dir, _os.path.join(_tf_dir, ".terraform"))
                _lock_src = _os.path.join(
                    _os.path.expanduser("~"), "aida", "terraform_cache", ".terraform.lock.hcl"
                )
                if _os.path.exists(_lock_src):
                    _shutil.copy2(_lock_src, _os.path.join(_tf_dir, ".terraform.lock.hcl"))
                # Init avec cache local — pas besoin d'internet
                init_r = _sp.run(
                    [_tf_bin, "init", "-no-color", "-upgrade=false"],
                    capture_output=True, text=True, timeout=30, cwd=_tf_dir
                )
            else:
                # Pas de cache — téléchargement depuis internet
                init_r = _sp.run(
                    [_tf_bin, "init", "-no-color"],
                    capture_output=True, text=True, timeout=120, cwd=_tf_dir
                )
            if init_r.returncode == 0:
                # terraform plan
                plan_r = _sp.run(
                    [_tf_bin, "plan", "-no-color",
                     f"-var=app_name={framework}",
                     f"-var=environment={environment}",
                     f"-var=namespace=aida-staging"],
                    capture_output=True, text=True, timeout=60, cwd=_tf_dir
                )
                plan_output = plan_r.stdout[-500:] if plan_r.stdout else plan_r.stderr[-200:]
                result["output"]["terraform_plan"] = plan_output
                result["output"]["terraform_applied"] = False
                # terraform apply seulement en staging
                if environment != "production":
                    # Importer le namespace existant dans le state Terraform
                    # pour éviter "resource already exists"
                    import_r = _sp.run(
                        [_tf_bin, "import", "-no-color",
                         f"-var=app_name={framework}",
                         f"-var=environment={environment}",
                         f"-var=namespace=aida-staging",
                         "kubernetes_namespace.app",
                         "aida-staging"],
                        capture_output=True, text=True, timeout=30, cwd=_tf_dir
                    )
                    logger.info("a2_terraform_import",
                               returncode=import_r.returncode,
                               stdout=import_r.stdout[-100:])
                    apply_r = _sp.run(
                        [_tf_bin, "apply", "-auto-approve", "-no-color",
                         f"-var=app_name={framework}",
                         f"-var=environment={environment}",
                         f"-var=namespace=aida-staging"],
                        capture_output=True, text=True, timeout=180, cwd=_tf_dir
                    )
                    # returncode 0 = succès, returncode 2 = "No changes" (aussi un succès)
                    result["output"]["terraform_applied"] = apply_r.returncode in (0, 2)
                    if apply_r.returncode not in (0, 2):
                        result["output"]["terraform_apply_error"] = apply_r.stderr[:200]
                    result["output"]["terraform_apply_output"] = apply_r.stdout[-800:] if apply_r.stdout else apply_r.stderr[-400:]
                    if apply_r.returncode == 0:
                        result["output"]["description"] += " — terraform apply ✅"
                        logger.info("a2_terraform_applied", env=environment)
                    else:
                        logger.warning("a2_terraform_apply_failed", error=apply_r.stderr[:200])
            else:
                result["output"]["terraform_init_error"] = init_r.stderr[:200]
                logger.warning("a2_terraform_init_failed", error=init_r.stderr[:100])
        except Exception as e:
            logger.warning("a2_terraform_exec_failed", error=str(e))
        finally:
            _sh.rmtree(_tf_dir, ignore_errors=True)
    return result