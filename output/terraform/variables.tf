# variables.tf — Paramètres configurables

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
}