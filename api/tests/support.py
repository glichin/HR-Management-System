import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from pydantic import SecretStr
from sqlalchemy.orm import Session

from hr_api.models import Employee, EmploymentStatus, Role, User

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
APP_URL = "https://hr.test"
KEYCLOAK_SETTINGS: dict[str, Any] = {
    "keycloak_public_url": f"{APP_URL}/auth",
    "keycloak_internal_url": "http://keycloak.test:8080/auth",
    "keycloak_client_secret": SecretStr("test-only-client-secret-0123456789"),
    "better_auth_url": APP_URL,
}


class HeaderSessionProvider:
    """Test only: trusts request headers. Never import this from hr_api."""

    def identify(self, request: Request) -> str | None:
        return request.headers.get("x-test-user")


def signed_in(user_id: str) -> dict[str, str]:
    return {"x-test-user": user_id}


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
    username = f"user{user_id[:8]}"
    tx.add(
        User(
            id=user_id,
            name=username,
            username=username,
            email=f"{username}@users.invalid",
            email_is_placeholder=True,
            role=role,
            employee_id=add_employee(tx, terminated=terminated).id,
            **columns,
        )
    )
    tx.flush()
    return user_id
