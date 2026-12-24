"""What a sign-in needs between the redirect to Keycloak and the callback.

State, nonce and PKCE verifier travel in an encrypted, short-lived cookie, so
only the browser that started a sign-in can finish it.
"""

import hmac
import re
import secrets
from base64 import urlsafe_b64encode

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import Request, Response
from pydantic import BaseModel, ValidationError

from hr_api.settings import KeycloakConfig
from hr_api.sign_in.keycloak import KeycloakClient

# __Host- makes browsers insist on Secure, Path=/ and no Domain.
SESSION_COOKIE = "__Host-hr_session"
ATTEMPT_COOKIE = "__Host-hr_sign_in_"
ASK_PASSWORD_COOKIE = "__Host-hr_ask_password"  # noqa: S105

SESSION_SECONDS = 7 * 24 * 60 * 60
# As long as Keycloak keeps its login page open.
ATTEMPT_SECONDS = 30 * 60

DEFAULT_RETURN_PATH = "/"
_NOT_A_PAGE = re.compile(r"/(login|api|auth)([/?#]|$)")
_FORBIDDEN_CHARACTERS = re.compile(r"[\x00-\x1f\x7f\\]")


def safe_return_path(value: str | None) -> str:
    """`value` if it is a page of this app, else the start page."""
    if (
        value is None
        or len(value) > 1000
        or not value.startswith("/")
        or value.startswith("//")
        or _FORBIDDEN_CHARACTERS.search(value)
        or _NOT_A_PAGE.match(value)
    ):
        return DEFAULT_RETURN_PATH
    return value


class SignInAttempt(BaseModel):
    state: str
    nonce: str
    code_verifier: str
    return_path: str


def set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    response.set_cookie(
        name, value, max_age=max_age, path="/", secure=True, httponly=True, samesite="lax"
    )


def clear_cookie(response: Response, name: str) -> None:
    response.delete_cookie(name, path="/", secure=True, httponly=True, samesite="lax")


def _attempt_cookie(state: str) -> str:
    # 16 names: sign-ins in several tabs rarely collide, and abandoned ones
    # cannot pile up until the request headers are too large.
    return ATTEMPT_COOKIE + state[:1]


class SignIn:
    """Everything the sign-in routes need. One per app."""

    def __init__(self, config: KeycloakConfig, keycloak: KeycloakClient | None = None) -> None:
        self.app_url = config.app_url
        self.keycloak = keycloak or KeycloakClient(config)
        secret = config.client_secret.get_secret_value()
        self._attempts = _fernet(secret, "sign-in attempt")
        self._id_tokens = _fernet(secret, "id token")

    def begin(self, response: Response, return_path: str, extra: dict[str, str]) -> str:
        """Remembers a new attempt in a cookie. Returns Keycloak's address for it."""
        attempt = SignInAttempt(
            state=secrets.token_hex(32),
            nonce=secrets.token_urlsafe(32),
            code_verifier=secrets.token_urlsafe(48),
            return_path=return_path,
        )
        sealed = self._attempts.encrypt(attempt.model_dump_json().encode()).decode()
        set_cookie(response, _attempt_cookie(attempt.state), sealed, ATTEMPT_SECONDS)
        return self.keycloak.authorization_url(
            state=attempt.state,
            nonce=attempt.nonce,
            code_verifier=attempt.code_verifier,
            extra=extra,
        )

    def resume(self, request: Request, state: str) -> SignInAttempt | None:
        """The attempt this browser started with `state`."""
        sealed = request.cookies.get(_attempt_cookie(state))
        if sealed is None:
            return None
        try:
            attempt = SignInAttempt.model_validate_json(
                self._attempts.decrypt(sealed, ttl=ATTEMPT_SECONDS)
            )
        except InvalidToken, ValidationError:
            return None
        return attempt if hmac.compare_digest(attempt.state.encode(), state.encode()) else None

    @staticmethod
    def forget(response: Response, state: str) -> None:
        clear_cookie(response, _attempt_cookie(state))

    def seal_id_token(self, id_token: str) -> str:
        return self._id_tokens.encrypt(id_token.encode()).decode()

    def open_id_token(self, sealed: str) -> str | None:
        """None if the client secret has changed since."""
        try:
            return self._id_tokens.decrypt(sealed).decode()
        except InvalidToken:
            return None


def _fernet(secret: str, purpose: str) -> Fernet:
    key = HKDF(SHA256(), length=32, salt=None, info=f"hr-api {purpose}".encode())
    return Fernet(urlsafe_b64encode(key.derive(secret.encode())))
