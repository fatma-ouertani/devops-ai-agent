# Canary Deployment — flask-app

## État actuel
- flask-app-stable : 19 pods — 95% du trafic
- flask-app-canary : 1 pod  — 5% du trafic

## Surveiller le canary (A5 le fait automatiquement)
kubectl logs -l track=canary -f
kubectl top pods -l track=canary

## Promouvoir le canary (si error rate < 1%)
# Étape 1 : monter à 50%
kubectl scale deployment flask-app-canary --replicas=19
kubectl scale deployment flask-app-stable --replicas=19
# Étape 2 : monter à 100%
kubectl scale deployment flask-app-canary --replicas=38
kubectl delete deployment flask-app-stable

## Rollback immédiat
kubectl delete deployment flask-app-canary
# Le stable continue de servir 100% du trafic
