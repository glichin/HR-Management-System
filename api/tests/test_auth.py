from fastapi.testclient import TestClient

from hr_api.db import Database
from hr_api.models import Role
from tests.support import NOW, add_user, signed_in


def test_a_disabled_login_is_signed_out(client: TestClient, database: Database) -> None:
    with database.transaction() as tx:
        user_id = add_user(tx, Role.HR_ADMIN, disabled_at=NOW)
    response = client.get("/api/departments", headers=signed_in(user_id))
    assert response.status_code == 401


def test_a_session_of_an_unknown_user_is_signed_out(client: TestClient) -> None:
    response = client.get("/api/departments", headers=signed_in("nobody"))
    assert response.status_code == 401


def test_a_forced_password_change_comes_first(client: TestClient, database: Database) -> None:
    with database.transaction() as tx:
        user_id = add_user(tx, Role.HR_ADMIN, must_change_password=True)
    response = client.get("/api/departments", headers=signed_in(user_id))
    assert response.status_code == 403
    assert response.json() == {
        "code": "FORBIDDEN",
        "message": "Change your password to continue.",
    }
