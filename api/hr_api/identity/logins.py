"""Logins in our database: the first half of every account change (ADR-0013 section 6).

Each function works in the caller's transaction, writes the audit entries of
web/src/auth/account-admin.ts and leaves an identity job. After the commit,
hr_api.identity.accounts does the second half in Keycloak.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.orm import Session

from hr_api.audit import REDACTED, REDACTED_CHANGED, AuditEvent, record_audit
from hr_api.auth import Actor
from hr_api.clock import utc_now
from hr_api.errors import ErrorCode, ServiceError
from hr_api.fields import length, trim
from hr_api.models import (
    AccessToken,
    AppSession,
    AuditAction,
    AuditTargetType,
    BetterAuthAccount,
    BetterAuthSession,
    IdentityJob,
    IdentityJobKind,
    LoginState,
    Role,
    User,
)

PLACEHOLDER_DOMAIN = "users.invalid"
_DISPLAY_NAME_MAX = 200
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
# The request itself does the job. The worker takes over if it does not finish.
_REQUEST_LEAD = timedelta(seconds=60)

_NOT_FOUND = "Login account not found."


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginJob:
    """What the second half needs."""

    job_id: int
    user_id: str
    username: str


def _snapshot(tx: Session, user_id: str) -> dict[str, Any]:
    row = tx.execute(
        select(
            User.username,
            User.name,
            User.email,
            User.role,
            User.employee_id.label("employeeId"),
            User.must_change_password.label("mustChangePassword"),
            User.disabled_at.label("disabledAt"),
        ).where(User.id == user_id)
    ).one_or_none()
    if row is None:
        raise ServiceError(ErrorCode.NOT_FOUND, _NOT_FOUND)
    return dict(row._mapping)


def _audit(
    tx: Session,
    actor: Actor | None,
    action: AuditAction,
    user_id: str,
    before: dict[str, Any] | None,
    after: dict[str, Any],
) -> None:
    record_audit(
        tx,
        AuditEvent(
            actor=actor,
            action=action,
            target_type=AuditTargetType.ACCOUNT,
            target_id=user_id,
            before=before,
            after=after,
        ),
    )


def _add_job(tx: Session, user_id: str, kind: IdentityJobKind) -> int:
    job = IdentityJob(user_id=user_id, kind=kind, next_attempt_at=utc_now() + _REQUEST_LEAD)
    tx.add(job)
    tx.flush()
    return job.id


def _login_email(tx: Session, username: str, email: str | None) -> tuple[str, bool]:
    """The employee's address if it is free, or a placeholder and True."""
    email = trim(email or "").lower()
    if _EMAIL.fullmatch(email) and not email.endswith(f"@{PLACEHOLDER_DOMAIN}"):
        taken = tx.scalar(select(User.id).where(func.lower(User.email) == email).limit(1))
        if taken is None:
            return email, False
    return f"{username}@{PLACEHOLDER_DOMAIN}", True


def create_login(
    tx: Session,
    actor: Actor | None,
    *,
    employee_id: int,
    username: str,
    display_name: str,
    email: str | None,
    role: Role,
) -> LoginJob:
    """A PENDING login. A taken username raises IntegrityError on users_username_key."""
    user_id = str(uuid.uuid4())
    login_email, is_placeholder = _login_email(tx, username, email)
    tx.execute(
        insert(User).values(
            id=user_id,
            name=display_name or username,
            email=login_email,
            email_is_placeholder=is_placeholder,
            username=username,
            display_username=username,
            role=role,
            must_change_password=True,
            employee_id=employee_id,
            login_state=LoginState.PENDING,
        )
    )
    # Without a password. After a rollback, v1.0.x can only reset a login that has one.
    tx.execute(
        insert(BetterAuthAccount).values(
            id=str(uuid.uuid4()), account_id=user_id, provider_id="credential", user_id=user_id
        )
    )
    _audit(tx, actor, AuditAction.CREATE, user_id, None, _snapshot(tx, user_id))
    return LoginJob(
        job_id=_add_job(tx, user_id, IdentityJobKind.CREATE), user_id=user_id, username=username
    )


def reset_login(
    tx: Session, actor: Actor | None, user_id: str, *, must_change_password: bool = True
) -> LoginJob:
    """Locks the user out until the new password is set in Keycloak."""
    tx.execute(select(User.id).where(User.id == user_id).with_for_update())
    before = _snapshot(tx, user_id)
    tx.execute(
        update(User)
        .where(User.id == user_id)
        .values(must_change_password=must_change_password, login_state=LoginState.PENDING)
    )
    _end_sessions(tx, user_id)
    # A reset is often the answer to a stolen password: cut off MCP access too.
    revoke_access_tokens(tx, actor, user_id)
    _audit(
        tx,
        actor,
        AuditAction.UPDATE,
        user_id,
        before | {"password": REDACTED},
        _snapshot(tx, user_id) | {"password": REDACTED_CHANGED},
    )
    return LoginJob(
        job_id=_add_job(tx, user_id, IdentityJobKind.RESET),
        user_id=user_id,
        username=before["username"],
    )


def disable_login(tx: Session, actor: Actor | None, user_id: str) -> LoginJob:
    before = _snapshot(tx, user_id)
    disabled = tx.scalar(
        update(User)
        .where(User.id == user_id, User.disabled_at.is_(None))
        .values(disabled_at=utc_now())
        .returning(User.id)
    )
    if disabled is not None:
        _audit(tx, actor, AuditAction.TERMINATE, user_id, before, _snapshot(tx, user_id))
    _end_sessions(tx, user_id)
    revoke_access_tokens(tx, actor, user_id)
    return LoginJob(
        job_id=_add_job(tx, user_id, IdentityJobKind.TERMINATE),
        user_id=user_id,
        username=before["username"],
    )


def rename_login(tx: Session, actor: Actor | None, user_id: str, name: str) -> None:
    """The display name. The username never changes."""
    name = " ".join(name.split())
    if length(name) > _DISPLAY_NAME_MAX:
        message = f"Use at most {_DISPLAY_NAME_MAX} characters."
        raise ServiceError(ErrorCode.VALIDATION, "Display name is too long.", {"name": [message]})
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in name):
        message = "Display name contains invalid characters."
        raise ServiceError(ErrorCode.VALIDATION, "Display name is invalid.", {"name": [message]})
    before = tx.scalar(select(User.name).where(User.id == user_id).with_for_update())
    tx.execute(update(User).where(User.id == user_id).values(name=name))
    _audit(tx, actor, AuditAction.UPDATE, user_id, {"name": before}, {"name": name})


def _end_sessions(tx: Session, user_id: str) -> None:
    tx.execute(delete(AppSession).where(AppSession.user_id == user_id))
    # Left over from v1.0.x. A rollback must not bring them back.
    tx.execute(delete(BetterAuthSession).where(BetterAuthSession.user_id == user_id))


def revoke_access_tokens(tx: Session, actor: Actor | None, user_id: str) -> None:
    now = utc_now()
    revoked = tx.scalars(
        update(AccessToken)
        .where(AccessToken.user_id == user_id, AccessToken.revoked_at.is_(None))
        .values(revoked_at=now)
        .returning(AccessToken.id)
    ).all()
    for token_id in sorted(revoked):
        record_audit(
            tx,
            AuditEvent(
                actor=actor,
                action=AuditAction.REVOKE,
                target_type=AuditTargetType.ACCESS_TOKEN,
                target_id=token_id,
                before={"revokedAt": None},
                after={"revokedAt": now},
            ),
        )
