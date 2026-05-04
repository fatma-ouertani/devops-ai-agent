import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { z } from 'zod';
import { Rocket, Github, ChevronDown, ChevronUp, KeyRound, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { keycloakInstance } from '@/auth/keycloak';
import { useAuthStore, type Environment } from '@/store/authStore';
import { Button } from '@/components/ui/button';
import { Logo } from '@/components/shared/Logo';
import { Badge } from '@/components/ui/badge';

const loginSchema = z.object({
  repoUrl: z
    .string()
    .min(1, 'Repository URL is required')
    .url('Must be a valid URL')
    .refine((v) => v.includes('github.com'), 'Must be a GitHub URL'),
  environment: z.enum(['staging', 'production']),
  token: z.string().optional(),
});

type LoginFormData = z.infer<typeof loginSchema>;

export function Login() {
  const navigate = useNavigate();
  const { setRepoUrl, setEnvironment, isAuthenticated } = useAuthStore();
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [isLoading, setIsLoading] = useState(false);

  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<LoginFormData>({
    resolver: zodResolver(loginSchema),
    defaultValues: { environment: 'staging' },
  });

  const onSubmit = async (data: LoginFormData) => {
    setIsLoading(true);
    setRepoUrl(data.repoUrl);
    setEnvironment(data.environment as Environment);

    // Si déjà authentifié via Keycloak → aller direct au chat
    if (isAuthenticated || keycloakInstance.authenticated) {
      navigate('/chat');
      return;
    }

    // Sinon → Keycloak OIDC redirect
    try {
      await keycloakInstance.login({
        redirectUri: `${window.location.origin}/chat`,
      });
    } catch {
      toast.error('Authentication failed. Please try again.');
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-background flex items-center justify-center p-4">
      {/* Background subtle grid */}
      <div
        className="absolute inset-0 pointer-events-none opacity-[0.03]"
        style={{
          backgroundImage: `radial-gradient(circle, hsl(var(--primary)) 1px, transparent 1px)`,
          backgroundSize: '32px 32px',
        }}
      />

      <div className="relative w-full max-w-md">
        {/* Logo + title */}
        <motion.div
          initial={{ opacity: 0, y: -20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4 }}
          className="text-center mb-8"
        >
          <div className="flex justify-center mb-4">
            <Logo className="h-12" />
          </div>
          <h1 className="text-xl font-bold text-foreground">
            Autonomous Intelligent DevOps Agent
          </h1>
          <p className="text-sm text-muted-foreground mt-1">
            Configure your deployment context to get started
          </p>
        </motion.div>

        {/* Card */}
        <motion.div
          initial={{ opacity: 0, y: 20, scale: 0.98 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          transition={{ duration: 0.4, delay: 0.1 }}
          className="bg-card border border-border rounded-xl p-6 shadow-lg"
        >
          <form onSubmit={handleSubmit(onSubmit)} className="flex flex-col gap-4">
            {/* Repository URL */}
            <div className="flex flex-col gap-1.5">
              <label htmlFor="repoUrl" className="text-sm font-medium text-foreground">
                GitHub Repository
              </label>
              <div className="relative">
                <Github className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
                <input
                  id="repoUrl"
                  type="url"
                  placeholder="https://github.com/org/repo"
                  {...register('repoUrl')}
                  className="w-full pl-9 pr-3 py-2 text-sm bg-background border border-input rounded-md outline-none focus:ring-2 focus:ring-ring placeholder:text-muted-foreground transition-shadow"
                />
              </div>
              {errors.repoUrl && (
                <p className="text-xs text-destructive">{errors.repoUrl.message}</p>
              )}
            </div>

            {/* Environment */}
            <div className="flex flex-col gap-1.5">
              <label htmlFor="environment" className="text-sm font-medium text-foreground">
                Environment
              </label>
              <select
                id="environment"
                {...register('environment')}
                className="w-full px-3 py-2 text-sm bg-background border border-input rounded-md outline-none focus:ring-2 focus:ring-ring transition-shadow"
              >
                <option value="staging">Staging</option>
                <option value="production">Production</option>
              </select>
              <p className="text-xs text-muted-foreground">
                Production deployments require additional approval
              </p>
            </div>

            {/* Advanced options */}
            <div>
              <button
                type="button"
                onClick={() => setShowAdvanced((v) => !v)}
                className="flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground transition-colors"
              >
                {showAdvanced ? (
                  <ChevronUp className="h-3.5 w-3.5" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" />
                )}
                Advanced options
              </button>

              {showAdvanced && (
                <motion.div
                  initial={{ opacity: 0, height: 0 }}
                  animate={{ opacity: 1, height: 'auto' }}
                  className="mt-3 flex flex-col gap-1.5"
                >
                  <label htmlFor="token" className="text-sm font-medium text-foreground">
                    AIDA Token
                  </label>
                  <div className="relative">
                    <KeyRound className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
                    <input
                      id="token"
                      type="password"
                      placeholder="dev-token (default)"
                      {...register('token')}
                      className="w-full pl-9 pr-3 py-2 text-sm bg-background border border-input rounded-md outline-none focus:ring-2 focus:ring-ring placeholder:text-muted-foreground font-mono transition-shadow"
                    />
                  </div>
                </motion.div>
              )}
            </div>

            {/* Submit */}
            <Button type="submit" className="w-full mt-2 gap-2" disabled={isLoading}>
              {isLoading ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Rocket className="h-4 w-4" />
              )}
              {isLoading ? 'Connecting to Keycloak…' : 'Start AIDA'}
            </Button>
          </form>
        </motion.div>

        {/* Footer */}
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ delay: 0.4 }}
          className="text-center mt-6 flex items-center justify-center gap-2"
        >
          <Badge variant="outline" className="text-[10px]">
            Keycloak OIDC
          </Badge>
          <Badge variant="outline" className="text-[10px]">
            PKCE S256
          </Badge>
          <Badge variant="outline" className="text-[10px]">
            SSE Streaming
          </Badge>
        </motion.div>
      </div>
    </div>
  );
}
