"""Sign-in and sign-out against a fake Keycloak."""

import hashlib
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from hr_api.auth import SignedIn
from hr_api.db import Database
from hr_api.errors import install_error_handling
from hr_api.models import AppSession, Employee, EmploymentStatus, LoginState, Role, User
from hr_api.sign_in.flow import REAUTHENTICATE_COOKIE, SESSION_COOKIE, SignIn, safe_return_path
from hr_api.sign_in.keycloak import KeycloakClient
from hr_api.sign_in.service import CookieSessionProvider
from tests.fake_keycloak import ISSUER, FakeKeycloak, new_key
from tests.support import APP_URL, KEYCLOAK_CONFIG, NOW, add_user

ORIGIN = {"origin": APP_URL}
FAILED = f"{APP_URL}/login?error=failed"
NOT_ALLOWED = f"{APP_URL}/login?error=not_allowed"
UNAVAILABLE = f"{APP_URL}/login?error=unavailable"


@pytest.fixture
def keycloak() -> FakeKeycloak:
    return FakeKeycloak()


@pytest.fixture
def browser(app: FastAPI, database: Database, keycloak: FakeKeycloak) -> Iterator[TestClient]:
    """A browser in front of the app, with the real session provider."""
    client = KeycloakClient(KEYCLOAK_CONFIG, httpx2.MockTransport(keycloak.handle))
    # By hand: monkeypatch cannot restore attributes of Starlette's State.
    before = app.state.sign_in, app.state.session_provider
    app.state.sign_in = SignIn(KEYCLOAK_CONFIG, client)
    app.state.session_provider = CookieSessionProvider(database, APP_URL)
    # Not a context manager: its shutdown would close the shared database.
    yield TestClient(app, base_url=APP_URL, follow_redirects=False)
    app.state.sign_in, app.state.session_provider = before


@pytest.fixture
def add_login(database: Database) -> Callable[..., str]:
    """A login that Keycloak knows. Returns the Keycloak user id."""

    def add(**columns: Any) -> str:
        keycloak_id = str(uuid.uuid4())
        with database.transaction() as tx:
            add_user(tx, Role.EMPLOYEE, keycloak_user_id=keycloak_id, **columns)
        return keycloak_id

    return add


def start(browser: TestClient, path: str = "/api/auth/login") -> str:
    response = browser.get(path)
    assert response.status_code == 303
    return str(response.headers["location"])


def sign_in(browser: TestClient, keycloak: FakeKeycloak, user: str) -> httpx2.Response:
    return browser.get(keycloak.authorize(start(browser), user))


def me(browser: TestClient) -> int:
    return browser.get("/api/auth/me").status_code


def session_count(database: Database) -> int:
    with database.transaction() as tx:
        return tx.scalar(select(func.count()).select_from(AppSession)) or 0


def test_sign_in(
    browser: TestClient,
    keycloak: FakeKeycloak,
    database: Database,
    add_login: Callable[..., str],
) -> None:
    user = add_login()
    callback = keycloak.authorize(start(browser, "/api/auth/login?returnTo=/leave?page=2"), user)
    response = browser.get(callback)
    assert response.status_code == 303
    assert response.headers["location"] == f"{APP_URL}/leave?page=2"
    assert response.headers["cache-control"] == "no-store"

    cookie = next(
        value
        for value in response.headers.get_list("set-cookie")
        if value.startswith(f"{SESSION_COOKIE}=")
    )
    attributes = {part.strip().lower() for part in cookie.split(";")[1:]}
    assert {"httponly", "secure", "samesite=lax", "path=/", "max-age=604800"} <= attributes

    token = browser.cookies[SESSION_COOKIE]
    with database.transaction() as tx:
        session = tx.scalars(select(AppSession)).one()
    assert session.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert session.expires_at - session.created_at == timedelta(days=7)
    # A JWT starts with "eyJ". Neither the browser nor the database sees one.
    assert not session.id_token.startswith("eyJ")
    seen_by_browser = str(response.headers) + response.text + str(dict(browser.cookies))
    assert "eyJ" not in seen_by_browser
    assert "secret-access" not in seen_by_browser

    body = browser.get("/api/auth/me").json()
    with database.transaction() as tx:
        row = tx.scalars(select(User).where(User.keycloak_user_id == user)).one()
    assert body == {
        "userId": row.id,
        "employeeId": row.employee_id,
        "username": row.username,
        "displayName": "Test Person",
        "role": "EMPLOYEE",
    }


def test_the_attempt_cookie_reveals_nothing(browser: TestClient) -> None:
    request = dict(parse_qsl(urlsplit(start(browser)).query))
    [cookie] = dict(browser.cookies).values()
    assert request["state"] not in cookie
    assert request["nonce"] not in cookie


@pytest.mark.parametrize("query", ["", "?code=abc", "?code=abc&state=", "?code=abc&state=forged"])
def test_missing_or_forged_state(browser: TestClient, query: str) -> None:
    start(browser)
    response = browser.get(f"/api/auth/callback{query}")
    assert response.headers["location"] == FAILED
    assert SESSION_COOKIE not in browser.cookies


def test_state_of_another_browser(
    app: FastAPI, browser: TestClient, keycloak: FakeKeycloak, add_login: Callable[..., str]
) -> None:
    """Login CSRF: the victim opens the attacker's callback address."""
    callback = keycloak.authorize(start(browser), add_login())
    victim = TestClient(app, base_url=APP_URL, follow_redirects=False)
    start(victim)
    assert victim.get(callback).headers["location"] == FAILED
    assert SESSION_COOKIE not in victim.cookies


def test_a_callback_works_once(
    browser: TestClient, keycloak: FakeKeycloak, add_login: Callable[..., str]
) -> None:
    callback = keycloak.authorize(start(browser), add_login())
    attempt = dict(browser.cookies)
    assert browser.get(callback).headers["location"] == f"{APP_URL}/"
    # The state is gone from the browser.
    assert browser.get(callback).headers["location"] == FAILED
    # With the state restored, Keycloak refuses the used code.
    for name, value in attempt.items():
        browser.cookies.set(name, value)
    assert browser.get(callback).headers["location"] == FAILED


def test_an_attempt_expires(
    browser: TestClient,
    keycloak: FakeKeycloak,
    add_login: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    callback = keycloak.authorize(start(browser), add_login())
    # Without the browser's help: the cookie is still sent, but too old for us.
    monkeypatch.setattr("hr_api.sign_in.flow.ATTEMPT_SECONDS", -1)
    assert browser.get(callback).headers["location"] == FAILED


def test_an_error_from_keycloak(browser: TestClient) -> None:
    state = dict(parse_qsl(urlsplit(start(browser)).query))["state"]
    response = browser.get(f"/api/auth/callback?state={state}&error=access_denied")
    assert response.headers["location"] == FAILED


def test_another_issuer_in_the_callback(
    browser: TestClient, keycloak: FakeKeycloak, add_login: Callable[..., str]
) -> None:
    callback = keycloak.authorize(start(browser), add_login())
    response = browser.get(callback.replace(ISSUER, "https://evil.test/realms/hr"))
    assert response.headers["location"] == FAILED


@pytest.mark.parametrize(
    "claims",
    [
        pytest.param({"nonce": "other"}, id="wrong nonce"),
        pytest.param({"nonce": None}, id="no nonce"),
        pytest.param({"iss": "https://evil.test/realms/hr"}, id="wrong issuer"),
        pytest.param({"iss": None}, id="no issuer"),
        pytest.param({"aud": "other-client"}, id="wrong audience"),
        pytest.param({"aud": ["hr-api", "other"], "azp": "other"}, id="issued to another client"),
        pytest.param({"exp": 1_700_000_000}, id="expired"),
        pytest.param({"exp": None}, id="no expiry"),
        pytest.param({"sub": None}, id="no user"),
        pytest.param({"sid": None}, id="no session id"),
    ],
)
def test_an_invalid_id_token(
    browser: TestClient,
    keycloak: FakeKeycloak,
    database: Database,
    add_login: Callable[..., str],
    claims: dict[str, Any],
) -> None:
    keycloak.claims = claims
    assert sign_in(browser, keycloak, add_login()).headers["location"] == FAILED
    assert session_count(database) == 0


@pytest.mark.parametrize("kid", ["one", "unknown"])
def test_a_wrong_signature(
    browser: TestClient, keycloak: FakeKeycloak, add_login: Callable[..., str], kid: str
) -> None:
    keycloak.signing_key = new_key(kid)
    assert sign_in(browser, keycloak, add_login()).headers["location"] == FAILED


def test_new_signing_keys_are_fetched_but_not_on_every_unknown_id(
    browser: TestClient,
    keycloak: FakeKeycloak,
    add_login: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = add_login()
    sign_in(browser, keycloak, user)
    keycloak.key = new_key("two")
    assert sign_in(browser, keycloak, user).headers["location"] == FAILED
    assert keycloak.keys_served == 1
    later = time.monotonic() + 61
    monkeypatch.setattr("hr_api.sign_in.keycloak.time.monotonic", lambda: later)
    assert sign_in(browser, keycloak, user).headers["location"] == f"{APP_URL}/"
    assert keycloak.keys_served == 2


@pytest.mark.parametrize(
    "path",
    [
        "https://evil.test/",
        "//evil.test/",
        "/\\evil.test/",
        "/a\\b",
        "javascript:alert(1)",
        "dashboard",
        "",
        "/a\r\nSet-Cookie: x=y",
        "/\t/evil.test",
        "/login",
        "/login?error=failed",
        "/api/auth/login",
        "/auth/realms/hr",
        "/" + "a" * 1000,
    ],
)
def test_no_open_redirect(path: str) -> None:
    assert safe_return_path(path) == "/"


@pytest.mark.parametrize("path", ["/dashboard", "/leave?a=1&b=//x", "/loginx", "/employees/1#top"])
def test_pages_of_the_app_are_kept(path: str) -> None:
    assert safe_return_path(path) == path


def test_a_refused_return_path_leads_to_the_start_page(
    browser: TestClient, keycloak: FakeKeycloak, add_login: Callable[..., str]
) -> None:
    location = start(browser, "/api/auth/login?returnTo=https://evil.test/")
    assert "evil" not in location
    response = browser.get(keycloak.authorize(location, add_login()))
    assert response.headers["location"] == f"{APP_URL}/"


@pytest.mark.parametrize(
    "columns",
    [
        pytest.param({"login_state": LoginState.PENDING}, id="pending"),
        pytest.param({"disabled_at": NOW}, id="disabled"),
        pytest.param({"terminated": True}, id="terminated"),
        pytest.param(None, id="unknown"),
    ],
)
def test_the_callback_refuses(
    browser: TestClient,
    keycloak: FakeKeycloak,
    database: Database,
    add_login: Callable[..., str],
    columns: dict[str, Any] | None,
) -> None:
    user = str(uuid.uuid4()) if columns is None else add_login(**columns)
    assert sign_in(browser, keycloak, user).headers["location"] == NOT_ALLOWED
    assert session_count(database) == 0
    assert SESSION_COOKIE not in browser.cookies
    # They can try another login.
    assert len(keycloak.ended_sessions) == 1


def test_an_imported_user_with_the_v1_password_flag_can_sign_in(
    browser: TestClient, keycloak: FakeKeycloak, add_login: Callable[..., str]
) -> None:
    sign_in(browser, keycloak, add_login(must_change_password=True))
    assert me(browser) == 200


def test_session_fixation(
    browser: TestClient,
    keycloak: FakeKeycloak,
    database: Database,
    add_login: Callable[..., str],
) -> None:
    # A session of the attacker, planted in the victim's browser.
    sign_in(browser, keycloak, add_login())
    planted = browser.cookies[SESSION_COOKIE]
    sign_in(browser, keycloak, add_login())
    assert browser.cookies[SESSION_COOKIE] != planted
    assert session_count(database) == 1
    browser.cookies.clear()
    browser.cookies.set(SESSION_COOKIE, planted)
    assert me(browser) == 401


@pytest.mark.parametrize("change", ["terminated", "disabled", "pending"])
def test_a_blocked_user_is_out_on_the_next_request(
    browser: TestClient,
    keycloak: FakeKeycloak,
    database: Database,
    add_login: Callable[..., str],
    change: str,
) -> None:
    user = add_login()
    sign_in(browser, keycloak, user)
    assert me(browser) == 200
    this = User.keycloak_user_id == user
    with database.transaction() as tx:
        if change == "terminated":
            employee = select(User.employee_id).where(this).scalar_subquery()
            tx.execute(
                update(Employee)
                .where(Employee.id == employee)
                .values(employment_status=EmploymentStatus.TERMINATED, terminated_at=NOW),
                execution_options={"synchronize_session": False},
            )
        elif change == "disabled":
            tx.execute(update(User).where(this).values(disabled_at=NOW))
        else:
            tx.execute(update(User).where(this).values(login_state=LoginState.PENDING))
    # Even while Keycloak is down.
    keycloak.down = True
    assert me(browser) == 401


def test_a_session_ends_after_seven_days_whatever_its_use(
    browser: TestClient,
    keycloak: FakeKeycloak,
    database: Database,
    add_login: Callable[..., str],
) -> None:
    sign_in(browser, keycloak, add_login())
    with database.transaction() as tx:
        before = tx.scalar(select(AppSession.expires_at))
    assert me(browser) == 200
    age = timedelta(days=7)
    with database.transaction() as tx:
        assert tx.scalar(select(AppSession.expires_at)) == before
        tx.execute(
            update(AppSession).values(
                created_at=AppSession.created_at - age, expires_at=AppSession.expires_at - age
            )
        )
    assert me(browser) == 401
    # The next sign-in of anyone cleans up.
    browser.cookies.clear()
    sign_in(browser, keycloak, add_login())
    assert session_count(database) == 1


def test_signed_in_users_keep_working_while_keycloak_is_down(
    browser: TestClient, keycloak: FakeKeycloak, add_login: Callable[..., str]
) -> None:
    user = add_login()
    sign_in(browser, keycloak, user)
    callback = keycloak.authorize(start(browser), user)
    keycloak.down = True
    assert browser.get(callback).headers["location"] == UNAVAILABLE
    assert me(browser) == 200


def test_logout_ends_both_sessions(
    browser: TestClient,
    keycloak: FakeKeycloak,
    database: Database,
    add_login: Callable[..., str],
) -> None:
    sign_in(browser, keycloak, add_login())
    token = browser.cookies[SESSION_COOKIE]
    response = browser.post("/api/auth/logout", headers=ORIGIN)
    assert response.status_code == 303
    assert response.headers["location"] == f"{APP_URL}/login"
    assert "eyJ" not in str(response.headers)
    assert dict(browser.cookies) == {}
    assert session_count(database) == 0
    [id_token] = keycloak.ended_sessions
    assert id_token.startswith("eyJ")
    # A copy of the cookie is worthless too.
    browser.cookies.set(SESSION_COOKIE, token)
    assert me(browser) == 401


def test_logout_while_keycloak_is_down_asks_for_the_password_next_time(
    browser: TestClient,
    keycloak: FakeKeycloak,
    database: Database,
    add_login: Callable[..., str],
) -> None:
    user = add_login()
    sign_in(browser, keycloak, user)
    keycloak.down = True
    assert browser.post("/api/auth/logout", headers=ORIGIN).status_code == 303
    assert session_count(database) == 0
    keycloak.down = False
    location = start(browser)
    assert dict(parse_qsl(urlsplit(location).query))["prompt"] == "login"
    browser.get(keycloak.authorize(location, user))
    assert REAUTHENTICATE_COOKIE not in browser.cookies


@pytest.mark.parametrize("origin", [None, "null", "https://evil.test", "http://hr.test"])
def test_logout_from_another_site(
    browser: TestClient, keycloak: FakeKeycloak, add_login: Callable[..., str], origin: str | None
) -> None:
    sign_in(browser, keycloak, add_login())
    headers = {} if origin is None else {"origin": origin}
    response = browser.post("/api/auth/logout", headers=headers)
    assert response.status_code == 403
    assert "set-cookie" not in response.headers
    assert me(browser) == 200


def test_writes_need_our_origin(
    app: FastAPI, browser: TestClient, keycloak: FakeKeycloak, add_login: Callable[..., str]
) -> None:
    sign_in(browser, keycloak, add_login())
    writer = FastAPI()
    writer.state = app.state
    install_error_handling(writer)

    @writer.post("/write")
    def write(actor: SignedIn) -> str:
        return actor.user_id

    client = TestClient(writer, base_url=APP_URL, cookies=dict(browser.cookies))
    assert client.post("/write", headers=ORIGIN).status_code == 200
    assert client.post("/write").status_code == 403
    assert client.post("/write", headers={"origin": "https://evil.test"}).status_code == 403


def test_back_channel_logout(
    browser: TestClient,
    keycloak: FakeKeycloak,
    database: Database,
    add_login: Callable[..., str],
) -> None:
    user = add_login()
    keycloak.claims = {"sid": "first"}
    sign_in(browser, keycloak, user)
    token = keycloak.logout_token("first")
    response = browser.post("/api/auth/backchannel-logout", data={"logout_token": token})
    assert response.status_code == 200
    assert session_count(database) == 0
    assert me(browser) == 401
    # Replayed after the user signed in again.
    keycloak.claims = {"sid": "second"}
    sign_in(browser, keycloak, user)
    browser.post("/api/auth/backchannel-logout", data={"logout_token": token})
    assert me(browser) == 200


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"iss": "https://evil.test/realms/hr"}, id="wrong issuer"),
        pytest.param({"aud": "other-client"}, id="wrong audience"),
        pytest.param({"exp": 1_700_000_000}, id="old token replayed"),
        pytest.param({"exp": None}, id="no expiry"),
        pytest.param({"sid": None, "sub": "someone"}, id="no session id"),
        pytest.param({"events": None}, id="no event"),
        pytest.param({"events": {"other": {}}}, id="other event"),
        pytest.param({"nonce": "x"}, id="an ID token"),
    ],
)
def test_an_invalid_logout_token(
    browser: TestClient,
    keycloak: FakeKeycloak,
    add_login: Callable[..., str],
    changes: dict[str, Any],
) -> None:
    keycloak.claims = {"sid": "s"}
    sign_in(browser, keycloak, add_login())
    token = keycloak.logout_token("s", **changes)
    response = browser.post("/api/auth/backchannel-logout", data={"logout_token": token})
    assert (response.status_code, response.json()["code"]) == (400, "VALIDATION")
    assert me(browser) == 200


def test_a_forged_logout_token(
    browser: TestClient, keycloak: FakeKeycloak, add_login: Callable[..., str]
) -> None:
    keycloak.claims = {"sid": "s"}
    sign_in(browser, keycloak, add_login())
    keycloak.signing_key = new_key("one")
    token = keycloak.logout_token("s")
    unsigned = "eyJhbGciOiJub25lIn0." + token.split(".")[1] + "."
    for forged in (token, unsigned, "garbage"):
        response = browser.post("/api/auth/backchannel-logout", data={"logout_token": forged})
        assert response.status_code == 400
    assert me(browser) == 200


def test_change_password_asks_for_the_current_one(
    browser: TestClient,
    keycloak: FakeKeycloak,
    database: Database,
    add_login: Callable[..., str],
) -> None:
    user = add_login()
    sign_in(browser, keycloak, user)
    location = start(browser, "/api/auth/change-password?returnTo=/profile")
    request = dict(parse_qsl(urlsplit(location).query))
    assert request["kc_action"] == "UPDATE_PASSWORD"
    assert (request["max_age"], request["prompt"]) == ("0", "login")
    response = browser.get(keycloak.authorize(location, user))
    assert response.headers["location"] == f"{APP_URL}/profile"
    assert session_count(database) == 1


@pytest.mark.parametrize("path", ["/api/auth/login", "/api/auth/change-password"])
@pytest.mark.parametrize("state", ["down", "starting"])
def test_keycloak_is_checked_before_the_browser_goes_there(
    browser: TestClient,
    keycloak: FakeKeycloak,
    add_login: Callable[..., str],
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    state: str,
) -> None:
    clock = time.monotonic()
    monkeypatch.setattr("hr_api.sign_in.keycloak.time.monotonic", lambda: clock)
    sign_in(browser, keycloak, add_login())
    checks = keycloak.checks

    # The last answer counts for a moment, so clicks add no load.
    assert start(browser, path).startswith(ISSUER)
    assert keycloak.checks == checks

    clock += 4
    setattr(keycloak, state, True)
    response = browser.get(path)
    assert response.headers["location"] == UNAVAILABLE
    assert "set-cookie" not in response.headers
    assert me(browser) == 200

    setattr(keycloak, state, False)
    assert start(browser, path) == UNAVAILABLE
    clock += 4
    assert start(browser, path).startswith(ISSUER)
