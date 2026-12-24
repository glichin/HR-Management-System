"""Who is calling, and may they?

A SessionProvider says which login a request belongs to. Role, disabled logins
and employee status are then read from our database on every request (ADR-0013).
There is no real provider yet. Without one, every protected route answers
UNAUTHENTICATED.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Protocol

from fastapi import Depends, Request
from sqlalchemy import select

from hr_api.db import Database
from hr_api.errors import ErrorCode, ServiceError
from hr_api.models import AuditSource, Employee, EmploymentStatus, Role, User


@dataclass(frozen=True, slots=True, kw_only=True)
class Actor:
    """First argument of every service function (ADR-0003)."""

    user_id: str
    employee_id: int | None
    role: Role
    source: AuditSource = AuditSource.WEB
    # Personal access token of an MCP request (ADR-0010).
    token_id: str | None = None


class LoginState(StrEnum):
    ACTIVE = "ACTIVE"
    # Account changed here but not yet in Keycloak (ADR-0013 section 6).
    PENDING = "PENDING"


@dataclass(frozen=True, slots=True, kw_only=True)
class Identity:
    user_id: str
    login_state: LoginState


class SessionProvider(Protocol):
    def identify(self, request: Request) -> Identity | None:
        """The login behind a valid session, or None."""


def get_database(request: Request) -> Database:
    database = request.app.state.database
    if not isinstance(database, Database):
        raise TypeError("app.state.database is not set")
    return database


DatabaseDep = Annotated[Database, Depends(get_database)]


def get_actor(request: Request, database: DatabaseDep) -> Actor:
    """The signed-in caller of any role."""
    provider: SessionProvider | None = request.app.state.session_provider
    identity = provider.identify(request) if provider is not None else None
    if identity is None or identity.login_state is not LoginState.ACTIVE:
        raise ServiceError(ErrorCode.UNAUTHENTICATED)

    with database.transaction() as tx:
        login = tx.execute(
            select(
                User.employee_id,
                User.role,
                User.disabled_at,
                User.must_change_password,
                Employee.employment_status,
            )
            .outerjoin(Employee, Employee.id == User.employee_id)
            .where(User.id == identity.user_id)
        ).one_or_none()

    if (
        login is None
        or login.disabled_at is not None
        or login.employment_status is EmploymentStatus.TERMINATED
    ):
        raise ServiceError(ErrorCode.UNAUTHENTICATED)
    if login.must_change_password:
        raise ServiceError(ErrorCode.FORBIDDEN, "Change your password to continue.")
    return Actor(user_id=identity.user_id, employee_id=login.employee_id, role=login.role)


SignedIn = Annotated[Actor, Depends(get_actor)]


def _require(role: Role) -> Callable[[Actor], Actor]:
    def dependency(actor: SignedIn) -> Actor:
        assert_role(actor, role)
        return actor

    return dependency


HrAdmin = Annotated[Actor, Depends(_require(Role.HR_ADMIN))]


def assert_role(actor: Actor, *roles: Role) -> None:
    """Services call this too, whatever the route already checked (ADR-0003)."""
    if actor.role not in roles:
        raise ServiceError(ErrorCode.FORBIDDEN)
