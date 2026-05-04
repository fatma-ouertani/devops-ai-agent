import { create } from 'zustand';

export type MessageRole = 'user' | 'assistant';
export type StreamingStatus = 'idle' | 'connecting' | 'streaming' | 'done' | 'error';
export type AgentStatus = 'pending' | 'running' | 'success' | 'failed';

export interface LogEntry {
  timestamp: string;
  level: 'info' | 'warn' | 'error' | 'debug';
  message: string;
}

export interface AgentState {
  id: string;
  name: string;
  status: AgentStatus;
  logs: LogEntry[];
  files?: string[];
  message?: string;
}

export interface IntentAnalysis {
  risk: number;
  cost: number;
  compliance: number;
  urgency: number;
  explanation: string;
}

export interface StrategyInfo {
  strategy: string;
  reason: string;
  alternative?: string;
}

export interface MemoryMatch {
  deployment_ids: string[];
  similarity: number;
  episodes: Array<{ id: string; strategy: string; status: string; timestamp: string }>;
}

export interface ChatMessage {
  id: string;
  role: MessageRole;
  content: string;
  timestamp: Date;
  intentAnalysis?: IntentAnalysis;
  strategyInfo?: StrategyInfo;
  memoryMatch?: MemoryMatch;
  agents?: Record<string, AgentState>;
  deploymentId?: string;
  requiresApproval?: boolean;
  approvalPrompt?: string;
  streamingStatus?: StreamingStatus;
  isStreaming?: boolean;
}

interface ChatStore {
  messages: ChatMessage[];
  streamingStatus: StreamingStatus;
  activeMessageId: string | null;
  activeDeploymentId: string | null;
  sessionId: string;
  abortController: AbortController | null;

  addUserMessage: (content: string) => string;
  addAidaMessage: () => string;
  appendToken: (messageId: string, token: string) => void;
  updateMessageIntent: (messageId: string, intent: IntentAnalysis) => void;
  updateMessageMemory: (messageId: string, memory: MemoryMatch) => void;
  updateMessageStrategy: (messageId: string, strategy: StrategyInfo) => void;
  upsertAgent: (messageId: string, agentId: string, agent: Partial<AgentState>) => void;
  appendAgentLog: (messageId: string, agentId: string, log: LogEntry) => void;
  setMessageApproval: (messageId: string, prompt: string) => void;
  finalizeMessage: (messageId: string, deploymentId?: string) => void;
  setStreamingStatus: (status: StreamingStatus) => void;
  setAbortController: (ctrl: AbortController | null) => void;
  stopStream: () => void;
  clearMessages: () => void;
}

function generateId(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
}

export const useChatStore = create<ChatStore>()((set, get) => ({
  messages: [],
  streamingStatus: 'idle',
  activeMessageId: null,
  activeDeploymentId: null,
  sessionId: generateId(),
  abortController: null,

  addUserMessage: (content) => {
    const id = generateId();
    set((s) => ({
      messages: [
        ...s.messages,
        { id, role: 'user', content, timestamp: new Date() },
      ],
    }));
    return id;
  },

  addAidaMessage: () => {
    const id = generateId();
    set((s) => ({
      activeMessageId: id,
      messages: [
        ...s.messages,
        { id, role: 'assistant', content: '', timestamp: new Date(), isStreaming: true },
      ],
    }));
    return id;
  },

  appendToken: (messageId, token) => {
    set((s) => ({
      messages: s.messages.map((m) =>
        m.id === messageId ? { ...m, content: m.content + token } : m
      ),
    }));
  },

  updateMessageIntent: (messageId, intent) => {
    set((s) => ({
      messages: s.messages.map((m) =>
        m.id === messageId ? { ...m, intentAnalysis: intent } : m
      ),
    }));
  },

  updateMessageMemory: (messageId, memory) => {
    set((s) => ({
      messages: s.messages.map((m) =>
        m.id === messageId ? { ...m, memoryMatch: memory } : m
      ),
    }));
  },

  updateMessageStrategy: (messageId, strategy) => {
    set((s) => ({
      messages: s.messages.map((m) =>
        m.id === messageId ? { ...m, strategyInfo: strategy } : m
      ),
    }));
  },

  upsertAgent: (messageId, agentId, agentPatch) => {
    set((s) => ({
      messages: s.messages.map((m) => {
        if (m.id !== messageId) return m;
        const existing = m.agents?.[agentId];
        return {
          ...m,
          agents: {
            ...(m.agents ?? {}),
            [agentId]: { id: agentId, name: agentId, status: 'pending', logs: [], ...existing, ...agentPatch },
          },
        };
      }),
    }));
  },

  appendAgentLog: (messageId, agentId, log) => {
    set((s) => ({
      messages: s.messages.map((m) => {
        if (m.id !== messageId) return m;
        const agent = m.agents?.[agentId];
        if (!agent) return m;
        return {
          ...m,
          agents: {
            ...m.agents,
            [agentId]: { ...agent, logs: [...agent.logs, log] },
          },
        };
      }),
    }));
  },

  setMessageApproval: (messageId, prompt) => {
    set((s) => ({
      messages: s.messages.map((m) =>
        m.id === messageId ? { ...m, requiresApproval: true, approvalPrompt: prompt } : m
      ),
    }));
  },

  finalizeMessage: (messageId, deploymentId) => {
    set((s) => ({
      streamingStatus: 'done',
      activeMessageId: null,
      activeDeploymentId: deploymentId ?? s.activeDeploymentId,
      messages: s.messages.map((m) =>
        m.id === messageId ? { ...m, isStreaming: false, deploymentId } : m
      ),
    }));
  },

  setStreamingStatus: (status) => set({ streamingStatus: status }),

  setAbortController: (ctrl) => set({ abortController: ctrl }),

  stopStream: () => {
    get().abortController?.abort();
    const activeId = get().activeMessageId;
    if (activeId) {
      set((s) => ({
        streamingStatus: 'idle',
        abortController: null,
        activeMessageId: null,
        messages: s.messages.map((m) =>
          m.id === activeId ? { ...m, isStreaming: false, content: m.content + '\n\n*Stopped.*' } : m
        ),
      }));
    }
  },

  clearMessages: () =>
    set({ messages: [], streamingStatus: 'idle', activeMessageId: null, activeDeploymentId: null }),
}));
