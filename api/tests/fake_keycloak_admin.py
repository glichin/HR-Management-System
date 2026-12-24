"""Keycloak's admin API in memory, as far as hr_api.identity uses it.

It can fail before or after doing what it was asked. tests/test_keycloak_e2e.py
checks the same behaviour against the real one.
"""

import json
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx2

_ADMIN = "/auth/admin/realms/hr"


@dataclass
class User:
    username: str
    enabled: bool = True
    password: str | None = None
    # As sent by the import.
    credential: dict[str, Any] | None = None
    required_actions: list[str] = field(default_factory=list)
    # Session id to start in milliseconds.
    sessions: dict[str, int] = field(default_factory=dict)
    id: str = field(default_factory=lambda: str(uuid.uuid4()))


@dataclass
class FakeKeycloakAdmin:
    users: dict[str, User] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    # "PUT password", "POST users", ... without token requests.
    calls: list[str] = field(default_factory=list)
    # Keycloak stops at this call, counted from 0. None: it stays up.
    stops_at: int | None = None
    # Whether that call is still done, and only its answer is lost.
    loses_answer: bool = False
    refuses_with: int | None = None
    tokens: int = 0

    def add(self, username: str, **values: Any) -> User:
        user = User(username, **values)
        self.users[user.id] = user
        return user

    def named(self, username: str) -> User:
        [user] = [user for user in self.users.values() if user.username == username]
        return user

    def stop(self) -> None:
        self.stops_at, self.loses_answer = len(self.calls), False

    def start(self) -> None:
        self.stops_at = None

    def changes_password(self, user: User, session: str | None, time_ms: int) -> str:
        """The user picks a new password on Keycloak's page. Returns the event id."""
        event_id = str(uuid.uuid4())
        details = {"credential_type": "password"} | ({"code_id": session} if session else {})
        self.events.append({"id": event_id, "time": time_ms, "userId": user.id, "details": details})
        return event_id

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        down = self.stops_at is not None and len(self.calls) >= self.stops_at
        if path.endswith("/protocol/openid-connect/token"):
            if down:
                raise httpx2.ConnectError("refused")
            assert parse_qs(request.content.decode())["grant_type"] == ["client_credentials"]
            self.tokens += 1
            return httpx2.Response(200, json={"access_token": "admin-token", "expires_in": 300})
        assert path.startswith(_ADMIN)
        assert request.headers["authorization"] == "Bearer admin-token"
        parts = path.removeprefix(_ADMIN).strip("/").split("/")
        last = len(self.calls) == self.stops_at
        self.calls.append(f"{request.method} {parts[-1] if len(parts) != 2 else parts[0][:-1]}")
        if down and not (last and self.loses_answer):
            raise httpx2.ConnectError("refused")
        if self.refuses_with is not None:
            return httpx2.Response(self.refuses_with)
        response = self._answer(request, parts)
        if down:
            raise httpx2.ReadTimeout("lost")
        return response

    def _answer(self, request: httpx2.Request, parts: list[str]) -> httpx2.Response:
        query = request.url.params
        body = json.loads(request.content) if request.content else {}
        match request.method, parts:
            case "GET", ["users"]:
                users = sorted(self.users.values(), key=lambda user: user.username)
                if "username" in query:
                    users = [user for user in users if user.username == query["username"]]
                return self._page(request, [self._user(user) for user in users])
            case "POST", ["users"]:
                if any(user.username == body["username"] for user in self.users.values()):
                    return httpx2.Response(409)
                assert set(body) <= {"username", "enabled", "requiredActions", "credentials"}
                user = self.add(
                    body["username"],
                    enabled=body["enabled"],
                    required_actions=body["requiredActions"],
                    credential=body.get("credentials", [None])[0],
                )
                return httpx2.Response(201, headers={"location": f"{request.url}/{user.id}"})
            case "GET", ["events"]:
                since = int(query["dateFrom"])
                assert query["type"] == "UPDATE_CREDENTIAL"
                assert query["direction"] == "asc"
                found = [event for event in self.events if event["time"] >= since]
                return self._page(request, sorted(found, key=lambda event: event["time"]))
            case "DELETE", ["sessions", session_id]:
                for user in self.users.values():
                    if user.sessions.pop(session_id, None) is not None:
                        return httpx2.Response(204)
                return httpx2.Response(404)
        found_user = self.users.get(parts[1])
        if found_user is None:
            return httpx2.Response(404)
        return self._answer_for(found_user, request.method, parts[2:], body)

    def _answer_for(
        self, user: User, method: str, action: list[str], body: dict[str, Any]
    ) -> httpx2.Response:
        match method, action:
            case "GET", []:
                return httpx2.Response(200, json=self._user(user))
            case "PUT", []:
                assert set(body) == {"enabled"}
                user.enabled = body["enabled"]
            case "DELETE", []:
                del self.users[user.id]
            case "PUT", ["reset-password"]:
                user.password = body["value"]
                user.credential = None
                user.required_actions = ["UPDATE_PASSWORD"] if body["temporary"] else []
            case "POST", ["logout"]:
                user.sessions.clear()
            case "GET", ["sessions"]:
                sessions = [{"id": key, "start": start} for key, start in user.sessions.items()]
                return httpx2.Response(200, json=sessions)
            case _:
                raise AssertionError((method, action))
        return httpx2.Response(204)

    @staticmethod
    def _user(user: User) -> dict[str, Any]:
        return {"id": user.id, "username": user.username, "enabled": user.enabled}

    @staticmethod
    def _page(request: httpx2.Request, items: list[dict[str, Any]]) -> httpx2.Response:
        first = int(request.url.params.get("first", "0"))
        count = int(request.url.params.get("max", "100"))
        return httpx2.Response(200, json=items[first : first + count])
