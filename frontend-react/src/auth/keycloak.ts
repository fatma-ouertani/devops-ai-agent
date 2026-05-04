import Keycloak from 'keycloak-js';

const keycloakConfig = {
  url: import.meta.env.VITE_KEYCLOAK_URL as string,
  realm: import.meta.env.VITE_KEYCLOAK_REALM as string,
  clientId: import.meta.env.VITE_KEYCLOAK_CLIENT_ID as string,
};

export const keycloakInstance = new Keycloak(keycloakConfig);

let initialized = false;
let refreshInterval: ReturnType<typeof setInterval> | null = null;

export async function initKeycloak(): Promise<boolean> {
  if (initialized) return keycloakInstance.authenticated ?? false;

  try {
    const authenticated = await keycloakInstance.init({
      onLoad: 'check-sso',
      silentCheckSsoRedirectUri: `${window.location.origin}/silent-check-sso.html`,
      pkceMethod: 'S256',
      checkLoginIframe: false,
    });

    initialized = true;

    if (authenticated) {
      setupTokenRefresh();
    }

    return authenticated;
  } catch (error) {
    console.error('[Keycloak] Initialisation échouée :', error);
    initialized = true;
    return false;
  }
}

function setupTokenRefresh(): void {
  if (refreshInterval) return;

  // Rafraîchir le token si moins de 70 secondes restantes
  refreshInterval = setInterval(async () => {
    try {
      await keycloakInstance.updateToken(70);
    } catch {
      console.warn('[Keycloak] Refresh du token échoué — déconnexion');
      keycloakInstance.logout();
    }
  }, 60_000);
}

export function clearTokenRefresh(): void {
  if (refreshInterval) {
    clearInterval(refreshInterval);
    refreshInterval = null;
  }
}

export async function getValidToken(): Promise<string | null> {
  if (!keycloakInstance.authenticated) return null;
  try {
    await keycloakInstance.updateToken(30);
    return keycloakInstance.token ?? null;
  } catch {
    return null;
  }
}
