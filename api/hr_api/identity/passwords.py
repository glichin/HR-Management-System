"""Passwords we hand out. Keycloak stores and checks all of them."""

import secrets

from hr_api.errors import ErrorCode, ServiceError
from hr_api.fields import length, trim

# Without characters that look alike.
_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_TEMPORARY_LENGTH = 16
_MIN_LENGTH = 8
_MAX_LENGTH = 128


def temporary_password() -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(_TEMPORARY_LENGTH))


def check_password(password: str, username: str) -> None:
    """The realm's policy (docker/keycloak/setup/realm.json), with a clear message."""
    errors = []
    if length(password) < _MIN_LENGTH:
        errors.append(f"Use at least {_MIN_LENGTH} characters.")
    if length(password) > _MAX_LENGTH:
        errors.append(f"Use at most {_MAX_LENGTH} characters.")
    if trim(password).lower() == username.lower():
        errors.append("The password must not be your username.")
    if errors:
        raise ServiceError(ErrorCode.VALIDATION, " ".join(errors), {"password": errors})
