"""The part of Keycloak's admin API we need, as the service account of `hr-api`.

Every call can be repeated. Errors name the call and the status only: the
answers may contain usernames.
"""

import time
from dataclasses import dataclass
from threading import Lock
from typing import Any, Literal

import httpx2

from hr_api.settings import KeycloakConfig
from hr_api.sign_in.keycloak import REALM, KeycloakUnavailableError

# Ending a session makes Keycloak call our back-channel logout before it answers.
_TIMEOUT_SECONDS = 10
PAGE_SIZE = 100


class KeycloakRefusedError(Exception):
    """Keycloak answered, but did not do what we asked."""


KEYCLOAK_ERRORS = (KeycloakUnavailableError, KeycloakRefusedError)


@dataclass(frozen=True, slots=True, kw_only=True)
class KeycloakUser:
    id: str
    username: str
    enabled: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class KeycloakSession:
    id: str
    # Milliseconds since 1970, cut to the second.
    started: int


@dataclass(frozen=True, slots=True, kw_only=True)
class PasswordChange:
    """The user chose a new password on Keycloak's page."""

    event_id: str
    user_id: str
    # The session it was changed in.
    session_id: str | None
    # Milliseconds since 1970.
    time: int


def _user(body: dict[str, Any]) -> KeycloakUser:
    return KeycloakUser(id=body["id"], username=body["username"], enabled=body["enabled"])


class KeycloakAdmin:
    def __init__(
        self, config: KeycloakConfig, transport: httpx2.BaseTransport | None = None
    ) -> None:
        self._token_url = f"{config.internal_url}/realms/{REALM}/protocol/openid-connect/token"
        self._admin_url = f"{config.internal_url}/admin/realms/{REALM}"
        self._client_id = config.client_id
        self._client_secret = config.client_secret
        # No proxy from the environment: Keycloak is on the internal network.
        self._http = httpx2.Client(timeout=_TIMEOUT_SECONDS, transport=transport, trust_env=False)
        self._token = ""
        self._token_expires = 0.0
        self._token_lock = Lock()

    def close(self) -> None:
        self._http.close()

    def check(self) -> None:
        """Raises if Keycloak is not there or does not accept us."""
        self._call("find users", "GET", "/users", params={"max": "1"})

    def get_user(self, user_id: str) -> KeycloakUser | None:
        response = self._call("get a user", "GET", f"/users/{user_id}", allowed=(404,))
        return None if response.status_code == 404 else _user(response.json())

    def find_user(self, username: str) -> KeycloakUser | None:
        params = {"username": username, "exact": "true"}
        found = self._call("find a user", "GET", "/users", params=params).json()
        return next((_user(body) for body in found if body["username"] == username), None)

    def list_users(self) -> list[KeycloakUser]:
        users = self._pages("list users", "/users", {"briefRepresentation": "true"})
        return [_user(body) for body in users]

    def create_user(
        self,
        username: str,
        *,
        enabled: bool = True,
        credential: dict[str, Any] | None = None,
        must_change_password: bool = False,
    ) -> str | None:
        """Only a username: Keycloak gets no name and no email (ADR-0013 section 4).

        Returns the id, or None if the username exists.
        """
        body: dict[str, Any] = {
            "username": username,
            "enabled": enabled,
            "requiredActions": ["UPDATE_PASSWORD"] if must_change_password else [],
        }
        if credential is not None:
            body["credentials"] = [credential]
        response = self._call("create a user", "POST", "/users", json=body, allowed=(409,))
        if response.status_code == 409:
            return None
        return str(response.headers["location"]).rsplit("/", 1)[1]

    def set_enabled(self, user_id: str, enabled: bool) -> None:
        self._call(
            "enable or disable a user", "PUT", f"/users/{user_id}", json={"enabled": enabled}
        )

    def set_password(self, user_id: str, password: str, *, temporary: bool) -> None:
        """A temporary one must be changed at the next sign-in."""
        self._call(
            "set a password",
            "PUT",
            f"/users/{user_id}/reset-password",
            json={"type": "password", "value": password, "temporary": temporary},
        )

    def end_sessions(self, user_id: str) -> None:
        self._call("end the sessions of a user", "POST", f"/users/{user_id}/logout")

    def list_sessions(self, user_id: str) -> list[KeycloakSession]:
        response = self._call("list sessions", "GET", f"/users/{user_id}/sessions", allowed=(404,))
        if response.status_code == 404:
            return []
        return [KeycloakSession(id=body["id"], started=body["start"]) for body in response.json()]

    def end_session(self, session_id: str) -> None:
        self._call("end a session", "DELETE", f"/sessions/{session_id}", allowed=(404,))

    def delete_user(self, user_id: str) -> None:
        """For development only."""
        self._call("delete a user", "DELETE", f"/users/{user_id}", allowed=(404,))

    def password_changes(self, since_ms: int) -> list[PasswordChange]:
        """Oldest first. Keycloak also sends UPDATE_PASSWORD for each, which it
        has deprecated, so only UPDATE_CREDENTIAL counts."""
        params = {"type": "UPDATE_CREDENTIAL", "dateFrom": str(since_ms), "direction": "asc"}
        return [
            PasswordChange(
                event_id=event["id"],
                user_id=event["userId"],
                session_id=event.get("sessionId") or event["details"].get("code_id"),
                time=event["time"],
            )
            for event in self._pages("read events", "/events", params)
            if event.get("userId") and event.get("details", {}).get("credential_type") == "password"
        ]

    def _pages(self, what: str, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        while True:
            page = {"first": str(len(result)), "max": str(PAGE_SIZE)}
            found = self._call(what, "GET", path, params=params | page).json()
            result += found
            if len(found) < PAGE_SIZE:
                return result

    def _call(
        self,
        what: str,
        method: Literal["GET", "POST", "PUT", "DELETE"],
        path: str,
        *,
        allowed: tuple[int, ...] = (),
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
    ) -> httpx2.Response:
        url = self._admin_url + path
        try:
            for renew in (False, True):
                headers = {"authorization": f"Bearer {self._access_token(renew=renew)}"}
                response = self._http.request(
                    method, url, headers=headers, params=params, json=json
                )
                # Keycloak may have restarted with other keys.
                if response.status_code != 401:
                    break
        except httpx2.HTTPError as exc:
            raise KeycloakUnavailableError(f"{what}: {type(exc).__name__}") from None
        if response.status_code in (502, 503, 504):
            raise KeycloakUnavailableError(f"{what}: {response.status_code}")
        if not response.is_success and response.status_code not in allowed:
            raise KeycloakRefusedError(f"{what}: {response.status_code}")
        return response

    def _access_token(self, *, renew: bool) -> str:
        with self._token_lock:
            if renew or time.monotonic() >= self._token_expires:
                response = self._http.post(
                    self._token_url,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": self._client_id,
                        "client_secret": self._client_secret.get_secret_value(),
                    },
                )
                if response.status_code >= 500:
                    raise KeycloakUnavailableError(f"get a token: {response.status_code}")
                if not response.is_success:
                    raise KeycloakRefusedError(f"get a token: {response.status_code}")
                body = response.json()
                self._token = body["access_token"]
                self._token_expires = time.monotonic() + body["expires_in"] / 2
            return self._token
