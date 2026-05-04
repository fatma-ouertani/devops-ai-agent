import type { ReactNode } from 'react';
import { Navigate } from 'react-router-dom';
import { keycloakInstance } from './keycloak';
import { useAuthContext } from './AuthProvider';
import { useAuthStore } from '@/store/authStore';
import { Skeleton } from '@/components/ui/skeleton';

interface ProtectedRouteProps {
  children: ReactNode;
}

export function ProtectedRoute({ children }: ProtectedRouteProps) {
  const { isLoading } = useAuthContext();
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated);

  if (isLoading) {
    return (
      <div className="flex h-screen w-screen items-center justify-center bg-background">
        <div className="flex flex-col items-center gap-4">
          {/* Logo mark pulsing */}
          <div className="animate-pulse-dot">
            <svg
              xmlns="http://www.w3.org/2000/svg"
              viewBox="0 0 32 32"
              fill="none"
              className="h-10 w-10"
            >
              <path d="M 6 28 L 16 6" stroke="#5B6AF5" strokeWidth="2.5" strokeLinecap="round" />
              <path d="M 16 6 L 26 28" stroke="#5B6AF5" strokeWidth="2.5" strokeLinecap="round" />
              <line
                x1="10.5"
                y1="20.5"
                x2="21.5"
                y2="20.5"
                stroke="#5B6AF5"
                strokeWidth="2.5"
                strokeLinecap="round"
              />
              <circle cx="16" cy="6" r="3" fill="#5B6AF5" />
              <circle cx="16" cy="6" r="1.5" fill="white" opacity="0.85" />
            </svg>
          </div>
          <div className="flex flex-col gap-2 w-48">
            <Skeleton className="h-2 w-full" />
            <Skeleton className="h-2 w-3/4 mx-auto" />
          </div>
        </div>
      </div>
    );
  }

  if (!isAuthenticated && !keycloakInstance.authenticated) {
    return <Navigate to="/login" replace />;
  }

  return <>{children}</>;
}
