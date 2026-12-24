"""Keycloak as OpenID provider: authorization code flow, ID and logout tokens, sign-out.

The addresses are built from the settings, not discovered.
"""

import logging
import time
from dataclasses import dataclass, field
from threading import Lock

import httpx2
from authlib.integrations.httpx_client import OAuth2Client, OAuthError
from authlib.oauth2.claims import ClaimsOption, JWTClaims
from authlib.oidc.core import CodeIDToken
from joserfc import jwt
from joserfc.errors import InvalidKeyIdError, JoseError
from joserfc.jwk import KeySet

from hr_api.settings import KeycloakConfig

logger = logging.getLogger(__name__)

REALM = "hr"
CALLBACK_PATH = "/api/auth/callback"
BACKCHANNEL_LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"

_ALGORITHMS = ["RS256"]
_CLOCK_SKEW_SECONDS = 30
_TIMEOUT_SECONDS = 5
# Before the browser is sent to Keycloak. The answer is kept for a moment.
_CHECK_TIMEOUT_SECONDS = 1.5
_CHECK_MAX_AGE_SECONDS = 3
_KEYS_MAX_AGE_SECONDS = 3600
# A token with an unknown key id refreshes the keys, at most this often.
_KEYS_MIN_AGE_SECONDS = 60


class KeycloakUnavailableError(Exception):
    """Keycloak did not answer, or answered with a server error."""


class InvalidTokenError(Exception):
    """Keycloak refused the code, or a token is not valid for us."""


@dataclass(frozen=True, slots=True, kw_only=True)
class KeycloakLogin:
    user_id: str
    session_id: str
    id_token: str = field(repr=False)


class KeycloakClient:
    def __init__(
        self, config: KeycloakConfig, transport: httpx2.BaseTransport | None = None
    ) -> None:
        public = f"{config.public_url}/realms/{REALM}"
        internal = f"{config.internal_url}/realms/{REALM}/protocol/openid-connect"
        self.issuer = public
        self._realm_url = f"{config.internal_url}/realms/{REALM}"
        self._authorize_url = f"{public}/protocol/openid-connect/auth"
        self._token_url = f"{internal}/token"
        self._keys_url = f"{internal}/certs"
        self._logout_url = f"{internal}/logout"
        self._redirect_uri = config.app_url + CALLBACK_PATH
        self._client_id = config.client_id
        self._client_secret = config.client_secret
        self._transport = transport
        self._keys: KeySet | None = None
        self._keys_fetched_at = 0.0
        self._keys_lock = Lock()
        self._available = False
        self._checked_at: float | None = None
        self._check_lock = Lock()

    def _client(self) -> OAuth2Client:
        return OAuth2Client(
            client_id=self._client_id,
            client_secret=self._client_secret.get_secret_value(),
            scope="openid",
            redirect_uri=self._redirect_uri,
            code_challenge_method="S256",
            timeout=_TIMEOUT_SECONDS,
            transport=self._transport,
            # No proxy from the environment: Keycloak is on the internal network.
            trust_env=False,
        )

    def is_available(self) -> bool:
        """Whether Keycloak answers. If not, its pages would not open either."""
        # Others wait for the check that is running and use its answer.
        with self._check_lock:
            now = time.monotonic()
            if self._checked_at is None or now - self._checked_at > _CHECK_MAX_AGE_SECONDS:
                self._available = self._check()
                self._checked_at = time.monotonic()
            return self._available

    def _check(self) -> bool:
        try:
            with httpx2.Client(
                timeout=_CHECK_TIMEOUT_SECONDS, transport=self._transport, trust_env=False
            ) as client:
                client.get(self._realm_url).raise_for_status()
        except httpx2.HTTPError as exc:
            logger.error("Keycloak is unavailable: %s", type(exc).__name__)
            return False
        return True

    def authorization_url(
        self, *, state: str, nonce: str, code_verifier: str, extra: dict[str, str]
    ) -> str:
        with self._client() as client:
            url, _state = client.create_authorization_url(
                self._authorize_url,
                state=state,
                nonce=nonce,
                code_verifier=code_verifier,
                **extra,
            )
        return url

    def exchange_code(self, code: str, *, nonce: str, code_verifier: str) -> KeycloakLogin:
        """Trades the code for tokens. Only the ID token is kept."""
        try:
            with self._client() as client:
                tokens = client.fetch_token(
                    self._token_url,
                    grant_type="authorization_code",
                    code=code,
                    code_verifier=code_verifier,
                )
            id_token = tokens["id_token"]
            decoded = self._decode(id_token)
            claims = CodeIDToken(
                decoded.claims,
                decoded.header,
                {"iss": {"essential": True, "value": self.issuer}, "sid": {"essential": True}},
                {
                    "client_id": self._client_id,
                    "nonce": nonce,
                    "access_token": tokens["access_token"],
                },
            )
            claims.validate(leeway=_CLOCK_SKEW_SECONDS)
        except httpx2.HTTPError as exc:
            raise KeycloakUnavailableError(type(exc).__name__) from exc
        except (OAuthError, JoseError) as exc:
            raise InvalidTokenError(exc.error) from exc
        except (KeyError, ValueError) as exc:
            raise InvalidTokenError(type(exc).__name__) from exc
        return KeycloakLogin(
            user_id=str(claims["sub"]), session_id=str(claims["sid"]), id_token=id_token
        )

    def end_session(self, id_token: str) -> bool:
        """Ends the Keycloak session, server to server.

        The usual browser redirect would put the ID token in a URL, and no
        Keycloak token may reach the browser.
        """
        try:
            with httpx2.Client(
                timeout=_TIMEOUT_SECONDS, transport=self._transport, trust_env=False
            ) as client:
                response = client.post(
                    self._logout_url,
                    data={"id_token_hint": id_token, "client_id": self._client_id},
                )
                response.raise_for_status()
        except httpx2.HTTPError as exc:
            logger.warning("Could not end a Keycloak session: %s", type(exc).__name__)
            return False
        return True

    def logged_out_session(self, logout_token: str) -> str:
        """The Keycloak session id of a valid back-channel logout token."""
        required: ClaimsOption = {"essential": True}
        try:
            decoded = self._decode(logout_token)
            claims = JWTClaims(
                decoded.claims,
                decoded.header,
                {
                    "iss": {"essential": True, "value": self.issuer},
                    "aud": {"essential": True, "value": self._client_id},
                    "iat": required,
                    "exp": required,
                    "sid": required,
                },
            )
            claims.validate(leeway=_CLOCK_SKEW_SECONDS)
        except httpx2.HTTPError as exc:
            raise KeycloakUnavailableError(type(exc).__name__) from exc
        except JoseError as exc:
            raise InvalidTokenError(exc.error) from exc
        except ValueError as exc:
            raise InvalidTokenError(type(exc).__name__) from exc
        events = claims.get("events")
        # An ID token has a nonce and no events. It must not pass as a logout token.
        if (
            not isinstance(events, dict)
            or BACKCHANNEL_LOGOUT_EVENT not in events
            or "nonce" in claims
        ):
            raise InvalidTokenError("not_a_logout_token")
        return str(claims["sid"])

    def _decode(self, token: str) -> jwt.Token:
        """Checks the signature only."""
        try:
            return jwt.decode(token, self._key_set(_KEYS_MAX_AGE_SECONDS), _ALGORITHMS)
        except InvalidKeyIdError:
            return jwt.decode(token, self._key_set(_KEYS_MIN_AGE_SECONDS), _ALGORITHMS)

    def _key_set(self, max_age: float) -> KeySet:
        with self._keys_lock:
            if self._keys is None or time.monotonic() - self._keys_fetched_at > max_age:
                with httpx2.Client(
                    timeout=_TIMEOUT_SECONDS, transport=self._transport, trust_env=False
                ) as client:
                    response = client.get(self._keys_url)
                    response.raise_for_status()
                self._keys = KeySet.import_key_set(response.json())
                self._keys_fetched_at = time.monotonic()
            return self._keys
