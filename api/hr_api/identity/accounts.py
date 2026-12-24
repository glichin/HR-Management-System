"""The second half of every account change: bringing Keycloak in line (ADR-0013 section 6).

Our database has already decided and committed. Whatever fails here leaves the
job open, and the worker repeats it. All of it runs under one lock per user, and
reads the login again under that lock, so jobs may repeat, overlap or arrive in
any order: the latest state of our database wins.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError

from hr_api.clock import utc_now
from hr_api.db import Database
from hr_api.errors import ErrorCode, ServiceError
from hr_api.identity.keycloak_admin import (
    KEYCLOAK_ERRORS,
    KeycloakAdmin,
    KeycloakRefusedError,
    KeycloakUser,
)
from hr_api.identity.logins import LoginJob
from hr_api.models import (
    Employee,
    EmploymentStatus,
    IdentityJob,
    IdentityJobKind,
    LoginState,
    User,
)

logger = logging.getLogger(__name__)

_NEEDS_PASSWORD = (IdentityJobKind.CREATE, IdentityJobKind.RESET)
_FIRST_DELAY_SECONDS = 5
_MAX_DELAY_SECONDS = 300
# The database counts too: a lock that takes too long is an OperationalError.
RETRY_ERRORS = (*KEYCLOAK_ERRORS, OperationalError)


class LoginChangedError(Exception):
    """Someone else reset or terminated the login in the meantime."""


def retry_at(attempts: int) -> datetime:
    """When to try again after `attempts` failures."""
    seconds = _FIRST_DELAY_SECONDS * 2 ** min(attempts, 10)
    return utc_now() + timedelta(seconds=min(seconds, _MAX_DELAY_SECONDS))


def describe(exc: Exception) -> str:
    return str(exc) if isinstance(exc, KEYCLOAK_ERRORS) else type(exc).__name__


@dataclass(frozen=True, slots=True, kw_only=True)
class _Login:
    user_id: str
    username: str
    keycloak_user_id: str | None
    state: LoginState
    # Disabled or terminated.
    blocked: bool


class Accounts:
    def __init__(self, database: Database, keycloak: KeycloakAdmin) -> None:
        self._database = database
        self.keycloak = keycloak

    def issue_password(self, job: LoginJob, password: str, *, temporary: bool = True) -> bool:
        """Finishes a create or reset. False if Keycloak could not: the login stays PENDING."""
        try:
            with self._database.exclusive(job.user_id) as database:
                self._issue_password(database, job, password, temporary=temporary)
        except RETRY_ERRORS as exc:
            self._failed(job.job_id, exc)
            return False
        return True

    def finish_termination(self, job: LoginJob) -> None:
        """Blocks the user in Keycloak too. Our database already does."""
        try:
            self.repeat(job.job_id, job.user_id)
        except RETRY_ERRORS as exc:
            self._failed(job.job_id, exc)

    def repeat(self, job_id: int, user_id: str) -> None:
        """Does what is possible without a password, for the worker."""
        with self._database.exclusive(user_id) as database:
            if not self._is_open(database, job_id):
                return
            login = self._read(database, user_id)
            if login.blocked:
                self._block(login)
            elif login.state is LoginState.PENDING:
                # HR repeats the reset, because nobody kept the password.
                user = self._find_or_create(database, login)
                self.keycloak.end_sessions(user.id)
            self._complete(database, user_id, job_id)

    def block(self, user_id: str) -> bool:
        """For the reconciliation. False if the user may sign in after all."""
        with self._database.exclusive(user_id) as database:
            login = self._read(database, user_id)
            if login.blocked:
                self._block(login)
            return login.blocked

    def _issue_password(
        self, database: Database, job: LoginJob, password: str, *, temporary: bool
    ) -> None:
        login = self._read(database, job.user_id)
        if login.blocked or self._is_superseded(database, job):
            raise LoginChangedError
        user = self._find_or_create(database, login)
        self.keycloak.set_password(user.id, password, temporary=temporary)
        if not user.enabled:
            self.keycloak.set_enabled(user.id, True)
        # After the password, so nobody can come back with the old one.
        self.keycloak.end_sessions(user.id)
        with database.transaction() as tx:
            # A reset locks this row before it adds its job, so the check is safe.
            tx.execute(select(User.id).where(User.id == job.user_id).with_for_update())
            activated = tx.scalar(
                update(User)
                .where(
                    User.id == job.user_id,
                    User.disabled_at.is_(None),
                    ~_newer_password_job(job).exists(),
                )
                .values(login_state=LoginState.ACTIVE)
                .returning(User.id)
            )
        if activated is None:
            raise LoginChangedError
        self._complete(database, job.user_id, job.job_id)

    def _is_superseded(self, database: Database, job: LoginJob) -> bool:
        with database.transaction() as tx:
            return tx.scalar(_newer_password_job(job)) is not None

    def _is_open(self, database: Database, job_id: int) -> bool:
        with database.transaction() as tx:
            query = select(IdentityJob.id).where(
                IdentityJob.id == job_id, IdentityJob.completed_at.is_(None)
            )
            return tx.scalar(query) is not None

    def _read(self, database: Database, user_id: str) -> _Login:
        with database.transaction() as tx:
            row = tx.execute(
                select(
                    User.username,
                    User.keycloak_user_id,
                    User.login_state,
                    User.disabled_at,
                    Employee.employment_status,
                )
                .outerjoin(Employee, Employee.id == User.employee_id)
                .where(User.id == user_id)
            ).one()
        return _Login(
            user_id=user_id,
            username=row.username,
            keycloak_user_id=row.keycloak_user_id,
            state=row.login_state,
            blocked=row.disabled_at is not None
            or row.employment_status is EmploymentStatus.TERMINATED,
        )

    def _find(self, login: _Login) -> KeycloakUser | None:
        if login.keycloak_user_id is not None:
            user = self.keycloak.get_user(login.keycloak_user_id)
            if user is not None:
                return user
        return self.keycloak.find_user(login.username)

    def _find_or_create(self, database: Database, login: _Login) -> KeycloakUser:
        """Adopts a user that an earlier attempt left. Only we create users in this realm."""
        user = self._find(login)
        if user is None:
            self.keycloak.create_user(login.username)
            user = self.keycloak.find_user(login.username)
            if user is None:
                raise KeycloakRefusedError("create a user: not found afterwards")
        if user.id != login.keycloak_user_id:
            with database.transaction() as tx:
                tx.execute(
                    update(User).where(User.id == login.user_id).values(keycloak_user_id=user.id)
                )
        return user

    def _block(self, login: _Login) -> None:
        user = self._find(login)
        if user is None:
            return
        if user.enabled:
            self.keycloak.set_enabled(user.id, False)
        self.keycloak.end_sessions(user.id)

    def _complete(self, database: Database, user_id: str, job_id: int) -> None:
        """This job and the older ones it makes pointless."""
        with database.transaction() as tx:
            tx.execute(
                update(IdentityJob)
                .where(
                    IdentityJob.user_id == user_id,
                    IdentityJob.id <= job_id,
                    IdentityJob.completed_at.is_(None),
                )
                .values(completed_at=utc_now())
            )

    def _failed(self, job_id: int, exc: Exception) -> None:
        logger.warning("Identity job %s will be repeated: %s", job_id, describe(exc))
        with self._database.transaction() as tx:
            tx.execute(
                update(IdentityJob)
                .where(IdentityJob.id == job_id, IdentityJob.completed_at.is_(None))
                .values(
                    attempts=IdentityJob.attempts + 1,
                    next_attempt_at=retry_at(0),
                    last_error=describe(exc),
                )
            )


def _newer_password_job(job: LoginJob):  # type: ignore[no-untyped-def]
    return (
        select(IdentityJob.id)
        .where(
            IdentityJob.user_id == job.user_id,
            IdentityJob.id > job.job_id,
            IdentityJob.kind.in_(_NEEDS_PASSWORD),
        )
        .limit(1)
    )


def get_accounts(request: Request) -> Accounts:
    accounts = request.app.state.accounts
    if not isinstance(accounts, Accounts):
        raise ServiceError(ErrorCode.UNAUTHENTICATED, "Sign-in is not set up.")
    return accounts


AccountsDep = Annotated[Accounts, Depends(get_accounts)]
