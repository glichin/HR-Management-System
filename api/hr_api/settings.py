from dataclasses import dataclass
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

# As in libpq, for every part of the stack (docs/platform/deployment.md).
SslMode = Literal["disable", "prefer", "require", "verify-full"]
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


def _check_http_url(value: str) -> str:
    url = urlsplit(value)
    if url.scheme not in ("http", "https") or not url.hostname or url.query or url.fragment:
        raise ValueError("must be an http:// or https:// URL without a query")
    return value.rstrip("/")


HttpUrl = Annotated[str, AfterValidator(_check_http_url)]


@dataclass(frozen=True, slots=True, kw_only=True)
class KeycloakConfig:
    # As the browser sees it. The token issuer.
    public_url: str
    # As this service reaches it.
    internal_url: str
    client_id: str
    client_secret: SecretStr
    # Origin of the app, without a path.
    app_url: str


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

    # One URL, for development and tests. Compose sets APP_DB_* instead.
    database_url: Annotated[SecretStr, AfterValidator(_check_database_url)] | None = None
    app_db_host: str | None = None
    app_db_port: int = Field(default=5432, ge=1, le=65535)
    app_db_name: str | None = None
    app_db_user: str | None = None
    app_db_password: SecretStr | None = None
    app_db_sslmode: SslMode = "prefer"
    # A PEM file for verify-full. Without it, the public CAs are trusted.
    app_db_ssl_ca: str | None = None

    log_level: LogLevel = "info"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    # Serves /docs and /openapi.json. For development.
    api_docs: bool = False

    # Sign-in stays off, and every protected route closed, until all are set.
    keycloak_public_url: HttpUrl | None = None
    keycloak_internal_url: HttpUrl | None = None
    keycloak_client_id: str = "hr-api"
    # Also the source of the keys that encrypt cookies and stored ID tokens.
    keycloak_client_secret: Annotated[SecretStr, Field(min_length=32)] | None = None
    # The app's public URL. Keeps its v1.0.x name (ADR-0013 section 9).
    better_auth_url: HttpUrl | None = None

    @model_validator(mode="after")
    def _a_database_must_be_set(self) -> Self:
        if self.app_db_host is None:
            if self.database_url is None:
                raise ValueError("database_url must be set, or APP_DB_HOST and the other APP_DB_*")
        elif not (self.app_db_name and self.app_db_user and self.app_db_password):
            raise ValueError("APP_DB_NAME, APP_DB_USER and APP_DB_PASSWORD must be set")
        if self.app_db_ssl_ca is not None and self.app_db_sslmode != "verify-full":
            raise ValueError("APP_DB_SSL_CA needs APP_DB_SSLMODE=verify-full")
        return self

    @model_validator(mode="after")
    def _browsers_must_accept_our_cookies(self) -> Self:
        if self.keycloak is not None:
            app = urlsplit(self.keycloak.app_url)
            if app.scheme != "https" and app.hostname not in ("localhost", "127.0.0.1"):
                raise ValueError("BETTER_AUTH_URL must be https:// to sign in with Keycloak")
            if app.path:
                raise ValueError("BETTER_AUTH_URL must not have a path")
        return self

    @property
    def keycloak(self) -> KeycloakConfig | None:
        if (
            self.keycloak_public_url is None
            or self.keycloak_internal_url is None
            or self.keycloak_client_secret is None
            or self.better_auth_url is None
        ):
            return None
        return KeycloakConfig(
            public_url=self.keycloak_public_url,
            internal_url=self.keycloak_internal_url,
            client_id=self.keycloak_client_id,
            client_secret=self.keycloak_client_secret,
            app_url=self.better_auth_url,
        )

    @property
    def sqlalchemy_url(self) -> URL:
        if self.app_db_host is not None and self.app_db_password is not None:
            query: dict[str, str] = {"sslmode": self.app_db_sslmode}
            if self.app_db_sslmode == "verify-full":
                # Debian's file, because the OpenSSL inside psycopg has none.
                query["sslrootcert"] = self.app_db_ssl_ca or "/etc/ssl/certs/ca-certificates.crt"
            return URL.create(
                "postgresql+psycopg",
                username=self.app_db_user,
                password=self.app_db_password.get_secret_value(),
                host=self.app_db_host,
                port=self.app_db_port,
                database=self.app_db_name,
                query=query,
            )
        if self.database_url is None:
            raise ValueError("no database is set")
        url = make_url(self.database_url.get_secret_value())
        return url.set(drivername="postgresql+psycopg")
