import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import { KeyRound, Lock, ChevronDown, ChevronUp, ExternalLink, Loader2, SkipForward, AlertTriangle } from 'lucide-react';
import { toast } from 'sonner';
import { apiClient, getApiError } from '@/api/client';
import { Button } from '@/components/ui/button';

const vaultSchema = z.object({
  token: z
    .string()
    .min(1, 'Token is required')
    .refine((v) => v.startsWith('ghp_') || v.startsWith('github_pat_'), {
      message: 'Must be a valid GitHub token (ghp_... or github_pat_...)',
    }),
});

type VaultFormData = z.infer<typeof vaultSchema>;

const STEPS = [
  'Go to github.com → Settings → Developer settings',
  'Click "Personal access tokens" → "Tokens (classic)"',
  'Click "Generate new token (classic)"',
  'Select scopes: repo, read:packages, write:packages',
  'Click "Generate token" and copy it',
];

export function VaultSetup() {
  const navigate = useNavigate();
  const [showSteps, setShowSteps] = useState(false);
  const [isLoading, setIsLoading] = useState(false);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<VaultFormData>({ resolver: zodResolver(vaultSchema) });

  const onSubmit = async (data: VaultFormData) => {
    setIsLoading(true);
    try {
      await apiClient.post('/v1/vault/github-token', { token: data.token });
      toast.success('GitHub token saved to Vault', { description: 'AIDA can now access your repository.' });
      navigate('/chat');
    } catch (error) {
      toast.error('Failed to save token', { description: getApiError(error) });
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="flex items-center justify-center min-h-full p-6">
      <div className="w-full max-w-md">
        <motion.div
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          className="flex flex-col gap-4"
        >
          {/* Warning card */}
          <div className="flex gap-3 p-4 rounded-lg border border-warning/30 bg-warning/8">
            <AlertTriangle className="h-5 w-5 text-warning shrink-0 mt-0.5" />
            <div>
              <p className="text-sm font-semibold text-foreground">GitHub Token Required</p>
              <p className="text-xs text-muted-foreground mt-0.5">
                AIDA needs a GitHub token to access your repository and push Kubernetes manifests.
              </p>
            </div>
          </div>

          {/* Form card */}
          <div className="bg-card border border-border rounded-xl p-6 shadow-sm">
            <form onSubmit={handleSubmit(onSubmit)} className="flex flex-col gap-4">
              <div className="flex flex-col gap-1.5">
                <label htmlFor="vault-token" className="text-sm font-medium text-foreground">
                  GitHub Personal Access Token
                </label>
                <div className="relative">
                  <KeyRound className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
                  <input
                    id="vault-token"
                    type="password"
                    placeholder="ghp_xxxxxxxxxxxx"
                    {...register('token')}
                    className="w-full pl-9 pr-3 py-2 text-sm font-mono bg-background border border-input rounded-md outline-none focus:ring-2 focus:ring-ring placeholder:text-muted-foreground placeholder:font-sans transition-shadow"
                  />
                </div>
                {errors.token && (
                  <p className="text-xs text-destructive">{errors.token.message}</p>
                )}
              </div>

              {/* How to get a token */}
              <button
                type="button"
                onClick={() => setShowSteps((v) => !v)}
                className="flex items-center gap-1.5 text-xs text-primary hover:text-primary/80 transition-colors"
              >
                <ExternalLink className="h-3.5 w-3.5" />
                How to get a GitHub token
                {showSteps ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
              </button>

              {showSteps && (
                <motion.ol
                  initial={{ opacity: 0, height: 0 }}
                  animate={{ opacity: 1, height: 'auto' }}
                  className="flex flex-col gap-1.5 pl-4 list-decimal"
                >
                  {STEPS.map((step, i) => (
                    <li key={i} className="text-xs text-muted-foreground">
                      {step}
                    </li>
                  ))}
                </motion.ol>
              )}

              <div className="flex flex-col gap-2 pt-2">
                <Button type="submit" className="w-full gap-2" disabled={isLoading}>
                  {isLoading ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Lock className="h-4 w-4" />
                  )}
                  Save to Vault
                </Button>

                <Button
                  type="button"
                  variant="ghost"
                  className="w-full gap-2 text-muted-foreground"
                  onClick={() => navigate('/chat')}
                >
                  <SkipForward className="h-4 w-4" />
                  Continue without token
                </Button>
              </div>
            </form>
          </div>
        </motion.div>
      </div>
    </div>
  );
}
