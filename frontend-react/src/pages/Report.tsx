import { motion } from 'framer-motion';
import { BarChart3 } from 'lucide-react';

export function Report() {
  return (
    <div className="flex items-center justify-center h-full">
      <motion.div
        initial={{ opacity: 0, scale: 0.95 }}
        animate={{ opacity: 1, scale: 1 }}
        className="text-center max-w-sm px-6"
      >
        <div className="flex justify-center mb-4">
          <div className="h-14 w-14 rounded-2xl bg-success/10 flex items-center justify-center">
            <BarChart3 className="h-7 w-7 text-success" />
          </div>
        </div>
        <h2 className="text-base font-semibold text-foreground mb-2">Report — Phase 5</h2>
        <p className="text-sm text-muted-foreground leading-relaxed">
          Monthly analytics with Recharts visualizations, narrative report, and PDF export.
        </p>
      </motion.div>
    </div>
  );
}
