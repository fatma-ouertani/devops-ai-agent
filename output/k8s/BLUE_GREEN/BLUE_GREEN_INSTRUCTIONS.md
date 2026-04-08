# Blue-Green Deployment — flask-app

## Architecture
- Blue (flask-app-blue) : version actuelle — reçoit 100% du trafic
- Green (flask-app-green) : nouvelle version — 0% trafic, en standby

## Pourquoi Blue-Green ?
Rollback instantané en 2 secondes. Si Green a un problème,
on repointe le Service vers Blue sans redémarrer quoi que ce soit.

## Étape 1 — Vérifier que Green fonctionne
kubectl port-forward deployment/flask-app-green 8080:5000 -n aida-staging
curl http://localhost:8080/health
curl http://localhost:8080/ready

## Étape 2 — Basculer le trafic vers Green (décision humaine)
kubectl patch svc flask-app-svc -n aida-staging \
  -p '{"spec":{"selector":{"version":"green"}}}'

## Étape 3 — Rollback vers Blue (si problème, 2 secondes)
kubectl patch svc flask-app-svc -n aida-staging \
  -p '{"spec":{"selector":{"version":"blue"}}}'

## Étape 4 — Supprimer Blue après validation (optionnel)
kubectl delete deployment flask-app-blue -n aida-staging
kubectl delete hpa flask-app-blue-hpa -n aida-staging
