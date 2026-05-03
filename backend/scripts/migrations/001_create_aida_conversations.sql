-- Migration 001 : table aida_conversations
-- Historique conversationnel persistant par session (OPTIMISATION 6)
-- Remplace le stockage Redis éphémère pour les échanges utilisateur/assistant.
--
-- Usage :
--   psql $DATABASE_URL -f backend/scripts/migrations/001_create_aida_conversations.sql

CREATE TABLE IF NOT EXISTS aida_conversations (
    id          BIGSERIAL    PRIMARY KEY,
    session_id  VARCHAR(100) NOT NULL,
    user_id     VARCHAR(100) NOT NULL DEFAULT 'anonymous',
    role        VARCHAR(20)  NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content     TEXT         NOT NULL,
    created_at  TIMESTAMP    NOT NULL DEFAULT NOW(),
    metadata    JSONB        NOT NULL DEFAULT '{}'
);

-- Accès rapide aux messages d'une session dans l'ordre chronologique
CREATE INDEX IF NOT EXISTS idx_conv_session_time
    ON aida_conversations (session_id, created_at DESC);

-- Accès rapide à l'historique d'un utilisateur
CREATE INDEX IF NOT EXISTS idx_conv_user_time
    ON aida_conversations (user_id, created_at DESC);

-- Nettoyage automatique des sessions de plus de 90 jours (optionnel, via pg_cron)
-- SELECT cron.schedule('cleanup_old_conversations', '0 3 * * *',
--   $$DELETE FROM aida_conversations WHERE created_at < NOW() - INTERVAL '90 days'$$);
