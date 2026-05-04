import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ReactQueryDevtools } from '@tanstack/react-query-devtools';
import { RouterProvider } from 'react-router-dom';
import { Toaster } from 'sonner';
import { AuthProvider } from '@/auth/AuthProvider';
import { ThemeInitializer } from '@/hooks/useTheme';
import { router } from '@/routes';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
    mutations: {
      retry: 0,
    },
  },
});

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      {/* Applique le thème light/dark au démarrage */}
      <ThemeInitializer />

      {/* Keycloak OIDC init + injection token dans authStore */}
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>

      {/* Notifications toast (Sonner) */}
      <Toaster
        position="top-right"
        richColors
        expand
        closeButton
        toastOptions={{ duration: 4000 }}
      />

      {/* React Query devtools (dev only) */}
      {import.meta.env.DEV && <ReactQueryDevtools initialIsOpen={false} buttonPosition="bottom-left" />}
    </QueryClientProvider>
  );
}
