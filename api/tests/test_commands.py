"""The commands in the API image, with the database and Keycloak of the tests."""

import io
import sys
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import select

from hr_api import commands, create_admin, dev_logins, import_users
from hr_api.db import Database
from hr_api.errors import ServiceError
from hr_api.identity.keycloak_admin import KeycloakAdmin
from hr_api.models import AuditLog, Employee, LoginState, Role, User
from hr_api.settings import Settings
from hr_api.sign_in.keycloak import KeycloakUnavailableError
from tests.fake_keycloak_admin import FakeKeycloakAdmin
from tests.support import KEYCLOAK_SETTINGS, add_user

PASSWORD = "a-long-test-password"


@pytest.fixture(autouse=True)
def environment(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    database: Database,
    keycloak_admin: KeycloakAdmin,
) -> None:
    @contextmanager
    def connected(command: str, _settings: Settings) -> Iterator[tuple[Database, KeycloakAdmin]]:
        try:
            yield database, keycloak_admin
        except ServiceError as exc:
            commands.fail(command, exc.message)
        except KeycloakUnavailableError as exc:
            commands.fail(command, f"Keycloak cannot be reached ({exc})")

    configured = settings.model_copy(update=KEYCLOAK_SETTINGS)
    for module in (create_admin, import_users, dev_logins):
        monkeypatch.setattr(module, "connected", connected)
        monkeypatch.setattr(module, "load_settings", lambda _command: configured)
    for name in ("USERNAME", "FIRST_NAME", "LAST_NAME", "EMAIL"):
        monkeypatch.delenv(f"CREATE_ADMIN_{name}", raising=False)


def run(monkeypatch: pytest.MonkeyPatch, *arguments: str, stdin: str | None = None) -> None:
    if stdin is not None:
        arguments = (*arguments, "--password-stdin")
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin.encode())))
    monkeypatch.setattr(sys, "argv", ["create-admin", *arguments])
    create_admin.main()


def admin(database: Database, username: str = "boss") -> User:
    with database.transaction() as tx:
        return tx.scalars(select(User).where(User.username == username)).one()


def test_a_generated_password_is_shown_once_and_temporary(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    database: Database,
    keycloak: FakeKeycloakAdmin,
) -> None:
    run(monkeypatch, "--username", " Boss ", "--email", "Boss@Example.com")
    password = keycloak.named("boss").password
    assert password is not None
    assert capsys.readouterr().out.count(password) == 1
    assert keycloak.named("boss").required_actions == ["UPDATE_PASSWORD"]
    user = admin(database)
    assert (user.role, user.login_state) == (Role.HR_ADMIN, LoginState.ACTIVE)
    assert (user.name, user.email, user.must_change_password) == (
        "HR Admin",
        "boss@example.com",
        True,
    )
    with database.transaction() as tx:
        employee = tx.scalars(select(Employee)).one()
        entries = tx.scalars(select(AuditLog).order_by(AuditLog.id)).all()
    assert (employee.first_name, employee.email) == ("HR", "boss@example.com")
    assert [(e.action, e.target_type, e.actor_user_id) for e in entries] == [
        ("CREATE", "EMPLOYEE", None),
        ("CREATE", "ACCOUNT", None),
    ]

    run(monkeypatch, "--username", "boss")
    output = capsys.readouterr().out
    assert "nothing changed" in output
    assert "password" not in output
    assert keycloak.named("boss").password == password


def test_a_password_from_stdin(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    database: Database,
    keycloak: FakeKeycloakAdmin,
) -> None:
    run(monkeypatch, "--username", "boss", "--first-name", "Ada", stdin=f"{PASSWORD}\r\n")
    assert PASSWORD not in capsys.readouterr().out
    assert keycloak.named("boss").password == PASSWORD
    assert keycloak.named("boss").required_actions == []
    assert (admin(database).name, admin(database).must_change_password) == ("Ada Admin", False)


def test_a_weak_password_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, database: Database, keycloak: FakeKeycloakAdmin
) -> None:
    with pytest.raises(SystemExit):
        run(monkeypatch, "--username", "boss", stdin="short")
    with database.transaction() as tx:
        assert tx.scalar(select(User.id)) is None
    assert keycloak.users == {}


def test_keycloak_is_down(
    monkeypatch: pytest.MonkeyPatch, database: Database, keycloak: FakeKeycloakAdmin
) -> None:
    keycloak.stop()
    with pytest.raises(SystemExit, match="Keycloak cannot be reached"):
        run(monkeypatch, "--username", "boss")
    with database.transaction() as tx:
        assert tx.scalar(select(User.id)) is None


@pytest.mark.parametrize("calls_before_the_outage", range(1, 6))
def test_repeating_finishes_what_an_outage_stopped(
    monkeypatch: pytest.MonkeyPatch,
    database: Database,
    keycloak: FakeKeycloakAdmin,
    calls_before_the_outage: int,
) -> None:
    keycloak.stops_at = calls_before_the_outage
    with pytest.raises(SystemExit, match="run the same command again"):
        run(monkeypatch, "--username", "boss", stdin=PASSWORD)
    assert admin(database).login_state is LoginState.PENDING
    keycloak.start()
    run(monkeypatch, "--username", "boss", stdin=PASSWORD)
    assert admin(database).login_state is LoginState.ACTIVE
    assert keycloak.named("boss").password == PASSWORD


def test_an_employee_is_not_promoted(monkeypatch: pytest.MonkeyPatch, database: Database) -> None:
    with database.transaction() as tx:
        add_user(tx, Role.EMPLOYEE, username="boss")
    with pytest.raises(SystemExit, match="is not an HR admin"):
        run(monkeypatch, "--username", "boss")


@pytest.mark.parametrize("arguments", [(), ("--username", " "), ("--username", "a-b")])
def test_a_username_is_needed(monkeypatch: pytest.MonkeyPatch, arguments: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit, match="username"):
        run(monkeypatch, *arguments)


def test_dev_logins_only_run_on_localhost(keycloak: FakeKeycloakAdmin) -> None:
    with pytest.raises(SystemExit, match="refused"):
        dev_logins.main()
    assert keycloak.calls == []


def test_import_reports_counts(capsys: pytest.CaptureFixture[str]) -> None:
    import_users.main()
    assert "0 created, 0 linked, 0 without" in capsys.readouterr().out


def test_failures_end_with_one_line(settings: Settings) -> None:
    configured = settings.model_copy(
        update=KEYCLOAK_SETTINGS | {"keycloak_internal_url": "http://127.0.0.1:9/auth"}
    )
    with (
        pytest.raises(SystemExit, match=r"Keycloak cannot be reached at http://127\.0\.0\.1:9"),
        commands.connected("test", configured) as (_, keycloak),
    ):
        keycloak.check()
