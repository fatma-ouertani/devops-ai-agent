# Dark Launch — flask-app

L'application est déployée MAIS aucun trafic utilisateur n'est routé vers elle.

## Pour activer le trafic (décision humaine)
```bash
kubectl apply -f service.yaml
```

## Pour vérifier que l'app fonctionne
```bash
kubectl port-forward deployment/flask-app-dark 8080:5000
curl http://localhost:8080/health
```

## Pour rollback
```bash
kubectl delete deployment flask-app-dark
```

Généré par AIDA Agent A4 — stratégie DARK_LAUNCH
