import pytest
from pydantic import ValidationError

from hr_api.settings import Settings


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
