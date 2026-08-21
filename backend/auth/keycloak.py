"""
AIDA — Authentification JWT avec 4 rôles
Remplace Keycloak par une auth JWT locale fonctionnelle.
4 rôles : viewer < developer < ops < admin
"""
import os
from datetime import datetime, timedelta
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import JWTError, jwt
from backend.config import settings
import structlog

logger = structlog.get_logger()
security = HTTPBearer()

# ── Configuration JWT ─────────────────────────────────────────────────────────
JWT_SECRET = os.environ.get("JWT_SECRET", "aida-jwt-secret-2026-change-in-production")
JWT_ALGORITHM = "HS256"
JWT_EXPIRY_HOURS = 24

# ── Hiérarchie des rôles ──────────────────────────────────────────────────────
ROLE_HIERARCHY = {
    "viewer":    1,   # Peut voir les déploiements et métriques
    "developer": 2,   # Peut lancer des déploiements
    "ops":       3,   # Peut gérer l'infrastructure et les secrets
    "admin":     4,   # Accès complet + gestion des utilisateurs
}

# ── Utilisateurs pré-configurés (en production → base de données) ─────────────
USERS_DB = {
     "ofatma": {
        "username": "ofatma",
        "password": "esprit2026",
        "role": "admin",
        "email": "ofatma@aida.esprit.tn",
        "full_name": "fatma Ouertani",
    },
    "admin": {
        "username": "admin",
        "password": "admin123",
        "role": "admin",
        "email": "admin@aida.local",
        "full_name": "AIDA Administrator",
    },
    "ops": {
        "username": "ops",
        "password": "ops123",
        "role": "ops",
        "email": "ops@aida.local",
        "full_name": "DevOps Engineer",
    },
    "developer": {
        "username": "developer",
        "password": "dev123",
        "role": "developer",
        "email": "developer@aida.local",
        "full_name": "Software Developer",
    },
    "viewer": {
        "username": "viewer",
        "password": "view123",
        "role": "viewer",
        "email": "viewer@aida.local",
        "full_name": "Read-Only Viewer",
    },
}

# ── Permissions par rôle ──────────────────────────────────────────────────────
ROLE_PERMISSIONS = {
    "viewer": [
        "GET /api/v1/memory/episodes",
        "GET /api/v1/monitoring/metrics",
        "GET /api/v1/k8s/status",
        "GET /api/v1/pipeline/last",
    ],
    "developer": [
        "POST /api/v1/chat/stream",
        "POST /api/v1/manifest/parse",
        "GET /api/v1/evaluation/results",
        "POST /api/v1/evaluation/run",
    ],
    "ops": [
        "POST /api/v1/debug/confirm-fix",
        "GET /api/v1/vault/github-token-status",
        "POST /api/v1/deploy/dual",
    ],
    "admin": [
        "GET /api/v1/config",
        "POST /api/v1/config",
        "DELETE /api/v1/*",
    ],
}


def get_role_permissions(role: str) -> list:
    """Retourne toutes les permissions d'un rôle (cumulatives)."""
    permissions = []
    for r, _ in sorted(ROLE_HIERARCHY.items(), key=lambda x: x[1]):
        permissions.extend(ROLE_PERMISSIONS.get(r, []))
        if r == role:
            break
    return permissions


# ── Création de token JWT ─────────────────────────────────────────────────────
def create_access_token(user: dict) -> str:
    """Crée un token JWT signé pour un utilisateur."""
    payload = {
        "sub": user["username"],
        "preferred_username": user["username"],
        "email": user["email"],
        "role": user["role"],
        "roles": [user["role"]],
        "full_name": user.get("full_name", ""),
        "exp": datetime.utcnow() + timedelta(hours=JWT_EXPIRY_HOURS),
        "iat": datetime.utcnow(),
        "iss": "aida-auth",
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


# ── Vérification du token JWT ─────────────────────────────────────────────────
async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> dict:
    """
    Dépendance FastAPI — vérifie le JWT à chaque requête.
    Accepte :
    1. Token JWT signé par AIDA
    2. dev-token en mode développement (rôle admin)
    """
    token = credentials.credentials

    # Mode développement — dev-token accepté avec rôle admin
    if settings.app_env == "development" and token == "dev-token":
        logger.info("auth_dev_mode", user="dev-user")
        return {
            "sub": "dev-user-id",
            "preferred_username": "developer",
            "email": "dev@aida.local",
            "roles": ["developer", "ops", "admin"],
            "role": "admin",
            "full_name": "Dev User (admin mode)",
        }

    # Vérification JWT réelle
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        username = payload.get("sub")
        role = payload.get("role", "viewer")
        if not username:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token invalide — sub manquant",
                headers={"WWW-Authenticate": "Bearer"},
            )
        logger.info("auth_success", username=username, role=role)
        return {
            "sub": payload.get("sub"),
            "preferred_username": username,
            "email": payload.get("email", ""),
            "role": role,
            "roles": [role],
            "full_name": payload.get("full_name", ""),
        }
    except JWTError as e:
        logger.warning("auth_jwt_error", error=str(e))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Token JWT invalide : {str(e)}",
            headers={"WWW-Authenticate": "Bearer"},
        )


# ── Vérification des rôles ────────────────────────────────────────────────────
def require_role(required_role: str):
    """
    Dépendance FastAPI — vérifie que l'utilisateur a le bon rôle.
    Usage : @app.post("/deploy", dependencies=[Depends(require_role("developer"))])
    """
    async def role_checker(
        current_user: dict = Depends(get_current_user),
    ) -> dict:
        user_role = current_user.get("role", "viewer")
        user_level = ROLE_HIERARCHY.get(user_role, 0)
        required_level = ROLE_HIERARCHY.get(required_role, 0)
        if user_level < required_level:
            logger.warning(
                "auth_forbidden",
                username=current_user.get("preferred_username"),
                user_role=user_role,
                required_role=required_role,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Accès refusé. Rôle requis : {required_role}. Votre rôle : {user_role}",
            )
        return current_user
    return role_checker
