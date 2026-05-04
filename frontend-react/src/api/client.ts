import axios, { type AxiosError } from 'axios';
import { keycloakInstance } from '@/auth/keycloak';

export const apiClient = axios.create({
  baseURL: '/api',
  timeout: 30_000,
  headers: { 'Content-Type': 'application/json' },
});

// Request interceptor — injecte le Bearer token Keycloak (toujours frais)
apiClient.interceptors.request.use(async (config) => {
  // Tenter un refresh silencieux si le token expire dans moins de 30s
  if (keycloakInstance.authenticated) {
    try {
      await keycloakInstance.updateToken(30);
    } catch {
      // Échec silencieux — le token existant sera utilisé
    }
  }

  const token = keycloakInstance.token;
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }

  return config;
});

// Response interceptor — gestion des erreurs globales
apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError) => {
    if (error.response?.status === 401) {
      // Token invalide → déconnecter et rediriger vers Keycloak
      keycloakInstance.logout({ redirectUri: `${window.location.origin}/login` });
    }
    return Promise.reject(error);
  }
);

// Helper pour extraire le message d'erreur API
export function getApiError(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const data = error.response?.data as Record<string, unknown> | undefined;
    if (data?.detail && typeof data.detail === 'string') return data.detail;
    if (data?.message && typeof data.message === 'string') return data.message;
    return error.message;
  }
  return 'An unexpected error occurred';
}
