# outputs.tf — Valeurs exportées après apply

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
}