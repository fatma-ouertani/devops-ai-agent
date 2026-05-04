import { useState } from 'react';
import { Outlet, useLocation } from 'react-router-dom';
import { motion } from 'framer-motion';
import { Sidebar } from './Sidebar';
import { Header } from './Header';

const PAGE_META: Record<string, { title: string; subtitle?: string }> = {
  '/chat': { title: 'Chat', subtitle: 'Deploy and interact with AIDA' },
  '/memory': { title: 'Memory', subtitle: 'Explore deployment history' },
  '/report': { title: 'Monthly Report', subtitle: 'Analytics and insights' },
  '/architecture': { title: 'Architecture', subtitle: 'Multi-agent system overview' },
  '/vault-setup': { title: 'Vault Setup', subtitle: 'Configure GitHub token' },
};

export function Layout() {
  const [collapsed, setCollapsed] = useState(false);
  const location = useLocation();
  const meta = PAGE_META[location.pathname] ?? { title: 'AIDA' };

  return (
    <div className="flex h-screen bg-background overflow-hidden">
      <Sidebar collapsed={collapsed} onToggle={() => setCollapsed((v) => !v)} />

      <div className="flex flex-col flex-1 min-w-0 overflow-hidden">
        <Header title={meta.title} subtitle={meta.subtitle} />

        <motion.main
          key={location.pathname}
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.2, ease: 'easeOut' }}
          className="flex-1 overflow-auto"
        >
          <Outlet />
        </motion.main>
      </div>
    </div>
  );
}
