"""Creates the first HR admin: python -m hr_api.create_admin --username NAME

Without --password-stdin it makes a temporary password and shows it once.
Repeating it changes nothing, except that it finishes an admin whose password
could not be set because Keycloak failed.
"""

import argparse
import os
import sys
from dataclasses import dataclass

from sqlalchemy import select, update

from hr_api.audit import REDACTED, REDACTED_CHANGED, AuditEvent, record_audit
from hr_api.commands import connected, fail, load_settings
from hr_api.db import Database
from hr_api.employees.schemas import clean_username
from hr_api.employees.service import add_employee
from hr_api.errors import ErrorCode, ServiceError
from hr_api.fields import trim
from hr_api.identity.accounts import Accounts
from hr_api.identity.logins import LoginJob, create_login, reset_login
from hr_api.identity.passwords import check_password, temporary_password
from hr_api.models import AuditAction, AuditTargetType, LoginState, Role, User
from hr_api.shared import full_name, lock_hr_admin_set

COMMAND = "create-admin"


@dataclass(frozen=True, slots=True, kw_only=True)
class NewAdmin:
    username: str
    first_name: str
    last_name: str
    email: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class Result:
    # False: the admin exists and nothing changed.
    changed: bool
    # False: the password could not be set.
    ready: bool


def create_hr_admin(
    database: Database, accounts: Accounts, admin: NewAdmin, password: str, *, temporary: bool
) -> Result:
    # Before anything is saved, so the usual mistake leaves nothing behind.
    accounts.keycloak.check()
    with database.transaction() as tx:
        lock_hr_admin_set(tx)
        existing = tx.scalar(select(User).where(User.username == admin.username))
        job: LoginJob
        if existing is not None:
            if existing.role is not Role.HR_ADMIN:
                message = f'"{admin.username}" already exists and is not an HR admin.'
                raise ServiceError(ErrorCode.CONFLICT, message, {"username": [message]})
            if existing.disabled_at is not None or existing.login_state is LoginState.ACTIVE:
                return Result(changed=False, ready=True)
            check_password(password, admin.username)
            job = reset_login(tx, None, existing.id, must_change_password=temporary)
        else:
            check_password(password, admin.username)
            employee_id = add_employee(
                tx,
                None,
                {
                    "first_name": admin.first_name,
                    "last_name": admin.last_name,
                    "email": admin.email,
                },
            )
            job = create_login(
                tx,
                None,
                employee_id=employee_id,
                username=admin.username,
                display_name=full_name(admin.first_name, None, admin.last_name),
                email=admin.email,
                role=Role.HR_ADMIN,
            )
            if not temporary:
                tx.execute(
                    update(User).where(User.id == job.user_id).values(must_change_password=False)
                )
                record_audit(
                    tx,
                    AuditEvent(
                        actor=None,
                        action=AuditAction.UPDATE,
                        target_type=AuditTargetType.ACCOUNT,
                        target_id=job.user_id,
                        before={"mustChangePassword": True, "password": REDACTED},
                        after={"mustChangePassword": False, "password": REDACTED_CHANGED},
                    ),
                )
    return Result(changed=True, ready=accounts.issue_password(job, password, temporary=temporary))


def _arguments() -> argparse.Namespace:
    env = os.environ.get
    parser = argparse.ArgumentParser(prog=COMMAND, description="Creates the first HR admin.")
    parser.add_argument("--username", default=env("CREATE_ADMIN_USERNAME"))
    parser.add_argument("--first-name", default=env("CREATE_ADMIN_FIRST_NAME"))
    parser.add_argument("--last-name", default=env("CREATE_ADMIN_LAST_NAME"))
    parser.add_argument("--email", default=env("CREATE_ADMIN_EMAIL"))
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the password from standard input instead of generating one",
    )
    parser.add_argument(
        "--temporary",
        action="store_true",
        help="the password from standard input must be changed at the first sign-in",
    )
    return parser.parse_args()


def _new_admin(arguments: argparse.Namespace) -> NewAdmin:
    if not arguments.username or not trim(arguments.username):
        fail(COMMAND, "--username (or CREATE_ADMIN_USERNAME) is required.")
    try:
        username = clean_username(arguments.username) or ""
    except ValueError:
        fail(
            COMMAND,
            "the username must be 3-30 characters: lower-case letters, digits, dots"
            " or underscores.",
        )
    return NewAdmin(
        username=username,
        first_name=trim(arguments.first_name or "") or "HR",
        last_name=trim(arguments.last_name or "") or "Admin",
        email=trim(arguments.email or "").lower() or None,
    )


def main() -> None:
    arguments = _arguments()
    admin = _new_admin(arguments)
    given = arguments.password_stdin
    if given:
        password = sys.stdin.buffer.read().decode("utf-8").removesuffix("\n").removesuffix("\r")
    else:
        password = temporary_password()
    temporary = arguments.temporary or not given

    settings = load_settings(COMMAND)
    with connected(COMMAND, settings) as (database, keycloak):
        result = create_hr_admin(
            database, Accounts(database, keycloak), admin, password, temporary=temporary
        )
    if not result.changed:
        _say(f'HR admin "{admin.username}" already exists; nothing changed.')
        return
    if not result.ready:
        fail(
            COMMAND,
            f'HR admin "{admin.username}" is saved, but Keycloak failed before the password'
            " was set. Check Keycloak and run the same command again.",
        )
    _say(f'HR admin "{admin.username}" is ready.')
    if not given:
        _say(f"Temporary password, shown only now: {password}")


def _say(message: str) -> None:
    sys.stdout.write(f"{COMMAND}: {message}\n")


if __name__ == "__main__":
    main()
