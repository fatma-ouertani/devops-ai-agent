# Dark Launch — flask-app

## Principe
L'application tourne dans Kubernetes mais AUCUN Service ne pointe vers elle.
Zéro utilisateur réel n'est exposé à cette version.

## État actuel
- Pods démarrés : 2
- Trafic utilisateur : 0%
- Service : non créé (intentionnel)

## Étape 1 — Vérifier que l'app fonctionne
kubectl port-forward deployment/flask-app-dark 8080:5000 -n aida-staging
curl http://localhost:8080/health
curl http://localhost:8080/ready

## Étape 2 — Inspecter les logs
kubectl logs -l version=dark -n aida-staging --tail=100

## Étape 3 — Activer le trafic (décision humaine obligatoire)
kubectl apply -f service-activate.yaml -n aida-staging
# Après cette commande, les utilisateurs voient la nouvelle version

## Étape 4 — Rollback (supprimer le dark launch)
kubectl delete deployment flask-app-dark -n aida-staging
# Si le service a été activé :
kubectl delete svc flask-app-svc -n aida-staging
