"""Applies the committed Keycloak settings through the admin API.

Runs on every deploy (service `keycloak-setup`) and can be repeated or resumed
at any point: every step looks at what exists and brings it to the wanted state.

1. On a new server, sign in as the temporary bootstrap client, create the realm
   and the `hr-setup` service account, which can administer only that realm.
2. As `hr-setup`, apply realm.json, user-profile.json and the clients.
3. Delete the bootstrap client. It goes last, so an interrupted first run can
   start again.

Standard library only. See docs/platform/keycloak.md.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
REALM = "hr"
API_CLIENT = "hr-api"
SETUP_CLIENT = "hr-setup"
BOOTSTRAP_CLIENT = "hr-bootstrap"

# Roles of `hr-setup` for our realm. It must hold the API's roles to grant them.
SETUP_ROLES = {"manage-realm", "manage-clients", "manage-users", "view-events"}
API_ROLES = {"manage-users", "view-events"}
# Keycloak 26.8 refuses admin API tokens without this client scope.
ADMIN_API_SCOPE = "kc-admin-api"

# Built-in clients nobody uses. admin-cli is public and allows password grants.
UNUSED_CLIENTS = ("admin-cli", "account", "account-console", "security-admin-console")
# Every other required action is turned off: the login page would offer it to
# anyone who adds `kc_action` to the address.
REQUIRED_ACTION = "UPDATE_PASSWORD"


class SetupError(Exception):
    pass


def send(method, url, *, token=None, form=None, body=None):
    """Returns (status, parsed body). HTTP errors are returned, not raised."""
    headers = {}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read()
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw.decode(errors="replace")


class Admin:
    """Admin API client for one service account of the master realm."""

    def __init__(self, base, client_id, secret):
        self.base = base
        self.client_id = client_id
        self.secret = secret
        self.token = None
        self.expires = 0.0

    def sign_in(self):
        """Returns False when Keycloak does not accept the client."""
        status, body = send(
            "POST",
            f"{self.base}/realms/master/protocol/openid-connect/token",
            form={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.secret,
            },
        )
        if status in (400, 401) and isinstance(body, dict):
            if body.get("error") in ("invalid_client", "unauthorized_client"):
                return False
        if status != 200:
            raise SetupError(f"sign-in as {self.client_id}: {status} {body}")
        self.token = body["access_token"]
        self.expires = time.monotonic() + body["expires_in"] / 2
        return True

    def call(self, method, path, body=None, *, missing_ok=False):
        if time.monotonic() >= self.expires and not self.sign_in():
            raise SetupError(f"{self.client_id} can no longer sign in")
        status, result = send(
            method, f"{self.base}/admin/realms{path}", token=self.token, body=body
        )
        if status == 404 and missing_ok:
            return None
        if status >= 300:
            raise SetupError(f"{method} {path}: {status} {result}")
        return result

    def client(self, realm, client_id):
        query = urllib.parse.urlencode({"clientId": client_id})
        found = self.call("GET", f"/{realm}/clients?{query}")
        return found[0] if found else None


def differences(wanted, actual, path=""):
    """Paths where `actual` lacks a wanted value. Extra keys are fine."""
    if isinstance(wanted, dict) and isinstance(actual, dict):
        return [
            d
            for key, value in wanted.items()
            for d in differences(value, actual.get(key), f"{path}.{key}")
        ]
    if isinstance(wanted, list) and isinstance(actual, list):
        if all(isinstance(v, str) for v in wanted + actual):
            return [] if sorted(wanted) == sorted(actual) else [path]
        if len(wanted) != len(actual):
            return [path]
        return [
            d
            for i, (w, a) in enumerate(zip(wanted, actual))
            for d in differences(w, a, f"{path}[{i}]")
        ]
    return [] if wanted == actual else [path]


def verify(what, wanted, actual):
    """Keycloak ignores settings it does not know, so read them back."""
    wrong = differences(wanted, actual)
    if wrong:
        raise SetupError(f"{what}: Keycloak did not keep {', '.join(wrong)}")


def put_client(admin, realm, wanted):
    """Creates or updates a client and returns its internal id."""
    client_id = wanted["clientId"]
    current = admin.client(realm, client_id)
    if current is None:
        admin.call("POST", f"/{realm}/clients", wanted)
    else:
        merged = {**current, **wanted}
        merged["attributes"] = {
            **current.get("attributes", {}),
            **wanted.get("attributes", {}),
        }
        admin.call("PUT", f"/{realm}/clients/{current['id']}", merged)
    current = admin.client(realm, client_id)
    verify(f"client {client_id}", {k: v for k, v in wanted.items() if k != "secret"}, current)
    return current["id"]


def exact_roles(admin, path, wanted):
    """Makes the role list at `path` (a role mapping endpoint) equal `wanted`."""
    current = admin.call("GET", path)
    names = {role["name"] for role in current}
    extra = [role for role in current if role["name"] not in wanted]
    if extra:
        admin.call("DELETE", path, extra)
    if wanted - names:
        available = admin.call("GET", f"{path}/available")
        missing = [role for role in available if role["name"] in wanted - names]
        if len(missing) != len(wanted - names):
            raise SetupError(f"{path}: cannot grant {sorted(wanted - names)}")
        admin.call("POST", path, missing)


def service_account(admin, realm, client, roles_client, roles):
    """Limits a client's service account to `roles` of `roles_client`."""
    owner = admin.client(realm, roles_client)["id"]
    user = admin.call("GET", f"/{realm}/clients/{client}/service-account-user")["id"]
    mappings = f"/{realm}/users/{user}/role-mappings"
    exact_roles(admin, f"{mappings}/realm", set())
    for other in admin.call("GET", mappings).get("clientMappings", {}).values():
        if other["id"] != owner:
            exact_roles(admin, f"{mappings}/clients/{other['id']}", set())
    exact_roles(admin, f"{mappings}/clients/{owner}", roles)
    # Without "full scope" a token carries only the roles mapped to the client.
    exact_roles(admin, f"/{realm}/clients/{client}/scope-mappings/clients/{owner}", roles)
    scopes = admin.call("GET", f"/{realm}/client-scopes")
    scope = next((s["id"] for s in scopes if s["name"] == ADMIN_API_SCOPE), None)
    if scope is None:
        raise SetupError(f"client scope {ADMIN_API_SCOPE} is missing in {realm}")
    admin.call("PUT", f"/{realm}/clients/{client}/default-client-scopes/{scope}")


def bootstrap(admin, realm, secret):
    """First run only: the realm, and the account that looks after it."""
    if admin.call("GET", f"/{REALM}", missing_ok=True) is None:
        print("Creating realm hr")
        admin.call("POST", "", realm)
        admin.expires = 0.0  # a new token carries the rights on the new realm
    client = put_client(
        admin,
        "master",
        {
            "clientId": SETUP_CLIENT,
            "description": "Applies the committed settings of realm hr",
            "secret": secret,
            "enabled": True,
            "publicClient": False,
            "standardFlowEnabled": False,
            "implicitFlowEnabled": False,
            "directAccessGrantsEnabled": False,
            "serviceAccountsEnabled": True,
            "fullScopeAllowed": False,
        },
    )
    service_account(admin, "master", client, f"{REALM}-realm", SETUP_ROLES)


def apply_realm(admin, realm):
    admin.call("PUT", f"/{REALM}", realm)
    verify("realm", realm, admin.call("GET", f"/{REALM}"))


def apply_profile(admin, profile):
    admin.call("PUT", f"/{REALM}/users/profile", profile)
    current = admin.call("GET", f"/{REALM}/users/profile")
    verify("user profile", profile, current)
    if current.get("unmanagedAttributePolicy"):
        raise SetupError("user profile: unmanaged attributes are allowed")


def apply_required_actions(admin):
    path = f"/{REALM}/authentication/required-actions"
    for action in admin.call("GET", path):
        wanted = action["alias"] == REQUIRED_ACTION
        if action["enabled"] != wanted or action["defaultAction"]:
            action.update(enabled=wanted, defaultAction=False)
            admin.call("PUT", f"{path}/{action['alias']}", action)
    # Always ask for the current password before changing it.
    config = {"config": {"max_auth_age": "0"}}
    admin.call("PUT", f"{path}/{REQUIRED_ACTION}/config", config)
    verify("required action", config, admin.call("GET", f"{path}/{REQUIRED_ACTION}/config"))


def apply_api_client(admin, secret, app_url, api_url):
    client = put_client(
        admin,
        REALM,
        {
            "clientId": API_CLIENT,
            "name": "HR Management",
            "description": "Sign-in and user management for the API",
            "secret": secret,
            "enabled": True,
            "publicClient": False,
            "bearerOnly": False,
            "clientAuthenticatorType": "client-secret",
            "standardFlowEnabled": True,
            "implicitFlowEnabled": False,
            "directAccessGrantsEnabled": False,
            "serviceAccountsEnabled": True,
            "fullScopeAllowed": False,
            "consentRequired": False,
            "frontchannelLogout": False,
            "rootUrl": app_url,
            "baseUrl": app_url,
            "redirectUris": [f"{app_url}/api/auth/callback"],
            "webOrigins": [],
            "attributes": {
                "pkce.code.challenge.method": "S256",
                "post.logout.redirect.uris": f"{app_url}/login",
                "backchannel.logout.url": f"{api_url}/api/auth/backchannel-logout",
                "backchannel.logout.session.required": "true",
                "backchannel.logout.revoke.offline.tokens": "false",
            },
        },
    )
    service_account(admin, REALM, client, "realm-management", API_ROLES)
    # Optional scopes can be requested by the browser, offline_access among them.
    optional = f"/{REALM}/clients/{client}/optional-client-scopes"
    for scope in admin.call("GET", optional):
        admin.call("DELETE", f"{optional}/{scope['id']}")


def disable_unused_clients(admin):
    for client_id in UNUSED_CLIENTS:
        if admin.client(REALM, client_id) is None:
            continue
        put_client(
            admin,
            REALM,
            {"clientId": client_id, "enabled": False, "directAccessGrantsEnabled": False},
        )


def required(name, minimum=1):
    value = os.environ.get(name, "")
    if len(value) < minimum:
        raise SetupError(f"{name} must be set, with at least {minimum} characters")
    return value


def web_url(name):
    value = required(name).rstrip("/")
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or "*" in value:
        raise SetupError(f"{name} must be an http(s) address")
    return value


def main():
    base = web_url("KEYCLOAK_INTERNAL_URL")
    app_url = web_url("APP_URL")
    api_url = web_url("API_INTERNAL_URL")
    setup_secret = required("KEYCLOAK_SETUP_SECRET", 32)
    api_secret = required("KEYCLOAK_CLIENT_SECRET", 32)
    realm = json.loads((HERE / "realm.json").read_text("utf-8"))
    profile = json.loads((HERE / "user-profile.json").read_text("utf-8"))

    # Keycloak creates the bootstrap client only together with an empty
    # database, so a refused sign-in means that an earlier run finished.
    temporary = Admin(base, BOOTSTRAP_CLIENT, setup_secret)
    first_run = temporary.sign_in()
    if first_run:
        bootstrap(temporary, realm, setup_secret)

    admin = Admin(base, SETUP_CLIENT, setup_secret)
    if not admin.sign_in():
        raise SetupError(
            f"Keycloak does not accept {SETUP_CLIENT}. Was KEYCLOAK_SETUP_SECRET "
            'changed? See "Lost or changed setup secret" in docs/platform/keycloak.md'
        )
    apply_realm(admin, realm)
    apply_profile(admin, profile)
    apply_required_actions(admin)
    disable_unused_clients(admin)
    apply_api_client(admin, api_secret, app_url, api_url)

    if first_run:
        client = temporary.client("master", BOOTSTRAP_CLIENT)
        temporary.call("DELETE", f"/master/clients/{client['id']}")
        if temporary.sign_in():
            raise SetupError("the bootstrap client still exists")
        print("Removed the temporary bootstrap client")
    print("Keycloak settings applied")


if __name__ == "__main__":
    try:
        main()
    except (SetupError, OSError) as error:
        sys.exit(f"Keycloak setup failed: {error}")
