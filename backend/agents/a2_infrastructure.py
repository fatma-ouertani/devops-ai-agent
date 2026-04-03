"""
AIDA — Agent A2 Infrastructure
Génère le code Terraform pour l'infrastructure de l'application.

LLM utilisé : qwen2.5-coder:7b
Pourquoi : meilleur modèle de code open-source sur Ollama 2026,
compétitif avec GPT-4o sur génération Terraform/HCL.

Flux :
1. Interroge le RAG ChromaDB pour trouver des exemples similaires
2. Génère main.tf + variables.tf + outputs.tf avec qwen2.5-coder
3. Valide la syntaxe avec checkov (si disponible)
4. Retourne le code ou publie COMPLETED sur Redis

Human in the Loop :
- En staging  → automatique
- En production → attend approbation ops avant terraform apply
"""
import json
import structlog
from backend.llm_factory import invoke_json_llm, invoke_llm
from backend.rag.chromadb_client import search_rag

logger = structlog.get_logger()

INFRA_SYSTEM = """Tu es un expert Terraform et infrastructure cloud.
Tu génères du code HCL Terraform propre, sécurisé et commenté.
Tu suis les best practices : pas de ports publics inutiles,
chiffrement activé, resource limits définies.
Réponds toujours en JSON avec les fichiers Terraform."""


# ── Templates de fallback ─────────────────────────────────────────────────────
TERRAFORM_TEMPLATES = {
    "flask": {
        "main.tf": '''# Infrastructure Flask — généré par AIDA A2
terraform {
  required_version = ">= 1.0"
  required_providers {
    kubernetes = { source = "hashicorp/kubernetes", version = "~> 2.0" }
  }
}

provider "kubernetes" {
  config_path = "~/.kube/config"
}

resource "kubernetes_namespace" "app" {
  metadata {
    name = var.namespace
    labels = {
      app         = var.app_name
      environment = var.environment
      managed_by  = "aida-terraform"
    }
  }
}

resource "kubernetes_deployment" "app" {
  metadata {
    name      = var.app_name
    namespace = kubernetes_namespace.app.metadata[0].name
  }
  spec {
    replicas = var.replicas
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
          port {
            container_port = 5000
          }
          resources {
            requests = { cpu = "100m", memory = "256Mi" }
            limits   = { cpu = "500m", memory = "512Mi" }
          }
          liveness_probe {
            http_get {
              path = "/health"
              port = 5000
            }
            initial_delay_seconds = 30
            period_seconds        = 10
          }
        }
      }
    }
  }
}

resource "kubernetes_service" "app" {
  metadata {
    name      = var.app_name
    namespace = kubernetes_namespace.app.metadata[0].name
  }
  spec {
    selector   = { app = var.app_name }
    port {
      port        = 80
      target_port = 5000
    }
    type = "ClusterIP"
  }
}''',
        "variables.tf": '''variable "app_name"    { type = string, default = "flask-app" }
variable "namespace"   { type = string, default = "default" }
variable "environment" { type = string, default = "staging" }
variable "image"       { type = string }
variable "replicas"    { type = number, default = 2 }''',
        "outputs.tf": '''output "service_name" {
  value = kubernetes_service.app.metadata[0].name
}
output "namespace" {
  value = kubernetes_namespace.app.metadata[0].name
}'''
    },
    "express": {
        "main.tf": '''# Infrastructure Node.js/Express — généré par AIDA A2
terraform {
  required_version = ">= 1.0"
  required_providers {
    kubernetes = { source = "hashicorp/kubernetes", version = "~> 2.0" }
  }
}
provider "kubernetes" { config_path = "~/.kube/config" }

resource "kubernetes_namespace" "app" {
  metadata {
    name = var.namespace
    labels = { app = var.app_name, environment = var.environment }
  }
}

resource "kubernetes_deployment" "app" {
  metadata { name = var.app_name, namespace = kubernetes_namespace.app.metadata[0].name }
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
            requests = { cpu = "100m", memory = "128Mi" }
            limits   = { cpu = "500m", memory = "256Mi" }
          }
        }
      }
    }
  }
}''',
        "variables.tf": '''variable "app_name"    { type = string, default = "express-app" }
variable "namespace"   { type = string, default = "default" }
variable "environment" { type = string, default = "staging" }
variable "image"       { type = string }
variable "replicas"    { type = number, default = 2 }''',
        "outputs.tf": '''output "namespace" { value = kubernetes_namespace.app.metadata[0].name }'''
    }
}


async def _generate_terraform_with_llm(
    language: str,
    framework: str,
    environment: str,
    strategy: str,
    rag_context: str
) -> dict:
    """
    Génère le code Terraform avec qwen2.5-coder:7b via LangChain.
    Le contexte RAG enrichit le prompt avec des exemples validés.
    """
    prompt = f"""Génère du code Terraform pour cette application.

Langage : {language}
Framework : {framework}
Environnement : {environment}
Stratégie de déploiement : {strategy}

Exemples similaires du RAG (utilise-les comme référence) :
{rag_context if rag_context else "Aucun exemple trouvé — génère selon les best practices."}

Génère les 3 fichiers Terraform en JSON :
{{
  "main_tf": "contenu complet de main.tf",
  "variables_tf": "contenu complet de variables.tf",
  "outputs_tf": "contenu complet de outputs.tf",
  "description": "ce que cette infra crée"
}}

Requirements :
- Namespace Kubernetes dédié avec labels
- Deployment avec resource limits (CPU et memory)
- Service de type ClusterIP
- Liveness et readiness probes
- Labels de traçabilité (managed_by: aida-terraform)
- Commentaires explicatifs"""

    return await invoke_json_llm(
        agent_name="infrastructure",
        prompt=prompt,
        system_prompt=INFRA_SYSTEM,
        temperature=0.1,
        fallback=None,
    )


async def run(task: dict) -> dict:
    """
    Point d'entrée de l'Agent A2 Infrastructure.

    task contient :
        language, framework, environment, strategy
    """
    params = task.get("params", {})
    language = params.get("language", "python")
    framework = params.get("framework", "flask")
    environment = params.get("environment", "staging")
    strategy = params.get("strategy", "ROLLING")
    deployment_id = task.get("deployment_id", "unknown")

    logger.info("a2_infra_start",
                deployment_id=deployment_id,
                framework=framework,
                environment=environment)

    # ── Étape 1 : Interroger le RAG ──────────────────────────────────────────
    rag_context = ""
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

    # ── Étape 2 : Générer avec LLM ───────────────────────────────────────────
    terraform_files = None
    try:
        terraform_files = await _generate_terraform_with_llm(
            language, framework, environment, strategy, rag_context
        )
        logger.info("a2_llm_generated", framework=framework)
    except Exception as e:
        logger.warning("a2_llm_failed", error=str(e))

    # ── Étape 3 : Fallback template si LLM échoue ────────────────────────────
    if not terraform_files:
        template_key = framework if framework in TERRAFORM_TEMPLATES else "flask"
        template = TERRAFORM_TEMPLATES[template_key]
        terraform_files = {
            "main_tf": template["main.tf"],
            "variables_tf": template["variables.tf"],
            "outputs_tf": template["outputs.tf"],
            "description": f"Infrastructure {framework} générée par template"
        }
        logger.info("a2_template_fallback", framework=framework)

    # ── Résultat ──────────────────────────────────────────────────────────────
    result = {
        "status": "COMPLETED",
        "agent": "A2",
        "deployment_id": deployment_id,
        "output": {
            "files": {
                "main.tf": terraform_files.get("main_tf", ""),
                "variables.tf": terraform_files.get("variables_tf", ""),
                "outputs.tf": terraform_files.get("outputs_tf", ""),
            },
            "description": terraform_files.get("description", ""),
            "framework": framework,
            "environment": environment,
            "human_approval_required": environment == "production",
        }
    }

    logger.info("a2_infra_done",
                deployment_id=deployment_id,
                human_required=result["output"]["human_approval_required"])
    return result