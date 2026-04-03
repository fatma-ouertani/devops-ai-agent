"""
AIDA — Schémas Pydantic
Définit la structure de toutes les requêtes et réponses de l'API.
Pydantic valide automatiquement les types et génère la doc Swagger.
"""
from pydantic import BaseModel, Field
from typing import Optional
from enum import Enum


class DeploymentStrategy(str, Enum):
    ROLLING = "ROLLING"
    CANARY = "CANARY"
    BLUE_GREEN = "BLUE_GREEN"
    DARK_LAUNCH = "DARK_LAUNCH"
    DEFER = "DEFER"


class Environment(str, Enum):
    STAGING = "staging"
    PRODUCTION = "production"


class UserRole(str, Enum):
    VIEWER = "viewer"
    DEVELOPER = "developer"
    OPS = "ops"
    ADMIN = "admin"


class ChatRequest(BaseModel):
    """Requête principale — ce que l'utilisateur envoie."""
    message: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="La requête en langage naturel",
        example="déploie mon app Flask en staging"
    )
    repo_url: Optional[str] = Field(
        None,
        description="URL du repo Git (public ou privé)",
        example="https://github.com/user/flask-app"
    )
    environment: Optional[Environment] = Field(
        Environment.STAGING,
        description="Environnement cible"
    )

    class Config:
        json_schema_extra = {
            "example": {
                "message": "déploie mon app Flask en staging",
                "repo_url": "https://github.com/user/flask-app",
                "environment": "staging"
            }
        }


class ContextScores(BaseModel):
    """Les 4 scores calculés par l'Intent Compiler."""
    risk: int = Field(..., ge=0, le=100, description="Score de risque 0-100")
    cost: int = Field(..., ge=0, le=100, description="Score de coût 0-100")
    compliance: int = Field(..., ge=0, le=100, description="Score de conformité 0-100")
    urgency: int = Field(..., ge=0, le=100, description="Score d'urgence 0-100")


class IntentCompilerResponse(BaseModel):
    """Réponse de l'Intent Compiler avant confirmation."""
    strategy: DeploymentStrategy
    scores: ContextScores
    explanation: str
    alternative: Optional[str] = None
    confirmation_required: bool = True
    signals: dict = {}


class ChatResponse(BaseModel):
    """Réponse complète de l'API."""
    status: str
    message: str
    deployment_id: Optional[str] = None
    intent_compiler: Optional[IntentCompilerResponse] = None
    requires_confirmation: bool = False


class HealthResponse(BaseModel):
    """Réponse du health check."""
    status: str
    services: dict