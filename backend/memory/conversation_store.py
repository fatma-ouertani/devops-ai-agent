"""
AIDA Memory — Conversation Store (PostgreSQL)
Historique conversationnel persistant par session.

Table : aida_conversations
  session_id  — identifiant unique de session (UUID)
  user_id     — identifiant utilisateur (Keycloak sub)
  role        — "user" | "assistant"
  content     — message (tronqué à 2000 chars à l'écriture)
  created_at  — horodatage automatique
  metadata    — JSONB libre (tokens, model, confidence…)
"""
import json
import structlog
from datetime import datetime
from backend.config import settings

logger = structlog.get_logger()

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS aida_conversations (
    id          BIGSERIAL PRIMARY KEY,
    session_id  VARCHAR(100) NOT NULL,
    user_id     VARCHAR(100) NOT NULL DEFAULT 'anonymous',
    role        VARCHAR(20)  NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content     TEXT         NOT NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT NOW(),
    metadata    JSONB        NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_conv_session_time
    ON aida_conversations (session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_conv_user_time
    ON aida_conversations (user_id, created_at DESC);
"""


async def _get_conn():
    import asyncpg
    db_url = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")
    return await asyncpg.connect(db_url)


async def init_conversations_table() -> None:
    """Crée la table si elle n'existe pas — appelé au démarrage."""
    try:
        conn = await _get_conn()
        await conn.execute(CREATE_TABLE_SQL)
        await conn.close()
        logger.info("conversations_table_initialized")
    except Exception as e:
        logger.warning("conversations_table_init_failed", error=str(e))


async def save_message(
    session_id: str,
    user_id: str,
    role: str,
    content: str,
    metadata: dict = None,
) -> bool:
    """
    Persiste un message dans aida_conversations.
    Le contenu est tronqué à 2000 chars pour éviter les lignes trop lourdes.
    """
    if not session_id or not content:
        return False
    try:
        conn = await _get_conn()
        await conn.execute(
            """
            INSERT INTO aida_conversations (session_id, user_id, role, content, metadata)
            VALUES ($1, $2, $3, $4, $5)
            """,
            session_id or "unknown",
            user_id or "anonymous",
            role,
            content[:2000],
            json.dumps(metadata or {}),
        )
        await conn.close()
        return True
    except Exception as e:
        logger.warning("save_message_failed", session_id=session_id, error=str(e))
        return False


async def load_history(
    session_id: str,
    limit: int = 10,
) -> list[dict]:
    """
    Charge les N derniers messages d'une session dans l'ordre chronologique.
    Retourne une liste de dicts {role, content, created_at}.
    """
    if not session_id:
        return []
    try:
        conn = await _get_conn()
        rows = await conn.fetch(
            """
            SELECT role, content, created_at
            FROM aida_conversations
            WHERE session_id = $1
            ORDER BY created_at DESC
            LIMIT $2
            """,
            session_id,
            limit,
        )
        await conn.close()
        # Renvoyer dans l'ordre chronologique (plus ancien en premier)
        messages = [
            {
                "role": r["role"],
                "content": r["content"],
                "created_at": r["created_at"].isoformat() if isinstance(r["created_at"], datetime) else str(r["created_at"]),
            }
            for r in reversed(rows)
        ]
        logger.debug("history_loaded", session_id=session_id, messages=len(messages))
        return messages
    except Exception as e:
        logger.warning("load_history_failed", session_id=session_id, error=str(e))
        return []


async def get_session_summary(session_id: str) -> dict:
    """Stats légères d'une session (nb messages, première/dernière interaction)."""
    try:
        conn = await _get_conn()
        row = await conn.fetchrow(
            """
            SELECT
                COUNT(*)          AS total,
                MIN(created_at)   AS first_at,
                MAX(created_at)   AS last_at
            FROM aida_conversations
            WHERE session_id = $1
            """,
            session_id,
        )
        await conn.close()
        if row:
            return {
                "session_id": session_id,
                "total_messages": row["total"],
                "first_at": row["first_at"].isoformat() if row["first_at"] else None,
                "last_at": row["last_at"].isoformat() if row["last_at"] else None,
            }
    except Exception as e:
        logger.warning("session_summary_failed", error=str(e))
    return {"session_id": session_id, "total_messages": 0}
