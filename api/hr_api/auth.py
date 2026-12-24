"""Who is calling, and may they?

A SessionProvider says which login a request belongs to. Role, login state,
disabled logins and employee status are then read from our database on every
request (ADR-0013). Without a provider, every protected route answers
UNAUTHENTICATED.

users.must_change_password is deliberately not checked. Keycloak enforces the
change before it lets anyone sign in, so whoever has a session has done it. The
flag of an imported user stays set, because v1.0.x needs it after a rollback:
there the old temporary password is valid again.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Protocol

from fastapi import Depends, Request
from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from hr_api.db import Database
from hr_api.errors import ErrorCode, ServiceError
from hr_api.models import AuditSource, Employee, EmploymentStatus, LoginState, Role, User


@dataclass(frozen=True, slots=True, kw_only=True)
class Actor:
    """First argument of every service function (ADR-0003)."""

    user_id: str
    employee_id: int | None
    role: Role
    source: AuditSource = AuditSource.WEB
    # Personal access token of an MCP request (ADR-0010).
    token_id: str | None = None


class SessionProvider(Protocol):
    def identify(self, request: Request) -> str | None:
        """The user id behind a valid session, or None."""


def find_actor(tx: Session, user: ColumnElement[bool], *, lock: bool = False) -> Actor | None:
    """The login, unless it is pending, disabled or of a terminated employee.

    With `lock`, it cannot be reset or disabled until the transaction ends.
    """
    query = (
        select(User.id, User.employee_id, User.role)
        .outerjoin(Employee, Employee.id == User.employee_id)
        .where(
            user,
            User.login_state == LoginState.ACTIVE,
            User.disabled_at.is_(None),
            Employee.employment_status.is_distinct_from(EmploymentStatus.TERMINATED),
        )
    )
    if lock:
        query = query.with_for_update(read=True, of=User)
    login = tx.execute(query).one_or_none()
    if login is None:
        return None
    return Actor(user_id=login.id, employee_id=login.employee_id, role=login.role)


def get_database(request: Request) -> Database:
    database = request.app.state.database
    if not isinstance(database, Database):
        raise TypeError("app.state.database is not set")
    return database


DatabaseDep = Annotated[Database, Depends(get_database)]


def get_actor(request: Request, database: DatabaseDep) -> Actor:
    """The signed-in caller of any role."""
    provider: SessionProvider | None = request.app.state.session_provider
    user_id = provider.identify(request) if provider is not None else None
    if user_id is None:
        raise ServiceError(ErrorCode.UNAUTHENTICATED)
    with database.transaction() as tx:
        actor = find_actor(tx, User.id == user_id)
    if actor is None:
        raise ServiceError(ErrorCode.UNAUTHENTICATED)
    return actor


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
