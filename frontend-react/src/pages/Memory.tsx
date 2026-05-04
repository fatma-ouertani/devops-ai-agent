import { motion } from 'framer-motion';
import { Brain } from 'lucide-react';

export function Memory() {
  return (
    <div className="flex items-center justify-center h-full">
      <motion.div
        initial={{ opacity: 0, scale: 0.95 }}
        animate={{ opacity: 1, scale: 1 }}
        className="text-center max-w-sm px-6"
      >
        <div className="flex justify-center mb-4">
          <div className="h-14 w-14 rounded-2xl bg-secondary/10 flex items-center justify-center">
            <Brain className="h-7 w-7 text-secondary" />
          </div>
        </div>
        <h2 className="text-base font-semibold text-foreground mb-2">Memory — Phase 5</h2>
        <p className="text-sm text-muted-foreground leading-relaxed">
          Semantic search across deployment history, episode timeline, and RAG-powered insights.
        </p>
      </motion.div>
    </div>
  );
}
