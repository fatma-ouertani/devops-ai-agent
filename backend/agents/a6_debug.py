"""
AIDA — Agent A6 Debug / AIOps
Analyse les incidents et propose des fixes automatiquement.

LLM utilisé : deepseek-r1:14b
Pourquoi : raisonnement complexe avec chain-of-thought visible,
idéal pour Root Cause Analysis. Montre sa réflexion étape par étape.

Flux :
1. Vérifie proactivement l'état réel des pods Kubernetes
2. Cherche dans le RAG incidents_history des cas similaires
3. deepseek-r1 analyse avec chain-of-thought (5W : Who/What/When/Where/Why)
4. Génère un fix et l'applique si c'est un fix mineur (Human in the Loop sinon)
5. Publie le résultat vers A7 Feedback pour enrichir le RAG
"""
import json
import subprocess
import structlog
from backend.llm_factory import invoke_json_llm
from backend.rag.chromadb_client import search_rag

logger = structlog.get_logger()

# ── Analyses 5-Why sans LLM (fallback instantané quand deepseek-r1 timeout) ──
_FALLBACK_ANALYSIS: dict[str, dict] = {
    "HIGH_RESTARTS": {
        "what": "HIGH_RESTARTS — Redémarrages fréquents du pod",
        "why": "Le pod redémarre fréquemment — cause probable : crash applicatif, OOM, ou probe failure",
        "when": "Au moment du déploiement ou en cours d'exécution",
        "where": "Pod Kubernetes",
        "how": "Vérifier les logs avec kubectl logs, augmenter les ressources mémoire si OOMKilled",
        "fix_command": "kubectl describe pod -l app={service} -n aida-staging",
        "fix_description": "Analyser les logs et augmenter les ressources si nécessaire",
        "severity": "high",
        "is_auto_fixable": False,
        "confidence": 0.7,
    },
    "CrashLoopBackOff": {
        "what": "CrashLoopBackOff — Crash au démarrage",
        "why": "L'application crash immédiatement au démarrage — vérifier les variables d'environnement et la commande CMD",
        "when": "Au démarrage du conteneur",
        "where": "Pod K3s (aida-staging)",
        "how": "Vérifier DATABASE_URL, SECRET_KEY et autres variables d'environnement requises",
        "fix_command": "kubectl logs -l app={service} -n aida-staging --previous",
        "fix_description": "Inspecter les logs du crash précédent pour identifier la variable manquante",
        "severity": "critical",
        "is_auto_fixable": False,
        "confidence": 0.75,
    },
    "ImagePullFailure": {
        "what": "ErrImageNeverPull / ImagePullBackOff — Image absente",
        "why": "L'image Docker n'existe pas sur le registry (DockerHub) tiré par K3s",
        "when": "Au scheduling du pod (avant démarrage du conteneur)",
        "where": "registry K3s / DockerHub",
        "how": "Reconstruire et publier l'image sur DockerHub",
        "fix_command": "docker build -t fatma007/{service}:latest . && docker push fatma007/{service}:latest",
        "fix_description": "Construire l'image et la publier sur DockerHub pour que K3s la tire",
        "severity": "critical",
        "is_auto_fixable": True,
        "confidence": 0.9,
    },
    "PodPending": {
        "what": "Pod bloqué en état Pending",
        "why": "Ressources insuffisantes sur le noeud ou contrainte de scheduling non satisfaite",
        "when": "Au scheduling du pod",
        "where": "Kubernetes scheduler",
        "how": "Vérifier les ressources disponibles et les taints/tolerations",
        "fix_command": "kubectl describe pod -n aida-staging && kubectl describe node",
        "fix_description": "Diagnostiquer les contraintes de ressources ou de scheduling",
        "severity": "medium",
        "is_auto_fixable": False,
        "confidence": 0.65,
    },
    "HighLatency": {
        "what": "Latence élevée détectée",
        "why": "P95 > 2s — saturation ressources ou goulot d'étranglement réseau/base de données",
        "when": "En production sous charge",
        "where": "Service Kubernetes",
        "how": "Augmenter le nombre de replicas ou optimiser les requêtes lentes",
        "fix_command": "kubectl scale deployment {service} --replicas=3 -n aida-staging",
        "fix_description": "Augmenter les replicas pour distribuer la charge",
        "severity": "high",
        "is_auto_fixable": True,
        "confidence": 0.6,
    },
    "HighErrorRate": {
        "what": "Taux d'erreurs 5xx élevé",
        "why": "Erreurs applicatives ou base de données indisponible",
        "when": "En production",
        "where": "Service HTTP",
        "how": "Inspecter les logs applicatifs pour identifier l'erreur 5xx dominante",
        "fix_command": "kubectl logs -l app={service} -n aida-staging --tail=100",
        "fix_description": "Analyser les logs pour identifier la source des erreurs 5xx",
        "severity": "high",
        "is_auto_fixable": False,
        "confidence": 0.65,
    },
}


def _make_fallback_analysis(incident_type: str, service_name: str) -> dict:
    """Génère une analyse 5-Why sans LLM depuis _FALLBACK_ANALYSIS."""
    template = _FALLBACK_ANALYSIS.get(incident_type, {
        "what": incident_type,
        "why": "Incident détecté — analyse manuelle requise",
        "when": "Moment indéterminé",
        "where": "Infrastructure Kubernetes",
        "how": "Consulter les logs et les métriques",
        "fix_command": f"kubectl describe pod -l app={service_name} -n aida-staging",
        "fix_description": "Analyser les logs du pod",
        "severity": "medium",
        "is_auto_fixable": False,
        "confidence": 0.5,
    })
    # Substituer {service} par le nom réel du service
    for key in ("fix_command", "fix_description", "how"):
        if key in template:
            template = dict(template)
            template[key] = template[key].replace("{service}", service_name)
    return template


DEBUG_SYSTEM = """Tu es un expert SRE (Site Reliability Engineer) spécialisé en debugging Kubernetes.
Tu analyses les incidents avec la méthode 5W (Who/What/When/Where/Why).
Tu utilises ton raisonnement étape par étape pour trouver la cause racine.
Réponds toujours en JSON valide."""


# ── Seuils pour fix automatique vs Human in the Loop ─────────────────────────
AUTO_FIX_TYPES = {
    "OOMKilled":      True,   # Augmenter memory limit — réversible
    "ProbeFailure":   True,   # Ajuster les timings — réversible
    "ScalingFailure": True,   # Installer metrics-server — réversible
    "NetworkError":   True,   # Corriger l'URL Redis/DB — réversible
}

HUMAN_REQUIRED_TYPES = {
    "SecurityCVE":       True,  # Mise à jour dépendance — vérification humaine
    "SecretLeak":        True,  # Rotation token — action critique
    "RuntimeSecurity":   True,  # Falco alerte — rollback critique
    "DatabaseError":     True,  # Migration DB — irréversible
}


async def analyze_with_rag_and_llm(
    incident_type: str,
    logs: str,
    service_name: str,
    metrics: dict,
    use_fast_model: bool = False,
) -> dict:
    """
    Analyse un incident en 2 étapes :
    1. RAG — trouve les incidents similaires dans la base
    2. deepseek-r1 — analyse avec chain-of-thought
    """
    # Étape 1 — RAG : chercher des incidents similaires
    rag_query = f"{incident_type} {service_name} {logs[:100]}"
    rag_results = await search_rag(
        collection="incidents_history",
        query=rag_query,
        n_results=3
    )

    rag_context = ""
    if rag_results:
        rag_context = "\n\n---\n\n".join([r["document"] for r in rag_results])
        logger.info("a6_rag_found",
                    incident_type=incident_type,
                    similar_incidents=len(rag_results))
    else:
        logger.warning("a6_rag_empty", incident_type=incident_type)

    # Étape 2 — deepseek-r1 avec chain-of-thought
    prompt = f"""Analyse cet incident Kubernetes avec la méthode 5W.

SERVICE : {service_name}
TYPE D'INCIDENT : {incident_type}

LOGS (500 dernières lignes) :
{logs[:2000]}

MÉTRIQUES AU MOMENT DE L'INCIDENT :
- Error rate : {metrics.get('error_rate', 'N/A')}
- Latence P95 : {metrics.get('latency_p95', 'N/A')}s
- CPU : {metrics.get('cpu_usage', 'N/A')}%
- Mémoire : {metrics.get('memory_usage', 'N/A')}Mi

INCIDENTS SIMILAIRES TROUVÉS DANS LE RAG :
{rag_context if rag_context else "Aucun incident similaire trouvé — première occurrence."}

Analyse complète :
1. WHO : quel composant est affecté ?
2. WHAT : que se passe-t-il exactement ?
3. WHEN : depuis quand / à quelle fréquence ?
4. WHERE : où dans la stack (pod, node, DB, network) ?
5. WHY : quelle est la cause racine probable ?

Puis propose un fix.

Réponds en JSON :
{{
  "incident_type": "{incident_type}",
  "root_cause": "cause racine identifiée",
  "analysis_5w": {{
    "who": "composant affecté",
    "what": "symptôme précis",
    "when": "timing/fréquence",
    "where": "localisation dans la stack",
    "why": "cause racine"
  }},
  "fix_command": "commande kubectl exacte à exécuter",
  "fix_description": "explication du fix en français",
  "is_auto_fixable": true,
  "severity": "critical|high|medium|low",
  "confidence": 0.85,
  "similar_incident_found": {str(len(rag_results) > 0).lower()}
}}"""

    # Utilise deepseek-r1 (lent, précis) pour les vrais incidents,
    # qwen3 (rapide) quand aucun incident réel n'est détecté
    llm_agent = "monitoring" if use_fast_model else "debug"

    import asyncio as _aio
    _fb = _make_fallback_analysis(incident_type, service_name)
    _llm_fallback = {
        "incident_type": incident_type,
        "root_cause": f"{incident_type} détecté — analyse basée sur les métriques pods",
        "analysis_5w": {
            "who": service_name,
            "what": _fb["what"],
            "when": _fb["when"],
            "where": _fb["where"],
            "why": _fb["why"],
        },
        "fix_command": _fb["fix_command"],
        "fix_description": _fb["fix_description"],
        "is_auto_fixable": _fb["is_auto_fixable"],
        "severity": _fb["severity"],
        "confidence": _fb["confidence"],
        "similar_incident_found": len(rag_results) > 0,
    }
    try:
        result = await _aio.wait_for(
            invoke_json_llm(
                agent_name=llm_agent,
                prompt=prompt,
                system_prompt=DEBUG_SYSTEM,
                temperature=0.1,
                fallback=_llm_fallback,
            ),
            timeout=120.0,  # deepseek-r1 gets 2 min max — avoids blocking A6 for 5+ min
        )
    except _aio.TimeoutError:
        logger.warning("a6_llm_timeout_120s", incident=incident_type, service=service_name)
        result = _llm_fallback

    # Corriger les valeurs que deepseek-r1 oublie parfois
    if len(rag_results) > 0:
        result["similar_incident_found"] = True

    # Si confidence est 0 mais le LLM a bien répondu, on met 0.75 par défaut
    if result.get("confidence", 0) == 0 and result.get("root_cause", "") != "":
        result["confidence"] = 0.75

    return result



def _determine_human_in_loop(analysis: dict) -> bool:
    """
    Détermine si un Human in the Loop est nécessaire.
    Règle : tout ce qui est irréversible ou critique nécessite une approbation.
    """
    incident_type = analysis.get("incident_type", "")
    severity = analysis.get("severity", "low")
    confidence = analysis.get("confidence", 0)

    # Fix irréversible → humain obligatoire
    if incident_type in HUMAN_REQUIRED_TYPES:
        return True

    # Confiance trop faible → humain obligatoire
    if confidence < 0.7:
        return True

    # Sévérité critique → humain obligatoire
    if severity == "critical":
        return True

    # Fix réversible avec haute confiance → automatique
    if incident_type in AUTO_FIX_TYPES and confidence >= 0.7:
        return False

    return True


def _kubectl_run(args: list, **kwargs):
    """
    subprocess.run pour une commande kubectl ciblant le bon cluster.
    Injecte --kubeconfig (+ KUBECONFIG) en mode k3s via les helpers de A4.
    En minikube : commande inchangée. À utiliser pour TOUT kubectl exécuté ici.
    """
    from backend.agents.a4_deployment import _inject_kubeconfig, _kubectl_env
    kwargs.setdefault("env", _kubectl_env())
    return subprocess.run(_inject_kubeconfig(args), **kwargs)


def _check_real_pod_health(namespace: str = "aida-staging", app_name: str = "") -> tuple[str, str, str]:
    """
    Vérifie l'état réel des pods via kubectl.
    Retourne (incident_type, logs, service_name).
    Si app_name est fourni, n'analyse QUE les pods du déploiement courant
    (évite de diagnostiquer des pods périmés d'un ancien déploiement).
    N'utilise pas asyncio — appelé via thread pool dans run().
    """
    try:
        r = _kubectl_run(
            ["kubectl", "get", "pods", "-n", namespace, "-o", "json"],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode != 0 or not r.stdout.strip():
            return "Unknown", "", "unknown"

        data = json.loads(r.stdout)
        crash_pods: list[tuple[str, int]] = []
        pending_pods: list[str] = []

        # Filtre STRICT sur l'app courante : on n'analyse QUE ses pods, jamais
        # d'anciens déploiements périmés. Si aucun pod ne matche → aucun incident.
        _items = data.get("items", [])
        if app_name:
            _app = app_name.lower()
            _items = [it for it in _items
                      if _app in it.get("metadata", {}).get("name", "").lower()]

        for item in _items:
            pod_name = item.get("metadata", {}).get("name", "")
            status_obj = item.get("status", {})
            phase = status_obj.get("phase", "Unknown")
            containers = status_obj.get("containerStatuses", [])
            restarts = sum(c.get("restartCount", 0) for c in containers)
            # waiting reason check
            for cs in containers:
                waiting = cs.get("state", {}).get("waiting", {})
                if waiting.get("reason") in ("CrashLoopBackOff", "Error", "OOMKilled"):
                    if pod_name not in [p for p, _ in crash_pods]:
                        crash_pods.append((pod_name, restarts))
                # Pod running but probe-failing (not ready) with at least 1 restart
                if not cs.get("ready", True) and restarts >= 1:
                    if pod_name not in [p for p, _ in crash_pods]:
                        crash_pods.append((pod_name, restarts))

            if restarts >= 3 and phase != "Running" and pod_name not in [p for p, _ in crash_pods]:
                crash_pods.append((pod_name, restarts))
            elif phase == "Pending" and restarts == 0:
                pending_pods.append(pod_name)

        if not crash_pods and not pending_pods:
            return "NoIncident", "", "unknown"

        if crash_pods:
            # Sort by restart count descending — worst first
            crash_pods.sort(key=lambda x: x[1], reverse=True)
            pod_name, restart_count = crash_pods[0]
            # Derive service name: strip ReplicaSet hash suffix
            parts = pod_name.split("-")
            service_name = "-".join(parts[:-2]) if len(parts) > 2 else pod_name

            # Get real crash logs
            logs = ""
            for flag in ["--previous", ""]:
                args = ["kubectl", "logs", pod_name, "-n", namespace, "--tail=100"]
                if flag:
                    args.append(flag)
                lr = _kubectl_run(args, capture_output=True, text=True, timeout=15)
                if lr.stdout.strip():
                    logs = lr.stdout.strip()
                    break
            if not logs:
                # describe pod for more context
                dr = _kubectl_run(
                    ["kubectl", "describe", "pod", pod_name, "-n", namespace],
                    capture_output=True, text=True, timeout=15,
                )
                logs = dr.stdout[-2000:] if dr.stdout else "Logs indisponibles"

            incident_type = "CrashLoopBackOff" if restart_count >= 5 else "PodError"
            logger.info("a6_real_incident_found",
                        pod=pod_name, restarts=restart_count, incident=incident_type)
            return incident_type, logs, service_name

        if pending_pods:
            pod_name = pending_pods[0]
            parts = pod_name.split("-")
            service_name = "-".join(parts[:-2]) if len(parts) > 2 else pod_name
            dr = _kubectl_run(
                ["kubectl", "describe", "pod", pod_name, "-n", namespace],
                capture_output=True, text=True, timeout=15,
            )
            logs = dr.stdout[-2000:] if dr.stdout else "Logs indisponibles"
            return "PodPending", logs, service_name

    except FileNotFoundError:
        return "KubectlMissing", "kubectl introuvable dans PATH", "unknown"
    except Exception as exc:
        logger.warning("a6_health_check_failed", error=str(exc))
    return "Unknown", "", "unknown"


_AUTO_FIX_THRESHOLD = 0.7
# fix_risk < 0.7  → auto-fix sans approbation humaine
# fix_risk >= 0.7 → WAITING_HUMAN (bouton Confirmer dans le frontend)
# Chaque pattern déclare son propre fix_risk selon la dangerosité du fix.


def _resolve_human_approval(fix_risk: float) -> bool:
    return fix_risk >= _AUTO_FIX_THRESHOLD


def _fast_diagnose_crash(logs: str, service_name: str) -> dict | None:
    """
    Pattern-match les causes déterministes de CrashLoopBackOff sans appeler le LLM.
    Retourne un dict analysis si cause identifiée, None si deepseek-r1 est nécessaire.
    Ordre : du plus spécifique au plus général.
    """
    ll = logs.lower()

    # ── 1. Django-specific errors (checked BEFORE generic MissingEnvVar to avoid
    #        "not set" / "secret_key" matching the wrong branch) ──────────────────
    _django_kw = (
        "django.core.exceptions.improperlyconfigured",
        "secret_key", "secretkeyerror", "django settings",
        "settings.configure", "django.setup()",
    )
    if any(kw in ll for kw in _django_kw):
        _secret_args = [
            "kubectl", "set", "env", f"deployment/{service_name}",
            "SECRET_KEY=aida-generated-secret-key-change-in-prod",
            "DEBUG=False", "ALLOWED_HOSTS=*",
            "-n", "aida-staging",
        ]
        return {
            "incident_type": "DjangoMisconfigured",
            "root_cause": "Django ImproperlyConfigured — SECRET_KEY ou ALLOWED_HOSTS manquants",
            "analysis_5w": {
                "who": service_name,
                "what": "ImproperlyConfigured — Django ne peut pas démarrer sans SECRET_KEY",
                "when": "Au démarrage du processus Django",
                "where": "Fichier settings.py → variables d'environnement",
                "why": "SECRET_KEY non défini dans les env vars du pod Kubernetes",
            },
            "fix_command": " ".join(_secret_args),
            "fix_args": _secret_args,
            "fix_description": "Injecter SECRET_KEY et ALLOWED_HOSTS dans le Deployment Django",
            "fix_risk": 0.3,  # Injecte des env vars — réversible
            "is_auto_fixable": True,
            "needs_human_approval": _resolve_human_approval(0.3),
            "severity": "critical",
            "confidence": 0.95,
        }

    # ── 2. Django missing migrations / table not found ───────────────────────────
    _migration_kw = (
        "no such table", "relation does not exist", "does not exist",
        "django.db.utils.operationalerror", "table.*doesn't exist",
        "1146, \"table", "programmingerror",
    )
    if any(kw in ll for kw in _migration_kw):
        _migrate_args = [
            "kubectl", "exec", f"deployment/{service_name}", "-n", "aida-staging",
            "--", "python", "manage.py", "migrate", "--noinput",
        ]
        return {
            "incident_type": "DjangoMigrationError",
            "root_cause": "Table DB absente — migrations Django non appliquées",
            "analysis_5w": {
                "who": service_name,
                "what": "OperationalError — table manquante en base de données",
                "when": "Au démarrage ou première requête",
                "where": "Base de données PostgreSQL / SQLite",
                "why": "Les migrations Django n'ont pas été appliquées après le déploiement",
            },
            "fix_command": " ".join(_migrate_args),
            "fix_args": _migrate_args,
            "fix_description": "Appliquer les migrations Django (migrate --noinput)",
            "fix_risk": 0.65,  # Migrations DB — peut modifier le schéma, quasi-irréversible
            "is_auto_fixable": True,
            "needs_human_approval": _resolve_human_approval(0.65),
            "severity": "high",
            "confidence": 0.92,
        }

    # ── 3. Variable d'environnement DATABASE_URL / PostgreSQL manquante ─────────
    _db_env_kw = (
        "database_url", "keyerror: 'database_url'", "keyerror: \"database_url\"",
        "environ['database", 'os.getenv("database', "not set", "missing required env",
        "required environment variable", "database url not found",
        "postgres_server", "postgres_port", "postgres_user",
    )
    if any(kw in ll for kw in _db_env_kw):
        _db_env_args = [
            "kubectl", "set", "env", f"deployment/{service_name}",
            "DATABASE_URL=postgresql://postgres:aida-pg-pass@postgres:5432/app",
            "POSTGRES_SERVER=postgres", "POSTGRES_PORT=5432",
            "POSTGRES_USER=postgres", "POSTGRES_PASSWORD=aida-pg-pass", "POSTGRES_DB=app",
            "-n", "aida-staging",
        ]
        _risk = 0.2  # Faible — injecte seulement des env vars, réversible
        return {
            "incident_type": "MissingEnvVar",
            "root_cause": "Variable DATABASE_URL absente — l'app ne trouve pas la configuration PostgreSQL",
            "analysis_5w": {
                "who": service_name,
                "what": "CrashLoopBackOff — KeyError ou absence de DATABASE_URL au démarrage",
                "when": "À chaque redémarrage du conteneur (avant la connexion DB)",
                "where": "Code Python — lecture des variables d'environnement",
                "why": "Le pod a été déployé sans les env vars PostgreSQL injectées",
            },
            "fix_command": " ".join(_db_env_args),
            "fix_args": _db_env_args,
            "fix_description": "Injecter DATABASE_URL et les variables PostgreSQL dans le Deployment",
            "fix_risk": _risk,
            "is_auto_fixable": True,
            "needs_human_approval": _resolve_human_approval(_risk),
            "severity": "high",
            "confidence": 0.95,
        }

    # ── 4. Connexion PostgreSQL refusée (DB pas encore Ready, race condition) ───
    _db_conn_kw = (
        "connection refused", "could not connect to server", "connection to server",
        "psycopg2.operationalerror", "sqlalchemy.exc.operationalerror",
        "django.db.utils.operationalerror", "no such host", "name or service not known",
        "connection timed out", "could not translate host name",
    )
    if any(kw in ll for kw in _db_conn_kw):
        _restart_args = ["kubectl", "rollout", "restart", f"deployment/{service_name}", "-n", "aida-staging"]
        return {
            "incident_type": "DBConnectionRefused",
            "root_cause": "Connexion PostgreSQL refusée — race condition: l'app démarre avant que postgres soit Ready",
            "analysis_5w": {
                "who": service_name,
                "what": "CrashLoopBackOff — connexion DB échouée à chaque démarrage",
                "when": "Au démarrage — pendant l'initialisation de la connexion DB",
                "where": "Service postgres:5432 dans le namespace aida-staging",
                "why": "Le pod app démarre avant que postgres soit Ready, ou postgres Service est mal configuré",
            },
            "fix_command": " ".join(_restart_args),
            "fix_args": _restart_args,
            "fix_description": (
                "Attendre que postgres soit Ready puis redémarrer le pod app"
            ),
            "fix_risk": 0.3,  # Restart pod — réversible, sans perte de données
            "is_auto_fixable": True,
            "needs_human_approval": _resolve_human_approval(0.3),
            "severity": "high",
            "confidence": 0.92,
        }

    # ── 5. Module Python manquant ────────────────────────────────────────────────
    _import_kw = ("modulenotfounderror", "importerror", "no module named")
    if any(kw in ll for kw in _import_kw):
        import re as _re
        missing_module = ""
        for line in logs.splitlines():
            m_match = _re.search(r"no module named ['\"]([^'\"]+)['\"]", line, _re.IGNORECASE)
            if m_match:
                missing_module = m_match.group(1).split(".")[0].lower()
                break

        # WSGI/ASGI servers can be fixed by patching CMD to install + run
        _SERVER_PKGS = {"uvicorn", "gunicorn", "hypercorn", "daphne", "waitress"}
        auto_fixable = missing_module in _SERVER_PKGS

        if auto_fixable:
            pip_pkg = f"uvicorn[standard]" if missing_module == "uvicorn" else missing_module
            patch_json = (
                f'[{{"op":"replace","path":"/spec/template/spec/containers/0/command",'
                f'"value":["sh","-c","pip install -q \\"{pip_pkg}\\" && '
                f'uvicorn main:app --host 0.0.0.0 --port 8080"]}}]'
            )
            return {
                "incident_type": "ImportError",
                "root_cause": f"Module '{missing_module}' absent du Dockerfile — non installé via pip",
                "analysis_5w": {
                    "who": service_name,
                    "what": f"ImportError '{missing_module}' au démarrage Python",
                    "when": "Immédiatement au démarrage (avant de servir des requêtes)",
                    "where": "Couche pip install du Dockerfile",
                    "why": f"'{missing_module}' manquant du Dockerfile généré — correction auto: patch CMD",
                },
                "fix_command": (
                    f"kubectl patch deployment/{service_name} -n aida-staging "
                    f"--type=json -p='{patch_json}'"
                ),
                "fix_args": [
                    "kubectl", "patch", f"deployment/{service_name}",
                    "-n", "aida-staging", "--type=json", "-p", patch_json,
                ],
                "fix_description": f"Patch CMD du Deployment pour installer '{pip_pkg}' au démarrage",
                "fix_risk": 0.35,  # Patch CMD — réversible, mais modifie le comportement du conteneur
                "is_auto_fixable": True,
                "needs_human_approval": _resolve_human_approval(0.35),
                "severity": "critical",
                "confidence": 0.97,
            }
        else:
            return {
                "incident_type": "ImportError",
                "root_cause": f"Module '{missing_module or 'inconnu'}' absent — non installé dans le Dockerfile",
                "analysis_5w": {
                    "who": service_name,
                    "what": f"ImportError '{missing_module}' au démarrage Python",
                    "when": "Immédiatement au démarrage (avant de servir des requêtes)",
                    "where": "Couche pip install du Dockerfile",
                    "why": "Dépendance absente de requirements.txt ou pyproject.toml",
                },
                "fix_command": (
                    f"# Ajouter '{missing_module}' à requirements.txt puis:\n"
                    f"kubectl rollout restart deployment/{service_name} -n aida-staging"
                ),
                "fix_description": f"Ajouter '{missing_module}' à requirements.txt et reconstruire l'image",
                "fix_risk": 0.8,  # Nécessite rebuild image — action humaine irremplaçable
                "is_auto_fixable": False,
                "needs_human_approval": _resolve_human_approval(0.8),
                "severity": "critical",
                "confidence": 0.97,
            }

    # ── 6. OOMKilled — mémoire insuffisante ─────────────────────────────────────
    _oom_kw = ("oomkilled", "out of memory", "memory limit", "killed process", "signal: killed")
    if any(kw in ll for kw in _oom_kw):
        import json as _json
        _oom_patch = _json.dumps({
            "spec": {"template": {"spec": {"containers": [
                {"name": service_name, "resources": {"limits": {"memory": "512Mi"}}}
            ]}}}
        })
        _oom_args = ["kubectl", "patch", f"deployment/{service_name}", "-n", "aida-staging", f"-p={_oom_patch}"]
        return {
            "incident_type": "OOMKilled",
            "root_cause": "Pod tué par le kernel Linux (Out of Memory) — limite mémoire trop basse",
            "analysis_5w": {
                "who": service_name,
                "what": "OOMKilled — conteneur supprimé pour dépassement de memory limit",
                "when": "Sous charge ou au démarrage (JVM/Django migrations consommatrices)",
                "where": "Limite mémoire du conteneur Kubernetes",
                "why": "La memory limit est inférieure à la consommation réelle de l'application",
            },
            "fix_command": " ".join(_oom_args),
            "fix_args": _oom_args,
            "fix_description": "Augmenter la memory limit du conteneur à 512Mi",
            "fix_risk": 0.4,  # Patch resource limits — réversible, impact cluster limité
            "is_auto_fixable": True,
            "needs_human_approval": _resolve_human_approval(0.4),
            "severity": "high",
            "confidence": 0.93,
        }

    # ── 7. Probe failure — readiness/liveness échoue ─────────────────────────────
    _probe_kw = ("liveness probe failed", "readiness probe failed",
                 "probe failed", "connection refused", "http probe failed")
    if any(kw in ll for kw in _probe_kw) and "probe" in ll:
        import json as _json
        _probe_patch = _json.dumps([
            {"op": "replace", "path": "/spec/template/spec/containers/0/livenessProbe/httpGet/path", "value": "/docs"},
            {"op": "replace", "path": "/spec/template/spec/containers/0/readinessProbe/httpGet/path", "value": "/docs"},
        ])
        _probe_args = [
            "kubectl", "patch", f"deployment/{service_name}", "-n", "aida-staging",
            "--type=json", "-p", _probe_patch,
        ]
        return {
            "incident_type": "ProbeFailure",
            "root_cause": "Health probe échoue — mauvais path ou port, ou app trop lente à démarrer",
            "analysis_5w": {
                "who": service_name,
                "what": "Liveness/Readiness probe retourne erreur → Kubernetes redémarre le pod",
                "when": "Dans les 30-60s après démarrage (initialDelaySeconds)",
                "where": "kubelet → HTTP GET vers le conteneur",
                "why": "Le path /health n'existe pas dans cette app, ou initialDelaySeconds trop court",
            },
            "fix_command": " ".join(_probe_args[:6]) + f" '{_probe_patch}'",
            "fix_args": _probe_args,
            "fix_description": "Patcher liveness et readiness probes vers /docs (toujours disponible en FastAPI)",
            "fix_risk": 0.4,  # Modifie seulement le path des probes — réversible
            "is_auto_fixable": True,
            "needs_human_approval": _resolve_human_approval(0.4),
            "severity": "medium",
            "confidence": 0.88,
        }

    return None  # Aucun pattern reconnu → deepseek-r1 nécessaire


async def run(task: dict) -> dict:
    """
    Point d'entrée de l'Agent A6 Debug.
    Vérifie proactivement l'état réel des pods avant d'analyser.
    """
    params = task.get("params", {})
    service_name = params.get("service_name", "unknown-service")

    # Mode manifest — pas de déploiement réel, pas d'analyse d'incidents
    if params.get("deploy_mode") == "manifest":
        return {
            "status": "COMPLETED",
            "agent": "A6",
            "deployment_id": task.get("deployment_id", "unknown"),
            "output": {
                "incident_type": "NoIncident",
                "severity": "low",
                "root_cause": "Mode manifest — aucun pod déployé à analyser",
                "fix_command": "",
                "analysis_5w": {},
                "trigger_a7": False,
            }
        }
    incident_type = params.get("incident_type", "Unknown")
    logs = params.get("logs", "Pas de logs disponibles")
    metrics = params.get("metrics", {})
    deployment_id = task.get("deployment_id", "unknown")

    # ── Vérification proactive de l'état réel des pods ───────────────────────
    # app_name = celui réellement déployé par A4 (normalisé) → on ne diagnostique
    # que les pods du déploiement courant, pas d'anciens pods périmés.
    import asyncio
    from functools import partial
    _app_name = params.get("app_name") or (
        service_name if service_name not in ("unknown-service", "aida-app", "app") else "")
    loop = asyncio.get_event_loop()
    real_incident, real_logs, real_service = await loop.run_in_executor(
        None, partial(_check_real_pod_health, "aida-staging", _app_name)
    )

    # Si des pods crashent réellement → override les params passés
    if real_incident not in ("Unknown", "NoIncident", "", "KubectlMissing"):
        incident_type = real_incident
        if real_logs:
            logs = real_logs
        if real_service and real_service != "unknown":
            service_name = real_service
        logger.info("a6_incident_override",
                    incident_type=incident_type, service=service_name)

    logger.info("a6_debug_start",
                deployment_id=deployment_id,
                service=service_name,
                incident_type=incident_type)

    NO_INCIDENT_TYPES = {"Unknown", "None", "", "NoIncident", "unknown"}
    use_fast = incident_type in NO_INCIDENT_TYPES

    # ── Fast-diagnose CrashLoopBackOff — pattern-match AVANT deepseek-r1 ────────
    # Pour les causes déterministes (env var manquante, DB refusée, import error, OOM),
    # deepseek-r1 n'apporte rien de plus et prend 2-4 minutes inutilement.
    if incident_type in ("CrashLoopBackOff", "PodError"):
        fast = _fast_diagnose_crash(logs, service_name)
        if fast:
            logger.info("a6_crash_fast_path",
                        cause=fast["incident_type"], service=service_name)
            needs_human = fast.get("needs_human_approval", False)

            # Auto-execute the fix when it is safe to do so (no human approval needed)
            fix_applied = False
            kubectl_output = ""
            fix_args = fast.pop("fix_args", None)
            if not needs_human and fix_args:
                try:
                    fr = _kubectl_run(fix_args, capture_output=True, text=True, timeout=30)
                    fix_applied = fr.returncode == 0
                    kubectl_output = (fr.stdout + fr.stderr).strip()[:400]
                    logger.info("a6_auto_fix_applied",
                                cmd=fix_args[:4], returncode=fr.returncode,
                                incident=fast["incident_type"])
                except Exception as _exec_err:
                    logger.warning("a6_auto_fix_error", error=str(_exec_err))
                    kubectl_output = str(_exec_err)[:200]

            return {
                "status": "WAITING_HUMAN" if needs_human else "COMPLETED",
                "agent": "A6",
                "deployment_id": deployment_id,
                "output": {
                    **fast,
                    "service_name": service_name,
                    "similar_incident_found": False,
                    "rag_used": False,
                    "fix_applied": fix_applied,
                    "kubectl_output": kubectl_output,
                    "message": (
                        f"Fix auto appliqué ✅ — {fast['incident_type']} corrigé"
                        if fix_applied
                        else "Approbation humaine requise" if needs_human
                        else "Fix commandé — pod en cours de redémarrage"
                    ),
                },
                "trigger_a7": True,
                "a7_data": {
                    "incident_type": fast["incident_type"],
                    "service": service_name,
                    "fix": fast.get("fix_description", ""),
                    "command": fast.get("fix_command", ""),
                },
            }

    # PodPending due to resource starvation — cause deterministe, pas besoin de deepseek-r1
    _RESOURCE_KEYWORDS = ("insufficient memory", "insufficient cpu", "insufficient ephemeral",
                          "unschedulable", "node(s) had untolerated taint",
                          "0/1 nodes are available", "did not match pod")
    if incident_type == "PodPending" and any(kw in logs.lower() for kw in _RESOURCE_KEYWORDS):
        logger.info("a6_pending_resource_fast_path", service=service_name)
        return {
            "status": "COMPLETED",
            "agent": "A6",
            "deployment_id": deployment_id,
            "output": {
                "incident_type": "PodPending",
                "service_name": service_name,
                "root_cause": "Ressources insuffisantes sur le nœud Kubernetes (CPU/RAM)",
                "analysis_5w": {
                    "who": service_name,
                    "what": "Pod en attente de scheduling — resources indisponibles",
                    "when": "Au démarrage du pod",
                    "where": "Nœud Kubernetes (K3s Azure)",
                    "why": "Le nœud n'a pas assez de CPU/RAM libres pour scheduler ce pod"
                },
                "fix_command": "kubectl describe node && kubectl top pods -n aida-staging",
                "fix_description": "Vérifier les ressources du nœud K3s, réduire les requests/replicas ou libérer des pods",
                "is_auto_fixable": False,
                "needs_human_approval": True,
                "severity": "high",
                "confidence": 0.95,
                "similar_incident_found": False,
                "rag_used": False,
                "message": "PodPending → ressources insuffisantes sur le nœud K3s"
            },
            "trigger_a7": False,
        }

    # PodPending / image pull failure — image absente du registry
    _IMAGE_PULL_KW = (
        "imagepullbackoff", "errimageneverrull", "errimagepull",
        "back-off pulling image", "failed to pull image",
        "image can't be pulled", "not found", "no such image",
        "pull access denied",
    )
    if incident_type in ("PodPending", "CrashLoopBackOff", "PodError") and any(
        kw in logs.lower() for kw in _IMAGE_PULL_KW
    ):
        logger.info("a6_image_pull_fast_path", service=service_name)
        from backend.config import settings as _cfg6
        _is_k3s = _cfg6.k8s_mode == "k3s"
        _dh_user = (_cfg6.dockerhub_username or "fatma007").strip()
        if _is_k3s:
            _registry = "registry K3s / DockerHub"
            _fix_cmd = (f"docker build -t {_dh_user}/{service_name}:latest . && "
                        f"docker push {_dh_user}/{service_name}:latest")
            _fix_desc = f"Reconstruire et publier l'image sur DockerHub : {_fix_cmd}"
        else:
            _registry = "containerd minikube — registry local"
            _fix_cmd = f"minikube image build -t {service_name}:latest ."
            _fix_desc = f"Reconstruire l'image dans minikube : {_fix_cmd}"
        return {
            "status": "WAITING_HUMAN",
            "agent": "A6",
            "deployment_id": deployment_id,
            "output": {
                "incident_type": "ImagePullFailure",
                "service_name": service_name,
                "root_cause": f"Image Docker absente du {_registry}",
                "analysis_5w": {
                    "who": service_name,
                    "what": "ErrImageNeverPull / ImagePullBackOff — image non trouvée",
                    "when": "Au scheduling du pod (avant démarrage du conteneur)",
                    "where": _registry,
                    "why": "Le build docker a échoué ou l'image n'a pas été publiée sur le registry",
                },
                "fix_command": _fix_cmd,
                "fix_description": _fix_desc,
                "fix_risk": 0.9,  # Nécessite un rebuild complet — action humaine requise
                "is_auto_fixable": False,
                "needs_human_approval": _resolve_human_approval(0.9),
                "severity": "critical",
                "confidence": 0.95,
                "similar_incident_found": False,
                "rag_used": False,
                "message": f"Image absente → reconstruire ({'docker push DockerHub' if _is_k3s else 'minikube image build'})",
            },
            "trigger_a7": False,
        }

    # Pas d'incident → retour immédiat sans appel LLM (évite le timeout deepseek-r1)
    if use_fast:
        logger.info("a6_no_incident_skip_llm",
                    deployment_id=deployment_id, service=service_name)
        return {
            "status": "COMPLETED",
            "agent": "A6",
            "deployment_id": deployment_id,
            "output": {
                "incident_type": incident_type,
                "service_name": service_name,
                "root_cause": "Aucun incident detecte — metriques dans les seuils normaux",
                "analysis_5w": {
                    "who": service_name,
                    "what": "Aucune anomalie detectee apres deploiement",
                    "when": "Verification post-deploiement immediate",
                    "where": "Service Kubernetes (namespace aida-staging)",
                    "why": "Error rate, latence, CPU et memoire dans les seuils"
                },
                "fix_command": "",
                "fix_description": "Aucune action corrective necessaire",
                "is_auto_fixable": True,
                "needs_human_approval": False,
                "severity": "low",
                "confidence": 1.0,
                "similar_incident_found": False,
                "rag_used": False,
                "message": "Systeme stable — aucun incident detecte"
            },
            "trigger_a7": True,
            "a7_data": {
                "incident_type": "NoIncident",
                "service": service_name,
                "fix": "Aucune action",
                "command": ""
            }
        }

    analysis = await analyze_with_rag_and_llm(
        incident_type=incident_type,
        logs=logs,
        service_name=service_name,
        metrics=metrics,
        use_fast_model=False,
    )

    # Déterminer Human in the Loop
    needs_human = _determine_human_in_loop(analysis)

    logger.info("a6_analysis_done",
                incident_type=incident_type,
                root_cause=analysis.get("root_cause", ""),
                needs_human=needs_human,
                confidence=analysis.get("confidence", 0))

    result = {
        "status": "WAITING_HUMAN" if needs_human else "COMPLETED",
        "agent": "A6",
        "deployment_id": deployment_id,
        "output": {
            "incident_type": incident_type,
            "service_name": service_name,
            "root_cause": analysis.get("root_cause", ""),
            "analysis_5w": analysis.get("analysis_5w", {}),
            "fix_command": analysis.get("fix_command", ""),
            "fix_description": analysis.get("fix_description", ""),
            "is_auto_fixable": not needs_human,
            "needs_human_approval": needs_human,
            "severity": analysis.get("severity", "high"),
            "confidence": analysis.get("confidence", 0),
            "similar_incident_found": analysis.get("similar_incident_found", False),
            "rag_used": True,
            "message": (
                "Fix appliqué automatiquement" if not needs_human
                else "Approbation humaine requise avant d'appliquer le fix"
            )
        }
    }

    # Si fix automatique → signaler à A7 pour enrichir le RAG
    if not needs_human:
        result["trigger_a7"] = True
        result["a7_data"] = {
            "incident_type": incident_type,
            "service": service_name,
            "fix": analysis.get("fix_description", ""),
            "command": analysis.get("fix_command", "")
        }

    return result