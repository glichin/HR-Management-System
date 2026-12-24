"""Passwords that users changed on Keycloak's page.

Keycloak only records the change. We write the audit entry and end the user's
other sessions, here and in Keycloak, once per event. An event counts as handled
when its identity job is committed. Until then the next poll repeats it.
"""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert

from hr_api.audit import REDACTED, REDACTED_CHANGED, AuditEvent, record_audit
from hr_api.auth import Actor
from hr_api.clock import truncate_to_ms, utc_now
from hr_api.db import Database
from hr_api.identity.accounts import RETRY_ERRORS, describe
from hr_api.identity.keycloak_admin import KeycloakAdmin, PasswordChange
from hr_api.models import (
    AppSession,
    AuditAction,
    AuditTargetType,
    IdentityJob,
    IdentityJobKind,
    User,
)

logger = logging.getLogger(__name__)


def handle_password_changes(database: Database, keycloak: KeycloakAdmin, since_ms: int) -> bool:
    """Handles every new event after `since_ms`. False if one must be repeated."""
    all_done = True
    for change in _unhandled(database, keycloak.password_changes(since_ms)):
        try:
            _handle(database, keycloak, change)
        except RETRY_ERRORS as exc:
            logger.warning("A password change will be handled again: %s", describe(exc))
            all_done = False
    return all_done


def _unhandled(database: Database, changes: Sequence[PasswordChange]) -> list[PasswordChange]:
    if not changes:
        return []
    ids = [change.event_id for change in changes]
    with database.transaction() as tx:
        handled = set(
            tx.scalars(
                select(IdentityJob.keycloak_event_id).where(IdentityJob.keycloak_event_id.in_(ids))
            )
        )
    return [change for change in changes if change.event_id not in handled]


def _handle(database: Database, keycloak: KeycloakAdmin, change: PasswordChange) -> None:
    with database.transaction() as tx:
        user = tx.execute(
            select(User.id, User.employee_id, User.role).where(
                User.keycloak_user_id == change.user_id
            )
        ).one_or_none()
    if user is None:
        return
    # Keycloak's first: an old session there could start a new one here without
    # the new password. It keeps whole seconds only, hence the comparison.
    old = [
        session.id
        for session in keycloak.list_sessions(change.user_id)
        if session.id != change.session_id and session.started // 1000 <= change.time // 1000
    ]
    for session_id in old:
        keycloak.end_session(session_id)

    changed_at = truncate_to_ms(datetime.fromtimestamp(change.time / 1000, UTC))
    with database.transaction() as tx:
        job = tx.scalar(
            insert(IdentityJob)
            .values(
                user_id=user.id,
                kind=IdentityJobKind.PASSWORD_CHANGED,
                keycloak_event_id=change.event_id,
                created_at=changed_at,
                completed_at=utc_now(),
            )
            .on_conflict_do_nothing(index_elements=[IdentityJob.keycloak_event_id])
            .returning(IdentityJob.id)
        )
        if job is None:
            # Another API process was faster.
            return
        tx.execute(
            delete(AppSession).where(
                AppSession.user_id == user.id,
                AppSession.keycloak_session_id != (change.session_id or ""),
                or_(
                    AppSession.created_at <= changed_at,
                    AppSession.keycloak_session_id.in_(old),
                ),
            )
        )
        record_audit(
            tx,
            AuditEvent(
                actor=Actor(user_id=user.id, employee_id=user.employee_id, role=user.role),
                action=AuditAction.UPDATE,
                target_type=AuditTargetType.ACCOUNT,
                target_id=user.id,
                before={"password": REDACTED},
                after={"password": REDACTED_CHANGED},
                at=changed_at,
            ),
        )
