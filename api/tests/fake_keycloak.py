"""Just enough of Keycloak to test the API's side, including answers a real one
would never give. tests/test_keycloak_e2e.py uses the real one."""

import hashlib
import time
import uuid
from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, parse_qsl, urlsplit

import httpx2
from joserfc import jwt
from joserfc.jwk import KeySet, RSAKey

from hr_api.sign_in.keycloak import BACKCHANNEL_LOGOUT_EVENT
from tests.support import APP_URL, KEYCLOAK_SETTINGS

ISSUER = f"{KEYCLOAK_SETTINGS['keycloak_public_url']}/realms/hr"
CLIENT_ID = "hr-api"


def new_key(kid: str) -> RSAKey:
    return RSAKey.generate_key(2048, {"kid": kid, "use": "sig", "alg": "RS256"})


def sign(claims: dict[str, Any], key: RSAKey) -> str:
    return jwt.encode({"alg": "RS256", "kid": key.kid}, claims, key)


@dataclass
class FakeKeycloak:
    key: RSAKey = field(default_factory=lambda: new_key("one"))
    down: bool = False
    # Answers, but not yet with the realm.
    starting: bool = False
    # Merged into the next ID tokens; None removes a claim.
    claims: dict[str, Any] = field(default_factory=dict)
    signing_key: RSAKey | None = None
    ended_sessions: list[str] = field(default_factory=list)
    keys_served: int = 0
    checks: int = 0
    _codes: dict[str, dict[str, str]] = field(default_factory=dict)

    def authorize(self, location: str, user_id: str) -> str:
        """The user signs in on Keycloak's page. Returns the callback address."""
        url = urlsplit(location)
        assert f"{url.scheme}://{url.netloc}{url.path}" == f"{ISSUER}/protocol/openid-connect/auth"
        request = dict(parse_qsl(url.query))
        assert request["client_id"] == CLIENT_ID
        assert request["response_type"] == "code"
        assert request["code_challenge_method"] == "S256"
        assert request["redirect_uri"] == f"{APP_URL}/api/auth/callback"
        code = uuid.uuid4().hex
        self._codes[code] = request | {"sub": user_id}
        return f"/api/auth/callback?state={request['state']}&iss={ISSUER}&code={code}"

    def logout_token(self, session_id: str | None, **changes: Any) -> str:
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "iat": now,
            "exp": now + 120,
            "jti": uuid.uuid4().hex,
            "sid": session_id,
            "events": {BACKCHANNEL_LOGOUT_EVENT: {}},
        } | changes
        return sign(
            {k: v for k, v in claims.items() if v is not None}, self.signing_key or self.key
        )

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if self.down:
            raise httpx2.ConnectError("refused")
        prefix = "/auth/realms/hr/protocol/openid-connect/"
        assert request.url.host == "keycloak.test"
        if request.url.path == "/auth/realms/hr":
            self.checks += 1
            return httpx2.Response(503 if self.starting else 200)
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        match request.url.path.removeprefix(prefix):
            case "certs":
                self.keys_served += 1
                return httpx2.Response(200, json=KeySet([self.key]).as_dict(private=False))
            case "token":
                return self._token(form)
            case "logout":
                self.ended_sessions.append(form["id_token_hint"])
                return httpx2.Response(200)
        return httpx2.Response(404)

    def _token(self, form: dict[str, str]) -> httpx2.Response:
        # As in Keycloak, a code works once.
        request = self._codes.pop(form["code"], None)
        challenge = urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest())
        if (
            request is None
            or form["redirect_uri"] != request["redirect_uri"]
            or challenge.rstrip(b"=").decode() != request["code_challenge"]
        ):
            return httpx2.Response(400, json={"error": "invalid_grant"})
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "azp": CLIENT_ID,
            "iat": now,
            "exp": now + 300,
            "sub": request["sub"],
            "nonce": request["nonce"],
            "sid": uuid.uuid4().hex,
        } | self.claims
        id_token = sign(
            {k: v for k, v in claims.items() if v is not None}, self.signing_key or self.key
        )
        return httpx2.Response(
            200,
            json={"access_token": "secret-access", "token_type": "Bearer", "id_token": id_token},
        )
