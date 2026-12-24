import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.orm import Session

from hr_api.db import Database
from hr_api.models import Employee, EmploymentStatus, Role, User
from hr_api.settings import KeycloakConfig

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
APP_URL = "https://hr.test"
KEYCLOAK_SETTINGS: dict[str, Any] = {
    "keycloak_public_url": f"{APP_URL}/auth",
    "keycloak_internal_url": "http://keycloak.test:8080/auth",
    "keycloak_client_secret": SecretStr("test-only-client-secret-0123456789"),
    "better_auth_url": APP_URL,
}
KEYCLOAK_CONFIG = KeycloakConfig(
    public_url=KEYCLOAK_SETTINGS["keycloak_public_url"],
    internal_url=KEYCLOAK_SETTINGS["keycloak_internal_url"],
    client_id="hr-api",
    client_secret=KEYCLOAK_SETTINGS["keycloak_client_secret"],
    app_url=APP_URL,
)


class HeaderSessionProvider:
    """Test only: trusts request headers. Never import this from hr_api."""

    def identify(self, request: Request) -> str | None:
        return request.headers.get("x-test-user")


def signed_in(user_id: str) -> dict[str, str]:
    return {"x-test-user": user_id}


def retire_logins(database: Database) -> None:
    """Puts logins and jobs of earlier tests out of the way. Nothing is deleted."""
    with database.transaction() as tx:
        tx.execute(
            text(
                "UPDATE users SET disabled_at = coalesce(disabled_at, now()),"
                " username = 'old' || left(replace(id, '-', ''), 24),"
                " email = id || '@users.invalid', email_is_placeholder = true,"
                " keycloak_user_id = NULL, login_state = 'PENDING'"
            )
        )
        tx.execute(text("UPDATE identity_jobs SET completed_at = now() WHERE completed_at IS NULL"))


def add_employee(tx: Session, *, terminated: bool = False, **columns: Any) -> Employee:
    if terminated:
        columns |= {"employment_status": EmploymentStatus.TERMINATED, "terminated_at": NOW}
    employee = Employee(**{"first_name": "Test", "last_name": "Person"} | columns)
    tx.add(employee)
    tx.flush()
    return employee


def add_user(tx: Session, role: Role, *, terminated: bool = False, **columns: Any) -> str:
    """A login with its employee. Returns the user id."""
    user_id = str(uuid.uuid4())
    username = columns.pop("username", f"user{user_id[:8]}")
    if "employee_id" not in columns:
        columns["employee_id"] = add_employee(tx, terminated=terminated).id
    tx.add(
        User(
            id=user_id,
            name=username,
            username=username,
            email=f"{username}@users.invalid",
            email_is_placeholder=True,
            role=role,
            **columns,
        )
    )
    tx.flush()
    return user_id
