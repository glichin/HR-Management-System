from fastapi.testclient import TestClient
from sqlalchemy import select, text

from hr_api.db import Database
from hr_api.models import LoginState, Role, User
from tests.support import NOW, add_user, signed_in


def test_a_disabled_login_is_signed_out(client: TestClient, database: Database) -> None:
    with database.transaction() as tx:
        user_id = add_user(tx, Role.HR_ADMIN, disabled_at=NOW)
    response = client.get("/api/departments", headers=signed_in(user_id))
    assert response.status_code == 401


def test_a_session_of_an_unknown_user_is_signed_out(client: TestClient) -> None:
    response = client.get("/api/departments", headers=signed_in("nobody"))
    assert response.status_code == 401


def test_the_v1_password_flag_locks_nobody_out_and_stays(
    client: TestClient, database: Database
) -> None:
    with database.transaction() as tx:
        user_id = add_user(tx, Role.HR_ADMIN, must_change_password=True)
    response = client.get("/api/departments", headers=signed_in(user_id))
    assert response.status_code == 200
    # v1.0.x still needs it after a rollback.
    with database.transaction() as tx:
        assert tx.scalar(select(User.must_change_password).where(User.id == user_id)) is True


def test_a_login_written_by_v1_is_active_and_not_linked(database: Database) -> None:
    """v1.0.x does not know the columns that ADR-0013 added."""
    with database.transaction() as tx:
        tx.execute(
            text(
                "INSERT INTO users (id, name, username, email, updated_at)"
                " VALUES ('v1-user', 'V1', 'v1user', 'v1@example.com', now())"
            )
        )
        row = tx.execute(
            select(User.login_state, User.keycloak_user_id).where(User.id == "v1-user")
        ).one()
    assert (row.login_state, row.keycloak_user_id) == (LoginState.ACTIVE, None)
