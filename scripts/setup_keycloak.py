"""
AIDA — Setup Keycloak
Configure automatiquement :
- Realm : aida-realm
- Rôles : viewer, developer, ops, admin
- Client : aida-backend
- Utilisateurs de test : un par rôle

Exécuter UNE SEULE FOIS après le démarrage de Keycloak :
    python scripts/setup_keycloak.py
"""
import requests
import json
import time
import sys

KEYCLOAK_URL = "http://localhost:8081"
ADMIN_USER = "admin"
ADMIN_PASS = "admin_password_2025"
REALM = "aida-realm"


def get_admin_token():
    """Récupère le token admin Keycloak."""
    resp = requests.post(
        f"{KEYCLOAK_URL}/realms/master/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": ADMIN_USER,
            "password": ADMIN_PASS,
        }
    )
    if resp.status_code != 200:
        print(f"❌ Impossible d'obtenir le token admin: {resp.text}")
        sys.exit(1)
    return resp.json()["access_token"]


def create_realm(token):
    """Crée le realm aida-realm."""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    # Vérifie si le realm existe déjà
    resp = requests.get(f"{KEYCLOAK_URL}/admin/realms/{REALM}", headers=headers)
    if resp.status_code == 200:
        print(f"  ✓ Realm '{REALM}' existe déjà")
        return

    resp = requests.post(
        f"{KEYCLOAK_URL}/admin/realms",
        headers=headers,
        json={
            "realm": REALM,
            "displayName": "AIDA DevOps Realm",
            "enabled": True,
            "registrationAllowed": False,
            "accessTokenLifespan": 3600,  # 1 heure
        }
    )
    if resp.status_code == 201:
        print(f"  ✓ Realm '{REALM}' créé")
    else:
        print(f"  ❌ Erreur realm: {resp.text}")
        sys.exit(1)


def create_roles(token):
    """Crée les 4 rôles dans le realm."""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    roles = [
        {"name": "viewer",    "description": "Peut voir dashboards, logs et métriques"},
        {"name": "developer", "description": "Peut générer pipelines et déployer en staging"},
        {"name": "ops",       "description": "Peut déployer en production et faire terraform apply"},
        {"name": "admin",     "description": "Accès complet — gère les utilisateurs et les règles OPA"},
    ]
    for role in roles:
        resp = requests.post(
            f"{KEYCLOAK_URL}/admin/realms/{REALM}/roles",
            headers=headers,
            json=role
        )
        if resp.status_code == 201:
            print(f"  ✓ Rôle '{role['name']}' créé")
        elif resp.status_code == 409:
            print(f"  ✓ Rôle '{role['name']}' existe déjà")
        else:
            print(f"  ❌ Erreur rôle {role['name']}: {resp.text}")


def create_client(token):
    """Crée le client aida-backend."""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    resp = requests.post(
        f"{KEYCLOAK_URL}/admin/realms/{REALM}/clients",
        headers=headers,
        json={
            "clientId": "aida-backend",
            "name": "AIDA Backend",
            "enabled": True,
            "publicClient": False,
            "standardFlowEnabled": True,
            "directAccessGrantsEnabled": True,  # Pour tester avec username/password
            "serviceAccountsEnabled": True,
            "redirectUris": ["http://localhost:8000/*", "http://localhost:8501/*"],
            "webOrigins": ["http://localhost:8000", "http://localhost:8501"],
            "secret": "aida-client-secret-2025",
        }
    )
    if resp.status_code == 201:
        print("  ✓ Client 'aida-backend' créé")
    elif resp.status_code == 409:
        print("  ✓ Client 'aida-backend' existe déjà")
    else:
        print(f"  ❌ Erreur client: {resp.text}")


def get_role_id(token, role_name):
    """Récupère l'ID d'un rôle par son nom."""
    headers = {"Authorization": f"Bearer {token}"}
    resp = requests.get(
        f"{KEYCLOAK_URL}/admin/realms/{REALM}/roles/{role_name}",
        headers=headers
    )
    if resp.status_code == 200:
        return resp.json()["id"]
    return None


def create_user(token, username, password, role_name, email):
    """Crée un utilisateur et lui assigne un rôle."""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    # Créer l'utilisateur
    resp = requests.post(
        f"{KEYCLOAK_URL}/admin/realms/{REALM}/users",
        headers=headers,
        json={
            "username": username,
            "email": email,
            "firstName": username.capitalize(),
            "lastName": "AIDA",
            "enabled": True,
            "emailVerified": True,
            "credentials": [{
                "type": "password",
                "value": password,
                "temporary": False,
            }]
        }
    )

    if resp.status_code == 201:
        print(f"  ✓ Utilisateur '{username}' créé (role: {role_name})")
    elif resp.status_code == 409:
        print(f"  ✓ Utilisateur '{username}' existe déjà")
        # Récupérer l'ID pour assigner le rôle quand même
    else:
        print(f"  ❌ Erreur utilisateur {username}: {resp.text}")
        return

    # Récupérer l'ID de l'utilisateur
    resp = requests.get(
        f"{KEYCLOAK_URL}/admin/realms/{REALM}/users?username={username}",
        headers=headers
    )
    users = resp.json()
    if not users:
        return
    user_id = users[0]["id"]

    # Récupérer l'ID du rôle
    role_id = get_role_id(token, role_name)
    if not role_id:
        print(f"  ❌ Rôle '{role_name}' non trouvé")
        return

    # Assigner le rôle à l'utilisateur
    resp = requests.post(
        f"{KEYCLOAK_URL}/admin/realms/{REALM}/users/{user_id}/role-mappings/realm",
        headers=headers,
        json=[{"id": role_id, "name": role_name}]
    )
    if resp.status_code == 204:
        print(f"  ✓ Rôle '{role_name}' assigné à '{username}'")
    else:
        print(f"  ⚠ Rôle déjà assigné ou erreur: {resp.status_code}")


def get_user_token(username, password):
    """
    Teste la connexion d'un utilisateur et retourne son token JWT.
    C'est ce que votre interface devra faire pour authentifier l'utilisateur.
    """
    resp = requests.post(
        f"{KEYCLOAK_URL}/realms/{REALM}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "aida-backend",
            "client_secret": "aida-client-secret-2025",
            "username": username,
            "password": password,
        }
    )
    if resp.status_code == 200:
        token = resp.json()["access_token"]
        return token
    return None


def main():
    print("\n╔══════════════════════════════════════════════╗")
    print("║     AIDA — Configuration Keycloak           ║")
    print("╚══════════════════════════════════════════════╝\n")

    # Attendre que Keycloak soit prêt
    print("▶ Attente de Keycloak...")
    for i in range(30):
        try:
            resp = requests.get(f"{KEYCLOAK_URL}/health/ready", timeout=3)
            if resp.status_code == 200:
                print("  ✓ Keycloak prêt\n")
                break
        except Exception:
            pass
        print(f"  . ({i+1}/30)")
        time.sleep(3)
    else:
        print("  ❌ Keycloak ne répond pas. Vérifiez qu'il est lancé.")
        sys.exit(1)

    # Token admin
    print("▶ Authentification admin...")
    token = get_admin_token()
    print("  ✓ Token admin obtenu\n")

    # Création du realm
    print(f"▶ Création du realm '{REALM}'...")
    create_realm(token)

    # Re-auth après création du realm (token peut expirer)
    token = get_admin_token()

    # Création des rôles
    print("\n▶ Création des rôles...")
    create_roles(token)

    # Création du client
    print("\n▶ Création du client...")
    create_client(token)

    # Création des utilisateurs de test
    print("\n▶ Création des utilisateurs de test...")
    users = [
        ("viewer_user",    "viewer123",     "viewer",    "viewer@aida.local"),
        ("dev_user",       "developer123",  "developer", "dev@aida.local"),
        ("ops_user",       "ops123",        "ops",       "ops@aida.local"),
        ("admin_user",     "admin123",      "admin",     "admin@aida.local"),
    ]
    for username, password, role, email in users:
        create_user(token, username, password, role, email)

    # Test de connexion
    print("\n▶ Test de connexion des utilisateurs...")
    for username, password, role, _ in users:
        token_user = get_user_token(username, password)
        if token_user:
            print(f"  ✓ {username} ({role}) → token JWT obtenu")
        else:
            print(f"  ❌ {username} → échec de connexion")

    print("\n╔══════════════════════════════════════════════╗")
    print("║              Setup terminé !                ║")
    print("╠══════════════════════════════════════════════╣")
    print("║  Utilisateurs créés :                       ║")
    print("║  viewer_user  / viewer123   (viewer)        ║")
    print("║  dev_user     / developer123 (developer)    ║")
    print("║  ops_user     / ops123      (ops)           ║")
    print("║  admin_user   / admin123    (admin)         ║")
    print("╠══════════════════════════════════════════════╣")
    print("║  Keycloak admin :                           ║")
    print(f"║  http://localhost:8081                      ║")
    print("║  admin / admin_password_2025                ║")
    print("╚══════════════════════════════════════════════╝\n")


if __name__ == "__main__":
    main()