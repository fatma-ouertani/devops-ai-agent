import { NavLink } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import {
  MessageSquare,
  Brain,
  BarChart3,
  Network,
  ChevronLeft,
  ChevronRight,
  Circle,
  GitBranch,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Logo, LogoMark } from '@/components/shared/Logo';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip';
import { Separator } from '@/components/ui/separator';
import { ScrollArea } from '@/components/ui/scroll-area';
import { useAuthStore } from '@/store/authStore';
import { Badge } from '@/components/ui/badge';

interface SidebarProps {
  collapsed: boolean;
  onToggle: () => void;
}

const NAV_ITEMS = [
  { path: '/chat', label: 'Chat', icon: MessageSquare, badge: null },
  { path: '/memory', label: 'Memory', icon: Brain, badge: null },
  { path: '/report', label: 'Report', icon: BarChart3, badge: null },
  { path: '/architecture', label: 'Architecture', icon: Network, badge: null },
] as const;

// Statut simulé des LLMs — sera remplacé par /health en Phase 2
const LLMS = [
  { name: 'qwen3:8b', role: 'Orchestrator', available: true },
  { name: 'qwen2.5-coder', role: 'Code', available: true },
  { name: 'deepseek-r1:14b', role: 'Reasoning', available: false },
  { name: 'gemma3:4b', role: 'Fast', available: true },
] as const;

export function Sidebar({ collapsed, onToggle }: SidebarProps) {
  const { repoUrl, environment } = useAuthStore();
  const repoName = repoUrl ? repoUrl.split('/').slice(-2).join('/') : null;

  return (
    <TooltipProvider delayDuration={200}>
      <motion.aside
        animate={{ width: collapsed ? 64 : 240 }}
        transition={{ duration: 0.22, ease: [0.4, 0, 0.2, 1] }}
        className={cn(
          'relative flex flex-col h-screen',
          'bg-card border-r border-border/60',
          'shrink-0 overflow-hidden'
        )}
      >
        {/* ── Header avec logo ───────────────────────────────── */}
        <div className="flex items-center h-14 px-3 shrink-0">
          <AnimatePresence mode="wait" initial={false}>
            {collapsed ? (
              <motion.div
                key="mark"
                initial={{ opacity: 0, scale: 0.8 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.8 }}
                transition={{ duration: 0.15 }}
                className="flex items-center justify-center w-full"
              >
                <LogoMark className="h-7 w-7" />
              </motion.div>
            ) : (
              <motion.div
                key="logo"
                initial={{ opacity: 0, x: -8 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -8 }}
                transition={{ duration: 0.15 }}
              >
                <Logo className="h-7" />
              </motion.div>
            )}
          </AnimatePresence>
        </div>

        <Separator className="opacity-60" />

        {/* ── Navigation ─────────────────────────────────────── */}
        <ScrollArea className="flex-1 py-2">
          <nav className="flex flex-col gap-0.5 px-2" aria-label="Navigation principale">
            {NAV_ITEMS.map(({ path, label, icon: Icon }) => (
              <NavItem
                key={path}
                path={path}
                label={label}
                icon={<Icon className="h-4 w-4 shrink-0" />}
                collapsed={collapsed}
              />
            ))}
          </nav>
        </ScrollArea>

        {/* ── Section inférieure ─────────────────────────────── */}
        <div className="shrink-0">
          <Separator className="opacity-60" />

          {/* Repo info */}
          {!collapsed && (
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              className="px-3 py-2.5"
            >
              {repoName ? (
                <div className="flex items-start gap-1.5">
                  <GitBranch className="h-3.5 w-3.5 text-muted-foreground mt-0.5 shrink-0" />
                  <div className="min-w-0">
                    <p className="text-xs font-medium text-foreground truncate">{repoName}</p>
                    <Badge
                      variant={environment === 'production' ? 'destructive' : 'outline'}
                      className="text-[10px] h-4 px-1.5 mt-0.5"
                    >
                      {environment}
                    </Badge>
                  </div>
                </div>
              ) : (
                <p className="text-xs text-muted-foreground italic">No repo configured</p>
              )}
            </motion.div>
          )}

          <Separator className="opacity-60" />

          {/* LLMs status */}
          <div className={cn('px-3 py-2.5', collapsed && 'flex flex-col items-center gap-1')}>
            {!collapsed && (
              <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground mb-2">
                LLM Status
              </p>
            )}
            <div className={cn('flex flex-col gap-1', collapsed && 'gap-1.5')}>
              {LLMS.map(({ name, role, available }) => (
                <Tooltip key={name}>
                  <TooltipTrigger asChild>
                    <div
                      className={cn(
                        'flex items-center gap-2',
                        collapsed ? 'justify-center' : 'px-0'
                      )}
                    >
                      <Circle
                        className={cn(
                          'h-2 w-2 shrink-0',
                          available
                            ? 'fill-success text-success animate-pulse-dot'
                            : 'fill-muted text-muted'
                        )}
                      />
                      {!collapsed && (
                        <span className="text-xs text-muted-foreground truncate">{name}</span>
                      )}
                    </div>
                  </TooltipTrigger>
                  <TooltipContent side="right">
                    <p className="font-medium">{name}</p>
                    <p className="text-muted-foreground text-[10px]">{role}</p>
                    <p className={cn('text-[10px]', available ? 'text-success' : 'text-muted-foreground')}>
                      {available ? 'Available' : 'Unavailable'}
                    </p>
                  </TooltipContent>
                </Tooltip>
              ))}
            </div>
          </div>
        </div>

        {/* ── Bouton collapse ────────────────────────────────── */}
        <button
          onClick={onToggle}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          className={cn(
            'absolute -right-3 top-[52px] z-10',
            'flex h-6 w-6 items-center justify-center rounded-full',
            'bg-card border border-border shadow-sm',
            'text-muted-foreground hover:text-foreground',
            'transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-ring'
          )}
        >
          {collapsed ? (
            <ChevronRight className="h-3.5 w-3.5" />
          ) : (
            <ChevronLeft className="h-3.5 w-3.5" />
          )}
        </button>
      </motion.aside>
    </TooltipProvider>
  );
}

// ── NavItem ────────────────────────────────────────────────────────────────────

interface NavItemProps {
  path: string;
  label: string;
  icon: React.ReactNode;
  collapsed: boolean;
}

function NavItem({ path, label, icon, collapsed }: NavItemProps) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <NavLink
          to={path}
          className={({ isActive }) =>
            cn(
              'flex items-center gap-2.5 rounded-md px-2.5 py-2 text-sm font-medium',
              'transition-colors duration-150 outline-none',
              'focus-visible:ring-2 focus-visible:ring-ring',
              collapsed ? 'justify-center px-2' : '',
              isActive
                ? 'bg-primary/10 text-primary'
                : 'text-muted-foreground hover:text-foreground hover:bg-accent'
            )
          }
          aria-label={collapsed ? label : undefined}
        >
          {icon}
          <AnimatePresence initial={false}>
            {!collapsed && (
              <motion.span
                initial={{ opacity: 0, width: 0 }}
                animate={{ opacity: 1, width: 'auto' }}
                exit={{ opacity: 0, width: 0 }}
                transition={{ duration: 0.18 }}
                className="overflow-hidden whitespace-nowrap"
              >
                {label}
              </motion.span>
            )}
          </AnimatePresence>
        </NavLink>
      </TooltipTrigger>
      {collapsed && (
        <TooltipContent side="right">
          <p>{label}</p>
        </TooltipContent>
      )}
    </Tooltip>
  );
}
