"""
AIDA — Authentification Keycloak
Vérifie les tokens JWT à chaque requête.
Extrait le rôle de l'utilisateur (viewer/developer/ops/admin).
"""
import httpx
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import JWTError, jwt
from backend.config import settings
import structlog

logger = structlog.get_logger()
security = HTTPBearer()

# Cache de la clé publique Keycloak
# On la télécharge une fois et on la réutilise
_keycloak_public_key: str | None = None


async def get_keycloak_public_key() -> str:
    """
    Récupère la clé publique de Keycloak.
    Cette clé permet de vérifier la signature des tokens JWT.
    Keycloak signe avec sa clé privée → on vérifie avec sa clé publique.
    """
    global _keycloak_public_key
    if _keycloak_public_key:
        return _keycloak_public_key

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(settings.keycloak_jwks_url)
            if resp.status_code == 200:
                jwks = resp.json()
                # Keycloak retourne un ensemble de clés (JWKS)
                # On prend la première clé RSA
                for key in jwks.get("keys", []):
                    if key.get("use") == "sig":
                        from jose.utils import base64url_decode
                        import json
                        _keycloak_public_key = json.dumps(key)
                        return _keycloak_public_key
    except Exception as e:
        logger.warning("keycloak_key_fetch_failed", error=str(e))

    return None


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security)
) -> dict:
    """
    Dépendance FastAPI — vérifie le JWT à chaque requête protégée.

    Comment l'utiliser dans une route :
        @app.get("/deploy")
        async def deploy(user = Depends(get_current_user)):
            return {"user": user}
    """
    token = credentials.credentials

    # Mode développement — pas de Keycloak configuré
    # On accepte un token de test simple
    if settings.app_env == "development" and token == "dev-token":
        logger.info("auth_dev_mode", user="dev-user")
        return {
            "sub": "dev-user-id",
            "preferred_username": "developer",
            "email": "dev@aida.local",
            "roles": ["developer"],
            "role": "developer"
        }

    # Mode production — vérification JWT Keycloak réelle
    try:
        # Décode le token sans vérifier (pour lire le header)
        header = jwt.get_unverified_header(token)

        # Décode et vérifie le token
        payload = jwt.decode(
            token,
            settings.keycloak_jwks_url,
            algorithms=["RS256"],
            audience=settings.keycloak_client_id,
            options={"verify_aud": False}  # Simplifié pour dev
        )

        # Extrait les rôles depuis le token Keycloak
        realm_access = payload.get("realm_access", {})
        roles = realm_access.get("roles", [])

        # Détermine le rôle principal
        role = "viewer"
        for r in ["admin", "ops", "developer", "viewer"]:
            if r in roles:
                role = r
                break

        user = {
            "sub": payload.get("sub"),
            "preferred_username": payload.get("preferred_username", "unknown"),
            "email": payload.get("email", ""),
            "roles": roles,
            "role": role
        }

        logger.info("auth_success", username=user["preferred_username"], role=role)
        return user

    except JWTError as e:
        logger.warning("auth_failed", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token invalide ou expiré",
            headers={"WWW-Authenticate": "Bearer"},
        )


def require_role(required_role: str):
    """
    Factory de dépendances — vérifie le rôle de l'utilisateur.

    Hiérarchie des rôles :
        admin > ops > developer > viewer

    Utilisation dans une route :
        @app.post("/deploy/production")
        async def deploy_prod(user = Depends(require_role("ops"))):
            ...
    """
    # Hiérarchie : admin peut tout faire, viewer peut seulement lire
    role_hierarchy = {
        "viewer": 0,
        "developer": 1,
        "ops": 2,
        "admin": 3
    }

    async def role_checker(
        current_user: dict = Depends(get_current_user)
    ) -> dict:
        user_role = current_user.get("role", "viewer")
        user_level = role_hierarchy.get(user_role, 0)
        required_level = role_hierarchy.get(required_role, 0)

        if user_level < required_level:
            logger.warning(
                "auth_forbidden",
                username=current_user.get("preferred_username"),
                user_role=user_role,
                required_role=required_role
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Accès refusé. Rôle requis : {required_role}. Votre rôle : {user_role}"
            )

        return current_user

    return role_checker