from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from hr_api.app import create_app
from hr_api.db import Database
from hr_api.settings import Settings
from tests.support import APP_URL, KEYCLOAK_SETTINGS, HeaderSessionProvider


@pytest.fixture(scope="session")
def settings() -> Settings:
    settings = Settings()
    name = settings.sqlalchemy_url.database or ""
    if not name.endswith(("_test", "_it")):
        pytest.exit(f'Refusing to test on database "{name}": its name must end in _test or _it')
    return settings


@pytest.fixture(scope="session")
def app(settings: Settings) -> Iterator[FastAPI]:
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
        yield database
        outer.rollback()
