"""Password changes, reconciliation and the import of v1.0.x logins."""

import hashlib
import json
import logging
import time
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select

from hr_api.clock import utc_now
from hr_api.db import Database
from hr_api.dev_logins import recreate_logins
from hr_api.identity.accounts import Accounts
from hr_api.identity.keycloak_admin import KeycloakAdmin
from hr_api.identity.password_changes import handle_password_changes
from hr_api.identity.reconciliation import reconcile
from hr_api.identity.user_import import ImportResult, import_users, keycloak_credential
from hr_api.identity.worker import IdentityWorker
from hr_api.models import (
    AppSession,
    AuditLog,
    BetterAuthAccount,
    IdentityJob,
    LoginState,
    Role,
    User,
)
from hr_api.sign_in.keycloak import KeycloakUnavailableError
from tests.fake_keycloak_admin import FakeKeycloakAdmin
from tests.support import NOW, add_user
from tests.test_accounts import together

SALT, HASH = "c29tZXNhbHQ", "aGFzaGhhc2hoYXNoaGFzaGhhc2hoYXNoaGFzaGhhc2g"
ARGON2 = f"$argon2id$v=19$m=19456,t=2,p=1${SALT}${HASH}"


def add_login(database: Database, username: str, **columns: Any) -> str:
    password = columns.pop("password", None)
    with database.transaction() as tx:
        user_id = add_user(tx, Role.EMPLOYEE, username=username, **columns)
        tx.flush()
        tx.add(
            BetterAuthAccount(
                id=f"account-{user_id}",
                account_id=user_id,
                provider_id="credential",
                user_id=user_id,
                password=password,
            )
        )
    return user_id


def add_session(database: Database, user_id: str, keycloak_session: str, age_seconds: int) -> None:
    created = utc_now() - timedelta(seconds=age_seconds)
    with database.transaction() as tx:
        tx.add(
            AppSession(
                token_hash=hashlib.sha256(f"{user_id} {keycloak_session}".encode()).hexdigest(),
                user_id=user_id,
                keycloak_session_id=keycloak_session,
                id_token="sealed",
                created_at=created,
                expires_at=created + timedelta(days=1),
            )
        )


def app_sessions(database: Database, user_id: str) -> set[str]:
    with database.transaction() as tx:
        query = select(AppSession.keycloak_session_id).where(AppSession.user_id == user_id)
        return set(tx.scalars(query))


def audit_entries(database: Database, user_id: str) -> list[AuditLog]:
    with database.transaction() as tx:
        return list(tx.scalars(select(AuditLog).where(AuditLog.target_id == user_id)))


def ago(seconds: int) -> int:
    return int(time.time() * 1000) - seconds * 1000


class TestPasswordChanges:
    def test_ends_the_other_sessions_and_is_audited_once(
        self, database: Database, accounts: Accounts, keycloak: FakeKeycloakAdmin
    ) -> None:
        user = keycloak.add("ann.lee")
        user.sessions = {"here": ago(100), "elsewhere": ago(90), "later": ago(10)}
        user_id = add_login(database, "ann.lee", keycloak_user_id=user.id)
        for session, age in (("here", 100), ("elsewhere", 90), ("later", 10)):
            add_session(database, user_id, session, age)
        changed = ago(50)
        event = keycloak.changes_password(user, "here", changed)

        worker = IdentityWorker(database, accounts)
        worker.run_once()
        worker.run_once()
        IdentityWorker(database, accounts).run_once()
        # A session started with the new password stays.
        assert set(user.sessions) == {"here", "later"}
        assert app_sessions(database, user_id) == {"here", "later"}
        [entry] = audit_entries(database, user_id)
        assert (entry.action, entry.target_type) == ("UPDATE", "ACCOUNT")
        assert entry.actor_user_id == user_id
        assert round(entry.created_at.timestamp() * 1000) == changed
        assert entry.changes == {
            "password": {"before": "[redacted]", "after": "[redacted, changed]"}
        }
        with database.transaction() as tx:
            [job] = tx.scalars(select(IdentityJob))
        assert (job.kind, job.keycloak_event_id) == ("PASSWORD_CHANGED", event)
        assert job.completed_at is not None

    def test_is_repeated_when_keycloak_fails(
        self, database: Database, accounts: Accounts, keycloak: FakeKeycloakAdmin
    ) -> None:
        user = keycloak.add("ann.lee", sessions={"old": ago(100)})
        user_id = add_login(database, "ann.lee", keycloak_user_id=user.id)
        add_session(database, user_id, "old", 100)
        keycloak.changes_password(user, None, ago(5))
        worker = IdentityWorker(database, accounts)
        # Events are read, then it stops.
        keycloak.stops_at = 1
        worker.run_once()
        assert audit_entries(database, user_id) == []
        keycloak.start()
        worker.run_once()
        assert len(audit_entries(database, user_id)) == 1
        assert user.sessions == {}
        assert app_sessions(database, user_id) == set()

    def test_ignores_users_without_a_login(
        self, database: Database, keycloak_admin: KeycloakAdmin, keycloak: FakeKeycloakAdmin
    ) -> None:
        keycloak.changes_password(keycloak.add("stranger"), None, ago(5))
        assert handle_password_changes(database, keycloak_admin, 0)
        with database.transaction() as tx:
            assert tx.scalar(select(func.count()).select_from(IdentityJob)) == 0

    def test_two_workers_write_one_entry(
        self, committed: Database, keycloak_admin: KeycloakAdmin, keycloak: FakeKeycloakAdmin
    ) -> None:
        user = keycloak.add("ann.lee")
        user_id = add_login(committed, "ann.lee", keycloak_user_id=user.id)
        for _ in range(5):
            keycloak.changes_password(user, None, ago(5))
        together(*[lambda: handle_password_changes(committed, keycloak_admin, 0)] * 4)
        assert len(audit_entries(committed, user_id)) == 5


class TestReconciliation:
    def test_only_disables(
        self,
        database: Database,
        accounts: Accounts,
        keycloak: FakeKeycloakAdmin,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        fine, off, gone, half, stranger, stranger_off = (
            keycloak.add("fine"),
            keycloak.add("off", enabled=False),
            keycloak.add("gone", sessions={"open": 1}),
            keycloak.add("half"),
            keycloak.add("stranger"),
            keycloak.add("stranger.off", enabled=False),
        )
        add_login(database, "fine", keycloak_user_id=fine.id)
        add_login(database, "off", keycloak_user_id=off.id)
        gone_id = add_login(database, "gone", keycloak_user_id=gone.id, terminated=True)
        # Terminated before the user in Keycloak was linked.
        half_id = add_login(database, "half", disabled_at=NOW)
        missing = add_login(database, "missing", keycloak_user_id="deleted-there")
        add_login(database, "pending", login_state=LoginState.PENDING)

        report = reconcile(database, accounts)
        assert set(report.disabled) == {gone_id, half_id}
        assert report.missing == [missing]
        assert set(report.unknown) == {stranger.id, stranger_off.id}
        assert [user.enabled for user in (fine, off, gone, half, stranger, stranger_off)] == [
            True,
            False,
            False,
            False,
            True,
            False,
        ]
        assert gone.sessions == {}
        assert len(keycloak.users) == 6
        assert "stranger" not in caplog.text
        assert reconcile(database, accounts).disabled == []

    def test_runs_at_startup_and_then_daily(
        self, database: Database, accounts: Accounts, keycloak: FakeKeycloakAdmin
    ) -> None:
        gone = keycloak.add("gone")
        add_login(database, "gone", keycloak_user_id=gone.id, terminated=True)
        worker = IdentityWorker(database, accounts)
        worker.run_once()
        assert gone.enabled is False
        gone.enabled = True
        worker.run_once()
        assert gone.enabled is True
        worker._reconcile_at = 0
        worker.run_once()
        assert gone.enabled is False


class TestImport:
    def test_credential(self) -> None:
        credential = keycloak_credential(ARGON2)
        assert credential is not None
        assert json.loads(credential["credentialData"]) == {
            "algorithm": "argon2",
            "hashIterations": 2,
            "additionalParameters": {
                "type": ["id"],
                "version": ["1.3"],
                "hashLength": ["32"],
                "memory": ["19456"],
                "parallelism": ["1"],
            },
        }
        assert json.loads(credential["secretData"]) == {"value": f"{HASH}=", "salt": f"{SALT}="}
        assert keycloak_credential("salt:scrypt") is None
        assert keycloak_credential(ARGON2.replace("argon2id", "argon2i")) is None

    def test_import(
        self, database: Database, keycloak_admin: KeycloakAdmin, keycloak: FakeKeycloakAdmin
    ) -> None:
        ids = {
            "plain": add_login(database, "plain", password=ARGON2),
            "must": add_login(database, "must", password=ARGON2, must_change_password=True),
            "off": add_login(database, "off", password=ARGON2, disabled_at=NOW),
            "gone": add_login(database, "gone", password=ARGON2, terminated=True),
        }
        add_login(database, "unusable", password="salt:scrypt")
        add_login(database, "none")
        add_login(database, "pending", login_state=LoginState.PENDING)
        assert import_users(database, keycloak_admin) == ImportResult(created=4, skipped=2)
        with database.transaction() as tx:
            linked = {
                name: tx.get_one(User, user_id).keycloak_user_id for name, user_id in ids.items()
            }
        assert linked == {user.username: user.id for user in keycloak.users.values()}
        assert keycloak.named("plain").credential == keycloak_credential(ARGON2)
        assert {name: keycloak.named(name).enabled for name in ids} == {
            "plain": True,
            "must": True,
            "off": False,
            "gone": False,
        }
        assert keycloak.named("plain").required_actions == []
        assert keycloak.named("must").required_actions == ["UPDATE_PASSWORD"]

        # Changed in Keycloak since. Another run leaves it alone.
        keycloak.named("plain").password = "new"
        keycloak.calls.clear()
        assert import_users(database, keycloak_admin) == ImportResult(skipped=2)
        assert keycloak.calls == []
        assert keycloak.named("plain").password == "new"

    def test_continues_after_an_interruption(
        self, database: Database, keycloak_admin: KeycloakAdmin, keycloak: FakeKeycloakAdmin
    ) -> None:
        for name in ("one", "two"):
            add_login(database, name, password=ARGON2)
        keycloak_admin.check()
        keycloak.stops_at, keycloak.loses_answer = len(keycloak.calls), True
        with pytest.raises(KeycloakUnavailableError):
            import_users(database, keycloak_admin)
        keycloak.start()
        [user] = keycloak.users.values()
        user.password = "changed meanwhile"
        result = import_users(database, keycloak_admin)
        assert result == ImportResult(created=1, linked=1)
        assert user.password == "changed meanwhile"

    def test_links_a_blocked_login_disabled(
        self, database: Database, keycloak_admin: KeycloakAdmin, keycloak: FakeKeycloakAdmin
    ) -> None:
        user = keycloak.add("gone")
        add_login(database, "gone", password=ARGON2, terminated=True)
        assert import_users(database, keycloak_admin) == ImportResult(linked=1)
        assert user.enabled is False

    def test_hashes_are_not_logged(
        self, database: Database, keycloak_admin: KeycloakAdmin, caplog: pytest.LogCaptureFixture
    ) -> None:
        add_login(database, "one", password=ARGON2)
        add_login(database, "two", password="unusable-hash")
        with caplog.at_level(logging.DEBUG):
            import_users(database, keycloak_admin)
        assert HASH not in caplog.text
        assert "unusable-hash" not in caplog.text

    def test_dev_logins_start_over(
        self, database: Database, keycloak_admin: KeycloakAdmin, keycloak: FakeKeycloakAdmin
    ) -> None:
        old = keycloak.add("ann.lee", password="changed")
        other = keycloak.add("not.seeded")
        add_login(database, "ann.lee", password=ARGON2, keycloak_user_id="stale")
        assert recreate_logins(database, keycloak_admin) == ImportResult(created=1)
        assert old.id not in keycloak.users
        assert other.id in keycloak.users
        assert keycloak.named("ann.lee").credential == keycloak_credential(ARGON2)
