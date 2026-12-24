"""App sessions. The cookie holds a random token, the database its SHA-256."""

import hashlib
import secrets
from datetime import timedelta

from fastapi import Request
from sqlalchemy import delete, select

from hr_api.auth import Actor, find_actor
from hr_api.clock import utc_now
from hr_api.db import Database
from hr_api.errors import ErrorCode, ServiceError
from hr_api.models import AppSession, Employee, User
from hr_api.sign_in.flow import SESSION_COOKIE, SESSION_SECONDS
from hr_api.sign_in.schemas import Me

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_origin(request: Request, app_url: str) -> None:
    """Stops writes that another site makes with the user's cookie."""
    if request.headers.get("origin") != app_url:
        raise ServiceError(ErrorCode.FORBIDDEN)


class CookieSessionProvider:
    def __init__(self, database: Database, app_url: str) -> None:
        self._database = database
        self._app_url = app_url

    def identify(self, request: Request) -> str | None:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        if request.method not in _SAFE_METHODS:
            check_origin(request, self._app_url)
        with self._database.transaction() as tx:
            return tx.scalar(
                select(AppSession.user_id).where(
                    AppSession.token_hash == _hash(token), AppSession.expires_at > utc_now()
                )
            )


def start_session(
    database: Database,
    *,
    keycloak_user_id: str,
    keycloak_session_id: str,
    sealed_id_token: str,
    replaces: str | None,
) -> str | None:
    """A new session token, or None if this user may not sign in.

    `replaces` is the session token the browser sent, if any. It is never
    reused, so a token planted in the browser gains nothing.
    """
    token = secrets.token_urlsafe(32)
    now = utc_now()
    with database.transaction() as tx:
        # Locked, so a reset at the same moment also ends this session.
        actor = find_actor(tx, User.keycloak_user_id == keycloak_user_id, lock=True)
        if actor is None:
            return None
        if replaces:
            tx.execute(delete(AppSession).where(AppSession.token_hash == _hash(replaces)))
        # Expired sessions of everyone. Two sign-ins at once skip each other's rows.
        expired = (
            select(AppSession.token_hash)
            .where(AppSession.expires_at <= now)
            .with_for_update(skip_locked=True)
        )
        tx.execute(delete(AppSession).where(AppSession.token_hash.in_(expired)))
        tx.add(
            AppSession(
                token_hash=_hash(token),
                user_id=actor.user_id,
                keycloak_session_id=keycloak_session_id,
                id_token=sealed_id_token,
                created_at=now,
                expires_at=now + timedelta(seconds=SESSION_SECONDS),
            )
        )
    return token


def end_session(database: Database, token: str) -> str | None:
    """Deletes the session. Returns its sealed ID token, or None if there was none."""
    with database.transaction() as tx:
        return tx.scalar(
            delete(AppSession)
            .where(AppSession.token_hash == _hash(token))
            .returning(AppSession.id_token)
        )


def end_keycloak_session(database: Database, keycloak_session_id: str) -> None:
    with database.transaction() as tx:
        tx.execute(delete(AppSession).where(AppSession.keycloak_session_id == keycloak_session_id))


def get_me(actor: Actor, database: Database) -> Me:
    with database.transaction() as tx:
        user = tx.execute(
            select(
                User.username,
                User.name,
                Employee.first_name,
                Employee.middle_name,
                Employee.last_name,
            )
            .outerjoin(Employee, Employee.id == User.employee_id)
            .where(User.id == actor.user_id)
        ).one()
    names = (user.first_name, user.middle_name, user.last_name)
    full_name = " ".join(name.strip() for name in names if name and name.strip())
    return Me(
        user_id=actor.user_id,
        employee_id=actor.employee_id,
        username=user.username,
        display_name=full_name or user.name or user.username,
        role=actor.role,
    )
