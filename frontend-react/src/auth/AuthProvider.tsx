import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { keycloakInstance, initKeycloak } from './keycloak';
import { useAuthStore } from '@/store/authStore';

interface AuthContextValue {
  isLoading: boolean;
}

const AuthContext = createContext<AuthContextValue>({ isLoading: true });

export function AuthProvider({ children }: { children: ReactNode }) {
  const [isLoading, setIsLoading] = useState(true);
  const { setAuthenticated, setInitializing } = useAuthStore();

  useEffect(() => {
    initKeycloak().then((authenticated) => {
      if (authenticated && keycloakInstance.token && keycloakInstance.tokenParsed) {
        const parsed = keycloakInstance.tokenParsed;
        setAuthenticated(
          {
            id: (parsed['sub'] as string | undefined) ?? '',
            username: (parsed['preferred_username'] as string | undefined) ?? '',
            email: (parsed['email'] as string | undefined) ?? '',
            name:
              (parsed['name'] as string | undefined) ??
              (parsed['given_name'] as string | undefined) ??
              '',
            roles: keycloakInstance.realmAccess?.roles ?? [],
          },
          keycloakInstance.token
        );
      }
      setIsLoading(false);
      setInitializing(false);
    });
  }, [setAuthenticated, setInitializing]);

  return <AuthContext.Provider value={{ isLoading }}>{children}</AuthContext.Provider>;
}

export function useAuthContext(): AuthContextValue {
  return useContext(AuthContext);
}
