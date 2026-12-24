from typing import Annotated, Literal

from pydantic import AfterValidator, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

LogLevel = Literal["fatal", "error", "warn", "info", "debug", "trace"]


def _check_database_url(value: SecretStr) -> SecretStr:
    message = "must be a postgres:// or postgresql:// URL with a database name"
    try:
        url = make_url(value.get_secret_value())
    except ArgumentError, ValueError:
        raise ValueError(message) from None
    if url.drivername not in ("postgres", "postgresql") or not url.database:
        raise ValueError(message)
    return value


class Settings(BaseSettings):
    """Environment variables, validated at startup. Empty means not set."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
        frozen=True,
        # A rejected DATABASE_URL must not print its password.
        hide_input_in_errors=True,
    )

    database_url: Annotated[SecretStr, AfterValidator(_check_database_url)]
    log_level: LogLevel = "info"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    # Serves /docs and /openapi.json. For development.
    api_docs: bool = False

    @property
    def sqlalchemy_url(self) -> URL:
        url = make_url(self.database_url.get_secret_value())
        return url.set(drivername="postgresql+psycopg")
