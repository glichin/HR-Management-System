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
from hr_api.auth import LoginState
from hr_api.db import Database
from hr_api.models import Role
from hr_api.settings import Settings
from tests.support import add_user, signed_in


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

MATRIX: dict[tuple[str, str], Row] = {
    ("GET", "/api/health"): PUBLIC,
    ("GET", "/api/departments"): HR_ONLY,
}

CODES = {401: "UNAUTHENTICATED", 403: "FORBIDDEN"}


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
        user_id = add_user(tx, role, terminated=caller is Caller.TERMINATED)
    state = LoginState.PENDING if caller is Caller.LOGIN_PENDING else LoginState.ACTIVE
    return signed_in(user_id, state)


def test_every_route_has_a_row(app: FastAPI) -> None:
    assert registered_routes(app) == set(MATRIX)


@pytest.mark.parametrize("caller", Caller)
@pytest.mark.parametrize("route", MATRIX, ids=" ".join)
def test_matrix(
    client: TestClient, database: Database, route: tuple[str, str], caller: Caller
) -> None:
    method, path = route
    expected = MATRIX[route].expected(caller)
    response = client.request(method, path, headers=headers_for(caller, database))
    assert response.status_code == expected
    if expected in CODES:
        assert response.json()["code"] == CODES[expected]


@pytest.mark.parametrize("route", MATRIX, ids=" ".join)
def test_without_a_session_provider_nobody_is_signed_in(
    settings: Settings, route: tuple[str, str]
) -> None:
    method, path = route
    with TestClient(create_app(settings)) as client:
        response = client.request(method, path, headers=signed_in("any"))
    assert response.status_code == (200 if MATRIX[route] is PUBLIC else 401)
