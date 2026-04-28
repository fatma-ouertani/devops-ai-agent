# Blue-Green Deployment — fastapi-app

## Architecture
- Blue (fastapi-app-blue) : version actuelle — reçoit 100% du trafic
- Green (fastapi-app-green) : nouvelle version — 0% trafic, en standby

## Pourquoi Blue-Green ?
Rollback instantané en 2 secondes. Si Green a un problème,
on repointe le Service vers Blue sans redémarrer quoi que ce soit.

## Étape 1 — Vérifier que Green fonctionne
kubectl port-forward deployment/fastapi-app-green 8080:5000 -n aida-staging
curl http://localhost:8080/health
curl http://localhost:8080/ready

## Étape 2 — Basculer le trafic vers Green (décision humaine)
kubectl patch svc fastapi-app-svc -n aida-staging \
  -p '{"spec":{"selector":{"version":"green"}}}'

## Étape 3 — Rollback vers Blue (si problème, 2 secondes)
kubectl patch svc fastapi-app-svc -n aida-staging \
  -p '{"spec":{"selector":{"version":"blue"}}}'

## Étape 4 — Supprimer Blue après validation (optionnel)
kubectl delete deployment fastapi-app-blue -n aida-staging
kubectl delete hpa fastapi-app-blue-hpa -n aida-staging
