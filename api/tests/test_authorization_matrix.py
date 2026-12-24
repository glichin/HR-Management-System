"""Every route x every kind of caller (ADR-0004, ADR-0013 section 8).

Adding a route without a row here fails the build.
"""

from dataclasses import dataclass
from enum import StrEnum

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from hr_api.app import create_app
from hr_api.db import Database
from hr_api.models import LoginState, Role, User
from hr_api.settings import Settings
from tests.support import APP_URL, add_user, signed_in


class Caller(StrEnum):
    ANONYMOUS = "anonymous"
    EMPLOYEE = "employee"
    HR_ADMIN = "HR admin"
    TERMINATED = "terminated"
    LOGIN_PENDING = "login pending"


@dataclass(frozen=True)
class Row:
    """Expected status per caller."""

    anonymous: int
    employee: int
    hr_admin: int
    terminated: int
    login_pending: int

    def expected(self, caller: Caller) -> int:
        return {
            Caller.ANONYMOUS: self.anonymous,
            Caller.EMPLOYEE: self.employee,
            Caller.HR_ADMIN: self.hr_admin,
            Caller.TERMINATED: self.terminated,
            Caller.LOGIN_PENDING: self.login_pending,
        }[caller]


PUBLIC = Row(anonymous=200, employee=200, hr_admin=200, terminated=200, login_pending=200)
HR_ONLY = Row(anonymous=401, employee=403, hr_admin=200, terminated=401, login_pending=401)
# HR gets past the check, to a body that is missing.
HR_INVALID = Row(anonymous=401, employee=403, hr_admin=400, terminated=401, login_pending=401)
SIGNED_IN = Row(anonymous=401, employee=200, hr_admin=200, terminated=401, login_pending=401)
# For everyone: these lead to Keycloak or back to the login page.
REDIRECT = Row(anonymous=303, employee=303, hr_admin=303, terminated=303, login_pending=303)

MATRIX: dict[tuple[str, str], Row] = {
    ("GET", "/api/health"): PUBLIC,
    ("GET", "/api/auth/login"): REDIRECT,
    ("GET", "/api/auth/callback"): REDIRECT,
    ("GET", "/api/auth/change-password"): Row(
        anonymous=401, employee=303, hr_admin=303, terminated=401, login_pending=401
    ),
    ("POST", "/api/auth/logout"): REDIRECT,
    # Needs a token signed by Keycloak, whoever calls.
    ("POST", "/api/auth/backchannel-logout"): Row(
        anonymous=400, employee=400, hr_admin=400, terminated=400, login_pending=400
    ),
    ("GET", "/api/auth/me"): SIGNED_IN,
    ("GET", "/api/departments"): HR_ONLY,
    ("GET", "/api/employees"): HR_ONLY,
    ("GET", "/api/employees/options"): HR_ONLY,
    ("GET", "/api/employees/form-options"): HR_ONLY,
    ("GET", "/api/employees/me"): SIGNED_IN,
    # Someone else's id. Employees must not learn whether it exists.
    ("GET", "/api/employees/{id}"): Row(
        anonymous=401, employee=404, hr_admin=200, terminated=401, login_pending=401
    ),
    ("POST", "/api/employees"): HR_INVALID,
    ("PUT", "/api/employees/{id}"): HR_INVALID,
    ("POST", "/api/employees/{id}/terminate"): HR_ONLY,
    ("POST", "/api/employees/{id}/login"): HR_INVALID,
    ("POST", "/api/employees/{id}/reset-password"): HR_ONLY,
}

CODES = {400: "VALIDATION", 401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND"}


def registered_routes(app: FastAPI) -> set[tuple[str, str]]:
    routes = set()
    for route in iter_route_contexts(app.routes):
        # A mount or websocket has no methods; "*" can't match a row.
        for method in route.methods or {"*"}:
            routes.add((method, route.path or repr(route.original_route)))
    return routes


def headers_for(caller: Caller, database: Database) -> dict[str, str]:
    if caller is Caller.ANONYMOUS:
        return {}
    # The locked-out callers are HR admins, so only the lockout can stop them.
    role = Role.EMPLOYEE if caller is Caller.EMPLOYEE else Role.HR_ADMIN
    with database.transaction() as tx:
        state = LoginState.PENDING if caller is Caller.LOGIN_PENDING else LoginState.ACTIVE
        user_id = add_user(tx, role, terminated=caller is Caller.TERMINATED, login_state=state)
    return signed_in(user_id)


def test_every_route_has_a_row(app: FastAPI) -> None:
    assert registered_routes(app) == set(MATRIX)


@pytest.mark.usefixtures("accounts")
@pytest.mark.parametrize("caller", Caller)
@pytest.mark.parametrize("route", MATRIX, ids=" ".join)
def test_matrix(
    client: TestClient,
    database: Database,
    route: tuple[str, str],
    caller: Caller,
) -> None:
    method, path = route
    with database.transaction() as tx:
        target = add_user(tx, Role.EMPLOYEE)
        path = path.replace("{id}", str(tx.get_one(User, target).employee_id))
    expected = MATRIX[route].expected(caller)
    headers = {"origin": APP_URL} | headers_for(caller, database)
    response = client.request(method, path, headers=headers)
    assert response.status_code == expected
    if expected in CODES:
        assert response.json()["code"] == CODES[expected]


@pytest.mark.parametrize("route", MATRIX, ids=" ".join)
def test_without_keycloak_settings_nobody_is_signed_in(
    settings: Settings, route: tuple[str, str]
) -> None:
    method, path = route
    with TestClient(create_app(settings)) as client:
        response = client.request(method, path, headers=signed_in("any"))
    assert response.status_code == (200 if MATRIX[route] is PUBLIC else 401)
