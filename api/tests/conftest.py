import hashlib
from collections.abc import Iterator
from contextlib import nullcontext

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from hr_api.app import create_app
from hr_api.db import Database
from hr_api.identity.accounts import Accounts
from hr_api.identity.keycloak_admin import KeycloakAdmin
from hr_api.settings import Settings
from tests.fake_keycloak_admin import FakeKeycloakAdmin
from tests.support import (
    APP_URL,
    KEYCLOAK_CONFIG,
    KEYCLOAK_SETTINGS,
    HeaderSessionProvider,
    retire_logins,
)


@pytest.fixture(scope="session")
def settings() -> Settings:
    settings = Settings()
    name = settings.sqlalchemy_url.database or ""
    if not name.endswith(("_test", "_it")):
        pytest.exit(f'Refusing to test on database "{name}": its name must end in _test or _it')
    return settings


@pytest.fixture(scope="session")
def committed_url(settings: Settings) -> URL | None:
    """A copy of the test database for tests that really commit.

    It is made once per schema version and kept, so the other tests still start
    from an empty database. None if this role may not create databases.
    """
    url = settings.sqlalchemy_url
    source = create_engine(url)
    with source.connect() as connection:
        migrations = connection.scalars(
            text("SELECT migration_name FROM _prisma_migrations ORDER BY migration_name")
        ).all()
    source.dispose()
    version = hashlib.sha256("\n".join(migrations).encode()).hexdigest()[:8]
    copy = url.set(database=f"{url.database}_commits_{version}")
    server = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    quote = server.dialect.identifier_preparer.quote
    with server.connect() as connection:
        allowed = connection.scalar(
            text("SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname = current_user")
        )
        exists = connection.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": copy.database}
        )
        if allowed and not exists:
            name, template = quote(copy.database or ""), quote(url.database or "")
            connection.execute(text(f"CREATE DATABASE {name} TEMPLATE {template}"))
    server.dispose()
    return copy if allowed or exists else None


# After committed_url, because a database with connections cannot be copied.
@pytest.fixture(scope="session")
def app(settings: Settings, committed_url: URL | None) -> Iterator[FastAPI]:  # noqa: ARG001
    with_keycloak = settings.model_copy(update=KEYCLOAK_SETTINGS)
    app = create_app(with_keycloak, session_provider=HeaderSessionProvider())
    yield app
    app.state.database.close()


@pytest.fixture(scope="session")
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url=APP_URL, follow_redirects=False) as client:
        yield client


@pytest.fixture
def database(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> Iterator[Database]:
    """The app's database. Everything a test writes is rolled back after it.

    Each Database.transaction() becomes a savepoint on one shared connection, so
    commits and rollbacks still behave as usual within the test.
    """
    database = app.state.database
    assert isinstance(database, Database)
    with database.engine.connect() as connection:
        # Without this outer transaction the first session would really commit.
        outer = connection.begin()
        sessions = sessionmaker(
            connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        monkeypatch.setattr(database, "_sessions", sessions)
        # A lock on another connection would not see this one's data.
        monkeypatch.setattr(database, "exclusive", lambda _name: nullcontext(database))
        yield database
        outer.rollback()


@pytest.fixture
def committed(committed_url: URL | None) -> Iterator[Database]:
    """For tests with several connections. They really commit, and earlier rows stay."""
    if committed_url is None:
        pytest.skip("The database role may not create databases")
    database = Database(committed_url)
    retire_logins(database)
    yield database
    database.close()


@pytest.fixture
def keycloak() -> FakeKeycloakAdmin:
    return FakeKeycloakAdmin()


@pytest.fixture
def keycloak_admin(keycloak: FakeKeycloakAdmin) -> KeycloakAdmin:
    return KeycloakAdmin(KEYCLOAK_CONFIG, httpx2.MockTransport(keycloak.handle))


@pytest.fixture
def accounts(app: FastAPI, database: Database, keycloak_admin: KeycloakAdmin) -> Iterator[Accounts]:
    """The app's own, in front of the fake Keycloak."""
    before = app.state.accounts
    app.state.accounts = Accounts(database, keycloak_admin)
    yield app.state.accounts
    app.state.accounts = before
