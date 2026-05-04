// ── Auth ─────────────────────────────────────────────────────────────────────

export interface UserProfile {
  id: string;
  username: string;
  email: string;
  name: string;
  roles: string[];
}

// ── Health ────────────────────────────────────────────────────────────────────

export interface ServiceHealth {
  status: 'ok' | 'degraded' | 'down';
  services: {
    ollama: boolean;
    chromadb: boolean;
    postgresql: boolean;
    redis: boolean;
    vault: boolean;
    keycloak: boolean;
  };
  models?: string[];
}

// ── Chat (non-streaming) ──────────────────────────────────────────────────────

export interface ChatRequest {
  message: string;
  repo_url: string;
  environment: 'staging' | 'production';
  session_id?: string;
}

export interface AgentResult {
  status: 'PENDING' | 'RUNNING' | 'COMPLETED' | 'FAILED' | 'TIMEOUT';
  output?: Record<string, unknown>;
  message?: string;
  files?: string[];
}

export interface ChatResponse {
  deployment_id: string;
  strategy: string;
  risk_score: number;
  cost_score: number;
  compliance_score: number;
  urgency_score: number;
  explanation: string;
  agents: Record<string, AgentResult>;
  status: 'started' | 'completed' | 'failed' | 'pending_approval';
  requires_approval: boolean;
  approval_prompt?: string;
}

export interface ApproveRequest {
  deployment_id: string;
  approved: boolean;
  comment?: string;
}

// ── SSE Events ────────────────────────────────────────────────────────────────

export type SSEEventType =
  | 'intent_analysis'
  | 'memory_match'
  | 'strategy_recommended'
  | 'repo_analyzed'
  | 'agent_start'
  | 'agent_log'
  | 'agent_complete'
  | 'approval_required'
  | 'token'
  | 'done'
  | 'error';

export interface SSEIntentAnalysis {
  type: 'intent_analysis';
  risk: number;
  cost: number;
  compliance: number;
  urgency: number;
  explanation: string;
}

export interface SSEMemoryMatch {
  type: 'memory_match';
  deployment_ids: string[];
  similarity: number;
  episodes: Array<{ id: string; strategy: string; status: string; timestamp: string }>;
}

export interface SSEStrategyRecommended {
  type: 'strategy_recommended';
  strategy: string;
  reason: string;
  alternative?: string;
}

export interface SSERepoAnalyzed {
  type: 'repo_analyzed';
  framework: string;
  language: string;
  environment: string;
  files_count?: number;
}

export interface SSEAgentStart {
  type: 'agent_start';
  agent: string;
  name: string;
}

export interface SSEAgentLog {
  type: 'agent_log';
  agent: string;
  level: 'info' | 'warn' | 'error' | 'debug';
  message: string;
  timestamp: string;
}

export interface SSEAgentComplete {
  type: 'agent_complete';
  agent: string;
  status: 'success' | 'failed';
  files?: string[];
  message?: string;
}

export interface SSEApprovalRequired {
  type: 'approval_required';
  prompt: string;
  deployment_id: string;
  strategy: string;
  risk_score: number;
}

export interface SSEToken {
  type: 'token';
  text: string;
  agent?: string;
}

export interface SSEDone {
  type: 'done';
  deployment_id: string;
}

export interface SSEError {
  type: 'error';
  message: string;
  code?: string;
}

export type SSEEvent =
  | SSEIntentAnalysis
  | SSEMemoryMatch
  | SSEStrategyRecommended
  | SSERepoAnalyzed
  | SSEAgentStart
  | SSEAgentLog
  | SSEAgentComplete
  | SSEApprovalRequired
  | SSEToken
  | SSEDone
  | SSEError;

// ── Memory ────────────────────────────────────────────────────────────────────

export interface ConversationRequest {
  question: string;
  session_id?: string;
  conversation_history?: Array<{ role: string; content: string }>;
}

export interface ConversationResponse {
  answer: string;
  key_insight: string;
  confidence: 'low' | 'medium' | 'high';
  source: string;
  rag_docs: number;
  episodes_count: number;
}

export interface Episode {
  deployment_id: string;
  timestamp: string;
  user_query: string;
  strategy: string;
  risk_score: number;
  urgency_score: number;
  status: string;
  framework: string;
  explanation: string;
}

// ── Report ────────────────────────────────────────────────────────────────────

export interface MonthlyStats {
  total: number;
  success: number;
  with_incidents: number;
  avg_duration: number | null;
  most_used_strategy: string | null;
  most_used_framework: string | null;
  friday_deploys: number;
  incidents: Episode[];
}

export interface MonthlyReport {
  year: number;
  month: number;
  stats: MonthlyStats;
  report: string;
}

// ── Vault ─────────────────────────────────────────────────────────────────────

export interface VaultTokenStatus {
  status: 'ok' | 'missing' | 'expired';
  message?: string;
}

export interface VaultSetRequest {
  token: string;
}
