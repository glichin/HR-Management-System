"""The whole flow against a real Keycloak (tests/keycloak/run.sh).

Runs only when KEYCLOAK_E2E is set, as in CI. The API listens on port 8000,
where Keycloak sends its back-channel logout. These tests really commit and
remove their users afterwards.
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
from sqlalchemy import delete, select

from hr_api.app import create_app
from hr_api.db import Database
from hr_api.models import Employee, Role, User
from hr_api.settings import Settings
from hr_api.sign_in.flow import ASK_PASSWORD_COOKIE, SESSION_COOKIE
from tests.support import add_user

pytestmark = pytest.mark.skipif("KEYCLOAK_E2E" not in os.environ, reason="KEYCLOAK_E2E is not set")

APP = "http://localhost:8000"
KEYCLOAK = "http://localhost:8080/auth"
ADMIN = f"{KEYCLOAK}/admin/realms/hr"
PASSWORD = "a first password"  # noqa: S105
NEW_PASSWORD = "a second password"  # noqa: S105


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


@pytest.fixture(scope="module")
def database(settings: Settings) -> Iterator[Database]:
    """The running API's database."""
    app = create_app(
        settings.model_copy(
            update={
                "keycloak_public_url": KEYCLOAK,
                # Not the issuer's address, as in production.
                "keycloak_internal_url": "http://127.0.0.1:8080/auth",
                "keycloak_client_secret": SecretStr("test-only-client-secret-0123456789"),
                "better_auth_url": APP,
            }
        )
    )
    config = uvicorn.Config(app, host="0.0.0.0", port=8000, log_config=None, ws="none")  # noqa: S104
    server = uvicorn.Server(config)
    thread = Thread(target=server.run)
    thread.start()
    while not server.started:
        assert thread.is_alive()
        time.sleep(0.05)
    yield app.state.database
    server.should_exit = True
    thread.join()


@pytest.fixture(scope="module")
def admin() -> Iterator[httpx2.Client]:
    response = httpx2.post(
        f"{KEYCLOAK}/realms/master/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": "admin",
            "password": "test-only",
        },
    )
    token = response.raise_for_status().json()["access_token"]
    with httpx2.Client(headers={"authorization": f"Bearer {token}"}) as client:
        yield client


@dataclass(frozen=True)
class Login:
    keycloak_id: str
    username: str


@pytest.fixture
def add_login(database: Database, admin: httpx2.Client) -> Iterator[Callable[..., Login]]:
    created: list[str] = []

    def add(*, known: bool = True, temporary: bool = False) -> Login:
        """Only a username, as ADR-0013 section 4 wants it."""
        username = f"e2e{uuid.uuid4().hex[:12]}"
        credential = {"type": "password", "value": PASSWORD, "temporary": temporary}
        response = admin.post(
            f"{ADMIN}/users",
            json={"username": username, "enabled": True, "credentials": [credential]},
        )
        keycloak_id = response.raise_for_status().headers["location"].rsplit("/", 1)[1]
        if known:
            with database.transaction() as tx:
                created.append(
                    add_user(
                        tx,
                        Role.EMPLOYEE,
                        keycloak_user_id=keycloak_id,
                        must_change_password=temporary,
                    )
                )
        return Login(keycloak_id, username)

    yield add
    with database.transaction() as tx:
        employees = list(tx.scalars(select(User.employee_id).where(User.id.in_(created))))
        tx.execute(delete(User).where(User.id.in_(created)))
        tx.execute(delete(Employee).where(Employee.id.in_(employees)))


def signed_in_browser(login: Login) -> Browser:
    browser = Browser()
    page = browser.open("/api/auth/login?returnTo=/done")
    assert asks_for_password(page)
    page = browser.submit(page, username=login.username, password=PASSWORD)
    assert str(page.url) == f"{APP}/done"
    return browser


def test_sign_in_and_out(admin: httpx2.Client, add_login: Callable[..., Login]) -> None:
    login = add_login()
    browser = Browser()
    page = browser.open("/api/auth/login?returnTo=/done")
    page = browser.submit(page, username=login.username, password="wrong")  # noqa: S106
    assert asks_for_password(page)
    assert browser.me().status_code == 401
    page = browser.submit(page, username=login.username, password=PASSWORD)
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
    assert ASK_PASSWORD_COOKIE not in browser.cookies
    assert browser.me().status_code == 401
    assert admin.get(f"{ADMIN}/users/{login.keycloak_id}/sessions").json() == []
    assert asks_for_password(browser.open("/api/auth/login"))


def test_back_channel_logout(admin: httpx2.Client, add_login: Callable[..., Login]) -> None:
    login = add_login()
    browser = signed_in_browser(login)
    assert browser.me().status_code == 200
    admin.post(f"{ADMIN}/users/{login.keycloak_id}/logout").raise_for_status()
    deadline = time.monotonic() + 10
    while browser.me().status_code != 401:
        assert time.monotonic() < deadline
        time.sleep(0.2)


def test_a_temporary_password_must_be_changed_first(add_login: Callable[..., Login]) -> None:
    login = add_login(temporary=True)
    browser = Browser()
    page = browser.open("/api/auth/login?returnTo=/done")
    page = browser.submit(page, username=login.username, password=PASSWORD)
    assert asks_for_new_password(page)
    assert browser.me().status_code == 401
    page = browser.submit(page, **{"password-new": NEW_PASSWORD, "password-confirm": NEW_PASSWORD})
    assert str(page.url) == f"{APP}/done"
    # users.must_change_password is still set and locks nobody out.
    assert browser.me().status_code == 200


def test_change_password(add_login: Callable[..., Login]) -> None:
    login = add_login()
    browser = signed_in_browser(login)
    page = browser.open("/api/auth/change-password?returnTo=/changed")
    # Seconds after signing in, the current password is asked for all the same.
    assert asks_for_password(page)
    page = browser.submit(page, username=login.username, password=PASSWORD)
    assert asks_for_new_password(page)
    page = browser.submit(page, **{"password-new": NEW_PASSWORD, "password-confirm": NEW_PASSWORD})
    assert str(page.url) == f"{APP}/changed"
    assert browser.me().status_code == 200

    other = Browser()
    page = other.open("/api/auth/login")
    page = other.submit(page, username=login.username, password=PASSWORD)
    assert asks_for_password(page)
    page = other.submit(page, username=login.username, password=NEW_PASSWORD)
    assert other.me().status_code == 200


def test_a_user_only_keycloak_knows(add_login: Callable[..., Login]) -> None:
    login = add_login(known=False)
    browser = Browser()
    page = browser.open("/api/auth/login")
    page = browser.submit(page, username=login.username, password=PASSWORD)
    assert str(page.url) == f"{APP}/login?error=not_allowed"
    assert browser.me().status_code == 401
    # Keycloak's session is gone as well, so another login can be tried.
    assert asks_for_password(browser.open("/api/auth/login"))
