"""Creates the logins of v1.0.x in Keycloak, with their password hashes (ADR-0013 section 5)."""

import json
import logging
import re
from base64 import b64decode
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update

from hr_api.db import Database
from hr_api.identity.keycloak_admin import KeycloakAdmin
from hr_api.models import BetterAuthAccount, Employee, EmploymentStatus, LoginState, User

logger = logging.getLogger(__name__)

_ARGON2ID = re.compile(
    r"\$argon2id\$v=19\$m=([0-9]+),t=([0-9]+),p=([0-9]+)\$([A-Za-z0-9+/]+)\$([A-Za-z0-9+/]+)"
)


@dataclass(slots=True)
class ImportResult:
    created: int = 0
    # Already in Keycloak from a run that stopped halfway.
    linked: int = 0
    # Without a usable password. They need a reset.
    skipped: int = 0


def _padded(value: str) -> str:
    """Keycloak compares hashes as padded base64 text."""
    return value + "=" * (-len(value) % 4)


def keycloak_credential(stored: str) -> dict[str, Any] | None:
    """An argon2id hash of v1.0.x as a Keycloak credential."""
    match = _ARGON2ID.fullmatch(stored)
    if match is None:
        return None
    memory, iterations, parallelism, salt, value = match.groups()
    return {
        "type": "password",
        "credentialData": json.dumps(
            {
                "algorithm": "argon2",
                "hashIterations": int(iterations),
                "additionalParameters": {
                    "type": ["id"],
                    "version": ["1.3"],
                    "hashLength": [str(len(b64decode(_padded(value))))],
                    "memory": [memory],
                    "parallelism": [parallelism],
                },
            }
        ),
        "secretData": json.dumps({"value": _padded(value), "salt": _padded(salt)}),
    }


def import_users(database: Database, keycloak: KeycloakAdmin) -> ImportResult:
    """Can be repeated. Only logins that are not linked to Keycloak yet are touched,
    and a user that exists there keeps their password."""
    result = ImportResult()
    with database.transaction() as tx:
        user_ids = list(
            tx.scalars(
                select(User.id)
                .where(User.keycloak_user_id.is_(None), User.login_state == LoginState.ACTIVE)
                .order_by(User.id)
            )
        )
    for user_id in user_ids:
        with database.exclusive(user_id) as locked:
            _import_user(locked, keycloak, user_id, result)
    return result


def _import_user(
    database: Database, keycloak: KeycloakAdmin, user_id: str, result: ImportResult
) -> None:
    with database.transaction() as tx:
        user = tx.execute(
            select(
                User.username,
                User.keycloak_user_id,
                User.login_state,
                User.must_change_password,
                User.disabled_at,
                Employee.employment_status,
                BetterAuthAccount.password,
            )
            .outerjoin(Employee, Employee.id == User.employee_id)
            .outerjoin(
                BetterAuthAccount,
                (BetterAuthAccount.user_id == User.id)
                & (BetterAuthAccount.provider_id == "credential"),
            )
            .where(User.id == user_id)
            .limit(1)
        ).one()
    if user.keycloak_user_id is not None or user.login_state is not LoginState.ACTIVE:
        # A reset was faster.
        return
    credential = keycloak_credential(user.password) if user.password else None
    if credential is None:
        logger.warning("User %s has no usable password and needs a reset", user_id)
        result.skipped += 1
        return
    enabled = user.disabled_at is None and user.employment_status is not EmploymentStatus.TERMINATED
    # One call, so a user in Keycloak always has a password.
    keycloak_id = keycloak.create_user(
        user.username,
        enabled=enabled,
        credential=credential,
        must_change_password=user.must_change_password,
    )
    if keycloak_id is not None:
        result.created += 1
    else:
        existing = keycloak.find_user(user.username)
        if existing is None:
            logger.warning("Keycloak refuses the username of user %s", user_id)
            result.skipped += 1
            return
        if existing.enabled and not enabled:
            keycloak.set_enabled(existing.id, False)
        keycloak_id = existing.id
        result.linked += 1
    with database.transaction() as tx:
        tx.execute(update(User).where(User.id == user_id).values(keycloak_user_id=keycloak_id))
