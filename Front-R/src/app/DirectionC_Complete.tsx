import { useState, useRef, useEffect, useCallback } from 'react';
import type { LoginConfig } from '../App';
import { generateSessionId } from '../lib/utils';

const API_BASE = import.meta.env.VITE_API_URL ?? 'http://localhost:8765';
import {
  MessageSquare,
  Rocket,
  GitBranch,
  Server,
  Box,
  Activity,
  Bug,
  Shield,
  Clock,
  ChevronRight,
  Send,
  Square,
  CheckCircle,
  XCircle,
  AlertTriangle,
  Loader2,
  TrendingUp,
  Cpu,
  HardDrive,
  Lock,
  Settings,
  Eye,
  EyeOff,
  Save,
  ExternalLink,
  BarChart2,
  Upload,
} from 'lucide-react';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer,
  LineChart, Line, PieChart, Pie, Cell,
} from 'recharts';

// ─── Types ────────────────────────────────────────────────────────────────────

type NavItem = {
  id: string;
  label: string;
  icon: React.ElementType;
};

type MessageRole = 'user' | 'aida';

interface AgentInfo {
  id: string;
  name: string;
  status: 'running' | 'success' | 'failed';
  message?: string;
  files?: string[];
  logs: Array<{ level: string; message: string; timestamp: string }>;
}

interface RepoAnalysis {
  language: string;
  framework: string;
  repo: string;
  files_count: number;
  dependencies_count: number;
  has_dockerfile: boolean;
  has_terraform: boolean;
  has_kubernetes: boolean;
  has_github_actions: boolean;
  has_tests: boolean;
  terraform_files: string[];
  kubernetes_files: string[];
  github_actions_workflows: string[];
  recommended_strategy: string;
  action_plan: string[];
}

interface IntentScores {
  risk: number;
  cost: number;
  compliance: number;
  urgency: number;
  explanation: string;
}

interface StrategyInfo {
  strategy: string;
  reason: string;
  alternative?: string;
}

interface HITLData {
  prompt: string;
  deployment_id: string;
  strategy: string;
  risk_score: number;
}

interface DeploymentSummaryItem {
  type: 'ok' | 'warn' | 'err';
  text: string;
}

interface DeploymentSummary {
  deployment_id: string;
  strategy: string;
  environment: string;
  overall: string;
  items: DeploymentSummaryItem[];
  manual_steps: string[];
  k8s_offline: boolean;
  app_url?: string;
  pipeline_steps?: string[];
  is_manifest?: boolean;
}

interface ChatMessage {
  id: string;
  role: MessageRole;
  content: string;
  streaming?: boolean;
  repoAnalysis?: RepoAnalysis;
  intent?: IntentScores;
  strategy?: StrategyInfo;
  agents?: AgentInfo[];
  hitl?: HITLData;
  deploymentId?: string;
  deploymentSummary?: DeploymentSummary;
}

// ─── UI Design System ──────────────────────────────────────────────────────────

type BadgeVariant = 'default' | 'success' | 'warning' | 'danger' | 'indigo' | 'outline';

const UBadge = ({ variant = 'default', children, style }: { variant?: BadgeVariant; children: React.ReactNode; style?: React.CSSProperties }) => {
  const v: Record<BadgeVariant, React.CSSProperties> = {
    default: { background: '#f3f4f6', color: '#374151', border: '1px solid #e5e7eb' },
    success: { background: '#ecfdf5', color: '#059669', border: '1px solid #6ee7b7' },
    warning: { background: '#fffbeb', color: '#d97706', border: '1px solid #fcd34d' },
    danger:  { background: '#fef2f2', color: '#dc2626', border: '1px solid #fca5a5' },
    indigo:  { background: '#eef2ff', color: '#4f46e5', border: '1px solid #c7d2fe' },
    outline: { background: 'transparent', color: '#6b7280', border: '1px solid #e5e7eb' },
  };
  return (
    <span style={{ ...v[variant], display: 'inline-flex', alignItems: 'center', padding: '2px 8px', borderRadius: 6, fontSize: 11, fontWeight: 600, letterSpacing: '0.02em', whiteSpace: 'nowrap' as const, ...style }}>
      {children}
    </span>
  );
};

const UCard = ({ children, style, padding = true }: { children: React.ReactNode; style?: React.CSSProperties; padding?: boolean }) => (
  <div style={{ background: '#ffffff', border: '1px solid #e5e7eb', borderRadius: 12, boxShadow: '0 1px 2px rgba(0,0,0,0.05)', ...(padding ? { padding: '20px 24px' } : {}), ...style }}>
    {children}
  </div>
);

const UStat = ({ label, value, sub, color = '#6366f1', icon }: { label: string; value: React.ReactNode; sub?: string; color?: string; icon?: React.ReactNode }) => (
  <div style={{ background: '#ffffff', border: '1px solid #e5e7eb', borderRadius: 12, padding: '20px 24px', boxShadow: '0 1px 2px rgba(0,0,0,0.05)' }}>
    <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: 12 }}>
      <span style={{ fontSize: 11, fontWeight: 500, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.06em' }}>{label}</span>
      {icon && <span style={{ color, opacity: 0.7 }}>{icon}</span>}
    </div>
    <div style={{ fontSize: 30, fontWeight: 700, color: '#111827', letterSpacing: '-0.02em', lineHeight: 1 }}>{value}</div>
    {sub && <div style={{ fontSize: 12, color: '#9ca3af', marginTop: 6 }}>{sub}</div>}
  </div>
);

const UProgress = ({ value, color = '#6366f1', height = 6 }: { value: number; color?: string; height?: number }) => (
  <div style={{ background: '#f3f4f6', borderRadius: 99, height, overflow: 'hidden' }}>
    <div style={{ width: `${Math.min(100, Math.max(0, value))}%`, height: '100%', background: color, borderRadius: 99, transition: 'width 0.4s ease' }} />
  </div>
);

type BtnVariant = 'primary' | 'outline' | 'success' | 'danger' | 'ghost';

const UBtn = ({ variant = 'primary', children, onClick, disabled, style, type = 'button' }: { variant?: BtnVariant; children: React.ReactNode; onClick?: () => void; disabled?: boolean; style?: React.CSSProperties; type?: 'button' | 'submit' }) => {
  const v: Record<BtnVariant, React.CSSProperties> = {
    primary: { background: '#6366f1', color: '#fff', border: '1px solid #6366f1' },
    outline: { background: '#fff', color: '#374151', border: '1px solid #e5e7eb' },
    success: { background: '#10b981', color: '#fff', border: '1px solid #10b981' },
    danger:  { background: '#ef4444', color: '#fff', border: '1px solid #ef4444' },
    ghost:   { background: 'transparent', color: '#6b7280', border: 'none' },
  };
  return (
    <button type={type} onClick={onClick} disabled={disabled}
      style={{ ...v[variant], padding: '8px 16px', borderRadius: 8, fontSize: 13, fontWeight: 600, cursor: disabled ? 'not-allowed' : 'pointer', opacity: disabled ? 0.5 : 1, fontFamily: 'inherit', display: 'inline-flex', alignItems: 'center', gap: 6, transition: 'all 0.15s', ...style }}>
      {children}
    </button>
  );
};

const USep = () => <div style={{ height: 1, background: '#f3f4f6', margin: '16px 0' }} />;

const UCardHeader = ({ title, subtitle, action }: { title: string; subtitle?: string; action?: React.ReactNode }) => (
  <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: 16 }}>
    <div>
      <h3 style={{ fontSize: 14, fontWeight: 600, color: '#111827', margin: 0 }}>{title}</h3>
      {subtitle && <p style={{ fontSize: 12, color: '#6b7280', margin: '3px 0 0' }}>{subtitle}</p>}
    </div>
    {action}
  </div>
);

// ── Legacy wrappers — compatible with windows redesigned in Parts 2-4 ───────────

const Badge = ({ color, children }: { color: string; children: React.ReactNode }) => (
  <span style={{ display: 'inline-flex', alignItems: 'center', padding: '2px 8px', borderRadius: 6, fontSize: 11, fontWeight: 600, letterSpacing: '0.04em', textTransform: 'uppercase' as const, background: color + '15', color, border: `1px solid ${color}30` }}>
    {children}
  </span>
);

const Card = ({ children, style }: { children: React.ReactNode; style?: React.CSSProperties }) => (
  <UCard style={style}>{children}</UCard>
);

const SectionLabel = ({ children }: { children: React.ReactNode }) => (
  <div style={{ fontSize: 11, fontWeight: 500, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.07em', marginBottom: 10 }}>
    {children}
  </div>
);

const StatCard = ({ label, value, sub, color = '#6366f1' }: { label: string; value: React.ReactNode; sub?: string; color?: string }) => (
  <UStat label={label} value={value} sub={sub} color={color} />
);

// ─── Constants ────────────────────────────────────────────────────────────────

const NAV_ITEMS: NavItem[] = [
  { id: 'config', label: 'Configuration', icon: Settings },
  { id: 'chat', label: 'Conversational', icon: MessageSquare },
  { id: 'deploy', label: 'Deployment', icon: Rocket },
  { id: 'cicd', label: 'CI/CD Pipeline', icon: GitBranch },
  { id: 'infra', label: 'Infrastructure', icon: Server },
  { id: 'k8s', label: 'Kubernetes', icon: Box },
  { id: 'monitoring', label: 'Monitoring', icon: Activity },
  { id: 'debug', label: 'Debug Agent', icon: Bug },
  { id: 'security', label: 'Security', icon: Shield },
  { id: 'history', label: 'History', icon: Clock },
  { id: 'evaluation', label: 'Évaluation', icon: BarChart2 },
];

const SUGGESTIONS = [
  'Deploy main branch to staging with canary strategy',
  'Run a full security scan on the repository',
  'Check infrastructure status and resource usage',
  'Show recent deployment incidents and root causes',
];

// ─── Helpers ──────────────────────────────────────────────────────────────────

function ScorePill({ label, value, invert = false }: { label: string; value: number; invert?: boolean }) {
  // Backend sends scores as integers 0-100
  const pct = Math.round(value);
  const good = invert ? pct < 40 : pct > 60;
  const warn = pct >= 40 && pct < 70;
  const color = good ? '#10b981' : warn ? '#f59e0b' : '#ef4444';
  return (
    <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 6, minWidth: 64 }}>
      <div style={{ fontSize: 24, fontWeight: 700, color, fontVariantNumeric: 'tabular-nums', letterSpacing: '-0.02em', lineHeight: 1 }}>
        {pct}
      </div>
      <UProgress value={pct} color={color} height={4} />
      <div style={{ fontSize: 10, fontWeight: 500, color: '#9ca3af', textTransform: 'uppercase' as const, letterSpacing: '0.06em' }}>
        {label}
      </div>
    </div>
  );
}

function StatusBadge({ status }: { status: string }) {
  const variantMap: Record<string, BadgeVariant> = {
    running: 'indigo', success: 'success', failed: 'danger',
    healthy: 'success', degraded: 'warning', down: 'danger',
    pending: 'default', passed: 'success', failed_build: 'danger', skipped: 'default',
  };
  const v: BadgeVariant = variantMap[status.toLowerCase()] ?? 'default';
  return <UBadge variant={v} style={{ textTransform: 'capitalize' as const }}>{status}</UBadge>;
}

// ─── Repo Analysis Card ───────────────────────────────────────────────────────

function RepoAnalysisCard({ ra }: { ra: RepoAnalysis }) {
  const checks: Array<{ label: string; ok: boolean; detail?: string }> = [
    { label: 'Dockerfile', ok: ra.has_dockerfile },
    { label: 'GitHub Actions CI/CD', ok: ra.has_github_actions, detail: ra.github_actions_workflows.join(', ') || undefined },
    { label: 'Terraform IaC', ok: ra.has_terraform, detail: ra.terraform_files.join(', ') || undefined },
    { label: 'Kubernetes', ok: ra.has_kubernetes, detail: ra.kubernetes_files.join(', ') || undefined },
    { label: 'Tests', ok: ra.has_tests },
  ];
  const willCreate = ra.action_plan.filter((s) => s.startsWith('🔨'));
  const alreadyOk = ra.action_plan.filter((s) => s.startsWith('✅'));

  return (
    <UCard style={{ marginBottom: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
        <GitBranch size={13} color="#6366f1" />
        <span style={{ fontSize: 11, fontWeight: 600, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.06em' }}>Analyse du repo</span>
        {ra.repo && <code style={{ fontSize: 11, color: '#9ca3af', fontFamily: 'monospace' }}>{ra.repo}</code>}
      </div>
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' as const, marginBottom: 10 }}>
        {ra.language && ra.language !== 'unknown' && <UBadge variant="indigo">{ra.language}</UBadge>}
        {ra.framework && ra.framework !== 'unknown' && <UBadge variant="default">{ra.framework}</UBadge>}
        {ra.files_count > 0 && <span style={{ fontSize: 12, color: '#9ca3af' }}>{ra.files_count} fichiers</span>}
        {ra.dependencies_count > 0 && <span style={{ fontSize: 12, color: '#9ca3af' }}>{ra.dependencies_count} dép.</span>}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '5px 12px', marginBottom: 10 }}>
        {checks.map(({ label, ok, detail }) => (
          <div key={label} title={detail} style={{ display: 'flex', alignItems: 'center', gap: 5, fontSize: 12 }}>
            {ok ? <CheckCircle size={12} color="#10b981" style={{ flexShrink: 0 }} /> : <XCircle size={12} color="#ef4444" style={{ flexShrink: 0 }} />}
            <span style={{ color: ok ? '#059669' : '#dc2626', fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' as const }}>{label}</span>
          </div>
        ))}
      </div>
      {(willCreate.length > 0 || alreadyOk.length > 0) && (
        <>
          <USep />
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' as const }}>
            {willCreate.length > 0 && (
              <div style={{ flex: 1, minWidth: 140 }}>
                <div style={{ fontSize: 10, fontWeight: 600, color: '#d97706', textTransform: 'uppercase' as const, letterSpacing: '0.06em', marginBottom: 4 }}>Aiden va créer</div>
                {willCreate.map((s) => <div key={s} style={{ fontSize: 12, color: '#92400e', lineHeight: 1.6 }}>{s}</div>)}
              </div>
            )}
            {alreadyOk.length > 0 && (
              <div style={{ flex: 1, minWidth: 140 }}>
                <div style={{ fontSize: 10, fontWeight: 600, color: '#059669', textTransform: 'uppercase' as const, letterSpacing: '0.06em', marginBottom: 4 }}>Déjà configuré</div>
                {alreadyOk.map((s) => <div key={s} style={{ fontSize: 12, color: '#065f46', lineHeight: 1.6 }}>{s}</div>)}
              </div>
            )}
          </div>
        </>
      )}
    </UCard>
  );
}

// ─── Deployment Summary Card ──────────────────────────────────────────────────

function DeploymentSummaryCard({ ds }: { ds: DeploymentSummary }) {
  const [copied, setCopied] = useState<string | null>(null);

  const isSuccess = ds.overall === 'success' || ds.overall === 'completed';
  const isPartial = ds.overall === 'partial';
  const overallColor = isSuccess ? '#10b981' : isPartial ? '#f59e0b' : '#ef4444';
  const overallVariant: BadgeVariant = isSuccess ? 'success' : isPartial ? 'warning' : 'danger';

  const itemIcon = (type: 'ok' | 'warn' | 'err') => {
    if (type === 'ok') return <CheckCircle size={13} color="#10b981" style={{ flexShrink: 0 }} />;
    if (type === 'warn') return <AlertTriangle size={13} color="#d97706" style={{ flexShrink: 0 }} />;
    return <XCircle size={13} color="#ef4444" style={{ flexShrink: 0 }} />;
  };

  const copyToClipboard = (text: string) => {
    navigator.clipboard.writeText(text).then(() => {
      setCopied(text);
      setTimeout(() => setCopied(null), 2000);
    });
  };

  return (
    <UCard style={{ marginBottom: 10, padding: 0, overflow: 'hidden' }}>
      {/* Header */}
      <div style={{ background: ds.is_manifest ? '#eef2ff' : isSuccess ? '#ecfdf5' : isPartial ? '#fffbeb' : '#fef2f2', padding: '10px 20px', display: 'flex', alignItems: 'center', gap: 8, borderBottom: `1px solid ${(ds.is_manifest ? '#6366f1' : overallColor)}25` }}>
        <Rocket size={14} color={ds.is_manifest ? '#6366f1' : overallColor} />
        <span style={{ fontSize: 12, fontWeight: 600, color: '#374151' }}>
          {ds.is_manifest ? 'Infrastructure générée' : 'Résumé du déploiement'}
        </span>
        {ds.is_manifest && <UBadge variant="indigo">📄 Mode Manifest</UBadge>}
        <UBadge variant={ds.is_manifest ? 'success' : overallVariant} style={{ marginLeft: 'auto' }}>
          {ds.is_manifest ? 'Généré ✅' : isSuccess ? 'Succès' : isPartial ? 'Partiel' : 'Échec'}
        </UBadge>
      </div>

      <div style={{ padding: '16px 20px' }}>
        {/* Meta */}
        <div style={{ display: 'flex', gap: 16, marginBottom: 12, flexWrap: 'wrap' as const }}>
          <span style={{ fontSize: 12, color: '#6b7280' }}>Stratégie: <strong style={{ color: '#374151' }}>{ds.strategy}</strong></span>
          <span style={{ fontSize: 12, color: '#6b7280' }}>Env: <strong style={{ color: '#374151', textTransform: 'capitalize' as const }}>{ds.environment}</strong></span>
          {ds.deployment_id && <code style={{ fontSize: 11, color: '#9ca3af' }}>#{ds.deployment_id.slice(0, 8)}</code>}
        </div>

        {ds.is_manifest && (
          <div style={{ margin: '0 0 12px', padding: '10px 14px', background: '#ecfdf5', border: '1px solid #6ee7b7', borderRadius: 10 }}>
            <div style={{ fontSize: 13, fontWeight: 600, color: '#059669' }}>Infrastructure générée ✅</div>
            <div style={{ fontSize: 12, color: '#6b7280', marginTop: 2 }}>Terraform + CI/CD + manifests K8s créés sans déploiement réel.</div>
          </div>
        )}

        {ds.items && ds.items.length > 0 && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 5, marginBottom: 12 }}>
            {ds.items.map((item, i) => (
              <div key={i} style={{ display: 'flex', alignItems: 'flex-start', gap: 8, fontSize: 13, color: '#374151', lineHeight: 1.4 }}>
                {itemIcon(item.type)}
                <span>{item.text}</span>
              </div>
            ))}
          </div>
        )}

        {ds.app_url && (
          <div style={{ margin: '10px 0', padding: '10px 14px', background: '#ecfdf5', border: '1px solid #6ee7b7', borderRadius: 10, display: 'flex', alignItems: 'center', gap: 12 }}>
            <div style={{ flex: 1 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: '#059669', marginBottom: 2 }}>Application déployée</div>
              <code style={{ fontSize: 12, color: '#065f46' }}>{ds.app_url}</code>
            </div>
            <a href={ds.app_url} target="_blank" rel="noopener noreferrer"
              style={{ padding: '6px 14px', background: '#10b981', color: '#fff', borderRadius: 8, fontSize: 12, fontWeight: 600, textDecoration: 'none', display: 'flex', alignItems: 'center', gap: 5, flexShrink: 0 }}>
              <Rocket size={12} />Ouvrir
            </a>
          </div>
        )}

        {ds.pipeline_steps && ds.pipeline_steps.length > 0 && (
          <div style={{ marginBottom: 10 }}>
            <div style={{ fontSize: 11, fontWeight: 500, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.06em', marginBottom: 6 }}>
              {ds.is_manifest ? 'Mode génération — manifests créés sans déploiement' : 'Pipeline A4'}
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
              {ds.pipeline_steps.map((step, i) => (
                <div key={i} style={{ fontSize: 12, color: '#374151', display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span style={{ color: '#9ca3af', fontFamily: 'monospace', fontSize: 10, minWidth: 20 }}>{String(i + 1).padStart(2, '0')}</span>
                  {step}
                </div>
              ))}
            </div>
          </div>
        )}

        {ds.k8s_offline && (
          <div style={{ background: '#fffbeb', border: '1px solid #fcd34d', borderRadius: 10, padding: '10px 14px', marginTop: 10 }}>
            <div style={{ fontSize: 12, fontWeight: 600, color: '#92400e', marginBottom: 6, display: 'flex', alignItems: 'center', gap: 6 }}>
              <AlertTriangle size={13} color="#d97706" />
              kubectl hors-ligne — manifests générés localement
            </div>
            <p style={{ fontSize: 12, color: '#78350f', marginBottom: 8, lineHeight: 1.5 }}>
              Fichiers dans <code style={{ background: '#fef3c7', padding: '1px 4px', borderRadius: 3 }}>output/k8s/{ds.strategy}/</code>
            </p>
            {ds.manual_steps && ds.manual_steps.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {ds.manual_steps.map((cmd, i) => (
                  <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8, background: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 7, padding: '6px 10px' }}>
                    <code style={{ flex: 1, fontSize: 11, color: '#374151', fontFamily: 'monospace', wordBreak: 'break-all' as const }}>{cmd}</code>
                    <button onClick={() => copyToClipboard(cmd)} title="Copier"
                      style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: copied === cmd ? '#10b981' : '#9ca3af', padding: '2px 4px', fontSize: 11 }}>
                      {copied === cmd ? '✓' : '⎘'}
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {ds.deployment_id && (
          <div style={{ paddingTop: 12, marginTop: 10, borderTop: '1px solid #f3f4f6', display: 'flex', justifyContent: 'flex-end' }}>
            <UBtn variant="outline" onClick={async () => {
              const token = import.meta.env.VITE_DEV_TOKEN || 'dev-token';
              const res = await fetch(`${API_BASE}/api/v1/report/pdf/${ds.deployment_id}`, { headers: { Authorization: `Bearer ${token}` } });
              if (res.ok) {
                const blob = await res.blob();
                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = `aida-report-${ds.deployment_id!.slice(0, 8)}.pdf`;
                a.click();
                URL.revokeObjectURL(url);
              }
            }}>
              <Shield size={13} />Télécharger le rapport PDF
            </UBtn>
          </div>
        )}
      </div>
    </UCard>
  );
}
// ─── Live Pipeline Widget ─────────────────────────────────────────────────────

function LivePipelineWidget({ steps, podCount, active, collapsed, onToggle }: {
  steps: Array<{ num: number; text: string; status: 'pending' | 'running' | 'done' | 'error' }>;
  podCount: { running: number; total: number };
  active: boolean;
  collapsed: boolean;
  onToggle: () => void;
}) {
  if (!active && steps.length === 0) return null;
  const doneCount = steps.filter(s => s.status === 'done').length;
  const pct = steps.length > 0 ? Math.round((doneCount / steps.length) * 100) : 0;

  return (
    <div style={{ marginBottom: 12, boxShadow: '0 1px 3px rgba(0,0,0,0.06)', borderRadius: 8 }}>
      {/* Header cliquable — repli/dépli */}
      <div
        onClick={onToggle}
        style={{
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          cursor: 'pointer', padding: '8px 14px',
          background: active ? '#eef2ff' : '#f0fdf4',
          borderRadius: collapsed ? 8 : '8px 8px 0 0',
          border: '1px solid #e5e7eb',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' as const }}>
          <span style={{ fontSize: 13, fontWeight: 700, color: '#111827' }}>Pipeline A4</span>
          <span style={{ fontSize: 12, color: '#6b7280' }}>{doneCount}/{steps.length} étapes</span>
          {active && (
            <span style={{ fontSize: 11, color: '#10b981', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 4 }}>
              <span style={{ width: 6, height: 6, borderRadius: '50%', background: '#10b981', display: 'inline-block', animation: 'pulse-live 1.5s ease-in-out infinite' }} />
              En cours
            </span>
          )}
          {!active && steps.length > 0 && (
            <span style={{ fontSize: 11, color: '#10b981', fontWeight: 600 }}>✅ Terminé</span>
          )}
          {podCount.total > 0 && (
            <span style={{ fontSize: 11, fontWeight: 700, color: podCount.running === podCount.total ? '#059669' : '#d97706' }}>
              {podCount.running}/{podCount.total} pods
            </span>
          )}
        </div>
        <span style={{ fontSize: 14, color: '#9ca3af', transform: collapsed ? 'rotate(-90deg)' : 'rotate(0deg)', transition: 'transform 0.2s ease', userSelect: 'none' as const }}>
          ▼
        </span>
      </div>

      {/* Contenu — masqué quand replié */}
      {!collapsed && (
        <div style={{ background: '#ffffff', border: '1px solid #e5e7eb', borderTop: 'none', borderRadius: '0 0 8px 8px', padding: '14px 16px', maxHeight: 300, overflowY: 'auto' as const }}>
          {/* Progress bar global */}
          {steps.length > 0 && (
            <div style={{ marginBottom: 14 }}>
              <div style={{ background: '#f3f4f6', borderRadius: 99, height: 6, overflow: 'hidden' }}>
                <div style={{ width: `${pct}%`, height: '100%', background: '#10b981', borderRadius: 99, transition: 'width 0.5s ease' }} />
              </div>
            </div>
          )}

          {/* Steps */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {steps.map(step => (
              <div key={step.num} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '7px 10px', borderRadius: 8, background: step.status === 'done' ? '#f0fdf4' : step.status === 'running' ? '#eef2ff' : step.status === 'error' ? '#fef2f2' : '#f9fafb', border: `1px solid ${step.status === 'done' ? '#bbf7d0' : step.status === 'running' ? '#c7d2fe' : step.status === 'error' ? '#fecaca' : '#f3f4f6'}`, transition: 'all 0.3s ease' }}>
                <div style={{ width: 22, height: 22, borderRadius: 6, background: step.status === 'done' ? '#10b981' : step.status === 'running' ? '#6366f1' : step.status === 'error' ? '#ef4444' : '#e5e7eb', color: step.status === 'pending' ? '#9ca3af' : '#ffffff', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 10, fontWeight: 700, flexShrink: 0, transition: 'background 0.3s ease' }}>
                  {step.status === 'done' ? '✓' : step.num}
                </div>
                <div style={{ fontSize: 12, fontWeight: 500, color: step.status === 'done' ? '#059669' : step.status === 'running' ? '#4f46e5' : step.status === 'error' ? '#dc2626' : '#9ca3af', flex: 1, transition: 'color 0.3s ease' }}>
                  {step.text}
                </div>
                {step.status === 'running' && (
                  <div style={{ width: 14, height: 14, border: '2px solid #c7d2fe', borderTopColor: '#6366f1', borderRadius: '50%', animation: 'spin 0.8s linear infinite', flexShrink: 0 }} />
                )}
              </div>
            ))}
            {active && steps.length === 0 && (
              <div style={{ fontSize: 12, color: '#9ca3af', textAlign: 'center' as const, padding: '8px 0' }}>
                En attente des étapes A4…
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

// ─── Chat Window (SSE wired) ──────────────────────────────────────────────────

function ChatWindow({ config, onDeploymentDone }: { config: LoginConfig; onDeploymentDone?: (id: string) => void }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [isStreaming, setIsStreaming] = useState(false);
  const [sessionId] = useState(() => generateSessionId());
  const abortRef = useRef<AbortController | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const pendingHITL = useRef<{ messageId: string; originalQuery: string } | null>(null);
  // ── Modes de déploiement ──────────────────────────────────────────────────
  const [deployMode, setDeployMode] = useState<'single' | 'manifest'>('single');
  const [manifestContent, setManifestContent] = useState('');
  const [manifestAppName, setManifestAppName] = useState('');
  const [manifestParsed, setManifestParsed] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [liveSteps, setLiveSteps] = useState<Array<{
    num: number; text: string; status: 'pending' | 'running' | 'done' | 'error';
  }>>([]);
  const [deploymentActive, setDeploymentActive] = useState(false);
  const [podCount, setPodCount] = useState({ running: 0, total: 0 });
  const [pipelineCollapsed, setPipelineCollapsed] = useState(false);

  // Replie automatiquement le widget 3s après la fin du déploiement
  useEffect(() => {
    if (!deploymentActive && liveSteps.length > 0) {
      const timer = setTimeout(() => setPipelineCollapsed(true), 3000);
      return () => clearTimeout(timer);
    }
  }, [deploymentActive, liveSteps.length]);

  const handleManifestFile = async (file: File) => {
    const text = await file.text();
    setManifestContent(text);
    // Parser le manifest pour extraire le nom de l'app
    try {
      const token = import.meta.env.VITE_DEV_TOKEN || 'dev-token';
      const fd = new FormData();
      fd.append('file', file);
      const res = await fetch(`${API_BASE}/api/v1/manifest/parse`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        body: fd,
      });
      const data = await res.json();
      if (data.status === 'OK') {
        setManifestAppName(data.manifest.app_name || 'manifest-app');
        setManifestParsed(true);
      }
    } catch { setManifestParsed(true); }
  };

  useEffect(() => {
    const id = 'aida-pipeline-animations';
    if (!document.getElementById(id)) {
      const style = document.createElement('style');
      style.id = id;
      style.textContent = `
        @keyframes pulse-live {
          0%, 100% { opacity: 1; transform: scale(1); }
          50% { opacity: 0.3; transform: scale(0.7); }
        }
      `;
      document.head.appendChild(style);
    }
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  const appendToken = useCallback((id: string, text: string) => {
    setMessages((prev) =>
      prev.map((m) => (m.id === id ? { ...m, content: m.content + text, streaming: true } : m))
    );
  }, []);

  const finalizeMessage = useCallback((id: string, deploymentId?: string) => {
    setMessages((prev) =>
      prev.map((m) =>
        m.id === id ? { ...m, streaming: false, ...(deploymentId ? { deploymentId } : {}) } : m
      )
    );
  }, []);

  const upsertAgent = useCallback((msgId: string, agentId: string, data: Partial<AgentInfo>) => {
    setMessages((prev) =>
      prev.map((m) => {
        if (m.id !== msgId) return m;
        const agents = m.agents ?? [];
        const idx = agents.findIndex((a) => a.id === agentId);
        if (idx === -1) {
          return {
            ...m,
            agents: [...agents, { id: agentId, name: data.name ?? agentId, status: data.status ?? 'running', message: data.message, files: data.files, logs: [] }],
          };
        }
        const updated = [...agents];
        updated[idx] = { ...updated[idx], ...data };
        return { ...m, agents: updated };
      })
    );
  }, []);

  const appendAgentLog = useCallback(
    (msgId: string, agentId: string, log: { level: string; message: string; timestamp: string }) => {
      setMessages((prev) =>
        prev.map((m) => {
          if (m.id !== msgId) return m;
          const agents = (m.agents ?? []).map((a) =>
            a.id === agentId ? { ...a, logs: [...a.logs, log] } : a
          );
          return { ...m, agents };
        })
      );
    },
    []
  );

  const streamChat = useCallback(
    async (userQuery: string, confirmed = false) => {
      if (isStreaming) return;

      const userMsgId = `user_${Date.now()}`;
      const aidaMsgId = `aida_${Date.now()}`;

      if (!confirmed) {
        setMessages((prev) => [
          ...prev,
          { id: userMsgId, role: 'user', content: userQuery },
          { id: aidaMsgId, role: 'aida', content: '', streaming: true },
        ]);
      } else {
        setMessages((prev) => [
          ...prev,
          { id: aidaMsgId, role: 'aida', content: '', streaming: true },
        ]);
      }

      setIsStreaming(true);
      setDeploymentActive(true);
      setLiveSteps([]);
      setPodCount({ running: 0, total: 0 });
      setPipelineCollapsed(false);
      const ctrl = new AbortController();
      abortRef.current = ctrl;

      try {
        // In local dev, VITE_DEV_TOKEN=dev-token overrides whatever was typed in the login form.
        // The backend only accepts the literal string "dev-token" when app_env=development.
        const token = import.meta.env.VITE_DEV_TOKEN || config.token || 'dev-token';
        const response = await fetch(`${API_BASE}/api/v1/chat/stream`, {
          method: 'POST',
          signal: ctrl.signal,
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({
            message: userQuery,
            repo_url: deployMode === 'manifest' ? '' : config.repoUrl,
            environment: config.environment,
            confirmed,
            session_id: sessionId,
            deploy_mode: deployMode,
            manifest_content: deployMode === 'manifest' ? manifestContent : undefined,
            manifest_app_name: manifestAppName || undefined,
          }),
        });

        if (!response.ok || !response.body) {
          const body = await response.text().catch(() => '');
          throw new Error(`HTTP ${response.status}${body ? ': ' + body.slice(0, 300) : ''}`);
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });

          const lines = buffer.split('\n');
          buffer = lines.pop() ?? '';

          for (const line of lines) {
            if (!line.startsWith('data: ')) continue;
            const raw = line.slice(6).trim();
            if (!raw || raw === '[DONE]') continue;
            let event: Record<string, unknown>;
            try {
              event = JSON.parse(raw);
            } catch {
              continue;
            }

            switch (event.type) {
              case 'token':
                appendToken(aidaMsgId, event.text as string);
                break;

              case 'repo_analyzed':
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === aidaMsgId
                      ? {
                          ...m,
                          repoAnalysis: {
                            language: event.language as string,
                            framework: event.framework as string,
                            repo: event.repo as string,
                            files_count: event.files_count as number,
                            dependencies_count: event.dependencies_count as number,
                            has_dockerfile: event.has_dockerfile as boolean,
                            has_terraform: event.has_terraform as boolean,
                            has_kubernetes: event.has_kubernetes as boolean,
                            has_github_actions: event.has_github_actions as boolean,
                            has_tests: event.has_tests as boolean,
                            terraform_files: event.terraform_files as string[],
                            kubernetes_files: event.kubernetes_files as string[],
                            github_actions_workflows: event.github_actions_workflows as string[],
                            recommended_strategy: event.recommended_strategy as string,
                            action_plan: event.action_plan as string[],
                          },
                        }
                      : m
                  )
                );
                break;

              case 'intent_analysis':
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === aidaMsgId
                      ? {
                          ...m,
                          intent: {
                            risk: event.risk as number,
                            cost: event.cost as number,
                            compliance: event.compliance as number,
                            urgency: event.urgency as number,
                            explanation: event.explanation as string,
                          },
                        }
                      : m
                  )
                );
                break;

              case 'strategy_recommended':
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === aidaMsgId
                      ? {
                          ...m,
                          strategy: {
                            strategy: event.strategy as string,
                            reason: event.reason as string,
                            alternative: event.alternative as string | undefined,
                          },
                        }
                      : m
                  )
                );
                break;

              case 'agent_start':
                upsertAgent(aidaMsgId, event.agent as string, {
                  name: event.name as string,
                  status: 'running',
                });
                break;

              case 'agent_log':
                appendAgentLog(aidaMsgId, event.agent as string, {
                  level: event.level as string,
                  message: event.message as string,
                  timestamp: event.timestamp as string,
                });
                if (event.agent === 'A4') {
                  const logMsg = (event.message as string) || '';
                  const podMatch = logMsg.match(/(\d+)\/(\d+)\s+Running/);
                  if (podMatch) {
                    setPodCount({ running: parseInt(podMatch[1]), total: parseInt(podMatch[2]) });
                  }
                  // Steps live : format "NN texte" OU tout message court mono-ligne
                  // (les steps A4 réels — "git clone ✅" — n'ont pas de préfixe numérique).
                  const stepMatch = logMsg.match(/^(\d{2})\s+(.+)/);
                  const isMultiline = logMsg.includes('\n') || logMsg.length > 180;
                  if (stepMatch || !isMultiline) {
                    const raw = stepMatch ? stepMatch[2] : logMsg;
                    const isDone = /✅|✓/.test(raw);
                    const isError = /❌/.test(raw) || /échec|failed/i.test(raw);
                    const clean = raw.replace(/✅|✓/g, '').trim();
                    if (clean) {
                      const newStatus = (isError ? 'error' : isDone ? 'done' : 'running') as 'pending' | 'running' | 'done' | 'error';
                      setLiveSteps(prev => {
                        const existing = prev.findIndex(s => s.text === clean);
                        if (existing >= 0) {
                          const updated = [...prev];
                          updated[existing] = { ...updated[existing], status: newStatus };
                          return updated;
                        }
                        // Nouvelle étape : les précédentes encore "running" passent à "done"
                        // (une seule étape — la dernière — reste active dans le widget).
                        const promoted = prev.map(s => s.status === 'running' ? { ...s, status: 'done' as const } : s);
                        const num = stepMatch ? parseInt(stepMatch[1]) : promoted.length + 1;
                        return [...promoted, { num, text: clean, status: newStatus }].sort((a, b) => a.num - b.num);
                      });
                    }
                  }
                }
                break;

              case 'agent_complete':
                upsertAgent(aidaMsgId, event.agent as string, {
                  status: (event.status as string) === 'success' ? 'success' : 'failed',
                  message: event.message as string | undefined,
                  files: event.files as string[] | undefined,
                });
                break;

              case 'approval_required':
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === aidaMsgId
                      ? {
                          ...m,
                          streaming: false,
                          hitl: {
                            prompt: event.prompt as string,
                            deployment_id: event.deployment_id as string,
                            strategy: event.strategy as string,
                            risk_score: event.risk_score as number,
                          },
                        }
                      : m
                  )
                );
                pendingHITL.current = { messageId: aidaMsgId, originalQuery: userQuery };
                setIsStreaming(false);
                return;

              case 'deployment_summary':
                setMessages((prev) =>
                  prev.map((m) =>
                    m.id === aidaMsgId
                      ? {
                          ...m,
                          deploymentSummary: {
                            deployment_id: event.deployment_id as string,
                            strategy: event.strategy as string,
                            environment: event.environment as string,
                            overall: event.overall as string,
                            items: event.items as DeploymentSummaryItem[],
                            manual_steps: event.manual_steps as string[],
                            k8s_offline: event.k8s_offline as boolean,
                            app_url: event.app_url as string | undefined,
                            pipeline_steps: event.pipeline_steps as string[] | undefined,
                            is_manifest: event.is_manifest as boolean | undefined,
                          },
                        }
                      : m
                  )
                );
                break;

              case 'done': {
                const doneId = event.deployment_id as string | undefined;
                finalizeMessage(aidaMsgId, doneId);
                setDeploymentActive(false);
                // Aucune étape ne doit rester en spinner une fois le pipeline terminé
                setLiveSteps(prev => prev.map(s => s.status === 'running' ? { ...s, status: 'done' as const } : s));
                if (doneId && onDeploymentDone) onDeploymentDone(doneId);
                break;
              }

              case 'error':
                appendToken(aidaMsgId, `\n\n**Error:** ${event.message as string}`);
                finalizeMessage(aidaMsgId);
                break;
            }
          }
        }

        finalizeMessage(aidaMsgId);
      } catch (err: unknown) {
        if (err instanceof Error && err.name === 'AbortError') return;
        const msg = err instanceof Error ? err.message : String(err);
        const isNetwork = msg.includes('fetch') || msg.includes('Failed') || msg.includes('NetworkError');
        appendToken(
          aidaMsgId,
          isNetwork
            ? `\n\n**Connection error** — backend unreachable at \`${API_BASE}\`. Is uvicorn running?`
            : `\n\n**Error:** ${msg}`
        );
        finalizeMessage(aidaMsgId);
      } finally {
        setIsStreaming(false);
        abortRef.current = null;
      }
    },
    [isStreaming, config, sessionId, appendToken, finalizeMessage, upsertAgent, appendAgentLog, onDeploymentDone]
  );

  const handleSend = () => {
    const text = input.trim();
    if (!text || isStreaming) return;
    setInput('');
    streamChat(text);
  };

  const handleApprove = () => {
    const hitl = pendingHITL.current;
    if (!hitl) return;
    pendingHITL.current = null;
    streamChat(hitl.originalQuery, true);
  };

  const handleReject = () => {
    pendingHITL.current = null;
    setMessages((prev) =>
      prev.map((m) => (m.hitl ? { ...m, hitl: undefined } : m))
    );
  };

  const handleStop = () => {
    abortRef.current?.abort();
    setIsStreaming(false);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', background: '#f9fafb', fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, sans-serif' }}>
      {/* Live pipeline widget — above messages, visible during active A4 deployment */}
      {(deploymentActive || liveSteps.length > 0) && (
        <div style={{ padding: '12px 24px 0', flexShrink: 0 }}>
          <LivePipelineWidget steps={liveSteps} podCount={podCount} active={deploymentActive} collapsed={pipelineCollapsed} onToggle={() => setPipelineCollapsed(c => !c)} />
        </div>
      )}
      {/* Message area */}
      <div style={{ flex: 1, overflowY: 'auto', padding: '24px' }}>
        {messages.length === 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', height: '100%', textAlign: 'center' as const }}>
            <div style={{ width: 56, height: 56, background: '#6366f1', borderRadius: 14, display: 'flex', alignItems: 'center', justifyContent: 'center', marginBottom: 20, boxShadow: '0 4px 14px rgba(99,102,241,0.3)' }}>
              <MessageSquare size={26} color="white" />
            </div>
            <h2 style={{ fontSize: 18, fontWeight: 700, color: '#111827', marginBottom: 8, letterSpacing: '-0.01em' }}>Aiden is ready</h2>
            <p style={{ fontSize: 14, color: '#6b7280', maxWidth: 360, lineHeight: 1.6, marginBottom: 28 }}>
              Describe what you want to deploy, analyze, or investigate.
            </p>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, width: '100%', maxWidth: 420 }}>
              {SUGGESTIONS.map((s) => (
                <button key={s} onClick={() => { setInput(''); streamChat(s); }}
                  style={{ padding: '11px 16px', border: '1px solid #e5e7eb', borderRadius: 10, background: '#ffffff', fontSize: 13, color: '#374151', textAlign: 'left' as const, cursor: 'pointer', boxShadow: '0 1px 2px rgba(0,0,0,0.05)', fontFamily: 'inherit', transition: 'all 0.15s' }}
                  onMouseEnter={e => { e.currentTarget.style.borderColor = '#6366f1'; e.currentTarget.style.background = '#eef2ff'; e.currentTarget.style.color = '#4f46e5'; }}
                  onMouseLeave={e => { e.currentTarget.style.borderColor = '#e5e7eb'; e.currentTarget.style.background = '#ffffff'; e.currentTarget.style.color = '#374151'; }}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div style={{ maxWidth: 740, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 18 }}>
            {messages.map((msg) => (
              <div key={msg.id}>
                {msg.role === 'user' ? (
                  <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                    <div style={{ background: '#eef2ff', border: '1px solid #c7d2fe', color: '#3730a3', padding: '10px 16px', borderRadius: '12px 12px 4px 12px', fontSize: 14, maxWidth: '72%', lineHeight: 1.5, whiteSpace: 'pre-wrap' as const }}>
                      {msg.content}
                    </div>
                  </div>
                ) : (
                  <div style={{ display: 'flex', gap: 10 }}>
                    <div style={{ width: 28, height: 28, background: '#6366f1', borderRadius: 99, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, marginTop: 2 }}>
                      <span style={{ color: 'white', fontSize: 11, fontWeight: 700 }}>A</span>
                    </div>
                    <div style={{ flex: 1 }}>
                      {msg.repoAnalysis && <RepoAnalysisCard ra={msg.repoAnalysis} />}

                      {msg.intent && (
                        <UCard style={{ marginBottom: 10 }}>
                          <UCardHeader title="Intent Analysis" />
                          <div style={{ display: 'flex', gap: 24, marginBottom: 10, flexWrap: 'wrap' as const }}>
                            <ScorePill label="Risk" value={msg.intent.risk} invert />
                            <ScorePill label="Cost" value={msg.intent.cost} invert />
                            <ScorePill label="Compliance" value={msg.intent.compliance} />
                            <ScorePill label="Urgency" value={msg.intent.urgency} />
                          </div>
                          {msg.intent.explanation && <p style={{ fontSize: 13, color: '#6b7280', margin: 0, lineHeight: 1.5 }}>{msg.intent.explanation}</p>}
                        </UCard>
                      )}

                      {msg.strategy && (
                        <UCard style={{ marginBottom: 10, borderLeft: '3px solid #6366f1' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                            <span style={{ fontSize: 11, fontWeight: 500, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.06em' }}>Strategy</span>
                            <UBadge variant="indigo">{msg.strategy.strategy}</UBadge>
                          </div>
                          <p style={{ fontSize: 13, color: '#374151', margin: 0, lineHeight: 1.5 }}>{msg.strategy.reason}</p>
                          {msg.strategy.alternative && <p style={{ fontSize: 12, color: '#9ca3af', marginTop: 6, marginBottom: 0 }}>Alternative: {msg.strategy.alternative}</p>}
                        </UCard>
                      )}

                      {msg.agents && msg.agents.length > 0 && (
                        <UCard style={{ marginBottom: 10 }}>
                          <UCardHeader title="Agent Pipeline" />
                          <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                            {msg.agents.map((agent) => {
                              const agentVariant: BtnVariant = agent.status === 'success' ? 'success' : agent.status === 'failed' ? 'danger' : 'primary';
                              const dotColor = agent.status === 'success' ? '#10b981' : agent.status === 'failed' ? '#ef4444' : '#6366f1';
                              return (
                                <div key={agent.id} style={{ display: 'flex', alignItems: 'flex-start', gap: 10, padding: '8px 0', borderBottom: '1px solid #f3f4f6' }}>
                                  <div style={{ width: 8, height: 8, borderRadius: '50%', background: dotColor, flexShrink: 0, marginTop: 5 }} />
                                  <div style={{ flex: 1 }}>
                                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 3 }}>
                                      {agent.status === 'running' && <Loader2 size={13} color="#6366f1" style={{ animation: 'spin 1s linear infinite', flexShrink: 0 }} />}
                                      {agent.status === 'success' && <CheckCircle size={13} color="#10b981" style={{ flexShrink: 0 }} />}
                                      {agent.status === 'failed' && <XCircle size={13} color="#ef4444" style={{ flexShrink: 0 }} />}
                                      <span style={{ fontSize: 13, fontWeight: 600, color: '#111827' }}>{agent.name}</span>
                                      <UBadge variant={agentVariant === 'success' ? 'success' : agentVariant === 'danger' ? 'danger' : 'indigo'}>{agent.status}</UBadge>
                                    </div>
                                    {agent.message && <div style={{ fontSize: 12, color: '#6b7280', lineHeight: 1.4 }}>{agent.message}</div>}
                                    {agent.files && agent.files.length > 0 && (
                                      <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' as const, marginTop: 4 }}>
                                        {agent.files.map(f => <code key={f} style={{ fontSize: 10, padding: '1px 5px', background: '#f3f4f6', border: '1px solid #e5e7eb', borderRadius: 4, color: '#374151' }}>{f}</code>)}
                                      </div>
                                    )}
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        </UCard>
                      )}

                      {msg.deploymentSummary && <DeploymentSummaryCard ds={msg.deploymentSummary} />}

                      {msg.streaming && !msg.content ? (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 4 }}>
                          <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />
                          <span style={{ fontSize: 13, color: '#9ca3af', fontStyle: 'italic' }}>Aiden is thinking…</span>
                        </div>
                      ) : msg.content ? (
                        <div className={msg.streaming ? 'streaming-cursor' : ''}
                          style={{ fontSize: 14, color: '#374151', lineHeight: 1.7, whiteSpace: 'pre-wrap' as const, wordBreak: 'break-word' as const }}>
                          {msg.content}
                        </div>
                      ) : null}

                      {msg.hitl && (
                        <UCard style={{ marginTop: 12, border: '1px solid #fcd34d', background: '#fffbeb' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
                            <AlertTriangle size={16} color="#d97706" />
                            <span style={{ fontSize: 13, fontWeight: 700, color: '#92400e' }}>Human Approval Required</span>
                          </div>
                          <p style={{ fontSize: 13, color: '#374151', marginBottom: 10, lineHeight: 1.5 }}>{msg.hitl.prompt}</p>
                          <div style={{ fontSize: 12, color: '#6b7280', marginBottom: 14 }}>
                            Strategy: <strong style={{ color: '#374151' }}>{msg.hitl.strategy}</strong> · Risk: <strong style={{ color: '#ef4444' }}>{Math.round(msg.hitl.risk_score)}%</strong>
                          </div>
                          <div style={{ display: 'flex', gap: 8 }}>
                            <UBtn variant="success" onClick={handleApprove}><CheckCircle size={13} />Approve & Deploy</UBtn>
                            <UBtn variant="danger" onClick={handleReject}><XCircle size={13} />Reject</UBtn>
                          </div>
                        </UCard>
                      )}
                    </div>
                  </div>
                )}
              </div>
            ))}
            <div ref={bottomRef} />
          </div>
        )}
      </div>

      {/* Input bar */}
      <div style={{ borderTop: '1px solid #e5e7eb', padding: '14px 24px', background: '#ffffff' }}>
        <div style={{ maxWidth: 740, margin: '0 auto 10px' }}>
          <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}>
            {([
              { id: 'single', label: '🔗 GitHub', desc: 'Repo GitHub' },
              { id: 'manifest', label: '📄 Manifest', desc: 'Fichier .md' },
            ] as const).map((mode) => (
              <button key={mode.id} onClick={() => setDeployMode(mode.id)} title={mode.desc}
                style={{ padding: '4px 12px', borderRadius: 7, border: '1px solid', background: deployMode === mode.id ? '#6366f1' : '#ffffff', color: deployMode === mode.id ? '#ffffff' : '#6b7280', borderColor: deployMode === mode.id ? '#6366f1' : '#e5e7eb', fontSize: 12, fontWeight: 600, cursor: 'pointer', fontFamily: 'inherit', transition: 'all 0.15s' }}>
                {mode.label}
              </button>
            ))}
          </div>
          {deployMode === 'manifest' && (
            <div style={{ marginBottom: 8 }}>
              <div
                onDragOver={e => { e.preventDefault(); setDragOver(true); }}
                onDragLeave={() => setDragOver(false)}
                onDrop={e => { e.preventDefault(); setDragOver(false); const f = e.dataTransfer.files[0]; if (f) handleManifestFile(f); }}
                onClick={() => document.getElementById('manifest-file-input')?.click()}
                style={{ border: `2px dashed ${dragOver ? '#6366f1' : manifestParsed ? '#10b981' : '#e5e7eb'}`, borderRadius: 10, padding: '10px 14px', background: dragOver ? '#eef2ff' : manifestParsed ? '#ecfdf5' : '#f9fafb', display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer', transition: 'all 0.15s' }}>
                <input id="manifest-file-input" type="file" accept=".md,.txt" style={{ display: 'none' }} onChange={e => { const f = e.target.files?.[0]; if (f) handleManifestFile(f); }} />
                {manifestParsed ? (
                  <><CheckCircle size={16} color="#10b981" />
                    <span style={{ fontSize: 12, color: '#059669', fontWeight: 600 }}>{manifestAppName} — manifest chargé</span>
                    <button onClick={e => { e.stopPropagation(); setManifestContent(''); setManifestParsed(false); setManifestAppName(''); }} style={{ marginLeft: 'auto', background: 'none', border: 'none', cursor: 'pointer', color: '#9ca3af', fontSize: 12 }}>✕</button>
                  </>
                ) : (
                  <><Upload size={16} color="#9ca3af" />
                    <div>
                      <div style={{ fontSize: 12, color: '#374151', fontWeight: 500 }}>Glissez votre aida-manifest.md</div>
                      <div style={{ fontSize: 11, color: '#9ca3af' }}>ou cliquez · <a href={`${API_BASE}/api/v1/manifest/template`} style={{ color: '#6366f1' }} onClick={e => e.stopPropagation()}>Télécharger le template</a></div>
                    </div>
                  </>
                )}
              </div>
            </div>
          )}
        </div>

        <div style={{ maxWidth: 740, margin: '0 auto' }}>
          <div style={{ display: 'flex', gap: 8, alignItems: 'flex-end', background: '#ffffff', border: '1px solid #e5e7eb', borderRadius: 12, padding: '8px 8px 8px 16px', boxShadow: '0 1px 3px rgba(0,0,0,0.06)' }}>
            <textarea value={input} onChange={e => setInput(e.target.value)} onKeyDown={handleKeyDown}
              placeholder="Ask Aiden anything about your infrastructure…" rows={1}
              style={{ flex: 1, border: 'none', outline: 'none', background: 'transparent', fontSize: 14, color: '#111827', resize: 'none', fontFamily: 'inherit', lineHeight: 1.5, maxHeight: 120, overflowY: 'auto' }} />
            {isStreaming ? (
              <UBtn variant="danger" onClick={handleStop} style={{ padding: '7px', borderRadius: 8, flexShrink: 0 }}>
                <Square size={16} color="white" fill="white" />
              </UBtn>
            ) : (
              <UBtn variant="primary" onClick={handleSend} disabled={!input.trim()} style={{ padding: '7px', borderRadius: 8, flexShrink: 0 }}>
                <Send size={16} />
              </UBtn>
            )}
          </div>
          <div style={{ display: 'flex', gap: 16, marginTop: 8 }}>
            <span style={{ fontSize: 11, color: '#9ca3af' }}>Repo: <strong style={{ color: '#6b7280' }}>{config.repoUrl.replace('https://github.com/', '')}</strong></span>
            <span style={{ fontSize: 11, color: '#9ca3af' }}>Env: <strong style={{ color: '#6b7280', textTransform: 'capitalize' as const }}>{config.environment}</strong></span>
          </div>
        </div>
      </div>
    </div>
  );
}

// ─── Deployment Window — real data from /api/v1/memory/episodes ──────────────

function DeploymentWindow({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    apiFetch('/api/v1/pipeline/last')
      .then((d) => { setData(d); setLoading(false); })
      .catch(() => setLoading(false));
  }, [refreshKey]);

  const deployId = String(data?.deployment_id ?? '');
  const deployIdShort = deployId.slice(0, 8);
  const agentResults = data?.agent_results as Record<string, Record<string, unknown>> | undefined;

  const agentDefs = [
    { id: 'A8', label: 'Security Scan', icon: '🛡️' },
    { id: 'A2', label: 'Terraform IaC', icon: '🏗️' },
    { id: 'A3', label: 'CI/CD Pipeline', icon: '🔄' },
    { id: 'A4', label: 'Kubernetes Deploy', icon: '☸️' },
    { id: 'A5', label: 'Monitoring', icon: '📊' },
    { id: 'A6', label: 'Debug Agent', icon: '🔍' },
  ];

  const getAgentStatus = (id: string) => {
    const r = agentResults?.[id];
    if (!r) return 'pending';
    const s = String(r.status ?? '');
    if (s === 'COMPLETED') return 'success';
    if (s === 'FAILED' || s === 'ERROR') return 'failed';
    if (s === 'SKIPPED') return 'skipped';
    return 'success';
  };

  const getAgentMsg = (id: string) => {
    const r = agentResults?.[id];
    if (!r) return '';
    const out = r.output as Record<string, unknown> | undefined;
    if (id === 'A4') {
      const steps = out?.steps as string[] | undefined;
      return steps ? `${steps.length} étapes` : '';
    }
    if (id === 'A8') return `${out?.total_findings ?? 0} findings`;
    if (id === 'A5') {
      const m = out?.metrics as Record<string, unknown> | undefined;
      return m ? `CPU ${Number(m.cpu_usage ?? 0).toFixed(1)}%` : '';
    }
    if (id === 'A2') return out?.terraform_applied ? 'apply ✅' : 'généré';
    return String(out?.description ?? '').slice(0, 40) || '';
  };

  const statusDot = (s: string) => {
    const colors: Record<string, string> = {
      success: '#16a34a', failed: '#ef4444', skipped: '#94a3b8', pending: '#e2e8f0'
    };
    return colors[s] || '#e2e8f0';
  };

  // Pipeline A4 steps
  const a4Out = agentResults?.A4?.output as Record<string, unknown> | undefined;
  const pipelineSteps = a4Out?.steps as string[] | undefined;
  const appUrl = a4Out?.app_url as string | undefined;
  const localImage = a4Out?.local_image as string | undefined;

  // Intent data
  const intentData = data?.intent_analysis as Record<string, unknown> | undefined;
  const strategy = String(data?.strategy ?? intentData?.strategy ?? '—');
  const risk = Number(intentData?.risk ?? 0);
  const urgency = Number(intentData?.urgency ?? 0);

  if (loading) return (
    <div style={{ padding: 28, display: 'flex', alignItems: 'center', gap: 8, color: '#6b7280', fontSize: 13 }}>
      <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} /> Chargement...
    </div>
  );

  if (!data || !deployId) return (
    <div style={{ padding: 28, textAlign: 'center' as const }}>
      <Rocket size={36} color="#e5e7eb" style={{ marginBottom: 12 }} />
      <p style={{ fontSize: 14, color: '#9ca3af' }}>Aucun déploiement — lancez un déploiement d'abord</p>
    </div>
  );

  return (
    <div style={{ padding: 24, overflowY: 'auto', height: '100%' }}>
      {/* Header + KPIs */}
      <div style={{ marginBottom: 20 }}>
        <h2 style={{ fontSize: 16, fontWeight: 600, color: '#111827', marginBottom: 4 }}>Dernier Déploiement</h2>
        <p style={{ fontSize: 12, color: '#9ca3af', fontFamily: 'monospace', marginBottom: 16 }}>
          <span style={{ color: '#6366f1' }}>#{deployIdShort}</span>
          {' · '}{String(data?.timestamp ?? '').slice(0, 16).replace('T', ' ')}
        </p>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12 }}>
          <UStat label="Stratégie" value={strategy} color="#6366f1" icon={<Rocket size={16} />} />
          <UStat label="Risk Score" value={`${risk}%`} color={risk > 50 ? '#ef4444' : risk > 30 ? '#f59e0b' : '#10b981'} icon={<Shield size={16} />} />
          <UStat label="Urgency" value={`${urgency}/100`} color={urgency > 70 ? '#ef4444' : '#6b7280'} icon={<Activity size={16} />} />
        </div>
      </div>

      {/* Agent status */}
      <UCard style={{ marginBottom: 16 }}>
        <UCardHeader title="Statut des Agents" subtitle="A2 · A3 · A4 · A5 · A6 · A8" />
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 8 }}>
          {agentDefs.map((ag) => {
            const st = getAgentStatus(ag.id);
            const msg = getAgentMsg(ag.id);
            const dot = statusDot(st);
            const agVariant: BadgeVariant = st === 'success' ? 'success' : st === 'failed' ? 'danger' : st === 'skipped' ? 'outline' : 'default';
            return (
              <div key={ag.id} style={{ padding: '10px 12px', background: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                  <span style={{ fontSize: 12, fontWeight: 600, color: '#374151' }}>{ag.icon} {ag.label}</span>
                  <UBadge variant={agVariant}>{st}</UBadge>
                </div>
                {msg && <div style={{ fontSize: 11, color: '#9ca3af' }}>{msg}</div>}
                <div style={{ marginTop: 6, height: 3, background: '#e5e7eb', borderRadius: 99, overflow: 'hidden' }}>
                  <div style={{ height: '100%', width: st === 'success' ? '100%' : st === 'failed' ? '100%' : st === 'skipped' ? '50%' : '60%', background: dot, borderRadius: 99, transition: 'width 0.4s' }} />
                </div>
              </div>
            );
          })}
        </div>
      </UCard>

      {/* Pipeline A4 steps */}
      {pipelineSteps && pipelineSteps.length > 0 && (
        <UCard style={{ marginBottom: 16 }}>
          <UCardHeader title={`Pipeline A4 — ${pipelineSteps.length} étapes`} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
            {pipelineSteps.map((step, i) => {
              const isOk = step.includes('✅') || step.includes('✓');
              const isWarn = step.includes('⚠') || step.includes('NON');
              return (
                <div key={i} style={{ display: 'flex', alignItems: 'flex-start', gap: 12, padding: '6px 0', borderBottom: i < pipelineSteps.length - 1 ? '1px solid #f3f4f6' : 'none' }}>
                  <UBadge variant="indigo" style={{ flexShrink: 0, paddingTop: 1, paddingBottom: 1 }}>{String(i + 1).padStart(2, '0')}</UBadge>
                  <span style={{ fontSize: 13, color: '#111827', lineHeight: 1.5 }}>
                    {String(step).replace(/✅|✓/g, '').trim()}
                  </span>
                  {isOk && <CheckCircle size={14} color="#10b981" style={{ flexShrink: 0, marginLeft: 'auto', marginTop: 2 }} />}
                  {isWarn && <AlertTriangle size={14} color="#f59e0b" style={{ flexShrink: 0, marginLeft: 'auto', marginTop: 2 }} />}
                </div>
              );
            })}
          </div>
        </UCard>
      )}

      {/* App info */}
      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' as const }}>
        {appUrl && (
          <a href={appUrl} target="_blank" rel="noreferrer"
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '8px 18px', background: '#10b981', color: '#fff', borderRadius: 8, fontSize: 13, fontWeight: 600, textDecoration: 'none', boxShadow: '0 1px 3px rgba(16,185,129,0.3)' }}>
            <Rocket size={14} />Ouvrir l'application
          </a>
        )}
        {localImage && (
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '8px 14px', background: '#ffffff', border: '1px solid #e5e7eb', borderRadius: 8, fontSize: 12, color: '#6b7280', fontFamily: 'monospace' }}>
            🐳 {localImage}
          </div>
        )}
      </div>
    </div>
  );
}

// ─── Shared API helper ────────────────────────────────────────────────────────

async function apiFetch(path: string) {
  const token = import.meta.env.VITE_DEV_TOKEN || 'dev-token';
  const res = await fetch(`${API_BASE}${path}`, { headers: { Authorization: `Bearer ${token}` } });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// ─── Configuration Window ────────────────────────────────────────────────────

interface RemoteConfig {
  github: { token_set: boolean; default_repo_url: string };
  ollama: { host: string; model_planner: string; model_coder: string; model_reasoning: string; model_light: string };
  infra: { apply_k8s: boolean; default_environment: string };
  monitoring: { prometheus_url: string; grafana_url: string; grafana_api_key_set: boolean };
  security: { sonarqube_url: string; sonarqube_token_set: boolean };
  app: { app_env: string };
}

function SecretField({ label, value, onChange, required = false }: { label: string; value: string; onChange: (v: string) => void; required?: boolean }) {
  const [show, setShow] = useState(false);
  return (
    <div style={{ marginBottom: 12 }}>
      <label style={{ fontSize: 11, fontWeight: 600, color: '#6b7280', display: 'block', marginBottom: 5, textTransform: 'uppercase' as const, letterSpacing: '0.06em' }}>
        {label} {required && <span style={{ color: '#ef4444', fontSize: 10 }}>requis</span>}
      </label>
      <div style={{ display: 'flex', gap: 6 }}>
        <input
          type={show ? 'text' : 'password'}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={value === '***' ? '(déjà configuré — saisir pour changer)' : ''}
          style={{ flex: 1, padding: '7px 10px', border: '1px solid #e5e7eb', borderRadius: 7, fontSize: 12, fontFamily: 'monospace', background: '#f9fafb', outline: 'none', color: '#111827' }}
        />
        <button onClick={() => setShow(!show)} style={{ padding: '0 10px', border: '1px solid #e5e7eb', borderRadius: 7, background: '#f9fafb', cursor: 'pointer' }}>
          {show ? <EyeOff size={13} color="#9ca3af" /> : <Eye size={13} color="#9ca3af" />}
        </button>
      </div>
    </div>
  );
}

function TextField({ label, value, onChange, placeholder = '', mono = false }: { label: string; value: string; onChange: (v: string) => void; placeholder?: string; mono?: boolean }) {
  return (
    <div style={{ marginBottom: 12 }}>
      <label style={{ fontSize: 11, fontWeight: 600, color: '#6b7280', display: 'block', marginBottom: 5, textTransform: 'uppercase' as const, letterSpacing: '0.06em' }}>{label}</label>
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        style={{ width: '100%', boxSizing: 'border-box' as const, padding: '7px 10px', border: '1px solid #e5e7eb', borderRadius: 7, fontSize: 12, fontFamily: mono ? 'monospace' : 'inherit', background: '#f9fafb', outline: 'none', color: '#111827' }}
      />
    </div>
  );
}

function SectionHeader({ title, ok, children }: { title: string; ok: boolean; children?: React.ReactNode }) {
  return (
    <div style={{ marginBottom: 16 }}>
      <UCard>
        <UCardHeader title={title} action={<UBadge variant={ok ? 'success' : 'warning'}>{ok ? '✓ Configuré' : '⚠ Incomplet'}</UBadge>} />
        {children}
      </UCard>
    </div>
  );
}

function ConfigWindow({ onConfigUpdate }: { onConfigUpdate: (u: { repoUrl?: string; environment?: 'staging' | 'production' }) => void }) {
  const [remote, setRemote] = useState<RemoteConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState('');

  // Form state
  const [githubToken, setGithubToken] = useState('');
  const [defaultRepo, setDefaultRepo] = useState('');
  const [ollamaHost, setOllamaHost] = useState('');
  const [modelPlanner, setModelPlanner] = useState('');
  const [modelCoder, setModelCoder] = useState('');
  const [modelReasoning, setModelReasoning] = useState('');
  const [modelLight, setModelLight] = useState('');
  const [applyK8s, setApplyK8s] = useState(false);
  const [defaultEnv, setDefaultEnv] = useState('staging');
  const [prometheusUrl, setPrometheusUrl] = useState('');
  const [grafanaUrl, setGrafanaUrl] = useState('');
  const [grafanaKey, setGrafanaKey] = useState('');
  const [sonarUrl, setSonarUrl] = useState('');
  const [sonarToken, setSonarToken] = useState('');
  const [appEnv, setAppEnv] = useState('development');

  useEffect(() => {
    apiFetch('/api/v1/config')
      .then((d: RemoteConfig) => {
        setRemote(d);
        setGithubToken(d.github.token_set ? '***' : '');
        setDefaultRepo(d.github.default_repo_url || '');
        setOllamaHost(d.ollama.host);
        setModelPlanner(d.ollama.model_planner);
        setModelCoder(d.ollama.model_coder);
        setModelReasoning(d.ollama.model_reasoning);
        setModelLight(d.ollama.model_light);
        setApplyK8s(d.infra.apply_k8s);
        setDefaultEnv(d.infra.default_environment || 'staging');
        setPrometheusUrl(d.monitoring.prometheus_url);
        setGrafanaUrl(d.monitoring.grafana_url);
        setGrafanaKey(d.monitoring.grafana_api_key_set ? '***' : '');
        setSonarUrl(d.security.sonarqube_url);
        setSonarToken(d.security.sonarqube_token_set ? '***' : '');
        setAppEnv(d.app.app_env);
      })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  const handleSave = async () => {
    setSaving(true);
    setSaveMsg('');
    const payload: Record<string, unknown> = {
      ollama_host: ollamaHost,
      ollama_model_planner: modelPlanner,
      ollama_model_coder: modelCoder,
      ollama_model_reasoning: modelReasoning,
      ollama_model_light: modelLight,
      aida_apply_k8s: applyK8s,
      prometheus_url: prometheusUrl,
      grafana_url: grafanaUrl,
      sonarqube_url: sonarUrl,
      app_env: appEnv,
      default_environment: defaultEnv,
      default_repo_url: defaultRepo,
    };
    // Only send secrets if the user actually changed them (not '***')
    if (githubToken && githubToken !== '***') payload.github_token = githubToken;
    if (grafanaKey && grafanaKey !== '***') payload.grafana_api_key = grafanaKey;
    if (sonarToken && sonarToken !== '***') payload.sonarqube_token = sonarToken;

    try {
      const token = import.meta.env.VITE_DEV_TOKEN || 'dev-token';
      const res = await fetch(`${API_BASE}/api/v1/config`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (data.status === 'ok' || data.status === 'partial') {
        setSaveMsg(data.warning ? `Partiel : ${data.warning}` : `Sauvegardé — ${(data.updated as string[]).length} champs mis à jour`);
        // Propagate repo/env changes to parent so ChatWindow uses new values
        if (defaultRepo) onConfigUpdate({ repoUrl: defaultRepo });
        if (defaultEnv === 'staging' || defaultEnv === 'production') onConfigUpdate({ environment: defaultEnv });
        // Refresh remote status
        apiFetch('/api/v1/config').then((d: RemoteConfig) => setRemote(d)).catch(() => {});
      } else {
        setSaveMsg('Erreur lors de la sauvegarde');
      }
    } catch {
      setSaveMsg('Erreur réseau');
    } finally {
      setSaving(false);
    }
  };

  if (loading) return (
    <div style={{ padding: 28, display: 'flex', alignItems: 'center', gap: 8, color: '#475569', fontSize: 13 }}>
      <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />Chargement…
    </div>
  );

  const githubOk = !!(remote?.github.token_set || (githubToken && githubToken !== '***'));
  const ollamaOk = !!(ollamaHost);
  const infraOk = true;
  const monitoringOk = !!(prometheusUrl);
  const securityOk = !!(sonarUrl && (remote?.security.sonarqube_token_set || (sonarToken && sonarToken !== '***')));

  return (
    <div style={{ height: '100%', overflowY: 'auto', padding: 24 }}>
      {/* Header */}
      <div style={{ marginBottom: 24 }}>
        <h2 style={{ fontSize: 17, fontWeight: 700, color: '#111827', marginBottom: 6, letterSpacing: '-0.02em' }}>Configuration</h2>
        <p style={{ fontSize: 13, color: '#6b7280' }}>
          Paramètres requis avant tout déploiement. Sauvegardés dans{' '}
          <code style={{ background: '#f3f4f6', padding: '1px 5px', borderRadius: 4, color: '#4f46e5', fontFamily: 'monospace' }}>.env</code>{' '}
          sans redémarrage.
        </p>
      </div>

      {/* Status pills */}
      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' as const, marginBottom: 24 }}>
        {[
          { label: 'GitHub', ok: githubOk },
          { label: 'LLM', ok: ollamaOk },
          { label: 'Infra', ok: infraOk },
          { label: 'Monitoring', ok: monitoringOk },
          { label: 'Sécurité', ok: securityOk },
        ].map(({ label, ok }) => (
          <UBadge key={label} variant={ok ? 'success' : 'warning'}>{ok ? '✓' : '⚠'} {label}</UBadge>
        ))}
      </div>

      {/* ── Section 1 : GitHub ── */}
      <SectionHeader title="GitHub" ok={githubOk}>
        <SecretField label="Personal Access Token (PAT)" value={githubToken} onChange={setGithubToken} required />
        <p style={{ fontSize: 11, color: '#6b7280', marginTop: -4, marginBottom: 10, lineHeight: 1.5 }}>
          Permissions : <code style={{ background: '#f3f4f6', padding: '1px 4px', borderRadius: 3, color: '#4f46e5' }}>repo</code>{' '}
          <code style={{ background: '#f3f4f6', padding: '1px 4px', borderRadius: 3, color: '#4f46e5' }}>workflow</code>{' '}
          <code style={{ background: '#f3f4f6', padding: '1px 4px', borderRadius: 3, color: '#4f46e5' }}>write:packages</code>
        </p>
        <TextField label="Repo par défaut (URL GitHub)" value={defaultRepo} onChange={setDefaultRepo} placeholder="https://github.com/owner/repo" mono />
      </SectionHeader>

      {/* ── Section 2 : LLM / Ollama ── */}
      <SectionHeader title="LLM / Ollama" ok={ollamaOk}>
        <TextField label="Ollama Host" value={ollamaHost} onChange={setOllamaHost} placeholder="http://localhost:11434" mono />
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          <TextField label="Modèle Planner" value={modelPlanner} onChange={setModelPlanner} placeholder="qwen3:8b" mono />
          <TextField label="Modèle Coder (YAML/IaC)" value={modelCoder} onChange={setModelCoder} placeholder="qwen2.5-coder:7b" mono />
          <TextField label="Modèle Reasoning (Debug)" value={modelReasoning} onChange={setModelReasoning} placeholder="deepseek-r1:14b" mono />
          <TextField label="Modèle Light (Monitoring)" value={modelLight} onChange={setModelLight} placeholder="gemma3:4b" mono />
        </div>
        <div style={{ marginTop: 8, padding: '8px 10px', background: '#eef2ff', border: '1px solid #c7d2fe', borderRadius: 7, fontSize: 11, color: '#4f46e5' }}>
          Modèles à télécharger : <code style={{ color: '#4f46e5', fontFamily: 'monospace' }}>ollama pull qwen3:8b</code>
        </div>
      </SectionHeader>

      {/* ── Section 3 : Infrastructure ── */}
      <SectionHeader title="Infrastructure" ok={infraOk}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14 }}>
          <div>
            <div style={{ fontSize: 12, fontWeight: 600, color: '#374151' }}>Appliquer K8s au cluster</div>
            <div style={{ fontSize: 11, color: '#6b7280', marginTop: 2 }}>OFF = dry-run · ON = kubectl apply réel</div>
          </div>
          <button
            onClick={() => setApplyK8s(!applyK8s)}
            style={{ width: 44, height: 24, borderRadius: 12, border: 'none', cursor: 'pointer', background: applyK8s ? '#6366f1' : '#e5e7eb', position: 'relative', transition: 'background 0.2s', flexShrink: 0 }}
          >
            <span style={{ position: 'absolute', top: 2, left: applyK8s ? 22 : 2, width: 20, height: 20, borderRadius: '50%', background: '#fff', transition: 'left 0.2s', boxShadow: '0 1px 3px rgba(0,0,0,0.15)' }} />
          </button>
        </div>
        <div>
          <label style={{ fontSize: 11, fontWeight: 600, color: '#6b7280', display: 'block', marginBottom: 5, textTransform: 'uppercase' as const, letterSpacing: '0.06em' }}>Environnement par défaut</label>
          <select
            value={defaultEnv}
            onChange={(e) => setDefaultEnv(e.target.value)}
            style={{ padding: '7px 10px', border: '1px solid #e5e7eb', borderRadius: 8, fontSize: 12, background: '#f9fafb', color: '#111827', outline: 'none', minWidth: 160 }}
          >
            <option value="staging">staging</option>
            <option value="production">production</option>
            <option value="dev">dev</option>
          </select>
        </div>
      </SectionHeader>

      {/* ── Section 4 : Monitoring ── */}
      <SectionHeader title="Monitoring" ok={monitoringOk}>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
          <TextField label="Prometheus URL" value={prometheusUrl} onChange={setPrometheusUrl} placeholder="http://localhost:9090" mono />
          <TextField label="Grafana URL" value={grafanaUrl} onChange={setGrafanaUrl} placeholder="http://localhost:3000" mono />
        </div>
        <SecretField label="Grafana API Key" value={grafanaKey} onChange={setGrafanaKey} />
      </SectionHeader>

      {/* ── Section 5 : Sécurité ── */}
      <SectionHeader title="Sécurité / SonarQube" ok={securityOk}>
        <TextField label="SonarQube URL" value={sonarUrl} onChange={setSonarUrl} placeholder="http://localhost:9000" mono />
        <SecretField label="SonarQube Token" value={sonarToken} onChange={setSonarToken} />
        <p style={{ fontSize: 11, color: '#6b7280', marginTop: -4 }}>
          SonarQube → My Account → Security → Generate Token
        </p>
      </SectionHeader>

      {/* ── Section 6 : Application ── */}
      <SectionHeader title="Application" ok>
        <label style={{ fontSize: 11, fontWeight: 600, color: '#6b7280', display: 'block', marginBottom: 5, textTransform: 'uppercase' as const, letterSpacing: '0.06em' }}>Mode d'application</label>
        <select
          value={appEnv}
          onChange={(e) => setAppEnv(e.target.value)}
          style={{ padding: '7px 10px', border: '1px solid #e5e7eb', borderRadius: 8, fontSize: 12, background: '#f9fafb', color: '#111827', outline: 'none', minWidth: 160 }}
        >
          <option value="development">development</option>
          <option value="production">production</option>
        </select>
      </SectionHeader>

      {/* Save */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginTop: 8, paddingBottom: 32 }}>
        <UBtn variant="primary" onClick={handleSave} disabled={saving}>
          {saving ? <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> : <Save size={14} />}
          {saving ? 'Sauvegarde…' : 'Sauvegarder la configuration'}
        </UBtn>
        {saveMsg && <UBadge variant={saveMsg.includes('Erreur') ? 'danger' : 'success'}>{saveMsg}</UBadge>}
      </div>
    </div>
  );
}

// ─── CI/CD Window — real A3 data ─────────────────────────────────────────────

function CICDWindow({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    setLoading(true); setError('');
    apiFetch('/api/v1/pipeline/last')
      .then((d) => { setData(d); setLoading(false); })
      .catch((e) => { setError(e.message); setLoading(false); });
  }, [refreshKey]);

  const a3 = (data?.agent_results as Record<string, unknown> | undefined)?.A3 as Record<string, unknown> | undefined;
  const out = a3?.output as Record<string, unknown> | undefined;
  const yaml: string = (out?.pipeline_yaml as string) || '';
  const framework: string = (out?.framework as string) || '';
  const committed: boolean = !!(out?.committed);
  const commitUrl: string = (out?.commit_url as string) || '';
  const dryRun: boolean = !!(out?.dry_run);
  const repoOwner: string = (out?.repo_owner_login as string) || '';
  const authUser: string = (out?.authenticated_user as string) || '';
  const deployId: string = (data?.deployment_id as string) || '';

  const handleDownload = () => {
    const blob = new Blob([yaml], { type: 'text/yaml' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'aida-deploy.yml';
    a.click();
    URL.revokeObjectURL(url);
  };

  if (loading) return (
    <div style={{ padding: 28, display: 'flex', alignItems: 'center', gap: 8, color: '#6b7280', fontSize: 13 }}>
      <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />Loading CI/CD data…
    </div>
  );

  if (error || !out) return (
    <div style={{ padding: 28 }}>
      <h2 style={{ fontSize: 16, fontWeight: 600, color: '#111827', marginBottom: 4 }}>CI/CD Pipeline</h2>
      <p style={{ fontSize: 13, color: '#6b7280', marginBottom: 16 }}>A3 · GitHub Actions</p>
      <UCard><p style={{ fontSize: 13, color: '#9ca3af', textAlign: 'center' as const, margin: 0 }}>{error ? `Error: ${error}` : 'No pipeline data yet — run a deployment first'}</p></UCard>
    </div>
  );

  const yamlLines = yaml.split('\n');
  const yamlPreview = yamlLines.slice(0, 35).join('\n');

  return (
    <div style={{ padding: 28 }}>
      <UCard>
        <UCardHeader
          title="CI/CD Pipeline"
          subtitle={`A3 · GitHub Actions${framework ? ` · ${framework}` : ''}`}
          action={
            <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' as const }}>
              {(out?.rag_docs_used as number) > 0 && (
                <UBadge variant="success">🧠 RAG · {out?.rag_docs_used as number} doc{(out?.rag_docs_used as number) > 1 ? 's' : ''}</UBadge>
              )}
              {framework && <UBadge variant="indigo">{framework}</UBadge>}
              {dryRun ? <UBadge variant="default">Dry-run</UBadge> : committed ? <UBadge variant="success">Committed</UBadge> : <UBadge variant="warning">Not committed</UBadge>}
            </div>
          }
        />

        {/* Dry-run banner */}
        {dryRun && (
          <div style={{ marginBottom: 16, padding: '12px 16px', background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: 10 }}>
            <div style={{ fontWeight: 600, color: '#374151', marginBottom: 6, display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
              <AlertTriangle size={14} color="#6b7280" />
              Mode Dry-run — repo externe détecté
            </div>
            <p style={{ color: '#6b7280', fontSize: 12, lineHeight: 1.6, margin: '0 0 10px' }}>
              Ce repo appartient à{' '}
              <code style={{ background: '#f3f4f6', padding: '1px 5px', borderRadius: 4, fontFamily: 'monospace', color: '#374151' }}>{repoOwner}</code>
              {authUser ? <>, pas à <code style={{ background: '#f3f4f6', padding: '1px 5px', borderRadius: 4, fontFamily: 'monospace', color: '#374151' }}>{authUser}</code></> : ''}.{' '}
              Pipeline généré mais <strong>non commité</strong>. Ajoutez-le dans <code style={{ background: '#f3f4f6', padding: '1px 5px', borderRadius: 4, fontFamily: 'monospace', color: '#374151' }}>.github/workflows/</code>.
            </p>
            <button onClick={handleDownload} style={{ background: '#6366f1', color: '#ffffff', border: '1px solid #6366f1', padding: '8px 16px', borderRadius: 8, fontSize: 13, fontWeight: 600, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 6, fontFamily: 'inherit' }}>
              ↓ Télécharger aida-deploy.yml
            </button>
          </div>
        )}

        {/* Commit info */}
        {!dryRun && deployId && (
          <div style={{ marginBottom: 16, padding: '8px 14px', background: '#eef2ff', border: '1px solid #c7d2fe', borderRadius: 8, fontSize: 12, display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ color: '#6b7280' }}>Deployment:</span>
            <code style={{ fontFamily: 'monospace', color: '#4f46e5' }}>{deployId}</code>
            {commitUrl && (
              <a href={commitUrl} target="_blank" rel="noreferrer"
                style={{ color: '#4f46e5', textDecoration: 'none', marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 4, fontSize: 11, fontWeight: 500 }}>
                View commit <ExternalLink size={11} />
              </a>
            )}
          </div>
        )}

        {/* YAML block */}
        <div style={{ background: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 10, padding: '14px 18px', fontFamily: "'Fira Code', 'Courier New', monospace", fontSize: 12, color: '#374151', lineHeight: 1.7, overflowX: 'auto', maxHeight: 440, overflowY: 'auto' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
            <span style={{ fontSize: 11, color: '#9ca3af' }}>
              .github/workflows/aida-deploy.yml
              <span style={{ color: '#6366f1', marginLeft: 6 }}>{yamlLines.length} lines</span>
            </span>
            {yaml && <button onClick={handleDownload} style={{ background: '#6366f1', color: '#ffffff', border: '1px solid #6366f1', padding: '8px 16px', borderRadius: 8, fontSize: 13, fontWeight: 600, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 6, fontFamily: 'inherit' }}>↓ Download</button>}
          </div>
          <pre style={{ margin: 0, whiteSpace: 'pre' as const }}>{yamlPreview}{yamlLines.length > 35 ? `\n\n# … +${yamlLines.length - 35} more lines` : ''}</pre>
        </div>
      </UCard>
    </div>
  );
}

// ─── Infrastructure Window — real A2 data ────────────────────────────────────

function InfraWindow({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [activeFile, setActiveFile] = useState<string | null>(null);

  useEffect(() => {
    setLoading(true); setError('');
    apiFetch('/api/v1/pipeline/last')
      .then((d) => { setData(d); setLoading(false); })
      .catch((e) => { setError(e.message); setLoading(false); });
  }, [refreshKey]);

  const a2 = (data?.agent_results as Record<string, unknown> | undefined)?.A2 as Record<string, unknown> | undefined;
  const out = a2?.output as Record<string, unknown> | undefined;
  const files = (out?.files as Record<string, string> | undefined) || {};
  const fileNames = Object.keys(files);
  const validation = out?.validation as { valid: boolean; issues: string[] } | undefined;
  const framework: string = (out?.framework as string) || '';
  const environment: string = (out?.environment as string) || '';
  const description: string = (out?.description as string) || '';
  const actionTaken: string = (out?.analyzer_action as string) || '';

  if (loading) return (
    <div style={{ padding: 28, display: 'flex', alignItems: 'center', gap: 8, color: '#6b7280', fontSize: 13 }}>
      <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />Loading infrastructure data…
    </div>
  );

  if (error || !out) return (
    <div style={{ padding: 28 }}>
      <h2 style={{ fontSize: 16, fontWeight: 600, color: '#111827', marginBottom: 4 }}>Infrastructure</h2>
      <p style={{ fontSize: 13, color: '#6b7280', marginBottom: 16 }}>A2 · Terraform IaC</p>
      <UCard><p style={{ fontSize: 13, color: '#9ca3af', textAlign: 'center' as const, margin: 0 }}>{error ? `Error: ${error}` : 'No infrastructure data yet — run a deployment first'}</p></UCard>
    </div>
  );

  const displayFile = activeFile || fileNames[0] || null;

  return (
    <div style={{ padding: 28 }}>
      <UCard>
        <UCardHeader
          title="Infrastructure"
          subtitle={`A2 · Terraform${framework ? ` · ${framework}` : ''}${environment ? ` · ${environment}` : ''}`}
          action={
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' as const }}>
              {(out?.rag_docs_used as number) > 0 && (
                <UBadge variant="success">🧠 RAG · {out?.rag_docs_used as number} doc{(out?.rag_docs_used as number) > 1 ? 's' : ''}</UBadge>
              )}
              {framework && <UBadge variant="default">{framework}</UBadge>}
              {validation?.valid !== false
                ? <UBadge variant="success">Valid HCL</UBadge>
                : <UBadge variant="danger">HCL errors</UBadge>}
            </div>
          }
        />

        {description && (
          <div style={{ marginBottom: 14, padding: '8px 14px', background: '#ecfdf5', border: '1px solid #6ee7b7', borderRadius: 8, fontSize: 13, color: '#065f46' }}>
            {actionTaken && <strong>{actionTaken} · </strong>}{description}
          </div>
        )}

        {validation?.issues && validation.issues.length > 0 && (
          <div style={{ marginBottom: 14, padding: '8px 14px', background: '#fef2f2', border: '1px solid #fca5a5', borderRadius: 8, fontSize: 12, color: '#dc2626' }}>
            {validation.issues.join(' · ')}
          </div>
        )}

        {fileNames.length > 0 && (
          <>
            {/* File tabs */}
            <div style={{ display: 'flex', borderBottom: '1px solid #e5e7eb', marginBottom: 0 }}>
              {fileNames.map((f) => (
                <button key={f} onClick={() => setActiveFile(f)}
                  style={{ padding: '8px 16px', fontSize: 12, fontWeight: 500, cursor: 'pointer', border: 'none', background: 'transparent', color: displayFile === f ? '#4f46e5' : '#6b7280', borderBottom: `2px solid ${displayFile === f ? '#6366f1' : 'transparent'}`, fontFamily: 'monospace', transition: 'all 0.15s', marginBottom: -1 }}>
                  {f}
                </button>
              ))}
            </div>
            {/* Code block */}
            <div style={{ background: '#f9fafb', border: '1px solid #e5e7eb', borderTop: 'none', borderRadius: '0 0 8px 8px', padding: '14px 18px', fontFamily: "'Fira Code', 'Courier New', monospace", fontSize: 12, color: '#374151', lineHeight: 1.7, maxHeight: 400, overflowY: 'auto', overflowX: 'auto' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                <span style={{ fontSize: 11, color: '#9ca3af' }}>{displayFile}</span>
                <UBtn variant="outline" onClick={() => displayFile && navigator.clipboard.writeText(files[displayFile])} style={{ fontSize: 11, padding: '3px 10px' }}>⎘ Copier</UBtn>
              </div>
              <pre style={{ margin: 0, whiteSpace: 'pre' as const }}>{displayFile ? files[displayFile] : ''}</pre>
            </div>
          </>
        )}
      </UCard>
    </div>
  );
}

// ─── Kubernetes Window — live kubectl data ────────────────────────────────────

interface K8sPod {
  name: string;
  namespace: string;
  status: string;
  restarts: number;
  cpu: string;
  mem: string;
  age: string;
}

function K8sWindow({ refreshKey = 0 }: { refreshKey?: number }) {
  const [pods, setPods] = useState<K8sPod[]>([]);
  const [available, setAvailable] = useState(true);
  const [clusterName, setClusterName] = useState('minikube');
  const [errorMsg, setErrorMsg] = useState('');
  const [loading, setLoading] = useState(true);
  const [manifests, setManifests] = useState<Record<string, string>>({});
  const [appUrl, setAppUrl] = useState('');
  const [activeManifest, setActiveManifest] = useState<string | null>(null);
  const [isManifestMode, setIsManifestMode] = useState(false);
  const [autoRefreshKey, setAutoRefreshKey] = useState(0);
  const [isAutoRefreshing, setIsAutoRefreshing] = useState(false);

  // Inject CSS animations once
  useEffect(() => {
    const style = document.createElement('style');
    style.textContent = `
      @keyframes pulse-live {
        0%, 100% { opacity: 1; transform: scale(1); }
        50% { opacity: 0.4; transform: scale(0.8); }
      }
      @keyframes pulse-row {
        0%, 100% { background: #fffbeb; }
        50% { background: #fef3c7; }
      }
    `;
    document.head.appendChild(style);
    return () => { try { document.head.removeChild(style); } catch {} };
  }, []);

  // Auto-refresh pods every 5s, reset on each new deployment
  useEffect(() => {
    setIsAutoRefreshing(true);
    const interval = setInterval(() => {
      setAutoRefreshKey(k => k + 1);
    }, 5000);
    const timeout = setTimeout(() => {
      clearInterval(interval);
      setIsAutoRefreshing(false);
    }, 600000);
    return () => {
      clearInterval(interval);
      clearTimeout(timeout);
    };
  }, [refreshKey]);

  // Fetch live pods — re-runs on auto-refresh
  useEffect(() => {
    setLoading(true); setErrorMsg('');
    apiFetch('/api/v1/k8s/status').then((d) => {
      setAvailable(d.available);
      setPods(d.pods || []);
      if (d.cluster) setClusterName(d.cluster);
      if (!d.available) setErrorMsg(d.error || 'kubectl unavailable');
      setLoading(false);
    }).catch((e) => { setErrorMsg(e.message); setAvailable(false); setLoading(false); });
  }, [refreshKey, autoRefreshKey]);

  // Fetch last A4 manifests — only on new deployment
  useEffect(() => {
    apiFetch('/api/v1/pipeline/last').then((d) => {
      const a4 = (d?.agent_results as Record<string, unknown> | undefined)?.A4 as Record<string, unknown> | undefined;
      const out = a4?.output as Record<string, unknown> | undefined;
      const m = (out?.manifests as Record<string, string> | undefined) || {};
      setManifests(m);
      const url = out?.app_url as string | undefined;
      if (url) setAppUrl(url);
      if (Object.keys(m).length > 0) setActiveManifest(Object.keys(m)[0]);
      setIsManifestMode((out?.skipped_reason as string | undefined) === 'manifest_mode');
    }).catch(() => {});
  }, [refreshKey]);

  const formatAge = (ts: string) => {
    if (!ts) return '—';
    const diff = Date.now() - new Date(ts).getTime();
    const mins = Math.floor(diff / 60000);
    if (mins < 60) return `${mins}m`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs}h`;
    return `${Math.floor(hrs / 24)}d`;
  };

  return (
    <div style={{ padding: 28 }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: 20, flexWrap: 'wrap' as const, gap: 10 }}>
        <div>
          <h2 style={{ fontSize: 16, fontWeight: 600, color: '#111827', marginBottom: 4 }}>Kubernetes</h2>
          <p style={{ fontSize: 12, color: '#6b7280' }}>
            Namespace: <code style={{ background: '#eef2ff', color: '#4f46e5', padding: '1px 5px', borderRadius: 4, fontFamily: 'monospace' }}>aida-staging</code> · Cluster: {clusterName}
          </p>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' as const }}>
          {isAutoRefreshing && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11, color: '#10b981', fontWeight: 600 }}>
              <span style={{ width: 7, height: 7, borderRadius: '50%', background: '#10b981', animation: 'pulse-live 1.5s ease-in-out infinite', display: 'inline-block' }} />
              Live · refresh 5s
            </div>
          )}
          {!loading && (available ? <UBadge variant="success">kubectl connected</UBadge> : <UBadge variant="warning">kubectl offline</UBadge>)}
        </div>
      </div>

      {loading && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, color: '#6b7280' }}>
          <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />Querying cluster…
        </div>
      )}

      {/* Pod table */}
      {!loading && available && pods.length > 0 && (
        <UCard style={{ marginBottom: 16, padding: 0, overflow: 'hidden' }}>
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
              <thead>
                <tr style={{ background: '#f9fafb', borderBottom: '1px solid #e5e7eb' }}>
                  {['Pod', 'Status', 'Restarts', 'CPU', 'Mem', 'Age'].map((h) => (
                    <th key={h} style={{ padding: '10px 16px', textAlign: 'left' as const, fontSize: 11, fontWeight: 500, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.06em' }}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {pods.map((pod, i) => {
                  const isRunning = pod.status === 'Running';
                  const rowStyle: React.CSSProperties = !isRunning
                    ? { background: '#fffbeb', animation: 'pulse-row 2s ease-in-out infinite' }
                    : { background: i % 2 === 0 ? '#ffffff' : '#fafafa' };
                  return (
                    <tr key={pod.name} style={{ borderBottom: '1px solid #f3f4f6', ...rowStyle }}>
                      <td style={{ padding: '10px 16px', color: '#374151', fontFamily: 'monospace', fontSize: 12 }}>{pod.name}</td>
                      <td style={{ padding: '10px 16px' }}><StatusBadge status={pod.status} /></td>
                      <td style={{ padding: '10px 16px', color: pod.restarts > 5 ? '#dc2626' : pod.restarts > 0 ? '#d97706' : '#9ca3af', fontWeight: pod.restarts > 0 ? 700 : 400 }}>{pod.restarts}</td>
                      <td style={{ padding: '10px 16px', color: '#6b7280', fontFamily: 'monospace', fontSize: 12 }}>{pod.cpu}</td>
                      <td style={{ padding: '10px 16px', color: '#6b7280', fontFamily: 'monospace', fontSize: 12 }}>{pod.mem}</td>
                      <td style={{ padding: '10px 16px', color: '#9ca3af', fontSize: 12 }}>{formatAge(pod.age)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </UCard>
      )}

      {/* Manifest mode banner */}
      {!loading && isManifestMode && (
        <div style={{ padding: '12px 16px', background: '#eef2ff', border: '1px solid #c7d2fe', borderRadius: 10, marginBottom: 14, display: 'flex', alignItems: 'center', gap: 10 }}>
          <Box size={16} color="#6366f1" />
          <div>
            <div style={{ fontSize: 13, fontWeight: 600, color: '#4f46e5', marginBottom: 2 }}>Mode manifest — infrastructure générée</div>
            <div style={{ fontSize: 12, color: '#6b7280' }}>Aucun pod déployé. Fournissez un repo GitHub pour déployer.</div>
          </div>
        </div>
      )}

      {/* App deployed */}
      {!loading && available && !isManifestMode && pods.some(p => String(p.status) === 'Running') && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', background: '#ecfdf5', border: '1px solid #6ee7b7', borderRadius: 10, padding: '14px 18px', marginBottom: 14, gap: 16 }}>
          <div>
            <div style={{ fontSize: 13, fontWeight: 600, color: '#065f46', marginBottom: 2 }}>
              Application déployée et accessible
            </div>
            <div style={{ fontSize: 12, color: '#059669', fontFamily: 'monospace' }}>
              {pods.filter(p => String(p.status) === 'Running').length} pod(s) Running · aida-staging
            </div>
          </div>
          <button
            onClick={async () => {
              // K3s Azure : A4 renvoie déjà l'URL NodePort publique
              // (http://172.160.248.111:<nodePort>) → l'ouvrir DIRECTEMENT,
              // sans port-forward (réservé à minikube/localhost).
              if (appUrl && !/127\.0\.0\.1|localhost/.test(appUrl)) {
                window.open(appUrl, '_blank');
                return;
              }
              const svcName = pods.length > 0
                ? (() => { const parts = pods[0].name.split('-'); const base = parts.slice(0, -2).join('-'); return base.replace(/-(blue|green|canary|stable)$/, '') + '-svc'; })()
                : '';
              const token = import.meta.env.VITE_DEV_TOKEN || 'dev-token';
              try {
                const res = await fetch(`${API_BASE}/api/v1/kubernetes/port-forward`, {
                  method: 'POST',
                  headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
                  body: JSON.stringify({ svc_name: svcName, namespace: 'aida-staging' }),
                }).then(r => r.json());
                if (res.url) window.open(res.url, '_blank');
              } catch { window.open(appUrl || 'http://127.0.0.1:8088', '_blank'); }
            }}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 8, background: '#10b981', color: '#fff', border: 'none', borderRadius: 8, padding: '8px 16px', fontSize: 13, fontWeight: 600, cursor: 'pointer', whiteSpace: 'nowrap' as const, fontFamily: 'inherit' }}>
            <ExternalLink size={14} />Ouvrir l'application
          </button>
        </div>
      )}

      {/* kubectl offline */}
      {!loading && !available && (() => {
        const notInstalled = errorMsg.toLowerCase().includes('not found') || errorMsg.toLowerCase().includes('introuvable');
        return (
          <UCard style={{ marginBottom: 14, border: '1px solid #fcd34d', background: '#fffbeb' }}>
            <div style={{ fontSize: 13, fontWeight: 600, color: '#92400e', marginBottom: 10, display: 'flex', alignItems: 'center', gap: 6 }}>
              <AlertTriangle size={15} color="#d97706" />
              {notInstalled ? 'minikube / kubectl non installés' : 'kubectl hors-ligne'}
            </div>
            {notInstalled ? (
              <>
                <p style={{ fontSize: 13, color: '#78350f', marginBottom: 10, lineHeight: 1.6 }}>Pour déployer automatiquement, installez :</p>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 10 }}>
                  {[
                    { label: '1. Docker Desktop', cmd: 'winget install Docker.DockerDesktop' },
                    { label: '2. kubectl', cmd: 'winget install Kubernetes.kubectl' },
                    { label: '3. minikube', cmd: 'winget install Kubernetes.minikube' },
                    { label: '4. Démarrer minikube', cmd: 'minikube start --driver=docker --memory=4096 --cpus=2' },
                  ].map(({ label, cmd }) => (
                    <div key={cmd}>
                      <div style={{ fontSize: 11, fontWeight: 600, color: '#92400e', marginBottom: 3 }}>{label}</div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6, background: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 7, padding: '6px 10px' }}>
                        <code style={{ flex: 1, fontSize: 11, color: '#374151', fontFamily: 'monospace', wordBreak: 'break-all' as const }}>{cmd}</code>
                        <button onClick={() => navigator.clipboard.writeText(cmd)} style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: '#9ca3af', fontSize: 12, flexShrink: 0 }} title="Copier">⎘</button>
                      </div>
                    </div>
                  ))}
                </div>
              </>
            ) : (
              <>
                <p style={{ fontSize: 13, color: '#78350f', marginBottom: 8, lineHeight: 1.5 }}>{errorMsg || 'kubectl non disponible'} — manifests prêts à appliquer.</p>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {['minikube start --driver=docker', 'kubectl apply -f output/k8s/ -n aida-staging', 'kubectl get pods -n aida-staging'].map((cmd) => (
                    <div key={cmd} style={{ display: 'flex', alignItems: 'center', gap: 6, background: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 7, padding: '6px 10px' }}>
                      <code style={{ flex: 1, fontSize: 11, color: '#374151', fontFamily: 'monospace', wordBreak: 'break-all' as const }}>{cmd}</code>
                      <button onClick={() => navigator.clipboard.writeText(cmd)} style={{ background: 'transparent', border: 'none', cursor: 'pointer', color: '#9ca3af', fontSize: 12, flexShrink: 0 }} title="Copier">⎘</button>
                    </div>
                  ))}
                </div>
              </>
            )}
          </UCard>
        );
      })()}

      {/* No pods */}
      {!loading && available && pods.length === 0 && (
        <UCard style={{ marginBottom: 14 }}>
          <p style={{ fontSize: 13, color: '#9ca3af', margin: 0 }}>
            Aucun pod dans <code style={{ background: '#f3f4f6', padding: '1px 5px', borderRadius: 4, color: '#374151' }}>aida-staging</code> — namespace vide.
            Activez <code style={{ background: '#f3f4f6', padding: '1px 5px', borderRadius: 4, color: '#374151' }}>AIDA_APPLY_K8S=true</code> et relancez un déploiement.
          </p>
        </UCard>
      )}

      {/* Generated manifests */}
      {Object.keys(manifests).length > 0 && (
        <UCard>
          <UCardHeader title={`Manifests générés par A4`} subtitle={`${Object.keys(manifests).length} fichiers`} />
          <div style={{ display: 'flex', borderBottom: '1px solid #e5e7eb', marginBottom: 0 }}>
            {Object.keys(manifests).map((f) => (
              <button key={f} onClick={() => setActiveManifest(f)}
                style={{ padding: '6px 14px', fontSize: 12, fontWeight: 500, cursor: 'pointer', border: 'none', background: 'transparent', color: activeManifest === f ? '#4f46e5' : '#6b7280', borderBottom: `2px solid ${activeManifest === f ? '#6366f1' : 'transparent'}`, fontFamily: 'monospace', transition: 'all 0.15s', marginBottom: -1 }}>
                {f}
              </button>
            ))}
          </div>
          <div style={{ background: '#f9fafb', border: '1px solid #e5e7eb', borderTop: 'none', borderRadius: '0 0 8px 8px', padding: '14px 18px', fontFamily: "'Fira Code', 'Courier New', monospace", fontSize: 12, color: '#374151', lineHeight: 1.7, maxHeight: 360, overflowY: 'auto', overflowX: 'auto' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8 }}>
              <span style={{ fontSize: 11, color: '#9ca3af' }}>{activeManifest}</span>
              <UBtn variant="outline" onClick={() => activeManifest && navigator.clipboard.writeText(manifests[activeManifest])} style={{ fontSize: 11, padding: '2px 8px' }}>⎘ Copier</UBtn>
            </div>
            <pre style={{ margin: 0, whiteSpace: 'pre' as const }}>{activeManifest ? manifests[activeManifest] : ''}</pre>
          </div>
        </UCard>
      )}
    </div>
  );
}

// ─── Monitoring Window — real Prometheus data ─────────────────────────────────
function MonitoringWindow({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<Record<string, unknown>>({});
  const [loading, setLoading] = useState(true);
  const [fetchedAt, setFetchedAt] = useState(() => new Date().toLocaleTimeString());
  const [grafanaBoard, setGrafanaBoard] = useState<'node' | 'fastapi'>('node');

  useEffect(() => {
    setLoading(true);
    apiFetch('/api/v1/monitoring/metrics').then((d) => {
      setData(d);
      setFetchedAt(new Date().toLocaleTimeString());
      setLoading(false);
    }).catch(() => setLoading(false));
    const interval = setInterval(() => {
      apiFetch('/api/v1/monitoring/metrics').then((d) => {
        setData(d);
        setFetchedAt(new Date().toLocaleTimeString());
      }).catch(() => {});
    }, 15000);
    return () => clearInterval(interval);
  }, [refreshKey]);

  const metrics = (data.metrics as Record<string, number>) || {};
  const source = String(data.source || '');
  const pods = (data.pods as { name: string; status: string; restarts: number; age: string }[]) || [];
  const services = (data.services as Record<string, boolean>) || {};
  const alerts = (data.alerts as { level: string; msg: string }[]) || [];

  const fmt = (key: string, val: number) => {
    if (key === 'error_rate') return `${(val * 100).toFixed(2)}%`;
    if (key === 'latency_p95') return `${(val * 1000).toFixed(0)}ms`;
    if (key === 'request_rate') return `${val.toFixed(2)}/s`;
    if (key === 'cpu_usage') return `${val.toFixed(1)}%`;
    if (key === 'memory_usage') return `${val.toFixed(0)}MB`;
    return val.toFixed(2);
  };

  const metricColor = (key: string, val: number) => {
    if (key === 'error_rate') return val > 0.05 ? '#ef4444' : val > 0.01 ? '#f59e0b' : '#16a34a';
    if (key === 'latency_p95') return val > 2.0 ? '#ef4444' : val > 0.5 ? '#f59e0b' : '#16a34a';
    if (key === 'cpu_usage') return val > 80 ? '#ef4444' : val > 60 ? '#f59e0b' : '#16a34a';
    if (key === 'memory_usage') return val > 85 ? '#ef4444' : val > 70 ? '#f59e0b' : '#16a34a';
    return '#2563eb';
  };

  const metricCards = [
    { key: 'request_rate', label: 'Request Rate', icon: TrendingUp },
    { key: 'error_rate', label: 'Error Rate', icon: AlertTriangle },
    { key: 'latency_p95', label: 'P95 Latency', icon: Activity },
    { key: 'cpu_usage', label: 'CPU Usage', icon: Cpu },
    { key: 'memory_usage', label: 'Memory', icon: HardDrive },
  ];

  return (
    <div style={{ padding: 28, overflowY: 'auto', height: '100%' }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: 20, flexWrap: 'wrap' as const, gap: 10 }}>
        <div>
          <h2 style={{ fontSize: 16, fontWeight: 600, color: '#111827', marginBottom: 4 }}>Monitoring</h2>
          <p style={{ fontSize: 12, color: '#6b7280' }}>A5 · Prometheus · Kubernetes · Services · Alertes</p>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          {source ? <UBadge variant="indigo">{source}</UBadge> : <UBadge variant="danger">offline</UBadge>}
          <span style={{ fontSize: 11, color: '#9ca3af' }}>{fetchedAt}</span>
        </div>
      </div>

      {loading && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 13, color: '#6b7280' }}>
          <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />Chargement…
        </div>
      )}

      {!loading && (
        <>
          {/* Métriques — grid 3+2 */}
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12, marginBottom: 12 }}>
            {metricCards.slice(0, 3).map((m) => {
              const val = metrics[m.key] ?? 0;
              const color = metricColor(m.key, val);
              return (
                <UStat key={m.key} label={m.label} value={fmt(m.key, val)} color={color}
                  icon={<m.icon size={16} />} sub={`seuil: ${m.key === 'error_rate' ? '5%' : m.key === 'latency_p95' ? '2s' : m.key === 'cpu_usage' ? '80%' : '—'}`} />
              );
            })}
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 12, marginBottom: 20 }}>
            {metricCards.slice(3).map((m) => {
              const val = metrics[m.key] ?? 0;
              const color = metricColor(m.key, val);
              return (
                <UStat key={m.key} label={m.label} value={fmt(m.key, val)} color={color} icon={<m.icon size={16} />} />
              );
            })}
          </div>

          {/* Dashboards Grafana officiels embarqués — sélecteur Système / App */}
          {(() => {
            const GBASE = 'http://localhost:3000';
            const boards = {
              node:    { uid: 'node-exporter-full',   sub: 'Node Exporter Full · officiel grafana.com #1860',   vars: '&var-job=node-exporter&var-node=node-exporter:9100' },
              fastapi: { uid: 'fastapi-observability', sub: 'FastAPI Observability · officiel grafana.com #22676', vars: '' },
            } as const;
            const b = boards[grafanaBoard];
            const btn = (key: 'node' | 'fastapi', text: string) => (
              <button
                key={key}
                onClick={() => setGrafanaBoard(key)}
                style={{
                  fontSize: 12, fontWeight: 600, padding: '4px 10px', borderRadius: 6, cursor: 'pointer',
                  border: '1px solid ' + (grafanaBoard === key ? '#6366f1' : '#e5e7eb'),
                  background: grafanaBoard === key ? '#6366f1' : '#fff',
                  color: grafanaBoard === key ? '#fff' : '#374151',
                }}
              >{text}</button>
            );
            return (
              <UCard style={{ marginBottom: 14 }}>
                <UCardHeader
                  title="Dashboards Grafana officiels"
                  subtitle={b.sub}
                  action={
                    <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                      {btn('node', 'Système')}
                      {btn('fastapi', 'App FastAPI')}
                      <a href={`${GBASE}/d/${b.uid}`} target="_blank" rel="noreferrer" style={{ fontSize: 12, color: '#6366f1', textDecoration: 'none', fontWeight: 500, marginLeft: 4 }}>Ouvrir ↗</a>
                    </div>
                  }
                />
                <iframe
                  key={grafanaBoard}
                  src={`${GBASE}/d/${b.uid}/?orgId=1&kiosk&theme=light&refresh=10s${b.vars}`}
                  title={`Grafana — ${grafanaBoard}`}
                  style={{ width: '100%', height: 680, border: 'none', borderRadius: 8, background: '#fff' }}
                />
              </UCard>
            );
          })()}

          {/* Pods */}
          <UCard style={{ marginBottom: 14 }}>
            <UCardHeader
              title="Pods Kubernetes — aida-staging"
              subtitle={`${pods.filter(p => p.status === 'Running').length}/${pods.length} Running`}
            />
            {pods.length === 0 ? (
              <p style={{ fontSize: 13, color: '#9ca3af', margin: 0 }}>Aucun pod actif</p>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {pods.map((pod) => (
                  <div key={pod.name} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '8px 0', borderBottom: '1px solid #f3f4f6' }}>
                    <code style={{ fontSize: 12, color: '#374151' }}>{pod.name}</code>
                    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                      <StatusBadge status={pod.status} />
                      {pod.restarts > 0 && (
                        <span style={{ fontSize: 12, color: pod.restarts > 5 ? '#dc2626' : '#d97706', fontWeight: 700 }}>↺ {pod.restarts}</span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </UCard>

          {/* Services */}
          <UCard style={{ marginBottom: 14 }}>
            <UCardHeader title="Santé des services Aiden" />
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 8 }}>
              {Object.entries(services).map(([svc, healthy]) => (
                <div key={svc} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 12px', background: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 8 }}>
                  <div style={{ width: 8, height: 8, borderRadius: '50%', background: healthy ? '#10b981' : '#ef4444', flexShrink: 0 }} />
                  <span style={{ fontSize: 13, color: '#374151', textTransform: 'capitalize' as const, flex: 1 }}>{svc}</span>
                  <UBadge variant={healthy ? 'success' : 'danger'}>{healthy ? 'healthy' : 'offline'}</UBadge>
                </div>
              ))}
            </div>
          </UCard>

          {/* Alertes */}
          <UCard>
            <UCardHeader
              title="Alertes actives"
              action={alerts.length > 0 ? <UBadge variant="danger">{alerts.length}</UBadge> : undefined}
            />
            {alerts.length === 0 ? (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 12px', background: '#ecfdf5', border: '1px solid #6ee7b7', borderRadius: 8 }}>
                <CheckCircle size={14} color="#10b981" />
                <span style={{ fontSize: 13, fontWeight: 500, color: '#059669' }}>Tous les systèmes sont opérationnels</span>
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {alerts.map((alert, i) => {
                  const isCrit = alert.level === 'critical';
                  return (
                    <div key={i} style={{ padding: '10px 14px', background: isCrit ? '#fef2f2' : '#fffbeb', border: `1px solid ${isCrit ? '#fca5a5' : '#fcd34d'}`, borderRadius: 8, fontSize: 13, color: isCrit ? '#dc2626' : '#92400e', fontWeight: 500, display: 'flex', alignItems: 'center', gap: 8 }}>
                      <AlertTriangle size={14} color={isCrit ? '#ef4444' : '#d97706'} />
                      {alert.msg}
                    </div>
                  );
                })}
              </div>
            )}
          </UCard>
        </>
      )}
    </div>
  );
}

// ─── Debug Window — real A6 RCA data ─────────────────────────────────────────

function DebugWindow({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    setLoading(true); setError('');
    apiFetch('/api/v1/pipeline/last')
      .then((d) => { setData(d); setLoading(false); })
      .catch((e) => { setError(e.message); setLoading(false); });
  }, [refreshKey]);

  const a6 = (data?.agent_results as Record<string, unknown> | undefined)?.A6 as Record<string, unknown> | undefined;
  const out = a6?.output as Record<string, unknown> | undefined;
  const incidentType: string = (out?.incident_type as string) || '';
  const rootCause: string = (out?.root_cause as string) || '';
  const severity: string = (out?.severity as string) || '';
  const fixCmd: string = (out?.fix_command as string) || '';
  const fixRisk: number = (out?.fix_risk as number) ?? 1.0;
  const fixRiskDisplay = fixRisk <= 1.0 ? `${Math.round(fixRisk * 100)}%` : `${Math.round(fixRisk)}%`;
  const needsHuman: boolean = (out?.needs_human_approval as boolean) ?? true;
  const w5 = (out?.analysis_5w as Record<string, string> | undefined) || {};
  const deployId: string = (data?.deployment_id as string) || '';
  const [fixStatus, setFixStatus] = useState<'idle' | 'loading' | 'success' | 'error'>('idle');
  const [fixOutput, setFixOutput] = useState('');

  const handleFix = async () => {
    if (!fixCmd || !deployId) {
      setFixStatus('error');
      setFixOutput('Aucune commande de fix disponible');
      return;
    }
    setFixStatus('loading');
    try {
      const token = 'dev-token';
      const resp = await fetch(`${API_BASE}/api/v1/debug/confirm-fix`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
        body: JSON.stringify({
          fix_command: fixCmd,
          deployment_id: deployId,
          incident_type: incidentType,
        }),
      });
      const res = await resp.json();
      if (res.success) {
        setFixStatus('success');
        setFixOutput(res.output || 'Fix exécuté avec succès');
      } else {
        setFixStatus('error');
        setFixOutput(res.output || res.message || 'Erreur lors du fix');
      }
    } catch (e: unknown) {
      setFixStatus('error');
      setFixOutput(e instanceof Error ? e.message : 'Erreur inconnue');
    }
  };

  const sevVariant: BadgeVariant = severity === 'critical' ? 'danger' : severity === 'high' ? 'warning' : severity === 'medium' ? 'indigo' : 'default';

  if (loading) return (
    <div style={{ padding: 28, display: 'flex', alignItems: 'center', gap: 8, color: '#6b7280', fontSize: 13 }}>
      <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />Loading debug data…
    </div>
  );

  if (error || !out) return (
    <div style={{ padding: 28 }}>
      <h2 style={{ fontSize: 16, fontWeight: 600, color: '#111827', marginBottom: 4 }}>Debug Agent</h2>
      <p style={{ fontSize: 13, color: '#6b7280', marginBottom: 16 }}>A6 · 5-Why Root Cause Analysis</p>
      <UCard><p style={{ fontSize: 13, color: '#9ca3af', textAlign: 'center' as const, margin: 0 }}>{error ? `Error: ${error}` : 'No debug data yet — run a deployment first'}</p></UCard>
    </div>
  );

  const noIncident = incidentType === 'NoIncident' || incidentType === 'None' || incidentType === '';

  return (
    <div style={{ padding: 28 }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: 16, flexWrap: 'wrap' as const, gap: 10 }}>
        <div>
          <h2 style={{ fontSize: 16, fontWeight: 600, color: '#111827', marginBottom: 4 }}>Debug Agent</h2>
          <p style={{ fontSize: 12, color: '#6b7280' }}>A6 · 5-Why Root Cause Analysis</p>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          {severity && <UBadge variant={sevVariant}>{severity.toUpperCase()}</UBadge>}
          {deployId && <code style={{ fontSize: 11, color: '#9ca3af' }}>#{deployId.slice(0, 8)}</code>}
        </div>
      </div>

      {/* Incident + Root Cause */}
      <UCard style={{ marginBottom: 14, border: `1px solid ${noIncident ? '#6ee7b7' : '#fcd34d'}`, background: noIncident ? '#ecfdf5' : '#fffbeb' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
          {noIncident ? <CheckCircle size={16} color="#10b981" /> : <AlertTriangle size={16} color="#d97706" />}
          <span style={{ fontSize: 14, fontWeight: 600, color: noIncident ? '#065f46' : '#92400e' }}>
            {noIncident ? 'No Incident Detected' : incidentType}
          </span>
        </div>
        {rootCause && <p style={{ fontSize: 13, color: noIncident ? '#059669' : '#78350f', margin: 0, lineHeight: 1.6 }}>{rootCause}</p>}
      </UCard>

      {/* 5-Why analysis */}
      {!noIncident && (
        <UCard style={{ marginBottom: 14 }}>
          <UCardHeader title="Analyse 5-Why" subtitle="Root Cause Analysis" />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 0 }}>
            {[
              { label: 'What?',  value: w5.what,  color: '#ef4444' },
              { label: 'Why?',   value: w5.why,   color: '#d97706' },
              { label: 'When?',  value: w5.when,  color: '#6366f1' },
              { label: 'Where?', value: w5.where, color: '#10b981' },
              { label: 'Who?',   value: w5.who,   color: '#3b82f6' },
            ].filter(i => i.value).map((item, idx, arr) => (
              <div key={item.label} style={{ display: 'flex', gap: 16, padding: '10px 0', borderBottom: idx < arr.length - 1 ? '1px solid #f3f4f6' : 'none' }}>
                <span style={{ fontSize: 11, fontWeight: 700, color: item.color, minWidth: 56, paddingTop: 2, textTransform: 'uppercase' as const, letterSpacing: '0.05em' }}>{item.label}</span>
                <span style={{ fontSize: 13, color: '#374151', lineHeight: 1.6 }}>{item.value}</span>
              </div>
            ))}
          </div>
        </UCard>
      )}

      {/* Fix command */}
      {fixCmd && (
        <UCard>
          <UCardHeader
            title="Commande de fix"
            action={<UBadge variant={fixRisk > 0.7 ? 'danger' : 'warning'}>risk {fixRiskDisplay}</UBadge>}
          />
          <div style={{ background: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 8, padding: '12px 16px', fontFamily: "'Fira Code', 'Courier New', monospace", fontSize: 13, color: '#374151', marginBottom: 12 }}>
            {fixCmd}
          </div>

          {fixStatus === 'idle' && (
            <UBtn
              variant={needsHuman ? 'outline' : 'success'}
              onClick={handleFix}
              style={{ width: '100%', justifyContent: 'center', ...(needsHuman ? { background: '#fffbeb', color: '#92400e', borderColor: '#fcd34d' } : {}) }}
            >
              {needsHuman ? '⚠ Confirmer le fix (approbation requise)' : '⚡ Exécuter le fix automatiquement'}
            </UBtn>
          )}

          {fixStatus === 'loading' && (
            <div style={{ padding: '10px 14px', background: '#eef2ff', border: '1px solid #c7d2fe', borderRadius: 8, fontSize: 13, color: '#4f46e5', textAlign: 'center' as const, display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8 }}>
              <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} />Exécution en cours…
            </div>
          )}

          {fixStatus === 'success' && (
            <div style={{ padding: '12px 16px', background: '#ecfdf5', border: '1px solid #6ee7b7', borderRadius: 8 }}>
              <div style={{ fontSize: 13, color: '#059669', fontWeight: 600, marginBottom: 6, display: 'flex', alignItems: 'center', gap: 6 }}>
                <CheckCircle size={14} />Fix exécuté avec succès
              </div>
              <pre style={{ color: '#374151', margin: 0, whiteSpace: 'pre-wrap' as const, fontSize: 12, fontFamily: 'monospace' }}>{fixOutput}</pre>
            </div>
          )}

          {fixStatus === 'error' && (
            <div style={{ padding: '12px 16px', background: '#fef2f2', border: '1px solid #fca5a5', borderRadius: 8 }}>
              <div style={{ fontSize: 13, color: '#dc2626', fontWeight: 600, marginBottom: 6, display: 'flex', alignItems: 'center', gap: 6 }}>
                <XCircle size={14} />Erreur lors du fix
              </div>
              <pre style={{ color: '#374151', margin: 0, whiteSpace: 'pre-wrap' as const, fontSize: 12, fontFamily: 'monospace' }}>{fixOutput}</pre>
            </div>
          )}
        </UCard>
      )}
    </div>
  );
}

// ─── Security Window — real A8 data ──────────────────────────────────────────

function SecurityWindow({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('ALL');
  const [mounted, setMounted] = useState(false);
  const [showAllCve, setShowAllCve] = useState(false);

  useEffect(() => {
    setLoading(true); setError(''); setMounted(false);
    apiFetch('/api/v1/pipeline/last')
      .then((d) => { setData(d); setLoading(false); setTimeout(() => setMounted(true), 60); })
      .catch((e) => { setError(e.message); setLoading(false); });
  }, [refreshKey]);

  const a8 = (data?.agent_results as Record<string, unknown> | undefined)?.A8 as Record<string, unknown> | undefined;
  const out = a8?.output as Record<string, unknown> | undefined;
  const overallStatus: string = (out?.overall_status as string) || '';
  const scans = (out?.scans as Record<string, Record<string, unknown>> | undefined) || {};
  const totalFindings: number = (out?.total_findings as number) || 0;
  const blocked: boolean = !!(out?.blocked);
  const deployId: string = (data?.deployment_id as string) || '';

  if (loading) return (
    <div style={{ padding: 28, display: 'flex', alignItems: 'center', gap: 8, color: '#6b7280', fontSize: 13 }}>
      <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />Loading security data…
    </div>
  );

  if (error || !out) return (
    <div style={{ padding: 28 }}>
      <h2 style={{ fontSize: 16, fontWeight: 600, color: '#111827', marginBottom: 4 }}>Security</h2>
      <p style={{ fontSize: 13, color: '#6b7280', marginBottom: 16 }}>A8 · Bandit · Checkov · Trivy · OPA · SonarQube</p>
      <UCard><p style={{ fontSize: 13, color: '#9ca3af', textAlign: 'center' as const, margin: 0 }}>{error ? `Error: ${error}` : 'No security scan data yet — run a deployment first'}</p></UCard>
    </div>
  );

  const num = (v: unknown): number => (typeof v === 'number' ? v : 0);
  const SEV_ORDER = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'];
  const SEV_COLOR: Record<string, string> = { CRITICAL: '#ef4444', HIGH: '#f97316', MEDIUM: '#f59e0b', LOW: '#3b82f6' };

  type Sev = { critical: number; high: number; medium: number; low: number };
  const sevOf = (s: Record<string, unknown>): Sev => ({
    critical: num(s.critical) || num(s.critical_count),
    high: num(s.high_severity) || num(s.high),
    medium: num(s.medium_severity) || num(s.medium),
    low: num(s.low_severity) || num(s.low),
  });
  const domSev = (sv: Sev): string =>
    sv.critical > 0 ? 'CRITICAL' : sv.high > 0 ? 'HIGH' : sv.medium > 0 ? 'MEDIUM' : 'LOW';
  const parseSev = (text: string): string | null => {
    const u = text.toUpperCase();
    return SEV_ORDER.find((s) => u.includes(s)) || null;
  };
  const scoreOf = (sv: Sev): number =>
    Math.max(0, Math.min(100, 100 - 30 * sv.critical - 15 * sv.high - 5 * sv.medium - 1 * sv.low));

  const scanEntries = Object.entries(scans);

  // Global score from aggregated severities (−30 CRITICAL, −15 HIGH, −5 MEDIUM, −1 LOW)
  const agg: Sev = { critical: 0, high: 0, medium: 0, low: 0 };
  scanEntries.forEach(([, s]) => {
    const sv = sevOf(s);
    agg.critical += sv.critical; agg.high += sv.high; agg.medium += sv.medium; agg.low += sv.low;
  });
  const globalScore = scoreOf(agg);
  const scoreColor = globalScore < 50 ? '#ef4444' : globalScore <= 75 ? '#f97316' : '#10b981';
  const scoreLabel = overallStatus || (globalScore > 75 ? 'PASS' : globalScore < 50 ? 'CRITICAL' : 'FIXABLE');

  // Flatten per-tool finding strings into a filterable, severity-sorted list
  const allFindings: { tool: string; text: string; sev: string }[] = [];
  scanEntries.forEach(([tool, s]) => {
    const list = (s.findings as string[]) || [];
    const dom = domSev(sevOf(s));
    list.forEach((text) => allFindings.push({ tool, text, sev: parseSev(text) || dom }));
  });
  allFindings.sort((a, b) => SEV_ORDER.indexOf(a.sev) - SEV_ORDER.indexOf(b.sev));
  const shownFindings = filter === 'ALL' ? allFindings : allFindings.filter((f) => f.sev === filter);
  const FILTERS = ['ALL', 'CRITICAL', 'HIGH', 'MEDIUM', 'LOW'];

  // Score ring geometry (animated on mount)
  const R = 54; const CIRC = 2 * Math.PI * R;
  const ringOffset = mounted ? CIRC * (1 - globalScore / 100) : CIRC;

  // Recommendations → action cards
  const report = out?.security_report as Record<string, unknown> | undefined;
  const recs = ((report?.recommendations as { check: string; severity: string; fix: string }[]) || []).slice(0, 3);
  const effortOf = (sev: string): string =>
    sev === 'CRITICAL' ? '2h' : sev === 'HIGH' ? '30 min' : sev === 'MEDIUM' ? '15 min' : '5 min';

  const toolIcon = (name: string) => {
    if (name.includes('Bandit')) return <Bug size={16} />;
    if (name.includes('Checkov')) return <Box size={16} />;
    if (name.includes('Trivy')) return <Shield size={16} />;
    if (name.includes('OPA')) return <Lock size={16} />;
    if (name.includes('Sonar')) return <Activity size={16} />;
    return <Shield size={16} />;
  };

  return (
    <div style={{ padding: 28 }}>
      <style>{`@keyframes secFadeUp { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }`}</style>

      {/* 1. HEADER — global security score ring */}
      <UCard style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 28, flexWrap: 'wrap' as const }}>
          <div style={{ position: 'relative' as const, width: 130, height: 130, flexShrink: 0 }}>
            <svg width={130} height={130}>
              <circle cx={65} cy={65} r={R} stroke="#f3f4f6" strokeWidth={12} fill="none" />
              <circle cx={65} cy={65} r={R} stroke={scoreColor} strokeWidth={12} fill="none"
                strokeDasharray={CIRC} strokeDashoffset={ringOffset} strokeLinecap="round"
                transform="rotate(-90 65 65)" style={{ transition: 'stroke-dashoffset 1.1s ease' }} />
            </svg>
            <div style={{ position: 'absolute' as const, inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center' }}>
              <span style={{ fontSize: 30, fontWeight: 700, color: scoreColor, lineHeight: 1 }}>{globalScore}</span>
              <span style={{ fontSize: 11, color: '#9ca3af' }}>/ 100</span>
            </div>
          </div>
          <div style={{ flex: 1, minWidth: 200 }}>
            <h2 style={{ fontSize: 18, fontWeight: 700, color: '#111827', margin: 0 }}>Security Score</h2>
            <div style={{ margin: '8px 0', display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' as const }}>
              <UBadge variant={scoreLabel === 'PASS' ? 'success' : scoreLabel === 'FIXABLE' ? 'warning' : 'danger'} style={{ fontSize: 12, padding: '4px 12px' }}>{scoreLabel}</UBadge>
              {blocked && <UBadge variant="danger">BLOCKED</UBadge>}
              {deployId && <code style={{ fontSize: 11, color: '#9ca3af' }}>#{deployId.slice(0, 8)}</code>}
            </div>
            <p style={{ fontSize: 13, color: '#6b7280', margin: 0 }}>
              {totalFindings} vulnérabilité{totalFindings > 1 ? 's' : ''} analysée{totalFindings > 1 ? 's' : ''} automatiquement par {scanEntries.length} outils
            </p>
          </div>
        </div>
      </UCard>

      {/* 2. FIVE TOOL CARDS */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: 10, marginBottom: 16 }}>
        {scanEntries.map(([toolName, scan]) => {
          const status = (scan.status as string) || 'PASS';
          const findings = num(scan.findings_count);
          const sv = sevOf(scan);
          const totalSev = sv.critical + sv.high + sv.medium + sv.low;
          const seg = (n: number, c: string) => (totalSev > 0 && n > 0
            ? <div key={c} style={{ width: `${(n / totalSev) * 100}%`, background: c }} /> : null);
          return (
            <UCard key={toolName} padding={false} style={{ padding: 14 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 7, color: '#4f46e5' }}>
                  {toolIcon(toolName)}
                  <span style={{ fontSize: 13, fontWeight: 600, color: '#111827' }}>{toolName.split(' ')[0]}</span>
                </div>
                <StatusBadge status={status === 'PASS' ? 'passed' : status === 'SKIPPED' ? 'skipped' : status === 'FIXABLE' ? 'pending' : 'failed'} />
              </div>
              <div style={{ fontSize: 22, fontWeight: 700, color: findings === 0 ? '#10b981' : '#111827', lineHeight: 1 }}>{findings}</div>
              <div style={{ fontSize: 11, color: '#9ca3af', marginBottom: 8 }}>finding{findings > 1 ? 's' : ''}</div>
              <div style={{ display: 'flex', height: 6, borderRadius: 99, overflow: 'hidden', background: '#f3f4f6' }}>
                {totalSev === 0
                  ? <div style={{ width: '100%', background: '#10b981' }} />
                  : <>{seg(sv.critical, SEV_COLOR.CRITICAL)}{seg(sv.high, SEV_COLOR.HIGH)}{seg(sv.medium, SEV_COLOR.MEDIUM)}{seg(sv.low, SEV_COLOR.LOW)}</>}
              </div>
            </UCard>
          );
        })}
        {scanEntries.length === 0 && (
          <UCard><p style={{ fontSize: 13, color: '#9ca3af', textAlign: 'center' as const, margin: 0 }}>No scans available</p></UCard>
        )}
      </div>

      {/* 3. FINDINGS LIST + severity filters */}
      <UCard style={{ marginBottom: 16 }}>
        <UCardHeader title="Findings détectés" subtitle={`${allFindings.length} affichés · top par outil`} />
        <div style={{ display: 'flex', gap: 6, marginBottom: 12, flexWrap: 'wrap' as const }}>
          {FILTERS.map((f) => {
            const active = filter === f;
            const col = f === 'ALL' ? '#4f46e5' : SEV_COLOR[f];
            return (
              <button key={f} onClick={() => setFilter(f)} style={{ padding: '4px 12px', borderRadius: 7, fontSize: 11, fontWeight: 600, cursor: 'pointer', fontFamily: 'inherit', border: `1px solid ${active ? col : '#e5e7eb'}`, background: active ? col : '#fff', color: active ? '#fff' : '#6b7280' }}>{f}</button>
            );
          })}
        </div>
        {shownFindings.length === 0 ? (
          <p style={{ fontSize: 13, color: '#9ca3af', textAlign: 'center' as const, margin: '12px 0' }}>Aucun finding {filter !== 'ALL' ? filter : ''}</p>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {shownFindings.map((f, i) => (
              <div key={i} style={{ display: 'flex', alignItems: 'flex-start', gap: 10, padding: '8px 10px', borderRadius: 8, background: '#fafafa', border: '1px solid #f3f4f6', animation: 'secFadeUp 0.3s ease both', animationDelay: `${Math.min(i, 12) * 50}ms` }}>
                <span style={{ flexShrink: 0, fontSize: 10, fontWeight: 700, color: '#fff', background: SEV_COLOR[f.sev], padding: '2px 7px', borderRadius: 5 }}>{f.sev}</span>
                <div style={{ minWidth: 0 }}>
                  <code style={{ fontSize: 12, color: '#374151', fontFamily: "'Fira Code', monospace", wordBreak: 'break-word' as const }}>{f.text}</code>
                  <div style={{ fontSize: 10, color: '#9ca3af', marginTop: 2 }}>{f.tool}</div>
                </div>
              </div>
            ))}
          </div>
        )}
      </UCard>

      {/* 3b. TRIVY CVE — affichage détaillé */}
      {(() => {
        const trivy = scans['Trivy CVE'];
        const cves = (trivy?.findings_detailed as Array<{ id: string; severity: string; package: string; version: string; fixed_version: string; description: string }> | undefined) || [];
        if (cves.length === 0) return null;
        const shown = showAllCve ? cves : cves.slice(0, 10);
        return (
          <UCard style={{ marginBottom: 16 }}>
            <UCardHeader title="Trivy — CVE détectées" subtitle={`${num(trivy?.findings_count)} vulnérabilité(s) dans les dépendances`} />
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {shown.map((c, i) => {
                const sev = (c.severity || 'LOW').toUpperCase();
                const sevColor = SEV_COLOR[sev] || '#3b82f6';
                const bg = sev === 'CRITICAL' ? '#fef2f2' : sev === 'HIGH' ? '#fff7ed' : '#fffbeb';
                return (
                  <div key={i} style={{ padding: '8px 12px', borderRadius: 8, background: bg, border: `1px solid ${sevColor}` }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' as const }}>
                      <span style={{ fontSize: 10, fontWeight: 700, color: '#fff', background: sevColor, padding: '2px 7px', borderRadius: 5 }}>{sev}</span>
                      <span style={{ fontWeight: 700, color: sevColor, fontSize: 13 }}>{c.id}</span>
                      <span style={{ fontSize: 12, color: '#6b7280' }}>{c.package} {c.version}</span>
                      {c.fixed_version && <span style={{ fontSize: 11, color: '#059669' }}>→ fix {c.fixed_version}</span>}
                    </div>
                    {c.description && <div style={{ fontSize: 12, color: '#374151', marginTop: 4, lineHeight: 1.5 }}>{c.description.slice(0, 120)}{c.description.length > 120 ? '…' : ''}</div>}
                  </div>
                );
              })}
            </div>
            {cves.length > 10 && (
              <button onClick={() => setShowAllCve((v) => !v)} style={{ marginTop: 10, padding: '6px 12px', borderRadius: 7, fontSize: 12, fontWeight: 600, cursor: 'pointer', fontFamily: 'inherit', border: '1px solid #e5e7eb', background: '#fff', color: '#4f46e5' }}>
                {showAllCve ? '← Réduire' : `Voir les ${cves.length - 10} autres CVE →`}
              </button>
            )}
          </UCard>
        );
      })()}

      {/* 4. RECOMMENDATIONS */}
      {recs.length > 0 && (
        <UCard style={{ marginBottom: 16 }}>
          <UCardHeader title="🛡️ Actions recommandées" />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {recs.map((r, i) => {
              const sevU = (r.severity || 'LOW').toUpperCase();
              const col = SEV_COLOR[sevU] || '#3b82f6';
              return (
                <div key={i} style={{ border: '1px solid #f3f4f6', borderLeft: `3px solid ${col}`, borderRadius: 8, padding: '10px 12px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                    <span style={{ fontSize: 10, fontWeight: 700, color: '#fff', background: col, padding: '2px 7px', borderRadius: 5 }}>{sevU}</span>
                    <span style={{ fontSize: 11, color: '#9ca3af' }}>⏱ {effortOf(sevU)}</span>
                  </div>
                  <div style={{ fontSize: 13, fontWeight: 600, color: '#111827' }}>{r.check}</div>
                  <div style={{ fontSize: 12, color: '#6b7280', marginTop: 3, lineHeight: 1.5 }}>{r.fix}</div>
                </div>
              );
            })}
          </div>
        </UCard>
      )}

      {/* 5. SCORE BREAKDOWN TABLE */}
      <UCard style={{ marginBottom: 16 }}>
        <UCardHeader title="Score par outil" />
        <div style={{ overflowX: 'auto' as const }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' as const, fontSize: 12 }}>
            <thead>
              <tr style={{ textAlign: 'left' as const, color: '#6b7280' }}>
                <th style={{ padding: '6px 8px', borderBottom: '1px solid #e5e7eb' }}>Outil</th>
                <th style={{ padding: '6px 8px', borderBottom: '1px solid #e5e7eb' }}>Findings</th>
                <th style={{ padding: '6px 8px', borderBottom: '1px solid #e5e7eb' }}>Statut</th>
                <th style={{ padding: '6px 8px', borderBottom: '1px solid #e5e7eb', textAlign: 'right' as const }}>Score</th>
              </tr>
            </thead>
            <tbody>
              {scanEntries.map(([toolName, scan]) => {
                const sc = scoreOf(sevOf(scan));
                const st = (scan.status as string) || 'PASS';
                return (
                  <tr key={toolName}>
                    <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6', fontWeight: 600, color: '#111827' }}>{toolName.split(' ')[0]}</td>
                    <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>{num(scan.findings_count)}</td>
                    <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>{st}</td>
                    <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6', textAlign: 'right' as const, fontWeight: 700, color: sc > 75 ? '#10b981' : sc < 50 ? '#ef4444' : '#f97316' }}>{sc}/100</td>
                  </tr>
                );
              })}
              <tr>
                <td style={{ padding: '8px', fontWeight: 700, color: '#111827' }}>GLOBAL</td>
                <td style={{ padding: '8px', fontWeight: 700 }}>{totalFindings}</td>
                <td style={{ padding: '8px', fontWeight: 700 }}>{scoreLabel}</td>
                <td style={{ padding: '8px', textAlign: 'right' as const, fontWeight: 700, color: scoreColor }}>{globalScore}/100</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p style={{ fontSize: 11, color: '#9ca3af', marginTop: 10, lineHeight: 1.5 }}>
          Score calculé sur {totalFindings} vulnérabilités détectées automatiquement par 5 outils (Bandit SAST, Checkov IaC, Trivy CVE, OPA Policies, SonarQube SAST) · −30 CRITICAL, −15 HIGH, −5 MEDIUM, −1 LOW
        </p>
      </UCard>
    </div>
  );
}

// ─── Evaluation Window — DeepEval ────────────────────────────────────────────
function EvaluationWindow({ refreshKey = 0 }: { refreshKey?: number }) {
  const [data, setData] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [activeTab, setActiveTab] = useState(0);
  const [progress, setProgress] = useState('');

  const loadResults = () => {
    setLoading(true); setError('');
    apiFetch('/api/v1/evaluation/results')
      .then((d) => { setData(d); setLoading(false); })
      .catch((e) => { setError(e.message); setLoading(false); });
  };

  useEffect(() => { loadResults(); }, [refreshKey]);

  const runEvaluation = async () => {
    setRunning(true);
    setError('');
    // Progression animée pendant l'évaluation (le backend renvoie tout d'un bloc)
    const agentSeq = ['A0', 'A1', 'A2', 'A3', 'A4', 'A5', 'A6', 'A8'];
    let idx = 0;
    setProgress(`Évaluation ${agentSeq[0]}…`);
    const timer = setInterval(() => {
      idx = (idx + 1) % agentSeq.length;
      setProgress(`Évaluation ${agentSeq[idx]}…`);
    }, 700);
    try {
      const token = 'dev-token';
      const resp = await fetch(`${API_BASE}/api/v1/evaluation/run`, {
        method: 'POST',
        headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
      });
      const result = await resp.json();
      setData(result);
      setActiveTab(0);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Erreur inconnue');
    }
    clearInterval(timer);
    setProgress('');
    setRunning(false);
  };

  interface EvalStatement { text: string; relevant: boolean }
  interface EvalResult {
    agent: string; metric: string; score: number; threshold: number; passed: boolean;
    reason: string; input: string; output: string; statements?: EvalStatement[];
  }
  const results = (data?.results as EvalResult[] | undefined) || [];
  const globalScore = (data?.global_score as number) ?? 0;
  const passed = (data?.passed as number) ?? 0;
  const total = (data?.total as number) ?? 0;
  const metricsCount = (data?.metrics_count as number) ?? new Set(results.map(r => r.metric)).size;
  const noData = (data?.status === 'NO_DATA' || !data || results.length === 0);

  const scoreColor = (score: number) =>
    score >= 0.75 ? '#10b981' : score >= 0.5 ? '#f59e0b' : '#ef4444';

  const active = results[Math.min(activeTab, Math.max(results.length - 1, 0))];
  const shortLabel = (agent: string) => agent.split(' ')[0];

  return (
    <div style={{ padding: 28 }}>
      {/* Header */}
      <div style={{ marginBottom: 16 }}>
        <h2 style={{ fontSize: 16, fontWeight: 600, color: '#111827', marginBottom: 4 }}>Évaluation des Agents</h2>
        <p style={{ fontSize: 12, color: '#6b7280' }}>DeepEval · Answer Relevancy · Faithfulness · GEval · Qualité LLM</p>
      </div>

      {loading && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: '#6b7280', fontSize: 13 }}>
          <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} />Chargement...
        </div>
      )}
      {error && <div style={{ color: '#dc2626', fontSize: 13, marginBottom: 12 }}>Erreur: {error}</div>}

      {noData && !loading && (
        <UCard style={{ textAlign: 'center' as const }}>
          <BarChart2 size={36} color="#e5e7eb" style={{ marginBottom: 12 }} />
          <p style={{ fontSize: 14, color: '#6b7280', marginBottom: 4 }}>Aucune évaluation disponible</p>
          <p style={{ fontSize: 12, color: '#9ca3af', margin: 0 }}>Lancez un déploiement puis cliquez sur "Lancer l'évaluation"</p>
        </UCard>
      )}

      {!noData && !loading && (
        <>
          {/* 1. HEADER — score global + barre + compteurs */}
          <UCard style={{ marginBottom: 16 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10, flexWrap: 'wrap' as const, gap: 8 }}>
              <span style={{ fontSize: 14, fontWeight: 700, color: '#111827' }}>Score Global</span>
              <span style={{ fontSize: 22, fontWeight: 700, color: scoreColor(globalScore) }}>{(globalScore * 100).toFixed(0)}%</span>
            </div>
            <UProgress value={globalScore * 100} color={scoreColor(globalScore)} height={10} />
            <div style={{ display: 'flex', gap: 18, marginTop: 12, flexWrap: 'wrap' as const, fontSize: 12, color: '#6b7280' }}>
              <span>Agents évalués : <b style={{ color: '#111827' }}>{total}/8</b></span>
              <span>Métriques : <b style={{ color: '#111827' }}>{metricsCount}</b></span>
              <span>PASS : <b style={{ color: '#10b981' }}>{passed}/{total}</b></span>
            </div>
          </UCard>

          {/* 2. TABS par agent */}
          <div style={{ display: 'flex', gap: 6, marginBottom: 14, flexWrap: 'wrap' as const }}>
            {results.map((r, i) => {
              const on = i === activeTab;
              const col = r.passed ? '#10b981' : '#ef4444';
              return (
                <button key={i} onClick={() => setActiveTab(i)}
                  style={{ padding: '6px 12px', borderRadius: 8, fontSize: 12, fontWeight: 700, cursor: 'pointer', fontFamily: 'inherit',
                    border: `1px solid ${on ? col : '#e5e7eb'}`, background: on ? col : '#fff', color: on ? '#fff' : col,
                    transition: 'all 0.15s', display: 'flex', alignItems: 'center', gap: 5 }}>
                  {shortLabel(r.agent)} {r.passed ? '✅' : '❌'}
                </button>
              );
            })}
          </div>

          {/* 3. PANEL détaillé de l'agent sélectionné */}
          {active && (
            <UCard style={{ marginBottom: 16 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4, flexWrap: 'wrap' as const, gap: 8 }}>
                <span style={{ fontSize: 14, fontWeight: 700, color: '#111827' }}>{active.agent}</span>
                <UBadge variant={active.passed ? 'success' : 'danger'}>
                  {active.passed ? 'PASS' : 'FAIL'} · seuil {(active.threshold * 100).toFixed(0)}%
                </UBadge>
              </div>
              <div style={{ fontSize: 12, color: '#6b7280', marginBottom: 8 }}>Métrique : {active.metric}</div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 14 }}>
                <div style={{ flex: 1 }}><UProgress value={active.score * 100} color={scoreColor(active.score)} height={8} /></div>
                <span style={{ fontSize: 18, fontWeight: 700, color: scoreColor(active.score), minWidth: 48, textAlign: 'right' as const }}>{(active.score * 100).toFixed(0)}%</span>
              </div>

              {active.input && (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontSize: 10, fontWeight: 600, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.06em', marginBottom: 4 }}>Input</div>
                  <div style={{ background: '#f9fafb', border: '1px solid #e5e7eb', borderRadius: 7, padding: '8px 10px', fontSize: 12, color: '#374151', fontStyle: 'italic' }}>"{active.input}"</div>
                </div>
              )}

              {active.statements && active.statements.length > 0 && (
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontSize: 10, fontWeight: 600, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.06em', marginBottom: 4 }}>Output analysé (statements)</div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    {active.statements.map((s, j) => (
                      <div key={j} style={{ display: 'flex', alignItems: 'flex-start', gap: 8, fontSize: 12, color: '#374151' }}>
                        <span style={{ color: s.relevant ? '#10b981' : '#9ca3af', flexShrink: 0 }}>{s.relevant ? '✅' : '⚪'}</span>
                        <span>{s.text} {s.relevant ? <span style={{ color: '#059669', fontSize: 11 }}>→ Pertinent</span> : <span style={{ color: '#9ca3af', fontSize: 11 }}>→ Neutre</span>}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {active.reason && (
                <div>
                  <div style={{ fontSize: 10, fontWeight: 600, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.06em', marginBottom: 4 }}>Justification DeepEval</div>
                  <div style={{ background: '#eef2ff', border: '1px solid #c7d2fe', borderRadius: 7, padding: '8px 10px', fontSize: 12, color: '#3730a3', lineHeight: 1.6 }}>{active.reason}</div>
                </div>
              )}
            </UCard>
          )}

          {/* 4. Comparaison benchmark */}
          <UCard style={{ marginBottom: 16 }}>
            <UCardHeader title="Comparaison benchmark" />
            <div style={{ overflowX: 'auto' as const }}>
              <table style={{ width: '100%', borderCollapse: 'collapse' as const, fontSize: 12 }}>
                <thead>
                  <tr style={{ textAlign: 'left' as const, color: '#6b7280' }}>
                    <th style={{ padding: '6px 8px', borderBottom: '1px solid #e5e7eb' }}>Métrique · Agent</th>
                    <th style={{ padding: '6px 8px', borderBottom: '1px solid #e5e7eb', textAlign: 'right' as const }}>Aiden</th>
                    <th style={{ padding: '6px 8px', borderBottom: '1px solid #e5e7eb', textAlign: 'right' as const }}>Seuil</th>
                    <th style={{ padding: '6px 8px', borderBottom: '1px solid #e5e7eb', textAlign: 'center' as const }}>Statut</th>
                  </tr>
                </thead>
                <tbody>
                  {results.map((r, i) => (
                    <tr key={i} style={{ cursor: 'pointer' }} onClick={() => setActiveTab(i)}>
                      <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6' }}>
                        <b style={{ color: '#111827' }}>{r.metric}</b> <span style={{ color: '#9ca3af' }}>{shortLabel(r.agent)}</span>
                      </td>
                      <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6', textAlign: 'right' as const, fontWeight: 700, color: scoreColor(r.score) }}>{(r.score * 100).toFixed(0)}%</td>
                      <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6', textAlign: 'right' as const, color: '#6b7280' }}>{(r.threshold * 100).toFixed(0)}%</td>
                      <td style={{ padding: '6px 8px', borderBottom: '1px solid #f3f4f6', textAlign: 'center' as const }}>{r.passed ? '✅ PASS' : '❌ FAIL'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </UCard>

          {data?.timestamp && (
            <p style={{ marginBottom: 12, fontSize: 11, color: '#9ca3af', textAlign: 'right' as const }}>
              Dernière évaluation : {new Date(data.timestamp as string).toLocaleString('fr-FR')}
            </p>
          )}
        </>
      )}

      {/* 5. Bouton + progression */}
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 8, marginTop: 16 }}>
        <UBtn variant="primary" onClick={runEvaluation} disabled={running}>
          {running ? <Loader2 size={13} style={{ animation: 'spin 1s linear infinite' }} /> : <BarChart2 size={13} />}
          {running ? 'Évaluation en cours...' : "Lancer l'évaluation"}
        </UBtn>
        {running && progress && <span style={{ fontSize: 12, color: '#6366f1', fontWeight: 600 }}>{progress}</span>}
      </div>

      {/* 6. Note explicative */}
      <p style={{ marginTop: 18, fontSize: 11, color: '#9ca3af', lineHeight: 1.6, textAlign: 'center' as const }}>
        Évaluation powered by <b>DeepEval</b> — framework open-source d'évaluation LLM. Métriques basées sur
        la cohérence, la fidélité aux sources RAG, et la pertinence des réponses des agents (A6/A8 évalués par LLM local Ollama).
      </p>
    </div>
  );
}

// ─── History Window — real data from /api/v1/memory/episodes ─────────────────

// ─── History Window — Analytics & Statistiques ────────────────────────────────
function HistoryWindow({ refreshKey = 0 }: { refreshKey?: number }) {
  const [episodes, setEpisodes] = useState<Record<string, unknown>[]>([]);
  const [totalDeployments, setTotalDeployments] = useState(0);
  const [loading, setLoading] = useState(true);
  interface FrameworkStat { success_rate: number; total: number; alert: boolean; avg_risk: number; incidents: number; }
  interface MemoryPatterns {
    framework_stats: Record<string, FrameworkStat>;
    risky_hours: Array<{ hour: number; failure_rate: number; total: number }>;
    safe_hours: Array<{ hour: number; failure_rate: number; total: number }>;
    best_strategies: Record<string, Array<{ strategy: string; total: number; success_rate: number }>>;
    trend: { recent_7d: { total: number; success_rate: number }; before_7d: { total: number; success_rate: number }; improving: boolean };
    failure_alerts: Array<{ framework: string; strategy: string; count: number; message: string }>;
  }
  const [patterns, setPatterns] = useState<MemoryPatterns | null>(null);

  useEffect(() => {
    setLoading(true);
    const token = import.meta.env.VITE_DEV_TOKEN || 'dev-token';
    fetch(`${API_BASE}/api/v1/memory/episodes?limit=50`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then((r) => r.json())
      .then((data) => { setEpisodes(data.episodes ?? []); setTotalDeployments(data.total ?? (data.episodes?.length ?? 0)); setLoading(false); })
      .catch(() => setLoading(false));
  }, [refreshKey]);

  useEffect(() => {
    apiFetch('/api/v1/memory/patterns')
      .then((d) => setPatterns(d.patterns ?? null))
      .catch(() => {});
  }, [refreshKey]);

  if (loading) return (
    <div style={{ padding: 28, display: 'flex', alignItems: 'center', gap: 8, color: '#6b7280', fontSize: 13 }}>
      <Loader2 size={14} color="#6366f1" style={{ animation: 'spin 1s linear infinite' }} /> Chargement de l'historique...
    </div>
  );

  if (episodes.length === 0) return (
    <div style={{ padding: 28, textAlign: 'center' as const }}>
      <Clock size={32} color="#d1d5db" style={{ marginBottom: 12 }} />
      <div style={{ fontSize: 14, color: '#6b7280' }}>Aucun épisode — lancez un déploiement d'abord</div>
    </div>
  );

  // ── Statistiques ────────────────────────────────────────────────────────
  const total = episodes.length;
  const completed = episodes.filter(e => String(e.status) === 'completed').length;
  const failed = episodes.filter(e => String(e.status) === 'failed').length;
  const risks = episodes.map(e => Number(e.risk_score ?? 0));
  const avgRisk = Math.round(risks.reduce((a, b) => a + b, 0) / risks.length);
  const successRate = Math.round((completed / total) * 100);

  // Daily activity — BarChart
  const dailyMap: Record<string, { date: string; completed: number; partial: number; failed: number }> = {};
  episodes.forEach((d: any) => {
    const day = String(d.timestamp || '').slice(5, 10);
    if (!dailyMap[day]) dailyMap[day] = { date: day, completed: 0, partial: 0, failed: 0 };
    if (d.status === 'completed') dailyMap[day].completed++;
    else if (d.status === 'partial') dailyMap[day].partial++;
    else dailyMap[day].failed++;
  });
  const dailyActivity = Object.values(dailyMap)
    .sort((a: any, b: any) => a.date.localeCompare(b.date))
    .slice(-7);

  // Risk history — LineChart
  const riskHistory = (episodes || []).slice(-10).map((d: any) => ({
    id: `#${String(d.deployment_id || '').slice(0, 4)}`,
    risk: typeof d.risk_score === 'number' ? d.risk_score : (typeof d.risk_score === 'string' ? parseFloat(d.risk_score) || 0 : 0),
  }));

  // Strategy distribution — PieChart
  const stratDist: Record<string, number> = {};
  episodes.forEach(e => {
    const s = String(e.strategy ?? 'unknown');
    stratDist[s] = (stratDist[s] || 0) + 1;
  });
  const stratData = Object.entries(stratDist).map(([name, value]) => ({ name, value }));
  const SCOL: Record<string, string> = { BLUE_GREEN: '#6366f1', ROLLING: '#10b981', CANARY: '#f59e0b' };

  return (
    <div style={{ padding: 24, overflowY: 'auto', height: '100%' }}>
      {/* 4 KPI stats */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 10, marginBottom: 20 }}>
        <UStat label="Total" value={totalDeployments || total} sub="déploiements" color="#6366f1" />
        <UStat label="Succès" value={`${successRate}%`} sub={`${completed} completed`} color="#10b981" />
        <UStat label="Échecs" value={failed} sub="déploiements" color="#ef4444" />
        <UStat label="Risk Moyen" value={`${avgRisk}%`} color={avgRisk > 50 ? '#ef4444' : avgRisk > 30 ? '#f59e0b' : '#10b981'} />
      </div>

      {/* Activité 7 jours — BarChart */}
      <UCard style={{ marginBottom: 16 }}>
        <UCardHeader title="Activité — 7 Derniers Jours" />
        <ResponsiveContainer width="100%" height={220}>
          <BarChart data={dailyActivity} margin={{ top: 5, right: 10, left: -15, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" vertical={false} />
            <XAxis dataKey="date" tick={{ fontSize: 11, fill: '#9ca3af' }} axisLine={false} tickLine={false} />
            <YAxis tick={{ fontSize: 11, fill: '#9ca3af' }} axisLine={false} tickLine={false} />
            <Tooltip contentStyle={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: 8, fontSize: 12 }} />
            <Legend wrapperStyle={{ fontSize: 12, paddingTop: 8 }} />
            <Bar dataKey="completed" name="Completed" fill="#10b981" radius={[4, 4, 0, 0]} maxBarSize={32} />
            <Bar dataKey="partial" name="Partial" fill="#f59e0b" radius={[4, 4, 0, 0]} maxBarSize={32} />
            <Bar dataKey="failed" name="Failed" fill="#ef4444" radius={[4, 4, 0, 0]} maxBarSize={32} />
          </BarChart>
        </ResponsiveContainer>
      </UCard>

      {/* Grid 2 colonnes : LineChart + PieChart */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14, marginBottom: 16 }}>
        {/* Évolution du Risque */}
        <UCard>
          <UCardHeader title="Évolution du Risque" />
          <ResponsiveContainer width="100%" height={200}>
            <LineChart data={riskHistory} margin={{ top: 5, right: 10, left: -15, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#f3f4f6" vertical={false} />
              <XAxis dataKey="id" tick={{ fontSize: 10, fill: '#9ca3af' }} axisLine={false} tickLine={false} tickFormatter={(val: string) => val.slice(0, 5)} interval={0} />
              <YAxis tick={{ fontSize: 11, fill: '#9ca3af' }} axisLine={false} tickLine={false} domain={[0, 100]} />
              <Tooltip formatter={(v: any) => [`${v}%`, 'Risk']} contentStyle={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: 8, fontSize: 12 }} />
              <Line type="monotone" dataKey="risk" stroke="#6366f1" strokeWidth={2.5}
                dot={{ fill: '#6366f1', r: 4, strokeWidth: 0 }} activeDot={{ r: 6 }} />
            </LineChart>
          </ResponsiveContainer>
        </UCard>

        {/* Distribution Stratégies */}
        <UCard>
          <UCardHeader title="Distribution Stratégies" />
          <ResponsiveContainer width="100%" height={200}>
            <PieChart>
              <Pie data={stratData} cx="50%" cy="50%" innerRadius={55} outerRadius={80}
                paddingAngle={3} dataKey="value">
                {stratData.map((e: any) => (
                  <Cell key={e.name} fill={SCOL[e.name] || '#9ca3af'} />
                ))}
              </Pie>
              <Tooltip contentStyle={{ background: '#fff', border: '1px solid #e5e7eb', borderRadius: 8, fontSize: 12 }} />
              <Legend iconType="circle" iconSize={8} wrapperStyle={{ fontSize: 12, color: '#6b7280' }} />
            </PieChart>
          </ResponsiveContainer>
        </UCard>
      </div>

      {/* Insights AIDA */}
      {patterns && (
        <UCard style={{ marginBottom: 16 }}>
          <UCardHeader title="🧠 Apprentissage automatique" subtitle="Basé sur l'historique PostgreSQL" />

          {(patterns.failure_alerts || []).map((alert: any, i: number) => (
            <div key={i} style={{ padding: '8px 12px', background: '#fef2f2', borderLeft: '3px solid #ef4444', borderRadius: '0 6px 6px 0', fontSize: 12, color: '#dc2626', fontWeight: 600, marginBottom: 8 }}>
              {alert.message}
            </div>
          ))}

          <div style={{ marginBottom: 12 }}>
            <div style={{ fontSize: 11, fontWeight: 600, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.06em', marginBottom: 8 }}>Performance par framework</div>
            <div style={{ display: 'flex', flexWrap: 'wrap' as const, gap: 6 }}>
              {Object.entries(patterns.framework_stats || {}).map(([fw, stats]) => (
                <UBadge key={fw} variant={stats.alert ? 'danger' : stats.success_rate >= 80 ? 'success' : 'warning'}>
                  {fw} {stats.success_rate}% ({stats.total})
                </UBadge>
              ))}
            </div>
          </div>

          {patterns.trend && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
              <span style={{ fontSize: 12, color: '#6b7280' }}>Tendance 7j :</span>
              <UBadge variant={(patterns.trend as any).improving ? 'success' : 'danger'}>
                {(patterns.trend as any).improving ? '↑ En amélioration' : '↓ En dégradation'}
              </UBadge>
              <span style={{ fontSize: 11, color: '#9ca3af' }}>
                ({(patterns.trend as any).recent_7d?.success_rate}% vs {(patterns.trend as any).before_7d?.success_rate}%)
              </span>
            </div>
          )}

          {(patterns.risky_hours || []).length > 0 && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' as const }}>
              <span style={{ fontSize: 11, color: '#6b7280' }}>⚠ Heures à risque :</span>
              {(patterns.risky_hours as any[]).map((h: any, i: number) => (
                <UBadge key={i} variant="warning">{h.hour}h ({h.failure_rate}%)</UBadge>
              ))}
            </div>
          )}
        </UCard>
      )}

      {/* 5 Derniers Déploiements */}
      <UCard>
        <UCardHeader title="5 Derniers Déploiements" />
        <div style={{ overflowX: 'auto' as const }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' as const, fontSize: 12 }}>
            <thead>
              <tr style={{ borderBottom: '1px solid #f3f4f6' }}>
                {['ID', 'Date', 'Stratégie', 'Risk'].map((h, i) => (
                  <th key={h} style={{ textAlign: i === 3 ? ('right' as const) : ('left' as const), padding: '6px 8px', fontSize: 11, fontWeight: 600, color: '#6b7280', textTransform: 'uppercase' as const, letterSpacing: '0.06em' }}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {episodes.slice(0, 5).map((ep, i) => {
                const risk = Number(ep.risk_score ?? 0);
                const ts = String(ep.timestamp ?? '').slice(0, 16).replace('T', ' ');
                const strat = String(ep.strategy ?? '—');
                const stratVariant: BadgeVariant = strat === 'BLUE_GREEN' ? 'indigo' : strat === 'ROLLING' ? 'success' : strat === 'CANARY' ? 'warning' : 'default';
                return (
                  <tr key={i} style={{ borderBottom: i < 4 ? '1px solid #f3f4f6' : 'none' }}>
                    <td style={{ padding: '8px 8px' }}>
                      <code style={{ fontFamily: 'monospace', fontSize: 11, color: '#6366f1' }}>#{String(ep.deployment_id ?? '').slice(0, 8)}</code>
                    </td>
                    <td style={{ padding: '8px 8px', color: '#6b7280', fontSize: 11 }}>{ts}</td>
                    <td style={{ padding: '8px 8px' }}><UBadge variant={stratVariant}>{strat}</UBadge></td>
                    <td style={{ padding: '8px 8px', textAlign: 'right' as const, fontWeight: 700, color: risk > 50 ? '#ef4444' : risk > 30 ? '#f59e0b' : '#10b981', fontSize: 12 }}>{risk}%</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </UCard>
    </div>
  );
}

// ─── Root Layout ──────────────────────────────────────────────────────────────

interface Props {
  config: LoginConfig;
}

// All windows stay mounted permanently — only display toggled — so chat messages
// and fetched data are never lost when the user navigates between panels.

export default function DirectionC({ config }: Props) {
  const [activeNav, setActiveNav] = useState('config');
  const [refreshKey, setRefreshKey] = useState(0);
  const [lastDeployId, setLastDeployId] = useState('');
  const [localConfig, setLocalConfig] = useState<LoginConfig>(config);

  const onDeploymentDone = useCallback((id: string) => {
    setLastDeployId(id);
    setRefreshKey((k) => k + 1);
    // Auto-switch to K8s tab after deployment so user sees pods immediately
    setActiveNav('k8s');
  }, []);

  const onConfigUpdate = useCallback((updates: { repoUrl?: string; environment?: 'staging' | 'production' }) => {
    setLocalConfig((prev) => ({ ...prev, ...updates }));
  }, []);

  return (
    <div style={{ display: 'flex', height: '100vh', background: '#f9fafb', overflow: 'hidden', fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, sans-serif' }}>

      {/* Sidebar — 180px icon + label */}
      <aside style={{ width: 180, background: '#ffffff', borderRight: '1px solid #e5e7eb', display: 'flex', flexDirection: 'column', flexShrink: 0, paddingTop: 16, paddingBottom: 12 }}>
        {/* Logo */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '0 12px', marginBottom: 16, flexShrink: 0 }}>
          <div style={{ width: 32, height: 32, background: 'linear-gradient(160deg, #2170e4, #0058be)', borderRadius: 8, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0, boxShadow: '0 2px 8px rgba(0,88,190,0.35)' }}>
            <svg width="19" height="19" viewBox="0 0 32 32" fill="none">
              <path d="M6 17 L16 7.5 L26 17" stroke="#fff" strokeWidth="3.4" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M6 24.5 L16 15 L26 24.5" stroke="#fff" strokeWidth="3.4" strokeLinecap="round" strokeLinejoin="round" strokeOpacity="0.55" />
            </svg>
          </div>
          <span style={{ fontSize: 14, fontWeight: 700, color: '#111827', letterSpacing: '-0.01em' }}>Aiden</span>
        </div>

        {/* Nav */}
        <nav style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 1, padding: '0 8px', overflowY: 'auto' }}>
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = activeNav === item.id;
            return (
              <button key={item.id} onClick={() => setActiveNav(item.id)}
                style={{ width: '100%', padding: '8px 12px', borderRadius: 8, border: 'none', background: active ? '#eef2ff' : 'transparent', color: active ? '#4f46e5' : '#9ca3af', display: 'flex', alignItems: 'center', gap: 10, cursor: 'pointer', flexShrink: 0, transition: 'all 0.12s', textAlign: 'left' as const, fontFamily: 'inherit' }}
                onMouseEnter={e => { if (!active) { e.currentTarget.style.background = '#f9fafb'; e.currentTarget.style.color = '#374151'; } }}
                onMouseLeave={e => { if (!active) { e.currentTarget.style.background = 'transparent'; e.currentTarget.style.color = '#9ca3af'; } }}>
                <Icon size={18} style={{ flexShrink: 0 }} />
                <span style={{ fontSize: 12, fontWeight: 600 }}>{item.label}</span>
              </button>
            );
          })}
        </nav>

        {/* Env indicator */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '8px 12px' }}>
          <div style={{ width: 6, height: 6, borderRadius: '50%', background: localConfig.environment === 'production' ? '#ef4444' : '#f59e0b', flexShrink: 0 }} />
          <span style={{ fontSize: 10, color: '#9ca3af', textTransform: 'capitalize' as const }}>{localConfig.environment}</span>
        </div>
      </aside>

      {/* Main */}
      <main style={{ flex: 1, overflow: 'hidden', display: 'flex', flexDirection: 'column' }}>
        {/* Topbar */}
        <div style={{ height: 56, borderBottom: '1px solid #e5e7eb', display: 'flex', alignItems: 'center', padding: '0 24px', gap: 12, flexShrink: 0, background: '#ffffff' }}>
          {(() => {
            const navItem = NAV_ITEMS.find(n => n.id === activeNav);
            const Icon = navItem?.icon ?? MessageSquare;
            return (
              <>
                <Icon size={16} color="#6366f1" />
                <span style={{ fontSize: 14, fontWeight: 600, color: '#111827' }}>{navItem?.label ?? 'Conversational'}</span>
                <UBadge variant="outline">{localConfig.environment}</UBadge>
              </>
            );
          })()}
          <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 10 }}>
            {lastDeployId && activeNav !== 'chat' && (
              <span style={{ fontSize: 11, color: '#6b7280', fontFamily: 'monospace' }}>
                last: <span style={{ color: '#6366f1' }}>{lastDeployId.slice(0, 8)}</span>
              </span>
            )}
            {activeNav !== 'chat' && (
              <UBtn variant="outline" onClick={() => setRefreshKey(k => k + 1)} style={{ fontSize: 12, padding: '4px 12px' }}>
                ↻ Refresh
              </UBtn>
            )}
            <div style={{ width: 7, height: 7, borderRadius: '50%', background: '#10b981' }} />
            <span style={{ fontSize: 12, color: '#6b7280' }}>connected</span>
          </div>
        </div>

        {/* Window panels — all stay mounted */}
        <div style={{ flex: 1, overflow: 'hidden', position: 'relative', background: '#f9fafb' }}>
          <div style={{ display: activeNav === 'config' ? 'block' : 'none', height: '100%', overflowY: 'auto' }}><ConfigWindow onConfigUpdate={onConfigUpdate} /></div>
          <div style={{ display: activeNav === 'chat' ? 'flex' : 'none', flexDirection: 'column', height: '100%' }}><ChatWindow config={localConfig} onDeploymentDone={onDeploymentDone} /></div>
          <div style={{ display: activeNav === 'deploy' ? 'block' : 'none', height: '100%', overflowY: 'auto' }}><DeploymentWindow refreshKey={refreshKey} /></div>
          <div style={{ display: activeNav === 'cicd' ? 'block' : 'none', height: '100%', overflowY: 'auto' }}><CICDWindow refreshKey={refreshKey} /></div>
          <div style={{ display: activeNav === 'infra' ? 'block' : 'none', height: '100%', overflowY: 'auto' }}><InfraWindow refreshKey={refreshKey} /></div>
          <div style={{ display: activeNav === 'k8s' ? 'block' : 'none', height: '100%', overflowY: 'auto' }}><K8sWindow refreshKey={refreshKey} /></div>
          <div style={{ display: activeNav === 'monitoring' ? 'block' : 'none', height: '100%', overflowY: 'auto' }}><MonitoringWindow refreshKey={refreshKey} /></div>
          <div style={{ display: activeNav === 'debug' ? 'block' : 'none', height: '100%', overflowY: 'auto' }}><DebugWindow refreshKey={refreshKey} /></div>
          <div style={{ display: activeNav === 'security' ? 'block' : 'none', height: '100%', overflowY: 'auto' }}><SecurityWindow refreshKey={refreshKey} /></div>
          <div style={{ display: activeNav === 'history' ? 'block' : 'none', height: '100%', overflowY: 'auto' }}><HistoryWindow refreshKey={refreshKey} /></div>
          <div style={{ display: activeNav === 'evaluation' ? 'block' : 'none', height: '100%', overflowY: 'auto' }}><EvaluationWindow refreshKey={refreshKey} /></div>
        </div>
      </main>

      <style>{`
        @keyframes spin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
        * { box-sizing: border-box; }
        ::-webkit-scrollbar { width: 6px; height: 6px; }
        ::-webkit-scrollbar-track { background: #f9fafb; }
        ::-webkit-scrollbar-thumb { background: #e5e7eb; border-radius: 3px; }
        ::-webkit-scrollbar-thumb:hover { background: #d1d5db; }
        textarea::placeholder { color: #9ca3af; }
        input::placeholder { color: #9ca3af; }
      `}</style>
    </div>
  );
}
