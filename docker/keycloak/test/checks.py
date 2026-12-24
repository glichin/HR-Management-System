"""Checks against the running test stack. Called by run.sh, one phase a time.

Requests to PUBLIC go through Caddy, like a browser's. Requests to INTERNAL go
straight to Keycloak, like the API's. Standard library only.
"""

import base64
import hashlib
import html
import http.cookiejar
import json
import os
import re
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, "/keycloak/setup")
import setup  # noqa: E402

INTERNAL = os.environ["KEYCLOAK_INTERNAL_URL"]
PUBLIC = os.environ["APP_URL"]
ADDRESS = os.environ["ADDRESS"]
CALLBACK = f"{PUBLIC}/api/auth/callback"
OIDC = "/realms/hr/protocol/openid-connect"
SPOOFED = {"X-Forwarded-For": "203.0.113.9", "X-Real-IP": "203.0.113.9"}
failed = []


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail != "" and not ok else ""))
    if not ok:
        failed.append(name)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Browser:
    """Cookies, no redirects, no certificate check (Caddy's own authority)."""

    def __init__(self, headers=None):
        self.headers = headers or {}
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.HTTPSHandler(context=ssl._create_unverified_context()),
            NoRedirect,
        )

    def fetch(self, url, form=None):
        data = urllib.parse.urlencode(form).encode() if form is not None else None
        request = urllib.request.Request(url, data=data, headers=self.headers)
        try:
            with self.opener.open(request, timeout=60) as r:
                return r.status, r.headers, r.read().decode(errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read().decode(errors="replace")


def authorize_url(**changes):
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    query = {
        "client_id": "hr-api",
        "response_type": "code",
        "scope": "openid",
        "redirect_uri": CALLBACK,
        "state": "s",
        "nonce": "n",
        "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
        "code_challenge_method": "S256",
        **changes,
    }
    query = {k: v for k, v in query.items() if v is not None}
    return f"{PUBLIC}/auth{OIDC}/auth?{urllib.parse.urlencode(query)}", verifier


def form_action(page, form_id):
    match = re.search(rf'<form[^>]*id="{form_id}"[^>]*action="([^"]+)"', page)
    return html.unescape(match[1]) if match else None


def submit_login(browser, username, password, **changes):
    url, verifier = authorize_url(**changes)
    status, _, page = browser.fetch(url)
    action = form_action(page, "kc-form-login")
    if not action:
        raise RuntimeError(f"no login form: {status} {page[:300]}")
    return *browser.fetch(action, {"username": username, "password": password}), verifier


def follow(browser, status, headers, page):
    """Follows Keycloak's redirects, but not the one back to the app."""
    while status in (302, 303) and not headers["Location"].startswith(CALLBACK):
        status, headers, page = browser.fetch(headers["Location"])
    return status, headers, page


def redirect_query(headers):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(headers.get("Location") or "").query))


def exchange(code, verifier):
    return setup.send(
        "POST",
        f"{INTERNAL}{OIDC}/token",
        form={
            "grant_type": "authorization_code",
            "client_id": "hr-api",
            "client_secret": os.environ["KEYCLOAK_CLIENT_SECRET"],
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": verifier,
        },
    )


def claims(token):
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def service_token(client_id="hr-api", secret="KEYCLOAK_CLIENT_SECRET", realm="hr"):
    status, body = setup.send(
        "POST",
        f"{INTERNAL}/realms/{realm}/protocol/openid-connect/token",
        form={
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": os.environ[secret],
        },
    )
    return status, body.get("access_token")


def admin(token, method, path, body=None):
    return setup.send(method, f"{INTERNAL}/admin/realms{path}", token=token, body=body)


def new_user(token, temporary=True):
    username, password = f"user.{secrets.token_hex(4)}", secrets.token_urlsafe(12)
    status, _ = admin(token, "POST", "/hr/users", {
        "username": username,
        "enabled": True,
        "credentials": [{"type": "password", "value": password, "temporary": temporary}],
    })
    if status != 201:
        raise RuntimeError(f"create user: {status}")
    _, found = admin(token, "GET", f"/hr/users?exact=true&username={username}")
    return found[0]["id"], username, password


# --- phases --------------------------------------------------------------------


def interrupted():
    """Cuts the first setup run off after 1, 2, 3 ... writes until one finishes."""
    real, limit, writes = setup.send, 0, 0

    class Interrupted(Exception):
        pass

    def cut(method, url, **kwargs):
        nonlocal writes
        result = real(method, url, **kwargs)
        if method != "GET" and "/admin/" in url:
            writes += 1
            if writes == limit:
                raise Interrupted
        return result

    setup.send = cut
    while True:
        limit, writes = limit + 1, 0
        try:
            setup.main()
            break
        except Interrupted:
            pass
    setup.send = real
    check(f"setup finishes after being cut off {limit - 1} times", limit > 10, limit)


def settings():
    print("--- bootstrap account")
    status, _ = service_token("hr-bootstrap", "KEYCLOAK_SETUP_SECRET", "master")
    check("bootstrap client cannot sign in", status == 401, status)

    print("--- hr-setup is limited to realm hr")
    status, token = service_token("hr-setup", "KEYCLOAK_SETUP_SECRET", "master")
    check("hr-setup can sign in", status == 200, status)
    for method, path, body in (
        ("GET", "/master/clients", None),
        ("GET", "/master/users", None),
        ("PUT", "/master", {"displayName": "x"}),
        ("POST", "", {"realm": "other"}),
    ):
        status, _ = admin(token, method, path, body)
        check(f"hr-setup: {method} {path or '/'} refused", status == 403, status)

    print("--- realm settings")
    _, realm = admin(token, "GET", "/hr")
    for key, value in {
        "registrationAllowed": False,
        "resetPasswordAllowed": False,
        "bruteForceProtected": True,
        "bruteForceStrategy": "LINEAR",
        "failureFactor": 20,
        "waitIncrementSeconds": 30,
        "maxFailureWaitSeconds": 900,
        "quickLoginCheckMilliSeconds": 0,
        "ssoSessionIdleTimeout": 604800,
        "ssoSessionMaxLifespan": 604800,
        "eventsEnabled": True,
    }.items():
        check(f"{key} is {value}", realm.get(key) == value, realm.get(key))
    check(
        "failures are remembered longer than the longest wait",
        realm["maxDeltaTimeSeconds"] > realm["maxFailureWaitSeconds"],
    )
    _, clients = admin(token, "GET", "/hr/clients")
    enabled = {c["clientId"] for c in clients if c["enabled"]}
    for client_id in setup.UNUSED_CLIENTS:
        check(f"{client_id} is off", client_id not in enabled)
    check("no client allows password grants", not [c["clientId"] for c in clients if c["directAccessGrantsEnabled"]])
    check(
        "only hr-api has a sign-in flow",
        [c["clientId"] for c in clients if c["enabled"] and not c["bearerOnly"]
         and (c["standardFlowEnabled"] or c["implicitFlowEnabled"])] == ["hr-api"],
    )
    api = next(c for c in clients if c["clientId"] == "hr-api")
    check("one redirect address", api["redirectUris"] == [CALLBACK], api["redirectUris"])
    check("hr-api has no optional scopes", api["optionalClientScopes"] == [], api["optionalClientScopes"])
    _, actions = admin(token, "GET", "/hr/authentication/required-actions")
    check(
        "only the password change is on as required action",
        [a["alias"] for a in actions if a["enabled"]] == ["UPDATE_PASSWORD"],
    )

    print("--- hr-api service account")
    _, token = service_token()
    access = claims(token)
    check(
        "token carries manage-users and view-events only",
        {k: sorted(v["roles"]) for k, v in access.get("resource_access", {}).items()}
        == {"realm-management": ["manage-users", "view-events"]}
        and not access.get("realm_access", {}).get("roles"),
        json.dumps({k: access.get(k) for k in ("resource_access", "realm_access")}),
    )
    user, username, _ = new_user(token)
    status, _ = admin(token, "GET", "/hr/events?max=1")
    check("can create users and read events", status == 200, status)
    status, _ = admin(token, "PUT", f"/hr/users/{user}", {"username": username, "enabled": False})
    check("can disable a user", status == 204, status)

    client = api["id"]
    management = next(c["id"] for c in clients if c["clientId"] == "realm-management")
    _, setup_token = service_token("hr-setup", "KEYCLOAK_SETUP_SECRET", "master")
    _, roles = admin(setup_token, "GET", f"/hr/clients/{management}/roles")
    stronger = [r for r in roles if r["name"] in ("realm-admin", "manage-realm", "manage-clients")]
    me = access["sub"]
    for method, path, body in (
        ("PUT", "/hr", {"registrationAllowed": True}),
        ("GET", "/hr/clients", None),
        ("GET", f"/hr/clients/{client}/client-secret", None),
        ("PUT", f"/hr/clients/{client}", {"directAccessGrantsEnabled": True}),
        ("POST", "/hr/clients", {"clientId": "x"}),
        ("POST", "/hr/roles", {"name": "x"}),
        ("PUT", "/hr/events/config", {"eventsEnabled": False}),
        ("PUT", "/hr/users/profile", {"attributes": []}),
        ("PUT", "/hr/authentication/required-actions/UPDATE_PASSWORD", {"enabled": False}),
        ("DELETE", "/hr", None),
        ("GET", "/master/users", None),
        ("POST", f"/hr/users/{me}/role-mappings/clients/{management}", stronger),
        ("POST", f"/hr/users/{user}/role-mappings/clients/{management}", stronger),
    ):
        status, _ = admin(token, method, path, body)
        check(f"{method} {re.sub('[0-9a-f-]{36}', '*', path)} refused", status in (401, 403), status)
    _, realm = admin(setup_token, "GET", "/hr")
    check("the refused changes had no effect", realm["registrationAllowed"] is False)


def public():
    browser = Browser()

    print("--- paths through Caddy")
    status, headers, body = browser.fetch(f"{PUBLIC}/auth/realms/hr/.well-known/openid-configuration")
    check("discovery document is served", status == 200, status)
    check("issuer is the public address", json.loads(body)["issuer"] == f"{PUBLIC}/auth/realms/hr", body[:200])
    status, internal = setup.send("GET", f"{INTERNAL}/realms/hr/.well-known/openid-configuration")
    check(
        "inside, same issuer and an internal token endpoint",
        internal["issuer"] == f"{PUBLIC}/auth/realms/hr"
        and internal["token_endpoint"] == f"{INTERNAL}{OIDC}/token",
    )
    # A leaked page would contain one of these.
    leak = re.compile(r"keycloak|realm|\"status\"|jvm_", re.I)
    for path in (
        "/auth", "/auth/", "/auth/admin", "/auth/admin/", "/auth/admin/master/console/",
        "/auth/admin/realms", "/auth/admin/realms/hr", "/auth/admin/realms/hr/users",
        "/auth/realms/master", "/auth/realms/master/.well-known/openid-configuration",
        "/auth/realms/master/protocol/openid-connect/token", "/auth/realms/hr",
        "/auth/health", "/auth/health/ready", "/auth/metrics", "/auth/js/keycloak.js",
        "/auth/realms/hr/../master", "/auth/realms/hr/../../admin/realms",
        "/auth/realms/hr/%2e%2e/master", "/auth/realms/hr/%2e%2e/%2e%2e/admin/realms",
        "/auth/realms/hr/..%2fmaster", "/auth/realms/hr/..;/master",
        "/auth/realms/hr/..;/..;/admin/realms", "/auth/resources/../admin/realms",
        "/auth/resources/%2e%2e/health", "/auth/resources/..;/admin/realms",
        "//auth/admin/realms", "/auth//admin/realms", "/AUTH/admin/realms",
    ):
        status, _, body = browser.fetch(PUBLIC + path)
        ok = status in (400, 404) or (status == 200 and body == '"stub"')
        check(f"closed: {path}", ok and not leak.search(body), f"{status} {body[:80]}")
    for path in ("/auth/realms/hr/account", "/auth/realms/hr/account/", "/auth/realms/hr/scim/v2/Users"):
        status, _, _ = browser.fetch(PUBLIC + path)
        check(f"not available: {path}", status in (401, 403, 404), status)

    print("--- password grants")
    _, token = service_token()
    _, username, password = new_user(token, temporary=False)
    for form in (
        {"client_id": "admin-cli"},
        {"client_id": "hr-api", "client_secret": os.environ["KEYCLOAK_CLIENT_SECRET"]},
    ):
        form |= {"grant_type": "password", "username": username, "password": password}
        status, _, body = browser.fetch(f"{PUBLIC}/auth{OIDC}/token", form)
        check(f"refused for {form['client_id']} with the right password",
              status in (400, 401) and "access_token" not in body, f"{status} {body}")

    print("--- sign-in rules")
    for name, changes in (("no PKCE", {"code_challenge": None, "code_challenge_method": None}),
                          ("plain PKCE", {"code_challenge": "a" * 43, "code_challenge_method": "plain"})):
        status, headers, _ = browser.fetch(authorize_url(**changes)[0])
        query = redirect_query(headers)
        check(f"{name} refused", query.get("error") == "invalid_request", f"{status} {query}")
    status, headers, _ = browser.fetch(authorize_url(redirect_uri=f"{PUBLIC}/other")[0])
    check("other redirect address refused", status == 400 and not headers.get("Location"), status)
    status, headers, _ = browser.fetch(authorize_url(scope="openid offline_access")[0])
    check("offline access refused", redirect_query(headers).get("error") == "invalid_scope", status)
    status, _, page = browser.fetch(authorize_url()[0])
    check("our theme", "/css/hr.css" in page and "HR Management" in page)
    check("no registration or reset link", "registration" not in page and "reset-credentials" not in page)
    css = re.search(r'href="([^"]+/css/hr\.css)"', page)[1]
    status, headers, body = browser.fetch(urllib.parse.urljoin(PUBLIC, css))
    check("theme CSS is served", status == 200 and "--hr-primary" in body, status)

    print("--- first sign-in with a temporary password")
    user, username, password = new_user(token)
    browser = Browser(SPOOFED)
    status, headers, page, verifier = submit_login(browser, username, password)
    status, headers, page = follow(browser, status, headers, page)
    action = form_action(page, "kc-passwd-update-form")
    check("a new password is asked for", status == 200 and action is not None, status)
    for bad in ("short77", "x" * 129, username):
        status, headers, page = browser.fetch(action, {"password-new": bad, "password-confirm": bad})
        action = form_action(page, "kc-passwd-update-form") or action
        check(f"password refused: {len(bad)} characters", status == 200 and "kc-passwd-update-form" in page, status)
    password = secrets.token_urlsafe(12)
    status, headers, page = browser.fetch(action, {"password-new": password, "password-confirm": password})
    status, headers, page = follow(browser, status, headers, page)
    code = redirect_query(headers).get("code")
    check("then back to the app with a code", code is not None, status)
    status, tokens = exchange(code, verifier)
    check("the code can be exchanged inside", status == 200, tokens)
    identity = claims(tokens["id_token"])
    check(
        "id token: issuer, audience, nonce, user, session",
        identity["iss"] == f"{PUBLIC}/auth/realms/hr" and identity["aud"] == "hr-api"
        and identity["nonce"] == "n" and identity["sub"] == user and identity.get("sid"),
    )
    check("id token has no name or email address", not {"email", "name", "given_name"} & identity.keys())
    status, headers, _ = browser.fetch(authorize_url(prompt="none")[0])
    check("single sign-on works", "code" in redirect_query(headers), redirect_query(headers))

    print("--- changing the password later")
    time.sleep(2)  # Keycloak counts whole seconds since the sign-in
    status, headers, page = browser.fetch(authorize_url(kc_action="UPDATE_PASSWORD")[0])
    status, headers, page = follow(browser, status, headers, page)
    check("the current password is asked for first", form_action(page, "kc-form-login") is not None)
    status, headers, page = browser.fetch(authorize_url(kc_action="UPDATE_PROFILE")[0])
    check("other actions are not offered", redirect_query(headers).get("kc_action_status") != "success"
          and "kc-update-profile-form" not in page, status)

    print("--- client address")
    status, _, _, _ = submit_login(Browser(SPOOFED), username, "wrong password")
    setup.send("POST", f"{INTERNAL}{OIDC}/token", form={"grant_type": "client_credentials", "client_id": "hr-api", "client_secret": "x"})
    direct = urllib.request.Request(
        f"{INTERNAL}{OIDC}/token",
        data=b"grant_type=client_credentials&client_id=direct-probe&client_secret=x",
        headers=SPOOFED,
    )
    try:
        urllib.request.urlopen(direct, timeout=30)
    except urllib.error.HTTPError:
        pass
    _, events = admin(token, "GET", "/hr/events?max=200")
    mine = [e for e in events if e.get("userId") == user]
    kinds = {e["type"] for e in mine}
    check("sign-in, failure and password change are stored",
          {"LOGIN", "LOGIN_ERROR", "UPDATE_PASSWORD"} <= kinds or {"LOGIN", "LOGIN_ERROR", "UPDATE_CREDENTIAL"} <= kinds, kinds)
    seen = {e["ipAddress"] for e in mine if e["type"] in ("LOGIN", "LOGIN_ERROR")}
    check("they have the real address, not the spoofed one", seen == {ADDRESS}, seen)
    check("no event has the spoofed address", all(e.get("ipAddress") != "203.0.113.9" for e in events))

    print("--- sign-out")
    query = urllib.parse.urlencode({"id_token_hint": tokens["id_token"], "post_logout_redirect_uri": f"{PUBLIC}/login"})
    status, headers, page = browser.fetch(f"{PUBLIC}/auth{OIDC}/logout?{query}")
    check("ends at /login", status == 302 and headers["Location"].startswith(f"{PUBLIC}/login"), f"{status} {headers.get('Location')}")
    told = []
    for _ in range(20):
        with urllib.request.urlopen("http://api:8000/received", timeout=10) as r:
            posts = [x["body"] for x in json.load(r) if x["path"] == "/api/auth/backchannel-logout"]
        told = [claims(urllib.parse.parse_qs(body)["logout_token"][0]).get("sid") for body in posts]
        if identity["sid"] in told:
            break
        time.sleep(0.5)
    check("the API is told, with the session id", identity["sid"] in told, told)

    print("--- lockout")
    _, username, password = new_user(token, temporary=False)

    def attempt(value):
        # Straight to Keycloak: the per-IP limit is not the subject here.
        b = Browser()
        page = b.fetch(authorize_url()[0])[2]
        action = form_action(page, "kc-form-login").replace(f"{PUBLIC}/auth", INTERNAL)
        cookies = "; ".join(f"{c.name}={c.value}" for h in b.opener.handlers
                            if isinstance(h, urllib.request.HTTPCookieProcessor) for c in h.cookiejar)
        inside = Browser({"Cookie": cookies, "X-Forwarded-Proto": "https"})
        return inside.fetch(action, {"username": username, "password": value})[0]

    for _ in range(19):
        attempt("wrong password")
    check("19 fast failures do not lock", attempt(password) == 302)
    for _ in range(20):
        attempt("wrong password")
    check("20 failures lock", attempt(password) == 200)


def drift():
    """Loosens settings by hand, for the next setup run to put right."""
    _, token = service_token("hr-setup", "KEYCLOAK_SETUP_SECRET", "master")
    admin(token, "PUT", "/hr", {"registrationAllowed": True, "bruteForceProtected": False, "quickLoginCheckMilliSeconds": 1000})
    _, clients = admin(token, "GET", "/hr/clients")
    ids = {c["clientId"]: c["id"] for c in clients}
    for client_id in ("admin-cli", "hr-api"):
        client = next(c for c in clients if c["clientId"] == client_id)
        client.update(enabled=True, directAccessGrantsEnabled=True, redirectUris=["*"])
        admin(token, "PUT", f"/hr/clients/{client['id']}", client)
    _, user = admin(token, "GET", f"/hr/clients/{ids['hr-api']}/service-account-user")
    path = f"/hr/users/{user['id']}/role-mappings/clients/{ids['realm-management']}"
    _, roles = admin(token, "GET", f"/hr/clients/{ids['realm-management']}/roles")
    status, _ = admin(token, "POST", path, [r for r in roles if r["name"] == "manage-clients"])
    _, realm = admin(token, "GET", "/hr")
    check("settings are loosened", realm["registrationAllowed"] and status == 204, status)


def limit():
    print("--- per-IP limit")
    allowed = int(os.environ["KEYCLOAK_RATE_LIMIT"])
    url = f"{PUBLIC}/auth{OIDC}/token"

    def post(i, target=url):
        spoofed = Browser({"X-Forwarded-For": f"203.0.113.{i}"})
        return spoofed.fetch(target, {"grant_type": "password", "username": f"u{i}", "client_id": "admin-cli"})[0]

    time.sleep(61)  # earlier phases used the same allowance
    results = [post(i) for i in range(allowed + 5)]
    check(f"{allowed} attempts pass, then 429", 429 not in results[:allowed] and set(results[allowed:]) == {429}, results)
    check("the login form is limited too", post(1, f"{PUBLIC}/auth/realms/hr/login-actions/authenticate") == 429)
    check("path tricks do not help", post(1, f"{PUBLIC}/auth/realms/hr/%6Cogin-actions;x/authenticate") == 429
          and post(1, f"{PUBLIC}//auth//realms/hr/protocol/openid-connect/token") in (429, 404))
    check("pages still load", Browser().fetch(authorize_url()[0])[0] == 200)


def unlimited():
    status, _, _ = Browser().fetch(f"{PUBLIC}/auth{OIDC}/token", {"grant_type": "password", "client_id": "admin-cli"})
    check("another address is not limited", status in (400, 401), status)


for phase in sys.argv[1:]:
    globals()[phase]()
print(f"\n{len(failed)} check(s) failed" if failed else "\nAll checks passed")
sys.exit(1 if failed else 0)
