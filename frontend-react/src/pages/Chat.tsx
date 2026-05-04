import { motion } from 'framer-motion';
import { MessageSquare, Zap } from 'lucide-react';

// Phase 4 — Implémentation complète du chat SSE streaming
// Ce stub sera remplacé par les composants ChatMessage, ChatInput, AgentCard, etc.

export function Chat() {
  return (
    <div className="flex items-center justify-center h-full">
      <motion.div
        initial={{ opacity: 0, scale: 0.95 }}
        animate={{ opacity: 1, scale: 1 }}
        className="text-center max-w-sm px-6"
      >
        <div className="flex justify-center mb-4">
          <div className="relative">
            <div className="h-14 w-14 rounded-2xl bg-primary/10 flex items-center justify-center">
              <MessageSquare className="h-7 w-7 text-primary" />
            </div>
            <span className="absolute -top-1 -right-1 flex h-4 w-4">
              <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-stream opacity-75" />
              <span className="relative inline-flex rounded-full h-4 w-4 bg-stream items-center justify-center">
                <Zap className="h-2.5 w-2.5 text-white" />
              </span>
            </span>
          </div>
        </div>

        <h2 className="text-base font-semibold text-foreground mb-2">Chat — Coming in Phase 4</h2>
        <p className="text-sm text-muted-foreground leading-relaxed">
          Full SSE streaming chat with live agent cards, intent analysis, and real-time logs will be
          implemented here.
        </p>

        <div className="mt-4 flex flex-wrap justify-center gap-2">
          {['SSE Streaming', 'Agent Cards', 'Live Logs', 'PDF Export'].map((f) => (
            <span
              key={f}
              className="text-[10px] font-medium px-2 py-1 rounded-full border border-border text-muted-foreground"
            >
              {f}
            </span>
          ))}
        </div>
      </motion.div>
    </div>
  );
}
