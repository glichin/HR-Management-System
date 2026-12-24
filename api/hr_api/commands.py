"""What the commands of this image have in common."""

import logging.config
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from typing import NoReturn

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from hr_api.db import Database
from hr_api.errors import ServiceError
from hr_api.identity.keycloak_admin import KeycloakAdmin, KeycloakRefusedError
from hr_api.log import log_config
from hr_api.settings import Settings
from hr_api.sign_in.keycloak import KeycloakUnavailableError


def fail(command: str, message: str) -> NoReturn:
    sys.exit(f"{command}: {message}")


def load_settings(command: str) -> Settings:
    try:
        settings = Settings()
    except ValidationError as exc:
        fail(command, f"the settings are not valid.\n{exc}")
    if settings.keycloak is None:
        fail(
            command,
            "KEYCLOAK_PUBLIC_URL, KEYCLOAK_INTERNAL_URL, KEYCLOAK_CLIENT_SECRET"
            " and BETTER_AUTH_URL must be set.",
        )
    logging.config.dictConfig(log_config(settings.log_level))
    return settings


@contextmanager
def connected(command: str, settings: Settings) -> Iterator[tuple[Database, KeycloakAdmin]]:
    """The database and Keycloak. Expected failures end the command with one line."""
    if settings.keycloak is None:
        raise ValueError("Keycloak is not configured")
    database = Database(settings.sqlalchemy_url)
    keycloak = KeycloakAdmin(settings.keycloak)
    try:
        yield database, keycloak
    except ServiceError as exc:
        fail(command, exc.message)
    except KeycloakUnavailableError as exc:
        fail(
            command,
            f"Keycloak cannot be reached at {settings.keycloak.internal_url} ({exc})."
            " Start it, wait until it is healthy, and run this again.",
        )
    except KeycloakRefusedError as exc:
        fail(command, f"Keycloak refused ({exc}). Has the setup job run?")
    except OperationalError:
        fail(command, "the database cannot be reached.")
    finally:
        keycloak.close()
        database.close()
