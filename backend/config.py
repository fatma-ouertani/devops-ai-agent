"""
AIDA — Configuration centrale
Lit toutes les variables depuis .env
Une seule source de vérité pour toute la configuration.
"""
from functools import lru_cache
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    aida_apply_k8s: bool = True

    # ── Application ──────────────────────────────
    app_env: str = "development"
    app_debug: bool = True
    app_secret_key: str = "change-me-in-production"
    log_level: str = "INFO"

    # ── PostgreSQL ───────────────────────────────
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "devops_ai_db"
    postgres_user: str = "aida_user"
    postgres_password: str = "aida_password_2025"

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    # ── Redis ────────────────────────────────────
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_url: str = "redis://localhost:6379"

    # ── Keycloak ─────────────────────────────────
    keycloak_url: str = "http://localhost:8081"
    keycloak_realm: str = "aida-realm"
    keycloak_client_id: str = "aida-backend"
    keycloak_client_secret: str = ""

    @property
    def keycloak_jwks_url(self) -> str:
        return (
            f"{self.keycloak_url}/realms/{self.keycloak_realm}"
            f"/protocol/openid-connect/certs"
        )

    # ── HashiCorp Vault ──────────────────────────
    vault_addr: str = "http://localhost:8200"
    vault_token: str = "devroot"
    # ── ChromaDB ─────────────────────────────────
    chroma_host: str = "localhost"
    chroma_port: int = 8001

    @property
    def chroma_url(self) -> str:
        return f"http://{self.chroma_host}:{self.chroma_port}"

    # ── Ollama + LLMs ────────────────────────────
    # Modèles choisis selon LMArena benchmarks 2026
    ollama_host: str = "http://localhost:11434"

    # qwen3:8b — meilleur raisonnement multilingue (français inclus)
    # Utilisation : Planner, Guard LLM, Intent Compiler
    ollama_model_planner: str = "qwen3:8b"

    # qwen3:8b aussi pour Guard — même profil de tâche
    ollama_model_guard: str = "qwen3:8b"

    # qwen3:8b pour Intent Compiler — génère des explications claires
    ollama_model_intent: str = "qwen3:8b"

    # qwen2.5-coder:7b — meilleur modèle de code open-source sur Ollama 2026
    # Utilisation : A2 Infra (Terraform), A3 CI/CD (YAML), A4 Deploy (K8s)
    ollama_model_coder: str = "qwen2.5-coder:7b"

    # deepseek-r1:14b — raisonnement complexe avec chain-of-thought
    # Utilisation : A6 Debug (Root Cause Analysis), A8 Security
    ollama_model_reasoning: str = "deepseek-r1:14b"

    # gemma3:4b — léger (4.2 GB RAM), tourne en continu
    # Utilisation : A5 Monitor, A7 Feedback
    ollama_model_light: str = "gemma3:4b"

    # ── Monitoring ───────────────────────────────
    prometheus_url: str = "http://localhost:9091"
    grafana_url: str = "http://localhost:3000"
    grafana_api_key: str = ""

    # ── SonarQube ────────────────────────────────
    sonarqube_url: str = ""
    sonarqube_token: str = ""

    # ── DockerHub / Container Registry ──────────
    dockerhub_username: str = ""   # ex: "ofatma02"
    dockerhub_token: str = ""      # DockerHub access token (Settings → Security)
    # Si vides → build local dans minikube uniquement (pas de push)

    # ── Kubernetes (minikube local OU K3s Azure) ────────────────
    # k8s_mode pilote tout l'agent A4 : "minikube" (local) ou "k3s" (Azure).
    k8s_mode: str = "minikube"
    k8s_server: str = "https://172.160.248.111:6443"
    # Chemin du kubeconfig Azure (requis quand k8s_mode="k3s").
    k8s_kubeconfig: str = ""
    # Accès SSH au noeud K3s pour importer l'image dans containerd (mode k3s).
    # Le mot de passe vit ici/.env, jamais en dur dans le code source.
    k3s_host: str = "172.160.248.111"
    k3s_ssh_user: str = "azureuser"
    k3s_ssh_password: str = ""
    # NodePort de repli si le Service n'expose pas encore de port.
    k3s_nodeport_default: int = 30080
    # Forcer `docker build --no-cache` (rarement utile : le tag unique + pull
    # Always règlent déjà la staleness ; --no-cache ralentit chaque build).
    docker_build_no_cache: bool = False
    # Dernière image déployée (écrite par A4 dans os.environ après push DockerHub,
    # lue par A8 pour le scan Trivy). Valeur .env = repli au démarrage.
    last_deployed_image: str = ""

    # ── Secrets ──────────────────────────────────
    github_token: str = ""

    # ── AIDA runtime preferences (written by ConfigWindow) ───────────────────
    aida_default_environment: str = "staging"
    aida_default_repo_url: str = ""

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False
        extra = "ignore"   # accepte les clés .env inconnues sans crash


@lru_cache()
def get_settings() -> Settings:
    return Settings()


settings = get_settings()