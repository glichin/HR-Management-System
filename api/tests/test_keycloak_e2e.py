"""Sign-in and accounts against a real Keycloak (tests/keycloak/run.sh), with the
realm of a real installation.

Runs only when KEYCLOAK_E2E is set, as in CI. The API runs here with its worker,
on the port where Keycloak sends its back-channel logout. These tests really
commit, to the database of the `committed` fixture, and leave their users behind.
"""

import html
import os
import re
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from threading import Thread
from typing import Any

import httpx2
import pytest
import uvicorn
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.engine import URL

from hr_api.app import create_app
from hr_api.create_admin import NewAdmin, create_hr_admin
from hr_api.db import Database
from hr_api.identity.accounts import Accounts
from hr_api.identity.keycloak_admin import KeycloakAdmin
from hr_api.identity.user_import import import_users
from hr_api.models import AuditLog, BetterAuthAccount, IdentityJob, Role, User
from hr_api.settings import KeycloakConfig, Settings
from hr_api.sign_in.flow import REAUTHENTICATE_COOKIE, SESSION_COOKIE
from tests.support import add_employee, add_user, retire_logins

pytestmark = pytest.mark.skipif("KEYCLOAK_E2E" not in os.environ, reason="KEYCLOAK_E2E is not set")

API_PORT = int(os.environ.get("E2E_API_PORT", "8000"))
KEYCLOAK_PORT = int(os.environ.get("KEYCLOAK_PORT", "8080"))
APP = f"http://localhost:{API_PORT}"
KEYCLOAK = f"http://localhost:{KEYCLOAK_PORT}/auth"
CONFIG = KeycloakConfig(
    public_url=KEYCLOAK,
    # Not the issuer's address, as in production.
    internal_url=f"http://127.0.0.1:{KEYCLOAK_PORT}/auth",
    client_id="hr-api",
    client_secret=SecretStr("test-only-client-secret-0123456789"),
    app_url=APP,
)
SETUP_SECRET = "test-only-setup-secret-0123456789abc"
PASSWORD = "a first password"
NEW_PASSWORD = "a second password"
# PASSWORD, hashed by v1.0.x (web/src/auth/password.ts).
V1_HASH = (
    "$argon2id$v=19$m=19456,t=2,p=1"
    "$Fyn3DGO+zIFfz6XrszZOZA$GTSMaOQW40lzre5D6zDSrrND0YOhWhvzOCvwUdPc/9s"
)


@dataclass
class Browser:
    """Keeps cookies as a browser does on localhost, Secure ones included."""

    cookies: dict[str, str] = field(default_factory=dict)

    def request(self, method: str, url: str, **options: Any) -> httpx2.Response:
        headers = options.pop("headers", {})
        headers["cookie"] = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        response = httpx2.request(method, url, headers=headers, timeout=30, **options)
        for cookie in response.headers.get_list("set-cookie"):
            name, value = cookie.split(";")[0].split("=", 1)
            if "max-age=0" in cookie.lower():
                self.cookies.pop(name, None)
            else:
                self.cookies[name] = value
        return response

    def follow(self, response: httpx2.Response) -> httpx2.Response:
        while response.is_redirect:
            response = self.request("GET", str(response.url.join(response.headers["location"])))
        return response

    def open(self, path: str) -> httpx2.Response:
        return self.follow(self.request("GET", APP + path))

    def submit(self, page: httpx2.Response, **fields: str) -> httpx2.Response:
        action = re.search(r'<form[^>]*\saction="([^"]+)"', page.text)
        assert action, page.text
        url = str(page.url.join(html.unescape(action[1])))
        return self.follow(self.request("POST", url, data=fields))

    def me(self) -> httpx2.Response:
        return self.request("GET", f"{APP}/api/auth/me")


def asks_for_password(page: httpx2.Response) -> bool:
    return str(page.url).startswith(KEYCLOAK) and 'id="kc-form-login"' in page.text


def asks_for_new_password(page: httpx2.Response) -> bool:
    return str(page.url).startswith(KEYCLOAK) and 'name="password-new"' in page.text


@dataclass(frozen=True)
class Api:
    app: Any
    database: Database
    accounts: Accounts

    @property
    def keycloak(self) -> KeycloakAdmin:
        return self.accounts.keycloak

    def user(self, username: str) -> User:
        with self.database.transaction() as tx:
            return tx.scalars(select(User).where(User.username == username)).one()

    def keycloak_id(self, username: str) -> str:
        user = self.keycloak.find_user(username)
        assert user is not None
        return user.id


def new_username() -> str:
    return f"e2e{uuid.uuid4().hex[:12]}"


def eventually(check: Callable[[], bool], seconds: int = 30) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.2)


@pytest.fixture(scope="module")
def api(settings: Settings, committed_url: URL | None) -> Iterator[Api]:
    assert committed_url is not None
    before = Database(committed_url)
    retire_logins(before)
    before.close()
    app = create_app(
        settings.model_copy(
            update={
                "database_url": SecretStr(
                    committed_url.set(drivername="postgresql").render_as_string(hide_password=False)
                ),
                "keycloak_public_url": CONFIG.public_url,
                "keycloak_internal_url": CONFIG.internal_url,
                "keycloak_client_secret": CONFIG.client_secret,
                "better_auth_url": APP,
            }
        ),
        identity_worker=True,
    )
    config = uvicorn.Config(app, host="0.0.0.0", port=API_PORT, log_config=None, ws="none")  # noqa: S104
    server = uvicorn.Server(config)
    thread = Thread(target=server.run)
    thread.start()
    while not server.started:
        assert thread.is_alive()
        time.sleep(0.05)
    yield Api(app, app.state.database, app.state.accounts)
    server.should_exit = True
    thread.join()


@pytest.fixture(scope="module")
def hr(api: Api) -> Browser:
    """An HR admin made by create-admin, signed in."""
    username = new_username()
    admin = NewAdmin(username=username, first_name="Hr", last_name="Admin", email=None)
    result = create_hr_admin(api.database, api.accounts, admin, PASSWORD, temporary=False)
    assert result.ready
    return signed_in_browser(username)


@pytest.fixture
def login(api: Api) -> str:
    """An imported login of v1.0.x. Returns its username, the password is PASSWORD."""
    return add_v1_login(api)


def add_v1_login(api: Api, **columns: Any) -> str:
    username = new_username()
    with api.database.transaction() as tx:
        user_id = add_user(tx, Role.EMPLOYEE, username=username, **columns)
        tx.flush()
        tx.add(
            BetterAuthAccount(
                id=f"account-{user_id}",
                account_id=user_id,
                provider_id="credential",
                user_id=user_id,
                password=V1_HASH,
            )
        )
    assert import_users(api.database, api.keycloak).created == 1
    return username


def sign_in(username: str, password: str) -> tuple[Browser, httpx2.Response]:
    browser = Browser()
    page = browser.open("/api/auth/login?returnTo=/done")
    assert asks_for_password(page)
    return browser, browser.submit(page, username=username, password=password)


def signed_in_browser(username: str, password: str = PASSWORD) -> Browser:
    browser, page = sign_in(username, password)
    assert str(page.url) == f"{APP}/done"
    assert browser.me().status_code == 200
    return browser


def choose_password(browser: Browser, page: httpx2.Response, password: str) -> httpx2.Response:
    assert asks_for_new_password(page)
    return browser.submit(page, **{"password-new": password, "password-confirm": password})


def hr_posts(hr: Browser, path: str, body: Any = None) -> Any:
    response = hr.request("POST", f"{APP}/api/employees{path}", json=body, headers={"origin": APP})
    assert response.is_success, response.text
    return response.json()


@pytest.fixture
def one_second_tokens() -> Iterator[None]:
    with httpx2.Client(base_url=KEYCLOAK) as client:
        token = client.post(
            "/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "client_credentials",
                "client_id": "hr-setup",
                "client_secret": SETUP_SECRET,
            },
        ).raise_for_status()
        client.headers["authorization"] = f"Bearer {token.json()['access_token']}"

        def set_lifespan(seconds: int) -> None:
            body = {"accessTokenLifespan": seconds}
            client.put("/admin/realms/hr", json=body).raise_for_status()

        set_lifespan(1)
        yield
        set_lifespan(300)


@pytest.mark.usefixtures("one_second_tokens")
def test_sign_in_and_out(api: Api, login: str) -> None:
    browser, page = sign_in(login, "wrong")
    assert asks_for_password(page)
    assert browser.me().status_code == 401
    page = browser.submit(page, username=login, password=PASSWORD)
    assert str(page.url) == f"{APP}/done"
    assert browser.me().status_code == 200

    # Keycloak's own session signs in again without a password.
    first = browser.cookies[SESSION_COOKIE]
    assert str(browser.open("/api/auth/login?returnTo=/again").url) == f"{APP}/again"
    assert browser.cookies[SESSION_COOKIE] != first

    # The ID token has expired by now. Keycloak still accepts it for sign-out.
    time.sleep(2)
    response = browser.request("POST", f"{APP}/api/auth/logout", headers={"origin": APP})
    assert response.headers["location"] == f"{APP}/login"
    assert REAUTHENTICATE_COOKIE not in browser.cookies
    assert browser.me().status_code == 401
    assert api.keycloak.list_sessions(api.keycloak_id(login)) == []
    assert asks_for_password(browser.open("/api/auth/login"))


def test_back_channel_logout(api: Api, login: str) -> None:
    browser = signed_in_browser(login)
    api.keycloak.end_sessions(api.keycloak_id(login))
    eventually(lambda: browser.me().status_code == 401)


def test_a_user_only_keycloak_knows(api: Api) -> None:
    username = new_username()
    user_id = api.keycloak.create_user(username)
    assert user_id is not None
    api.keycloak.set_password(user_id, PASSWORD, temporary=False)
    browser, page = sign_in(username, PASSWORD)
    assert str(page.url) == f"{APP}/login?error=not_allowed"
    assert browser.me().status_code == 401
    # Keycloak's session is gone as well, so another login can be tried.
    assert asks_for_password(browser.open("/api/auth/login"))


def test_the_import_keeps_later_passwords(api: Api) -> None:
    login = add_v1_login(api, must_change_password=True)
    browser, page = sign_in(login, PASSWORD)
    page = choose_password(browser, page, NEW_PASSWORD)
    assert str(page.url) == f"{APP}/done"
    # users.must_change_password is still set and locks nobody out.
    assert browser.me().status_code == 200
    # Even if the link was lost, e.g. with a restored database.
    with api.database.transaction() as tx:
        tx.get_one(User, api.user(login).id).keycloak_user_id = None
    assert import_users(api.database, api.keycloak).linked == 1
    assert asks_for_password(sign_in(login, PASSWORD)[1])
    signed_in_browser(login, NEW_PASSWORD)


def test_a_disabled_login_is_imported_disabled(api: Api) -> None:
    login = add_v1_login(api, terminated=True)
    user = api.keycloak.find_user(login)
    assert user is not None
    assert not user.enabled
    assert asks_for_password(sign_in(login, PASSWORD)[1])


def test_changing_the_password_ends_the_other_sessions(api: Api, login: str) -> None:
    other, browser = signed_in_browser(login), signed_in_browser(login)
    # Keycloak keeps whole seconds of a session's start.
    time.sleep(1)
    before = int(time.time() * 1000)
    page = browser.open("/api/auth/change-password?returnTo=/changed")
    # Seconds after signing in, the current password is asked for all the same.
    assert asks_for_password(page)
    page = browser.submit(page, username=login, password=PASSWORD)
    page = choose_password(browser, page, NEW_PASSWORD)
    assert str(page.url) == f"{APP}/changed"

    eventually(lambda: other.me().status_code == 401)
    assert browser.me().status_code == 200
    assert asks_for_password(other.open("/api/auth/login"))
    signed_in_browser(login, NEW_PASSWORD)
    user = api.user(login)
    with api.database.transaction() as tx:
        [entry] = tx.scalars(select(AuditLog).where(AuditLog.target_id == user.id))
    assert entry.actor_user_id == user.id
    assert set(entry.changes) == {"password"}

    def changes(since: int) -> list[str]:
        return [change.user_id for change in api.keycloak.password_changes(since)]

    assert changes(before).count(user.keycloak_user_id or "") == 1
    assert changes(int(time.time() * 1000) + 60_000) == []


def test_create_reset_and_terminate(api: Api, hr: Browser) -> None:
    username = new_username()
    options = hr.request("GET", f"{APP}/api/employees/form-options").json()
    assert options["countries"]
    employee = hire(api, username)
    credentials = hr_posts(hr, f"/{employee}/login", {"username": username})["credentials"]
    browser, page = sign_in(username, credentials["temporaryPassword"])
    assert browser.me().status_code == 401
    page = choose_password(browser, page, NEW_PASSWORD)
    assert browser.me().status_code == 200

    credentials = hr_posts(hr, f"/{employee}/reset-password")["credentials"]
    assert browser.me().status_code == 401
    assert asks_for_password(browser.open("/api/auth/login"))
    assert asks_for_password(sign_in(username, NEW_PASSWORD)[1])
    browser, page = sign_in(username, credentials["temporaryPassword"])
    choose_password(browser, page, PASSWORD)
    assert browser.me().status_code == 200

    hr_posts(hr, f"/{employee}/terminate")
    assert browser.me().status_code == 401
    assert asks_for_password(sign_in(username, PASSWORD)[1])
    user = api.keycloak.find_user(username)
    assert user is not None
    assert not user.enabled


def hire(api: Api, name: str) -> int:
    with api.database.transaction() as tx:
        return add_employee(tx, first_name=name).id


def test_the_worker_finishes_what_an_outage_stopped(api: Api, hr: Browser, login: str) -> None:
    """The requests cannot reach Keycloak. The worker still can, a few seconds later."""
    browser = signed_in_browser(login)
    employee, pending = api.user(login).employee_id, new_username()
    unreachable = KeycloakConfig(
        public_url=CONFIG.public_url,
        internal_url="http://127.0.0.1:9/auth",
        client_id=CONFIG.client_id,
        client_secret=CONFIG.client_secret,
        app_url=CONFIG.app_url,
    )
    api.app.state.accounts = Accounts(api.database, KeycloakAdmin(unreachable))
    try:
        hr_posts(hr, f"/{employee}/terminate")
        created = hr_posts(hr, f"/{hire(api, pending)}/login", {"username": pending})
    finally:
        api.app.state.accounts = api.accounts
    # Our database decides at once.
    assert browser.me().status_code == 401
    assert created["credentials"] is None

    ids = [api.user(name).id for name in (login, pending)]

    def done() -> bool:
        with api.database.transaction() as tx:
            open_jobs = select(IdentityJob.id).where(
                IdentityJob.user_id.in_(ids), IdentityJob.completed_at.is_(None)
            )
            return tx.scalar(open_jobs) is None

    eventually(done)
    user = api.keycloak.find_user(login)
    assert user is not None
    assert not user.enabled
    assert api.user(pending).keycloak_user_id == api.keycloak_id(pending)
    # HR resets it, as the page tells them to.
    employee = api.user(pending).employee_id
    credentials = hr_posts(hr, f"/{employee}/reset-password")["credentials"]
    assert asks_for_new_password(sign_in(pending, credentials["temporaryPassword"])[1])
