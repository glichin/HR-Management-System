from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from hr_api.settings import Settings
from tests.support import KEYCLOAK_SETTINGS


@pytest.fixture(autouse=True)
def _no_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.mark.parametrize(
    "url", [None, "", "mysql://u:hunter2@db/x", "postgresql://u:hunter2@db", "hunter2"]
)
def test_a_bad_database_url_stops_startup_without_printing_it(
    monkeypatch: pytest.MonkeyPatch, url: str | None
) -> None:
    if url is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", url)
    with pytest.raises(ValidationError, match="database_url") as error:
        Settings()
    assert "hunter2" not in str(error.value)


def test_empty_optional_values_mean_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgres://u:p@db:5432/hr_web")
    monkeypatch.setenv("LOG_LEVEL", "")
    settings = Settings()
    assert settings.log_level == "info"
    assert settings.sqlalchemy_url.drivername == "postgresql+psycopg"


DATABASE_URL = SecretStr("postgresql://localhost/unused")


@pytest.mark.parametrize("missing", KEYCLOAK_SETTINGS)
def test_sign_in_stays_off_until_all_keycloak_settings_are_set(missing: str) -> None:
    assert Settings(database_url=DATABASE_URL, **KEYCLOAK_SETTINGS).keycloak is not None
    partial = {name: value for name, value in KEYCLOAK_SETTINGS.items() if name != missing}
    assert Settings(database_url=DATABASE_URL, **partial).keycloak is None


@pytest.mark.parametrize(
    "change",
    [
        {"keycloak_client_secret": SecretStr("hunter2")},
        {"better_auth_url": "http://hr.test"},
        {"better_auth_url": "https://hr.test/app"},
        {"keycloak_public_url": "hr.test/auth"},
    ],
)
def test_unsafe_keycloak_settings_stop_startup(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as error:
        Settings(database_url=DATABASE_URL, **(KEYCLOAK_SETTINGS | change))
    assert "hunter2" not in str(error.value)


APP_DB: dict[str, Any] = {
    "app_db_host": "db.example.com",
    "app_db_name": "app",
    "app_db_user": "app",
    "app_db_password": SecretStr("p@ss:/?#%&= '\"\\$x"),
}


def test_the_password_and_ssl_mode_reach_the_driver_unchanged() -> None:
    url = Settings(**APP_DB, app_db_sslmode="require").sqlalchemy_url
    assert url.password == "p@ss:/?#%&= '\"\\$x"
    assert (url.host, url.port, url.database) == ("db.example.com", 5432, "app")
    assert url.query == {"sslmode": "require"}


def test_verify_full_always_names_a_ca() -> None:
    own = Settings(**APP_DB, app_db_sslmode="verify-full", app_db_ssl_ca="/run/ca.pem")
    assert own.sqlalchemy_url.query["sslrootcert"] == "/run/ca.pem"
    public = Settings(**APP_DB, app_db_sslmode="verify-full")
    assert public.sqlalchemy_url.query["sslrootcert"] == "/etc/ssl/certs/ca-certificates.crt"


@pytest.mark.parametrize(
    "change",
    [
        {"app_db_sslmode": "verify_full"},
        {"app_db_ssl_ca": "/run/ca.pem"},
        {"app_db_password": None},
        {"app_db_host": None},
    ],
)
def test_bad_database_settings_stop_startup(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(**(APP_DB | change))
