"""
AIDA — Vault Client
Récupère les secrets depuis HashiCorp Vault.
Aucun secret n'est jamais écrit dans le code ou les logs.

Pourquoi Vault ?
- Le token GitHub dans .env → visible dans les logs, les backups, Git
- Le token GitHub dans Vault → chiffré AES-256, donné en mémoire vive uniquement
  au moment exact où un agent en a besoin, jamais loggué
"""
import httpx
import structlog
from backend.config import settings

logger = structlog.get_logger()


async def get_secret(path: str, key: str) -> str | None:
    """
    Récupère un secret depuis Vault.

    path : chemin dans Vault (ex: "github", "postgres", "aws")
    key  : nom du champ (ex: "token", "password", "api_key")

    Retourne la valeur ou None si non trouvé.
    """
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{settings.vault_addr}/v1/secret/data/{path}",
                headers={"X-Vault-Token": settings.vault_token}
            )
            if resp.status_code == 200:
                data = resp.json()
                value = data.get("data", {}).get("data", {}).get(key)
                if value:
                    logger.info("vault_secret_retrieved", path=path, key=key)
                    return value
                logger.warning("vault_secret_not_found", path=path, key=key)
            else:
                logger.warning("vault_request_failed",
                             path=path, status=resp.status_code)
    except Exception as e:
        logger.warning("vault_unavailable", error=str(e))

    # Fallback sur .env si Vault indisponible (dev uniquement)
    if path == "github" and key == "token":
        if settings.github_token:
            logger.warning("vault_fallback_env", key="GITHUB_TOKEN")
            return settings.github_token

    return None


async def get_github_token() -> str | None:
    """Récupère le token GitHub depuis Vault."""
    return await get_secret("github", "token")