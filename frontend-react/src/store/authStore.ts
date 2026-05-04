import { create } from 'zustand';
import { persist, createJSONStorage } from 'zustand/middleware';
import { keycloakInstance, clearTokenRefresh } from '@/auth/keycloak';

export type Environment = 'staging' | 'production';

export interface UserProfile {
  id: string;
  username: string;
  email: string;
  name: string;
  roles: string[];
}

interface AuthState {
  isAuthenticated: boolean;
  isInitializing: boolean;
  user: UserProfile | null;
  token: string | null;
  repoUrl: string;
  environment: Environment;

  setAuthenticated: (user: UserProfile, token: string) => void;
  setInitializing: (value: boolean) => void;
  refreshToken: () => Promise<string | null>;
  logout: () => void;
  setRepoUrl: (url: string) => void;
  setEnvironment: (env: Environment) => void;
  getToken: () => string | null;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set, get) => ({
      isAuthenticated: false,
      isInitializing: true,
      user: null,
      token: null,
      repoUrl: '',
      environment: 'staging',

      setAuthenticated: (user, token) =>
        set({ isAuthenticated: true, user, token, isInitializing: false }),

      setInitializing: (value) => set({ isInitializing: value }),

      refreshToken: async () => {
        try {
          await keycloakInstance.updateToken(30);
          const token = keycloakInstance.token ?? null;
          set({ token });
          return token;
        } catch {
          get().logout();
          return null;
        }
      },

      logout: () => {
        clearTokenRefresh();
        set({ isAuthenticated: false, user: null, token: null });
        keycloakInstance.logout({ redirectUri: `${window.location.origin}/login` });
      },

      setRepoUrl: (url) => set({ repoUrl: url }),
      setEnvironment: (environment) => set({ environment }),

      // Retourne toujours le token Keycloak en priorité (frais)
      getToken: () => keycloakInstance.token ?? get().token,
    }),
    {
      name: 'aida-auth',
      storage: createJSONStorage(() => localStorage),
      // Seuls repoUrl et environment sont persistés — le token est géré par Keycloak
      partialize: (state) => ({
        repoUrl: state.repoUrl,
        environment: state.environment,
      }),
    }
  )
);
