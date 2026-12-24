"""Compares all logins with Keycloak, e.g. after one database was restored.

It may only disable. It reports everything else and never enables, creates or
deletes anyone. The log gets ids, not usernames.
"""

import logging
from dataclasses import dataclass, field

from sqlalchemy import select

from hr_api.db import Database
from hr_api.identity.accounts import Accounts
from hr_api.models import Employee, EmploymentStatus, LoginState, User

logger = logging.getLogger(__name__)
_MAX_LOGGED = 50


@dataclass(frozen=True, slots=True, kw_only=True)
class _Login:
    id: str
    username: str
    keycloak_user_id: str | None
    blocked: bool
    ready: bool


@dataclass(slots=True)
class Report:
    # Our user ids.
    disabled: list[str] = field(default_factory=list)
    # Our user ids: they may sign in here, but Keycloak has no user linked to them.
    missing: list[str] = field(default_factory=list)
    # Keycloak user ids that no login here belongs to. Our sign-in refuses them.
    unknown: list[str] = field(default_factory=list)


def _logins(database: Database) -> list[_Login]:
    with database.transaction() as tx:
        rows = tx.execute(
            select(
                User.id,
                User.username,
                User.keycloak_user_id,
                User.disabled_at,
                User.login_state,
                Employee.employment_status,
            ).outerjoin(Employee, Employee.id == User.employee_id)
        ).all()
    return [
        _Login(
            id=row.id,
            username=row.username,
            keycloak_user_id=row.keycloak_user_id,
            blocked=row.disabled_at is not None
            or row.employment_status is EmploymentStatus.TERMINATED,
            ready=row.login_state is LoginState.ACTIVE,
        )
        for row in rows
    ]


def reconcile(database: Database, accounts: Accounts) -> Report:
    # Read before and after, so logins created meanwhile are not reported.
    before = _logins(database)
    keycloak_users = accounts.keycloak.list_users()
    after = _logins(database)

    report = Report()
    by_keycloak_id = {login.keycloak_user_id: login for login in after if login.keycloak_user_id}
    # Left by a create that stopped halfway, or not linked yet.
    by_username = {login.username: login for login in after if not login.keycloak_user_id}
    for user in keycloak_users:
        login = by_keycloak_id.get(user.id) or by_username.get(user.username)
        if login is None:
            report.unknown.append(user.id)
        elif login.blocked and user.enabled and accounts.block(login.id):
            report.disabled.append(login.id)

    known = {user.id for user in keycloak_users}
    report.missing = [
        login.id
        for login in before
        if login.ready and not login.blocked and login.keycloak_user_id not in known
    ]
    _log(report)
    return report


def _log(report: Report) -> None:
    findings = {
        "disabled": report.disabled,
        "missingInKeycloak": report.missing,
        "unknownInKeycloak": report.unknown,
    }
    if any(findings.values()):
        logger.warning(
            "Logins and Keycloak differed",
            extra={
                "fields": {
                    name: {"count": len(ids), "ids": ids[:_MAX_LOGGED]}
                    for name, ids in findings.items()
                    if ids
                }
            },
        )
    else:
        logger.info("Logins and Keycloak agree")
