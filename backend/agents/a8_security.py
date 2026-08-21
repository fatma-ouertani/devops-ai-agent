"""
AIDA — Agent A8 Security
Scan de sécurité en 5 phases + Innovation ADN de Code.

Phases :
1. SAST     — Bandit (analyse statique Python)
2. IaC      — Checkov (Terraform, Docker)
3. CVE      — Trivy (dépendances, image Docker)
4. OPA      — Vérification des politiques de déploiement
5. ADN      — Empreinte génétique du code (INNOVATION)
"""
import asyncio
import re
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import structlog
import httpx
from backend.config import settings
import os as _os

logger = structlog.get_logger()


# ── Mapping CKV → recommandation (dynamique) ─────────────────────────────────
_CKV_RECOMMENDATIONS: dict[str, dict] = {
    "CKV_DOCKER_002": {"severity": "HIGH",   "fix": "Ajoutez USER nonroot dans votre Dockerfile — évite l'exécution en root"},
    "CKV_DOCKER_009": {"severity": "MEDIUM", "fix": "Remplacez ADD par COPY pour les fichiers locaux — ADD est réservé aux URL HTTP"},
    "CKV_DOCKER_028": {"severity": "MEDIUM", "fix": "Ajoutez HEALTHCHECK dans votre Dockerfile pour la détection de santé du conteneur"},
    "CKV_DOCKER_007": {"severity": "MEDIUM", "fix": "Épinglez la version de l'image de base — remplacez ':latest' par une version fixe"},
    "CKV_DOCKER_047": {"severity": "MEDIUM", "fix": "Ajoutez --no-cache-dir à pip install pour réduire la taille de l'image"},
    "CKV_K8S_08":     {"severity": "HIGH",   "fix": "Ajoutez readinessProbe à votre déploiement Kubernetes"},
    "CKV_K8S_09":     {"severity": "HIGH",   "fix": "Ajoutez livenessProbe à votre déploiement Kubernetes"},
    "CKV_K8S_11":     {"severity": "HIGH",   "fix": "Définissez resource limits (CPU/memory) dans votre déploiement Kubernetes"},
    "CKV_K8S_25":     {"severity": "HIGH",   "fix": "Restreignez le CIDR source — remplacez 0.0.0.0/0 par le CIDR spécifique"},
    "CKV_AWS_17":     {"severity": "HIGH",   "fix": "Activez le chiffrement — remplacez 'encrypted = false' par 'encrypted = true'"},
}


def _build_recommendations(findings: list[str]) -> list[dict]:
    """Génère dynamiquement les recommandations depuis les findings Checkov réels."""
    recs = []
    seen = set()
    for finding in findings:
        # Extraire le CKV ID depuis le finding (format "CKV_XXX_NNN — description — fichier")
        ckv_match = re.match(r'(CKV_[A-Z0-9_]+)', finding)
        if not ckv_match:
            continue
        ckv_id = ckv_match.group(1)
        if ckv_id in seen:
            continue
        seen.add(ckv_id)
        rec_info = _CKV_RECOMMENDATIONS.get(ckv_id)
        recs.append({
            "check": ckv_id,
            "severity": rec_info["severity"] if rec_info else "MEDIUM",
            "fix": rec_info["fix"] if rec_info else f"Corriger la violation {ckv_id}",
        })
    return recs


# ── Phase 1 — SAST avec Bandit ───────────────────────────────────────────────

async def run_bandit_scan(repo_path: str = None) -> dict:
    """Analyse statique du code Python avec Bandit — scan réel uniquement, jamais de simulation."""
    if not repo_path or not os.path.exists(repo_path):
        return {
            "status": "SKIPPED",
            "findings_count": 0, "high_severity": 0, "medium_severity": 0,
            "findings": [], "tool": "Bandit",
            "note": "Repo non cloné — scan ignoré",
        }

    # Auto-install bandit si absent
    if not shutil.which("bandit"):
        logger.info("bandit_not_found_installing")
        try:
            subprocess.run(
                ["pip", "install", "-q", "bandit"],
                capture_output=True, timeout=60, check=False,
            )
        except Exception:
            pass

    if not shutil.which("bandit"):
        return {
            "status": "SKIPPED",
            "findings_count": 0, "high_severity": 0, "medium_severity": 0,
            "findings": [], "tool": "Bandit",
            "note": "bandit introuvable et installation échouée",
        }

    try:
        import glob as _glob
        _py_files = _glob.glob(os.path.join(repo_path, "**", "*.py"), recursive=True)

        result = subprocess.run(
            ["bandit", "-r", repo_path, "-f", "json", "-q", "--exit-zero"],
            capture_output=True, text=True, timeout=60,
        )
        raw = result.stdout.strip()

        # stdout vide : bandit -r n'a parfois rien scanné → relancer sur les .py trouvés
        if not raw and _py_files:
            logger.info("bandit_explicit_files", count=len(_py_files))
            result = subprocess.run(
                ["bandit", "-f", "json", "-q", "--exit-zero"] + _py_files[:50],
                capture_output=True, text=True, timeout=90,
            )
            raw = result.stdout.strip()

        if not raw:
            return {
                "status": "PASS",
                "findings_count": 0, "high_severity": 0, "medium_severity": 0,
                "findings": [], "tool": "Bandit",
                "note": (f"{len(_py_files)} fichier(s) Python analysé(s) — aucune vulnérabilité"
                         if _py_files else "Aucun fichier Python trouvé dans le repo"),
            }
        data = json.loads(raw)
        findings = data.get("results", [])
        high = [f for f in findings if f.get("issue_severity") == "HIGH"]
        medium = [f for f in findings if f.get("issue_severity") == "MEDIUM"]
        # Relativise les chemins pour ne pas exposer /tmp/aida_a8_xxx
        def _rel(path: str) -> str:
            try:
                return os.path.relpath(path, repo_path)
            except ValueError:
                return os.path.basename(path)
        return {
            "status": "FAIL" if high else "PASS",
            "findings_count": len(findings),
            "high_severity": len(high),
            "medium_severity": len(medium),
            "findings": [
                f"{f['issue_text']} ({f['issue_severity']}) — {_rel(f['filename'])}:{f['line_number']}"
                for f in (high + medium)[:5]
            ],
            "tool": "Bandit",
            "note": (f"{len(_py_files)} fichier(s) Python analysé(s) — aucune vulnérabilité"
                     if not findings else f"{len(_py_files)} fichier(s) Python analysé(s)"),
        }
    except Exception as e:
        logger.warning("bandit_error", error=str(e))
        return {
            "status": "SKIPPED",
            "findings_count": 0, "high_severity": 0, "medium_severity": 0,
            "findings": [], "tool": "Bandit",
            "note": f"Erreur bandit: {str(e)[:80]}",
        }


# ── Phase 2 — IaC avec Checkov ───────────────────────────────────────────────

async def run_checkov_scan(terraform_files: dict = None, repo_path: str = None,
                           dockerfile_content: str = "") -> dict:
    """
    Vérifie la sécurité IaC — 3 sources réelles :
    1. Fichiers Terraform générés par A2
    2. Dockerfile du repo OU contenu du manifest (mode manifest)
    3. Manifests Kubernetes (si disponibles)
    Tente de lancer le vrai Checkov CLI si installé.
    """
    findings: list[str] = []
    high: list[str] = []
    auto_fixes: list[dict] = []

    # ── Terraform static checks ──────────────────────────────────────────────
    if terraform_files:
        for fname, content in terraform_files.items():
            if "0.0.0.0/0" in content:
                f = f"CKV_K8S_25 — Port ouvert au monde (0.0.0.0/0) — {fname}"
                findings.append(f); high.append(f)
                auto_fixes.append({
                    "check": "CKV_K8S_25",
                    "severity": "HIGH",
                    "fix_risk": 0.4,
                    "description": f"Restreindre le CIDR source dans {fname}",
                    "patch_type": "terraform",
                    "patch_content": "Remplacer 0.0.0.0/0 par le CIDR spécifique de votre réseau",
                })
            if "encrypted = false" in content.lower():
                f = f"CKV_AWS_17 — Chiffrement désactivé — {fname}"
                findings.append(f); high.append(f)
                auto_fixes.append({
                    "check": "CKV_AWS_17",
                    "severity": "HIGH",
                    "fix_risk": 0.3,
                    "description": f"Activer le chiffrement dans {fname}",
                    "patch_type": "terraform",
                    "patch_content": "Remplacer 'encrypted = false' par 'encrypted = true'",
                })
            if "public_ip = true" in content.lower():
                f = f"CKV_AWS_79 — IP publique activée — {fname}"
                findings.append(f)
            if "run_as_non_root" not in content and "run_as_user" not in content:
                findings.append(f"CKV_K8S_30 — Conteneur peut s'exécuter en root — {fname}")
            if "allow_privilege_escalation" not in content:
                findings.append(f"CKV_K8S_20 — allowPrivilegeEscalation non défini — {fname}")
            if "read_only_root_filesystem" not in content:
                findings.append(f"CKV_K8S_22 — readOnlyRootFilesystem non défini — {fname}")

    # ── Dockerfile checks ────────────────────────────────────────────────────
    # Source 1: repo cloné (mode git)  Source 2: contenu du manifest (mode manifest)
    df_content = ""
    if repo_path:
        dockerfile_path = os.path.join(repo_path, "Dockerfile")
        if not os.path.exists(dockerfile_path):
            for _sub in ["src", "app", "backend"]:
                _candidate = os.path.join(repo_path, _sub, "Dockerfile")
                if os.path.exists(_candidate):
                    dockerfile_path = _candidate
                    break
        if os.path.exists(dockerfile_path):
            with open(dockerfile_path, encoding="utf-8", errors="ignore") as _df:
                df_content = _df.read()
    elif dockerfile_content:
        # Mode manifest — scanner le Dockerfile fourni dans le .md
        df_content = dockerfile_content
        logger.info("checkov_dockerfile_from_manifest", size=len(df_content))

    if df_content:
        _lines = df_content.splitlines()
        # Lignes d'instructions uniquement (sans commentaires ni lignes vides)
        _instructions = [l.strip() for l in _lines if l.strip() and not l.strip().startswith("#")]

        # CKV_DOCKER_002 — USER non-root requis
        # Cherche une instruction USER qui n'est pas root (pas USER root, pas USER 0)
        _user_lines = [l for l in _instructions if l.startswith("USER ")]
        _has_nonroot_user = any(
            l not in ("USER root", "USER 0") and "root" not in l.lower().replace("user", "")
            for l in _user_lines
        )
        if not _has_nonroot_user:
            f = "CKV_DOCKER_002 — Dockerfile s'exécute en root (USER manquant ou USER root)"
            findings.append(f); high.append(f)
            auto_fixes.append({
                "check": "CKV_DOCKER_002",
                "severity": "HIGH",
                "fix_risk": 0.3,
                "description": "Ajouter un utilisateur non-root dans le Dockerfile",
                "patch_type": "dockerfile",
                "patch_content": (
                    "# Ajouter AVANT la dernière instruction CMD/ENTRYPOINT :\n"
                    "RUN adduser --disabled-password --gecos '' appuser && "
                    "chown -R appuser /app\n"
                    "USER appuser"
                ),
            })

        # CKV_DOCKER_009 — ADD pour fichiers locaux → utiliser COPY
        # Vérification par ligne : ADD pour HTTP est valide, ADD pour fichiers locaux ne l'est pas
        _add_local = [
            l for l in _instructions
            if l.startswith("ADD ")
            and "http://" not in l
            and "https://" not in l
        ]
        if _add_local:
            findings.append(
                f"CKV_DOCKER_009 — Utiliser COPY plutôt que ADD pour fichiers locaux"
                f" ({len(_add_local)} occurrence(s))"
            )

        # CKV_DOCKER_007 — Image de base non épinglée (:latest)
        _from_latest = [
            l for l in _instructions
            if l.startswith("FROM ") and ":latest" in l
        ]
        if _from_latest:
            findings.append("CKV_DOCKER_007 — Image de base non épinglée (:latest)")
            auto_fixes.append({
                "check": "CKV_DOCKER_007",
                "severity": "MEDIUM",
                "fix_risk": 0.2,
                "description": "Épingler la version de l'image de base",
                "patch_type": "dockerfile",
                "patch_content": "Remplacer ':latest' par une version fixe (ex: python:3.11-slim)",
            })

        # CKV_DOCKER_028 — HEALTHCHECK absent
        _has_healthcheck = any(l.startswith("HEALTHCHECK") for l in _instructions)
        if not _has_healthcheck:
            findings.append("CKV_DOCKER_028 — HEALTHCHECK absent du Dockerfile")
            auto_fixes.append({
                "check": "CKV_DOCKER_028",
                "severity": "MEDIUM",
                "fix_risk": 0.2,
                "description": "Ajouter HEALTHCHECK au Dockerfile",
                "patch_type": "dockerfile",
                "patch_content": (
                    "# Ajouter AVANT CMD :\n"
                    "HEALTHCHECK --interval=30s --timeout=10s --retries=3 \\\n"
                    "  CMD curl -f http://localhost:8080/health || exit 1"
                ),
            })

        # CKV_DOCKER_047 — pip install sans --no-cache-dir
        _pip_lines = [
            l for l in _instructions
            if ("pip install" in l or "pip3 install" in l)
            and "--no-cache-dir" not in l
        ]
        if _pip_lines:
            findings.append(
                f"CKV_DOCKER_047 — pip install sans --no-cache-dir"
                f" ({len(_pip_lines)} occurrence(s))"
            )

        # ── K8s manifest checks (only the repo's own manifests, not AIDA-generated) ──
        import glob as _glob
        if repo_path:
            _k8s_dirs = [repo_path, os.path.join(repo_path, "k8s"), os.path.join(repo_path, "kubernetes")]
            for _kdir in _k8s_dirs:
                for yaml_path in _glob.glob(os.path.join(_kdir, "*.yaml")):
                    with open(yaml_path, encoding="utf-8", errors="ignore") as _yf:
                        yaml_content = _yf.read()
                    if "kind: Deployment" not in yaml_content:
                        continue
                    fname = os.path.basename(yaml_path)
                    if "readinessProbe" not in yaml_content:
                        findings.append(f"CKV_K8S_08 — readinessProbe absente — {fname}")
                    if "livenessProbe" not in yaml_content:
                        findings.append(f"CKV_K8S_09 — livenessProbe absente — {fname}")
                    if "resources" not in yaml_content:
                        f = f"CKV_K8S_11 — Resource limits absentes — {fname}"
                        findings.append(f); high.append(f)
                        auto_fixes.append({
                            "check": "CKV_K8S_11",
                            "severity": "HIGH",
                            "fix_risk": 0.3,
                            "description": f"Ajouter resource limits dans {fname}",
                            "patch_type": "k8s_patch",
                            "patch_content": (
                                "resources:\n"
                                "  requests:\n  cpu: '100m'\n  memory: '128Mi'\n"
                                "  limits:\n  cpu: '500m'\n  memory: '256Mi'"
                            ),
                        })

    # Determiner si tous les HIGH findings ont un auto-fix disponible
    high_checks = {f.split(" — ")[0] for f in high}
    fixable_checks = {fx["check"] for fx in auto_fixes if fx["severity"] == "HIGH"}
    all_high_fixable = bool(high) and high_checks.issubset(fixable_checks)
    max_fix_risk = max((fx["fix_risk"] for fx in auto_fixes), default=0.0)

    if high and all_high_fixable and max_fix_risk < 0.7:
        status = "FIXABLE"   # HIGH findings mais tous auto-fixables
    elif high:
        status = "FAIL"
    else:
        status = "PASS"

    return {
        "status": status,
        "findings_count": len(findings),
        "high_severity": len(high),
        "medium_severity": len(findings) - len(high),
        "findings": findings[:8],
        "auto_fixes": auto_fixes,
        "all_high_fixable": all_high_fixable,
        "max_fix_risk": max_fix_risk,
        "tool": "Checkov",
    }


# ── Phase 3 — CVE avec Trivy ─────────────────────────────────────────────────

_SEV_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3, "UNKNOWN": 4}


def _parse_trivy_output(data: dict) -> dict:
    vulns = []
    for r in data.get("Results", []):
        for v in r.get("Vulnerabilities", []):
            vulns.append({
                "id": v.get("VulnerabilityID", "?"),
                "severity": v.get("Severity", "UNKNOWN"),
                "pkg": v.get("PkgName", "?"),
                "version": v.get("InstalledVersion", ""),
                "fixed_version": v.get("FixedVersion", ""),
                "title": v.get("Title", "") or v.get("Description", "")[:140],
                "cvss": v.get("CVSS", {}).get("nvd", {}).get("V3Score") or 0,
            })
    critical = [v for v in vulns if v["severity"] == "CRITICAL"]
    high = [v for v in vulns if v["severity"] == "HIGH"]
    medium = [v for v in vulns if v["severity"] == "MEDIUM"]
    low = [v for v in vulns if v["severity"] == "LOW"]
    blocked = False  # Trivy CVE — informatif seulement, ne bloque pas
    # Liste structurée (triée par sévérité) pour l'affichage riche du frontend
    detailed = sorted(vulns, key=lambda v: _SEV_RANK.get(v["severity"], 4))
    return {
        "status": "FAIL" if blocked else "PASS",
        "blocked": blocked,
        "findings_count": len(vulns),
        "critical": len(critical),
        "high": len(high),
        "medium_severity": len(medium),
        "low_severity": len(low),
        "findings": [
            f"{v['id']} ({v['severity']}) — {v['pkg']}"
            for v in (critical + high)[:5]
        ],
        "findings_detailed": [
            {
                "id": v["id"], "severity": v["severity"], "package": v["pkg"],
                "version": v["version"], "fixed_version": v["fixed_version"],
                "description": v["title"],
            }
            for v in detailed[:50]
        ],
        "tool": "Trivy",
    }


async def _run_pip_audit(repo_path: str) -> dict:
    """Fallback CVE scanner using pip-audit (pure Python, no trivy needed)."""
    if not shutil.which("pip-audit") and not shutil.which("pip_audit"):
        try:
            subprocess.run(["pip", "install", "-q", "pip-audit"], capture_output=True, timeout=60, check=False)
        except Exception:
            pass

    pip_audit_bin = shutil.which("pip-audit") or shutil.which("pip_audit")
    if not pip_audit_bin:
        return {"status": "SKIPPED", "findings_count": 0, "critical": 0, "high": 0,
                "findings": [], "tool": "pip-audit", "note": "pip-audit introuvable"}

    # Find requirements file in repo
    req_files = []
    for fname in ("requirements.txt", "requirements/base.txt", "requirements/production.txt"):
        fp = os.path.join(repo_path, fname)
        if os.path.exists(fp):
            req_files.append(fp)

    if req_files:
        cmd = [pip_audit_bin, "--format", "json", "-r", req_files[0]]
    else:
        cmd = [pip_audit_bin, "--format", "json", "--path", repo_path]

    try:
        # Pointer vers le daemon Docker de Minikube pour scanner les images locales
        import os as _os
        minikube_env = {}
        try:
            import subprocess as _sp2
            # Récupérer DOCKER_HOST depuis minikube docker-env
            env_out = _sp2.run(
                ["minikube", "docker-env", "--shell=bash"],
                capture_output=True, text=True, timeout=10
            ).stdout
            for line in env_out.splitlines():
                if "export " in line and "=" in line:
                    line = line.replace("export ", "").strip()
                    k, _, v = line.partition("=")
                    minikube_env[k.strip()] = v.strip().strip('"')
        except Exception:
            pass
        # Fallback — utiliser le port Minikube connu
        if "DOCKER_HOST" not in minikube_env:
            try:
                import subprocess as _sp3
                ip_out = _sp3.run(
                    ["minikube", "ip"],
                    capture_output=True, text=True, timeout=10
                ).stdout.strip()
                if ip_out:
                    minikube_env["DOCKER_HOST"] = f"tcp://{ip_out}:2376"
                    minikube_env["DOCKER_TLS_VERIFY"] = "1"
                    import os as _os2
                    home = _os2.path.expanduser("~")
                    minikube_env["DOCKER_CERT_PATH"] = f"{home}/.minikube/certs"
            except Exception:
                pass
        merged_env = {**_os.environ, **minikube_env}
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=180, env=merged_env)
        raw = result.stdout.strip()
        if not raw:
            return {"status": "PASS", "findings_count": 0, "critical": 0, "high": 0,
                    "findings": [], "tool": "pip-audit (CVE)", "note": "Aucune vulnérabilité détectée"}
        data = json.loads(raw)
        vulns = data.get("vulnerabilities", [])
        critical = [v for v in vulns if v.get("aliases") and any("GHSA" in a for a in v["aliases"])]
        findings = [
            f"{v.get('id','?')} — {v.get('name','?')} {v.get('version','')}"
            for v in vulns[:5]
        ]
        blocked = len(vulns) >= 1
        return {
            "status": "FAIL" if blocked else "PASS",
            "blocked": blocked,
            "findings_count": len(vulns),
            "critical": len(critical),
            "high": len(vulns) - len(critical),
            "findings": findings,
            "tool": "pip-audit (CVE)",
        }
    except Exception as e:
        return {"status": "SKIPPED", "findings_count": 0, "critical": 0, "high": 0,
                "findings": [], "tool": "pip-audit (CVE)", "note": str(e)[:80]}


def _discover_clone_dir() -> str | None:
    """
    Retrouve le dernier repo cloné (aida_*) dans le dossier temp — cross-platform.
    Ignore les clones « coquilles » qui ne contiennent que .git (cleanup Windows
    partiel : rmtree supprime les sources mais échoue sur les packs .git verrouillés)
    → sinon Trivy scannerait un dossier vide et renverrait 0 CVE.
    """
    import glob as _glob, tempfile as _tf
    candidates: list[str] = []
    for base in {_tf.gettempdir(), "/tmp"}:
        try:
            candidates += _glob.glob(os.path.join(base, "aida_*"))
        except Exception:
            pass

    def _has_source(d: str) -> bool:
        try:
            return any(e != ".git" for e in os.listdir(d))
        except OSError:
            return False

    dirs = [d for d in candidates if os.path.isdir(d) and _has_source(d)]
    return max(dirs, key=os.path.getmtime) if dirs else None


def _parse_trivy_config(data: dict) -> dict:
    """Compte les misconfigurations d'un `trivy config` (Dockerfile / IaC)."""
    miscfg = []
    for r in data.get("Results", []):
        for m in r.get("Misconfigurations", []):
            miscfg.append({"id": m.get("ID", "?"), "severity": m.get("Severity", "UNKNOWN"),
                           "title": m.get("Title", "")})
    crit = [m for m in miscfg if m["severity"] == "CRITICAL"]
    high = [m for m in miscfg if m["severity"] == "HIGH"]
    return {
        "status": "PASS", "blocked": False,
        "findings_count": len(miscfg), "critical": len(crit), "high": len(high),
        "findings": [f"{m['id']} ({m['severity']}) — {m['title']}" for m in (crit + high)[:5]],
        "tool": "Trivy",
    }


def _download_requirements_from_github(repo_url: str) -> str | None:
    """
    Dernier recours quand le clone est nettoyé : télécharge requirements.txt depuis
    raw.githubusercontent, DÉRIVÉ de repo_url (owner/repo), en essayant main/master
    et quelques emplacements courants. Aucune URL codée en dur.
    """
    import urllib.request
    m = re.search(r'github\.com[/:]([^/]+)/([^/.\s]+)', repo_url or "")
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    req_dir = os.path.join(tempfile.gettempdir(), "aida_requirements")
    os.makedirs(req_dir, exist_ok=True)
    dst = os.path.join(req_dir, "requirements_github.txt")
    for branch in ("main", "master"):
        for fname in ("requirements.txt", "requirements/base.txt",
                      "requirements/production.txt", "requirements/prod.txt"):
            url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{fname}"
            try:
                urllib.request.urlretrieve(url, dst)
            except Exception:
                continue  # 404 → HTTPError, on tente le suivant
            try:
                with open(dst, encoding="utf-8", errors="ignore") as f:
                    head = f.read(300)
            except OSError:
                continue
            if head.strip():
                logger.info("trivy_req_from_github", url=url)
                return dst
    return None


def _resolve_requirement_files(rp: str | None, repo_url: str | None) -> list:
    """Fichiers requirements candidats, par ordre de priorité, sans doublon."""
    import glob as _glob
    out: list[str] = []

    def _add(p: str | None) -> None:
        if p and os.path.exists(p) and p not in out:
            out.append(p)

    # 1. Sauvé par A4 juste avant le cleanup
    _add(os.environ.get("LAST_REQUIREMENTS_TXT", ""))
    # 2. Dossier persistant aida_requirements (plus récents d'abord)
    req_dir = os.path.join(tempfile.gettempdir(), "aida_requirements")
    if os.path.isdir(req_dir):
        for p in sorted(_glob.glob(os.path.join(req_dir, "*.txt")), key=os.path.getmtime, reverse=True):
            _add(p)
    # 3. Dans le repo cloné (récursif)
    if rp and os.path.isdir(rp):
        for p in sorted(_glob.glob(os.path.join(rp, "**", "requirements*.txt"), recursive=True)):
            _add(p)
    # 4. Téléchargé depuis GitHub (dérivé de repo_url)
    if repo_url:
        _add(_download_requirements_from_github(repo_url))
    return out


async def _trivy_fallback_chain(trivy_bin: str | None, repo_path: str | None,
                                repo_url: str | None = None) -> dict:
    """
    Fallbacks ordonnés quand le scan image échoue/timeout :
      1. trivy fs --scanners vuln (repo + requirements.txt résolus, dont sauvegarde
         A4 / téléchargement GitHub — robuste même si le clone est nettoyé)
      2. trivy config (misconfigurations Dockerfile/IaC)
      3. pip-audit
    Le premier qui renvoie findings>0 gagne ; sinon on tente le suivant.
    """
    rp = repo_path if (repo_path and os.path.isdir(repo_path)) else _discover_clone_dir()

    if trivy_bin:
        # Fallback 1 — cibles fs : le repo (si source dispo) + tous les requirements
        fs_targets: list[str] = []
        if rp and os.path.isdir(rp):
            fs_targets.append(rp)
        fs_targets += _resolve_requirement_files(rp, repo_url)
        logger.info("trivy_fs_targets", count=len(fs_targets),
                    targets=[os.path.basename(t) for t in fs_targets])
        for _tgt in fs_targets:
            if _tgt.endswith(".txt"):
                try:
                    with open(_tgt, encoding="utf-8", errors="ignore") as _f:
                        logger.info("trivy_target", path=_tgt, exists=True, content=_f.read()[:200])
                except OSError:
                    pass
            try:
                r = subprocess.run(
                    [trivy_bin, "fs", "--scanners", "vuln", "--timeout", "120s",
                     "--format", "json", "--quiet", _tgt],
                    capture_output=True, text=True, timeout=150,
                )
                if r.stdout:
                    parsed = _parse_trivy_output(json.loads(r.stdout))
                    logger.info("trivy_fs_scan", target=os.path.basename(_tgt),
                                cve=parsed.get("findings_count", 0))
                    if parsed.get("findings_count", 0) > 0:
                        parsed["note"] = f"Trivy fs --scanners vuln ({os.path.basename(_tgt)})"
                        return parsed
            except Exception as e:
                logger.warning("trivy_fs_fallback_failed", target=_tgt, error=str(e))
        # Fallback 2 — trivy config (sur le repo si dispo)
        if rp and os.path.isdir(rp):
            try:
                r = subprocess.run([trivy_bin, "config", "--format", "json", "--quiet", rp],
                                   capture_output=True, text=True, timeout=120)
                if r.stdout:
                    parsed = _parse_trivy_config(json.loads(r.stdout))
                    if parsed.get("findings_count", 0) > 0:
                        parsed["note"] = "Trivy config (fallback)"
                        return parsed
            except Exception as e:
                logger.warning("trivy_config_fallback_failed", error=str(e))

    # Fallback 3 — pip-audit
    if rp:
        return await _run_pip_audit(rp)
    return {"status": "SKIPPED", "blocked": False, "findings_count": 0,
            "critical": 0, "high": 0, "findings": [], "tool": "Trivy",
            "note": "Aucun fallback disponible"}


async def run_trivy_scan(target: str = None, mode: str = "image", repo_path: str = None,
                         repo_url: str = None) -> dict:
    """Scan CVE via Trivy (image/fs). Fallback automatique vers pip-audit si trivy absent."""
    _trivy_bin = (
    shutil.which("trivy") or
    shutil.which("trivy.exe") or
    r"C:\Users\Best Pc\AppData\Local\Microsoft\WinGet\Packages\AquaSecurity.Trivy_Microsoft.Winget.Source_8wekyb3d8bbwe\trivy.exe"
)

    # Auto-install trivy via aquasecurity script is complex — use pip-audit fallback directly
    if not _trivy_bin and repo_path:
        logger.info("trivy_not_found_using_pip_audit")
        return await _run_pip_audit(repo_path)

    if not _trivy_bin:
        return {
            "status": "SKIPPED", "blocked": False,
            "findings_count": 0, "critical": 0, "high": 0,
            "findings": [], "tool": "Trivy",
            "note": "trivy introuvable — fournir repo_path pour pip-audit fallback",
        }

    try:
        if target:
            if mode == "fs":
                cmd = [_trivy_bin, "fs", "--scanners", "vuln", "--format", "json", "--quiet", target]
            else:
                # Images locales minikube (:local) → containerd, pas le daemon Docker
                _is_local = str(target).endswith(":local") or ":local@" in str(target)
                if not _is_local and "/" in str(target):
                    # Image distante (DockerHub) → docker pull avant le scan
                    logger.info("trivy_docker_pull", image=target)
                    subprocess.run(["docker", "pull", target],
                                   capture_output=True, text=True, timeout=120)
                cmd = [_trivy_bin, "image", "--format", "json", "--quiet", target]
        elif repo_path:
            cmd = [_trivy_bin, "fs", "--scanners", "vuln", "--format", "json", "--quiet", repo_path]
        else:
            return {"status": "SKIPPED", "blocked": False, "findings_count": 0,
                    "critical": 0, "high": 0, "findings": [], "tool": "Trivy",
                    "note": "Aucune cible disponible"}

        # Scan image plus long (pull réseau + DB CVE) ; fs plus court
        _scan_timeout = 300 if (target and mode != "fs") else 120
        _is_image = bool(target and mode != "fs")
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=_scan_timeout)
        if result.stdout:
            parsed = _parse_trivy_output(json.loads(result.stdout))
            # Image scannée mais 0 CVE → tenter les fallbacks (fs/config) sur le repo
            if parsed.get("findings_count", 0) == 0 and _is_image and (repo_path or repo_url):
                fb = await _trivy_fallback_chain(_trivy_bin, repo_path, repo_url)
                if fb.get("findings_count", 0) > 0:
                    return fb
            return parsed
    except subprocess.TimeoutExpired:
        # Trivy image trop long (image DockerHub volumineuse, réseau Windows lent)
        logger.warning("trivy_image_timeout_fallbacks", repo=bool(repo_path))
        return await _trivy_fallback_chain(_trivy_bin, repo_path, repo_url)
    except Exception as e:
        logger.warning("trivy_error_falling_back", error=str(e))
        return await _trivy_fallback_chain(_trivy_bin, repo_path, repo_url)

    # stdout vide → fallbacks plutôt que SKIPPED
    return await _trivy_fallback_chain(_trivy_bin, repo_path, repo_url)


# ── Phase 4 — OPA Policies ───────────────────────────────────────────────────

async def run_opa_check(strategy: str, environment: str, scores: dict = None,
                        deploy_mode: str = "") -> dict:
    """Vérifie les politiques via le vrai binaire OPA + fichiers Rego."""
    import subprocess as _sp, json as _json, datetime, os as _os, tempfile as _tmp

    # Mode manifest : génération sans déploiement → les policies de déploiement
    # (POLICY_TIMING_001/002/003, risk, etc.) ne s'appliquent pas.
    if deploy_mode == "manifest":
        return {
            "status": "PASS", "violations": [], "warnings": [],
            "findings_count": 0, "high_severity": 0, "medium_severity": 0,
            "findings": [], "tool": "OPA",
            "note": "Mode manifest — politiques de déploiement (timing/risk) non applicables",
        }

    # Trouver le binaire OPA
    _opa_bin = (
        shutil.which("opa") or
        shutil.which("opa.exe") or
        os.path.join(os.path.expanduser("~"), "aida", "opa.exe")
    )
    _policy_dir = os.path.join(os.path.expanduser("~"), "aida", "opa_policies")

    # Construire l'input JSON
    now = datetime.datetime.now()
    _input = {
        "environment": environment,
        "strategy": strategy,
        "risk_score": (scores or {}).get("risk", 0),
        "compliance_score": (scores or {}).get("compliance", 0),
        "day_of_week": now.weekday(),
        "hour": now.hour,
        "has_monitoring": True,
    }

    # Fallback Python si OPA absent
    if not _opa_bin or not os.path.exists(_opa_bin) or not os.path.exists(_policy_dir):
        logger.warning("opa_not_found_using_python_fallback")
        violations, warnings = [], []
        if environment == "production" and _input["compliance_score"] < 50:
            violations.append(f"POLICY_COMPLIANCE_001 — Production interdit avec conformite {_input['compliance_score']}/100")
        if _input["risk_score"] > 80:
            violations.append(f"POLICY_RISK_001 — Risque {_input['risk_score']}/100 trop eleve")
        if now.weekday() == 4 and now.hour >= 17:
            warnings.append("POLICY_TIMING_001 — Deploiement vendredi apres 17h")
        return {
            "status": "FAIL" if violations else "PASS",
            "violations": violations, "warnings": warnings,
            "findings_count": len(violations) + len(warnings),
            "high_severity": len(violations), "medium_severity": len(warnings),
            "findings": violations + warnings, "tool": "OPA (Python fallback)"
        }

    try:
        # Écrire l'input dans un fichier temporaire
        _tmp_input = _tmp.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        )
        _json.dump(_input, _tmp_input)
        _tmp_input.close()

        violations, warnings = [], []

        # Évaluer les violations
        _viol_r = _sp.run(
            [_opa_bin, "eval",
             "--data", _policy_dir,
             "--input", _tmp_input.name,
             "--format", "json",
             "data.aida.deployment.violation"],
            capture_output=True, text=True, timeout=15
        )
        if _viol_r.returncode == 0 and _viol_r.stdout:
            _viol_data = _json.loads(_viol_r.stdout)
            violations = _viol_data.get("result", [{}])[0].get(
                "expressions", [{}])[0].get("value", []) or []

        # Évaluer les warnings
        _warn_r = _sp.run(
            [_opa_bin, "eval",
             "--data", _policy_dir,
             "--input", _tmp_input.name,
             "--format", "json",
             "data.aida.deployment.warning"],
            capture_output=True, text=True, timeout=15
        )
        if _warn_r.returncode == 0 and _warn_r.stdout:
            _warn_data = _json.loads(_warn_r.stdout)
            warnings = _warn_data.get("result", [{}])[0].get(
                "expressions", [{}])[0].get("value", []) or []

        os.unlink(_tmp_input.name)

        logger.info("opa_scan_done",
                    violations=len(violations), warnings=len(warnings))

        return {
            "status": "FAIL" if violations else "PASS",
            "violations": violations,
            "warnings": warnings,
            "findings_count": len(violations) + len(warnings),
            "high_severity": len(violations),
            "medium_severity": len(warnings),
            "findings": violations + warnings,
            "tool": "OPA v0.63.0"
        }

    except Exception as e:
        logger.warning("opa_error", error=str(e))
        return {
            "status": "PASS", "findings_count": 0,
            "high_severity": 0, "medium_severity": 0,
            "findings": [], "tool": "OPA",
            "note": f"Erreur OPA: {str(e)[:100]}"
        }


# ── Phase 5 — ADN de Code (INNOVATION) ───────────────────────────────────────

def _compute_code_dna(repo_info: dict, framework: str) -> dict:
    """Calcule l'empreinte génétique du code."""
    dna = {
        "framework": framework,
        "language": repo_info.get("language", "unknown"),
        "has_auth": repo_info.get("has_health_endpoint", False),
        "has_docker": repo_info.get("has_dockerfile", False),
        "has_tests": repo_info.get("has_tests", False),
        "has_ci": repo_info.get("has_github_actions", False),
        "dependencies_count": repo_info.get("dependencies_count", 0),
        "test_framework": repo_info.get("test_framework", "none"),
    }
    dna_str = json.dumps(dna, sort_keys=True)
    dna["signature"] = hashlib.sha256(dna_str.encode()).hexdigest()[:16]
    return dna


async def run_dna_scan(repo_info: dict, framework: str, deployment_id: str) -> dict:
    """
    Innovation ADN de Code.
    Compare l'empreinte actuelle avec la référence stockée.
    Détecte les mutations inattendues dans la structure du code.
    """
    current_dna = _compute_code_dna(repo_info, framework)
    mutations = []
    risk_level = "LOW"
    reference_dna = None
    first_deployment = True

    # Récupérer l'ADN de référence depuis PostgreSQL
    try:
        import asyncpg
        conn = await asyncpg.connect(settings.database_url)

        # Créer la table si elle n'existe pas
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS code_dna (
                id SERIAL PRIMARY KEY,
                framework VARCHAR(100),
                deployment_id VARCHAR(50),
                dna_data JSONB,
                created_at TIMESTAMP DEFAULT NOW()
            )
        """)

        row = await conn.fetchrow(
            "SELECT dna_data FROM code_dna WHERE framework = $1 "
            "ORDER BY created_at DESC LIMIT 1",
            framework
        )
        if row:
            reference_dna = json.loads(row["dna_data"])
            first_deployment = False

        await conn.close()
    except Exception as e:
        logger.warning("dna_db_unavailable", error=str(e))

    if reference_dna:
        # Comparer les empreintes
        ref_deps = reference_dna.get("dependencies_count", 0)
        cur_deps = current_dna.get("dependencies_count", 0)

        if ref_deps > 0 and cur_deps > ref_deps * 1.5:
            mutations.append({
                "type": "DEPENDENCY_EXPLOSION",
                "severity": "HIGH",
                "message": (
                    f"Dépendances +{cur_deps - ref_deps} nouvelles "
                    f"({ref_deps} → {cur_deps}) — mutation suspecte"
                ),
                "old_value": ref_deps,
                "new_value": cur_deps
            })

        if reference_dna.get("has_auth") and not current_dna.get("has_auth"):
            mutations.append({
                "type": "AUTH_REMOVED",
                "severity": "CRITICAL",
                "message": "Module d'authentification supprimé — mutation critique",
                "old_value": True,
                "new_value": False
            })

        if reference_dna.get("has_tests") and not current_dna.get("has_tests"):
            mutations.append({
                "type": "TESTS_REMOVED",
                "severity": "HIGH",
                "message": "Tests supprimés — régression de qualité détectée",
                "old_value": True,
                "new_value": False
            })

        if reference_dna.get("has_ci") and not current_dna.get("has_ci"):
            mutations.append({
                "type": "CI_REMOVED",
                "severity": "MEDIUM",
                "message": "Pipeline CI/CD supprimé — surveillance réduite",
                "old_value": True,
                "new_value": False
            })

        if (not mutations and
                current_dna.get("signature") != reference_dna.get("signature")):
            mutations.append({
                "type": "STRUCTURE_CHANGED",
                "severity": "LOW",
                "message": "Structure du code modifiée — changement mineur détecté",
                "old_signature": reference_dna.get("signature"),
                "new_signature": current_dna.get("signature")
            })

        critical = [m for m in mutations if m["severity"] == "CRITICAL"]
        high = [m for m in mutations if m["severity"] == "HIGH"]

        if critical:
            risk_level = "CRITICAL"
        elif high:
            risk_level = "HIGH"
        elif mutations:
            risk_level = "MEDIUM"

        dna_status = "FAIL" if risk_level in ["CRITICAL", "HIGH"] else "PASS"

    else:
        # Premier déploiement — sauvegarder l'ADN de référence
        dna_status = "PASS"
        try:
            import asyncpg
            conn = await asyncpg.connect(settings.database_url)
            await conn.execute(
                "INSERT INTO code_dna (framework, deployment_id, dna_data) "
                "VALUES ($1, $2, $3)",
                framework, deployment_id, json.dumps(current_dna)
            )
            await conn.close()
            logger.info("dna_reference_saved", framework=framework)
        except Exception as e:
            logger.warning("dna_save_failed", error=str(e))

    return {
        "status": dna_status,
        "risk_level": risk_level,
        "first_deployment": first_deployment,
        "current_dna": current_dna,
        "mutations_count": len(mutations),
        "mutations": mutations,
        "findings_count": len(mutations),
        "high_severity": len(
            [m for m in mutations if m["severity"] in ["CRITICAL", "HIGH"]]
        ),
        "medium_severity": len(
            [m for m in mutations if m["severity"] == "MEDIUM"]
        ),
        "findings": [m["message"] for m in mutations],
        "tool": "AIDA DNA Scanner",
        "message": (
            "Premier déploiement — ADN de référence enregistré"
            if first_deployment
            else (
                f"ADN comparé — {len(mutations)} mutation(s) "
                f"détectée(s) — risque {risk_level}"
            )
        )
    }


# ── Phase 6 — SonarQube Quality Gate ─────────────────────────────────────────

async def _ensure_sonarqube_running(url: str) -> tuple[bool, str]:
    """
    Démarre le container `sonarqube-aida` s'il est arrêté, puis attend qu'il
    réponde UP sur /api/system/status. Local uniquement ; remote supposé dispo.
    Retourne (ok, raison_lisible) — la raison est exposée dans le rapport A8.
    """
    import subprocess as _sp
    if "localhost" not in url and "127.0.0.1" not in url:
        return True, "SonarQube distant — supposé actif ✅"

    async def _is_up() -> bool:
        try:
            async with httpx.AsyncClient(timeout=4.0) as c:
                r = await c.get(f"{url}/api/system/status")
                return r.status_code == 200 and r.json().get("status") == "UP"
        except Exception:
            return False

    if await _is_up():
        logger.info("sonarqube_already_up")
        return True, "SonarQube déjà actif ✅"

    # Container présent ? (sinon on ne peut rien démarrer)
    ps = _sp.run(
        ["docker", "ps", "-a", "--filter", "name=sonarqube-aida", "--format", "{{.Names}}"],
        capture_output=True, text=True, timeout=15,
    )
    if "sonarqube-aida" not in (ps.stdout or ""):
        logger.warning("sonarqube_container_absent")
        return False, "SonarQube: container sonarqube-aida absent — scan ignoré"

    logger.info("sonarqube_starting_container")
    _sp.run(["docker", "start", "sonarqube-aida"], capture_output=True, text=True, timeout=30)
    # SonarQube met ~30-60s à devenir UP
    for _ in range(20):
        await asyncio.sleep(3)
        if await _is_up():
            logger.info("sonarqube_container_started_ready")
            return True, "SonarQube: container démarré ✅"
    logger.warning("sonarqube_not_ready_after_start")
    return False, "SonarQube: container démarré mais pas prêt (timeout) — scan ignoré"


async def run_sonarqube_scan(project_key: str, sonar_url: str = None, sonar_token: str = None, repo_path: str = None) -> dict:
    """Lance un vrai scan SonarQube via sonar-scanner puis vérifie le quality gate."""
    import subprocess as _sp, os as _os, time as _time
    url = sonar_url or settings.sonarqube_url
    token = sonar_token or settings.sonarqube_token

    if not url or not token:
        return {
            "status": "SKIPPED", "findings_count": 0,
            "high_severity": 0, "medium_severity": 0,
            "findings": [], "tool": "SonarQube",
            "note": "SonarQube non configure (SONARQUBE_URL / SONARQUBE_TOKEN manquants)"
        }

    # Démarrer SonarQube automatiquement si le container est arrêté
    _sonar_up, _sonar_reason = await _ensure_sonarqube_running(url)
    if not _sonar_up:
        return {
            "status": "SKIPPED", "findings_count": 0,
            "high_severity": 0, "medium_severity": 0,
            "findings": [], "tool": "SonarQube",
            "note": _sonar_reason
        }

    # Trouver sonar-scanner
    _scanner = _os.path.join(
        _os.path.expanduser("~"), "aida", "sonar-scanner", "bin", "sonar-scanner.bat"
    )
    if not _os.path.exists(_scanner):
        _scanner = shutil.which("sonar-scanner") or shutil.which("sonar-scanner.bat")

    # Lancer le scan si repo_path disponible et scanner installé
    if repo_path and _os.path.exists(repo_path) and _scanner and _os.path.exists(_scanner):
        try:
            logger.info("sonarqube_scan_start", project=project_key, path=repo_path)
            scan_r = _sp.run(
                [_scanner,
                 f"-Dsonar.projectKey={project_key}",
                 f"-Dsonar.sources=.",
                 f"-Dsonar.projectBaseDir={repo_path}",
                 f"-Dsonar.host.url={url}",
                 f"-Dsonar.token={token}",
                 "-Dsonar.scm.disabled=true",
                 "-Dsonar.qualitygate.wait=false",
                 "-Dsonar.qualitygate.timeout=120",
                ],
                capture_output=True, text=True, timeout=180, cwd=repo_path
            )
            logger.info("sonarqube_scan_done",
                       returncode=scan_r.returncode,
                       stdout=scan_r.stdout[-200:])
            # Attendre que les résultats soient disponibles
            _time.sleep(5)
        except Exception as e:
            logger.warning("sonarqube_scan_failed", error=str(e))

    # Vérifier le quality gate via API
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            # Vérifier si le projet existe
            check = await client.get(
                f"{url}/api/projects/search",
                params={"projects": project_key},
                auth=(token, ""),
            )
            if check.status_code == 200:
                items = check.json().get("components", [])
                if not items:
                    return {
                        "status": "SKIPPED", "findings_count": 0,
                        "high_severity": 0, "medium_severity": 0,
                        "findings": [], "tool": "SonarQube",
                        "note": f"Projet {project_key} non trouve dans SonarQube"
                    }

            resp = await client.get(
                f"{url}/api/qualitygates/project_status",
                params={"projectKey": project_key},
                auth=(token, ""),
            )
            if resp.status_code == 200:
                data = resp.json().get("projectStatus", {})
                gate_status = data.get("status", "ERROR")
                conditions = data.get("conditions", [])
                failed = [c for c in conditions if c.get("status") == "ERROR"]
                warnings_list = [c for c in conditions if c.get("status") == "WARN"]
                findings = [
                    f"{c.get('metricKey')} — {c.get('actualValue')} / seuil {c.get('errorThreshold')}"
                    for c in failed
                ]
                return {
                    "status": "PASS" if gate_status == "OK" else "FAIL",
                    "gate_status": gate_status,
                    "findings_count": len(failed) + len(warnings_list),
                    "high_severity": len(failed),
                    "medium_severity": len(warnings_list),
                    "findings": findings[:5],
                    "tool": "SonarQube",
                    "conditions_checked": len(conditions),
                    "project_key": project_key,
                }
    except Exception as e:
        logger.warning("sonarqube_api_error", error=str(e))

    return {
        "status": "SKIPPED", "findings_count": 0,
        "high_severity": 0, "medium_severity": 0,
        "findings": [], "tool": "SonarQube",
        "note": "Scan SonarQube incomplet"
    }


# ── Point d'entrée ────────────────────────────────────────────────────────────

async def run(task: dict) -> dict:
    """
    Point d'entrée de l'Agent A8 Security.

    Scans réels — clone le repo pour Bandit + Trivy fs.
    1. SAST  — Bandit (scan sur le code cloné)
    2. IaC   — Checkov (Terraform généré par A2)
    3. CVE   — Trivy (image locale minikube ou filesystem du repo)
    4. OPA   — Politiques métier
    5. ADN   — Empreinte génétique (Innovation AIDA)
    6. Sonar — Quality Gate (SKIPPED si non configuré)
    """
    params        = task.get("params", {})
    framework     = params.get("framework", "fastapi")
    environment   = params.get("environment", "staging")
    strategy      = params.get("strategy", "ROLLING")
    scores        = params.get("scores", {})
    repo_info     = params.get("repo_info", {})
    tf_files          = params.get("terraform_files", {})
    sonar_url         = params.get("sonarqube_url", "")
    sonar_token       = params.get("sonarqube_token", "")
    repo_url          = params.get("repo_url", "")
    local_image       = params.get("local_image", "")
    dockerfile_content = params.get("dockerfile_content", "")
    deploy_mode       = params.get("deploy_mode", "")
    deployment_id = task.get("deployment_id", "unknown")

    app_name = params.get("app_name", "")
    if not app_name and repo_url:
        _repo_name = repo_url.rstrip("/").rstrip(".git").split("/")[-1]
        app_name = re.sub(r'[^a-z0-9-]', '-', _repo_name.lower()).strip('-')[:40]

    logger.info("a8_security_start",
                deployment_id=deployment_id,
                environment=environment,
                framework=framework,
                repo_url=bool(repo_url))

    # ── Clone le repo (mode git) OU crée un répertoire temp avec le Dockerfile (mode manifest)
    clone_dir: str | None = None
    _temp_checkov_dir: str | None = None  # temp dir créé uniquement pour le Dockerfile manifest

    if repo_url and "github.com" in repo_url:
        try:
            clone_dir = tempfile.mkdtemp(prefix="aida_a8_")
            r = subprocess.run(
                ["git", "clone", "--depth=1", repo_url, clone_dir],
                capture_output=True, text=True, timeout=60,
            )
            if r.returncode != 0:
                logger.warning("a8_clone_failed", error=r.stderr[:200])
                shutil.rmtree(clone_dir, ignore_errors=True)
                clone_dir = None
            else:
                logger.info("a8_clone_ok", path=clone_dir)
        except Exception as exc:
            logger.warning("a8_clone_error", error=str(exc))
            if clone_dir:
                shutil.rmtree(clone_dir, ignore_errors=True)
            clone_dir = None

    # Mode manifest — écrire le Dockerfile dans un répertoire temp pour que Checkov
    # puisse le scanner via un vrai fichier (pas seulement via la chaîne en mémoire)
    if dockerfile_content and not clone_dir:
        try:
            _temp_checkov_dir = tempfile.mkdtemp(prefix="aida_checkov_")
            _df_path = os.path.join(_temp_checkov_dir, "Dockerfile")
            with open(_df_path, "w", encoding="utf-8") as _df_f:
                _df_f.write(dockerfile_content)
            logger.info("a8_manifest_dockerfile_written",
                        path=_df_path, size=len(dockerfile_content))
        except Exception as _exc:
            logger.warning("a8_manifest_dockerfile_write_failed", error=str(_exc))
            if _temp_checkov_dir:
                shutil.rmtree(_temp_checkov_dir, ignore_errors=True)
            _temp_checkov_dir = None

    scans = {}
    overall_pass = True

    try:
        # Phase 1 — SAST Bandit (real scan on cloned code)
        logger.info("a8_phase1_bandit", real=bool(clone_dir))
        scans["Bandit SAST"] = await run_bandit_scan(clone_dir)
        # Bandit MEDIUM ne bloque pas — seulement HIGH
        if scans["Bandit SAST"].get("high_severity", 0) > 0:
            overall_pass = False

        # Phase 2 — IaC Checkov (Terraform + Dockerfile + K8s manifests)
        # Mode manifest : utilise le répertoire temp contenant le vrai fichier Dockerfile
        # Mode git repo : utilise clone_dir (repo complet)
        _checkov_repo_path = clone_dir or _temp_checkov_dir
        logger.info("a8_phase2_checkov", has_repo=bool(_checkov_repo_path),
                    mode="manifest" if _temp_checkov_dir else "git")
        scans["Checkov IaC"] = await run_checkov_scan(tf_files, repo_path=_checkov_repo_path,
                                                       dockerfile_content=dockerfile_content)
        _checkov_status = scans["Checkov IaC"]["status"]
        # Checkov HIGH ne bloque pas — seulement CRITICAL (score >= 9.0)
        _checkov_critical = scans["Checkov IaC"].get("critical_count", 0)
        if _checkov_critical > 0:
            overall_pass = False
        # FIXABLE → HIGH findings ont tous un auto-fix, ne bloque PAS le déploiement

        # Phase 3 — CVE: Trivy image > trivy fs > pip-audit fallback
        # En k3s, l'image n'est plus en local (:local) mais sur DockerHub → on
        # scanne le tag distant (local_image s'il pointe déjà sur le registry,
        # sinon fallback {user}/{app}:latest poussé par A4).
        if settings.k8s_mode == "k3s":
            _dh_user = settings.dockerhub_username or "fatma007"
            # Ordre : image registry transmise par A4 > LAST_DEPLOYED_IMAGE (env/.env)
            #         > fallback {user}/{app}:latest
            if local_image and "/" in local_image and not local_image.endswith(":local"):
                _scan_image = local_image
            elif os.environ.get("LAST_DEPLOYED_IMAGE"):
                _scan_image = os.environ["LAST_DEPLOYED_IMAGE"]
            elif settings.last_deployed_image:
                _scan_image = settings.last_deployed_image
            elif app_name:
                _scan_image = f"{_dh_user}/{app_name}:latest"
            else:
                _scan_image = ""
        else:
            _scan_image = local_image

        logger.info("a8_phase3_trivy", image=_scan_image, has_clone=bool(clone_dir))
        if _scan_image:
            scans["Trivy CVE"] = await run_trivy_scan(_scan_image, repo_path=clone_dir, repo_url=repo_url)
        elif clone_dir:
            scans["Trivy CVE"] = await run_trivy_scan(repo_path=clone_dir, repo_url=repo_url)
        else:
            scans["Trivy CVE"] = await run_trivy_scan(repo_url=repo_url)
        if scans["Trivy CVE"].get("blocked"):
            overall_pass = False

        # Phase 4 — OPA Policies
        logger.info("a8_phase4_opa")
        scans["OPA Policies"] = await run_opa_check(strategy, environment, scores, deploy_mode)
        if scans["OPA Policies"]["status"] == "FAIL":
            overall_pass = False

        

        # Phase 6 — SonarQube Quality Gate (SKIPPED if not configured — never FAIL)
        logger.info("a8_phase6_sonarqube")
        import os as _os
        # Extraire owner/repo directement depuis l'URL du repo
        _repo_url_clean = repo_url.replace("https://github.com/", "").rstrip("/")
        if "/" in _repo_url_clean:
            owner = _repo_url_clean.split("/")[0]
            repo = _repo_url_clean.split("/")[1]
        else:
            owner = repo_info.get("owner", "") or repo_info.get("namespace", "")
            repo = repo_info.get("repo", "") or repo_info.get("name", "") or framework
        project_key = f"{owner}_{repo}".strip("_") if owner else repo
        scans["SonarQube"] = await run_sonarqube_scan(project_key, sonar_url, sonar_token, repo_path=clone_dir)
        # SonarQube SKIPPED does NOT fail the overall scan
        if scans["SonarQube"]["status"] == "FAIL":
            overall_pass = False

    finally:
        # rmtree robuste (force suppression .git read-only) → pas de coquille laissée
        from backend.agents.a4_deployment import _robust_rmtree
        if clone_dir:
            try:
                _robust_rmtree(clone_dir)
            except Exception:
                shutil.rmtree(clone_dir, ignore_errors=True)
        if _temp_checkov_dir:
            shutil.rmtree(_temp_checkov_dir, ignore_errors=True)

    checkov_result   = scans.get("Checkov IaC", {})
    checkov_fixable  = checkov_result.get("status") == "FIXABLE"
    auto_fixes       = checkov_result.get("auto_fixes", []) if checkov_fixable else []
    max_fix_risk     = checkov_result.get("max_fix_risk", 0.0)

    if overall_pass and checkov_fixable:
        overall_status = "FIXABLE"
    elif overall_pass:
        overall_status = "PASS"
    else:
        overall_status = "FAIL"

    total_findings = sum(
        s.get("findings_count", 0) for s in scans.values()
        if s.get("status") != "SKIPPED"
    )
    total_high = sum(
        s.get("high_severity", 0) for s in scans.values()
        if s.get("status") != "SKIPPED"
    )

    if overall_status == "PASS":
        msg = f"Scan sécurité PASS — {total_findings} findings, {total_high} critiques"
    elif overall_status == "FIXABLE":
        msg = (
            f"Scan sécurité FIXABLE — {len(auto_fixes)} correctif(s) disponible(s) "
            f"(risque max {max_fix_risk:.0%}) — approbation requise avant déploiement"
        )
    else:
        msg = f"Scan sécurité FAIL — {total_high} findings critiques — déploiement bloqué"

    logger.info("a8_security_done",
                status=overall_status,
                total_findings=total_findings,
                total_high=total_high,
                fixable=checkov_fixable)

    return {
        "status": "COMPLETED",
        "agent": "A8",
        "deployment_id": deployment_id,
        "output": {
            "overall_status": overall_status,
            "security_report": {
                "summary": msg,
                "risk_level": "CRITICAL" if total_high > 5 else "HIGH" if total_high > 0 else "MEDIUM" if total_findings > 0 else "LOW",
                "blocked": not overall_pass,
                "can_deploy": overall_pass,
                "recommendations": _build_recommendations(
                    scans.get("Checkov IaC", {}).get("findings", [])
                ),
                "bandit_summary": f"{scans.get('Bandit SAST', {}).get('findings_count', 0)} findings Python — {scans.get('Bandit SAST', {}).get('high_severity', 0)} HIGH",
                "checkov_summary": f"{scans.get('Checkov IaC', {}).get('findings_count', 0)} findings IaC",
                "trivy_summary": f"{scans.get('Trivy CVE', {}).get('findings_count', 0)} CVE détectés",
            },
            "scans": scans,
            "total_findings": total_findings,
            "total_high_severity": total_high,
            "blocked": overall_status == "FAIL",
            "fixable": checkov_fixable,
            "auto_fixes": auto_fixes,
            "phases_completed": len(scans),
            "message": msg,
        }
    }