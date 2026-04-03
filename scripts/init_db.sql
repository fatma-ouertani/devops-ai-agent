CREATE TABLE IF NOT EXISTS deployments (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id          VARCHAR(100) NOT NULL,
    user_role        VARCHAR(50)  NOT NULL,
    repo_url         VARCHAR(500) NOT NULL,
    language         VARCHAR(50),
    framework        VARCHAR(50),
    environment      VARCHAR(50),
    strategy         VARCHAR(50),
    risk_score       INTEGER,
    cost_score       INTEGER,
    compliance_score INTEGER,
    urgency_score    INTEGER,
    status           VARCHAR(50) DEFAULT 'pending',
    started_at       TIMESTAMP DEFAULT NOW(),
    completed_at     TIMESTAMP,
    duration_seconds INTEGER,
    error_message    TEXT,
    created_at       TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS incidents (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deployment_id   UUID REFERENCES deployments(id),
    service_name    VARCHAR(200) NOT NULL,
    incident_type   VARCHAR(100),
    severity        VARCHAR(20),
    description     TEXT,
    raw_logs        TEXT,
    root_cause      TEXT,
    fix_applied     TEXT,
    fix_validated   BOOLEAN DEFAULT FALSE,
    resolved_at     TIMESTAMP,
    human_approved  BOOLEAN DEFAULT FALSE,
    created_at      TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS agent_tasks (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deployment_id UUID REFERENCES deployments(id),
    task_type     VARCHAR(100) NOT NULL,
    agent_name    VARCHAR(50)  NOT NULL,
    status        VARCHAR(50)  DEFAULT 'pending',
    input_data    JSONB,
    output_data   JSONB,
    error_message TEXT,
    depends_on    TEXT[],
    started_at    TIMESTAMP,
    completed_at  TIMESTAMP,
    created_at    TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS security_scans (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    deployment_id   UUID REFERENCES deployments(id),
    scan_type       VARCHAR(50),
    tool_used       VARCHAR(50),
    result          VARCHAR(20),
    findings        JSONB,
    cvss_max_score  FLOAT,
    human_override  BOOLEAN DEFAULT FALSE,
    created_at      TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS org_patterns (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pattern_type       VARCHAR(100),
    key                VARCHAR(200),
    value              JSONB,
    confidence         FLOAT DEFAULT 0.5,
    observation_count  INTEGER DEFAULT 1,
    last_seen          TIMESTAMP DEFAULT NOW(),
    created_at         TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS dora_metrics (
    id                       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    period_start             TIMESTAMP NOT NULL,
    period_end               TIMESTAMP NOT NULL,
    deployment_frequency     FLOAT,
    lead_time_hours          FLOAT,
    change_failure_rate      FLOAT,
    time_to_restore_minutes  FLOAT,
    calculated_at            TIMESTAMP DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_deployments_user    ON deployments(user_id);
CREATE INDEX IF NOT EXISTS idx_deployments_status  ON deployments(status);
CREATE INDEX IF NOT EXISTS idx_deployments_created ON deployments(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_incidents_type      ON incidents(incident_type);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_deploy  ON agent_tasks(deployment_id);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_status  ON agent_tasks(status);

INSERT INTO org_patterns (pattern_type, key, value, confidence, observation_count) VALUES
    ('risk_pattern',          'high_risk_days',        '"[\"friday\", \"saturday\"]"',  0.9, 15),
    ('risk_pattern',          'high_risk_hours',       '"[17, 18, 19, 20]"',            0.8, 12),
    ('deployment_preference', 'flask_memory_limit_mi', '{"recommended": 768}',          0.7,  5),
    ('team_convention',       'min_test_coverage',     '{"percent": 70}',               0.95,20),
    ('team_convention',       'require_human_prod',    '{"enabled": true}',             1.0, 50)
ON CONFLICT DO NOTHING;
