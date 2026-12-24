from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import func, select, text

from hr_api.audit import (
    AuditEvent,
    diff_snapshots,
    record_audit,
    record_audit_many,
    record_dataset_event,
    record_mcp_tool_call,
)
from hr_api.auth import Actor
from hr_api.db import Database
from hr_api.models import (
    AccessToken,
    AuditAction,
    AuditLog,
    AuditSource,
    AuditTargetType,
    EmploymentStatus,
    Role,
)
from tests.support import add_user

TOKEN_ID = "abcdefgh"  # noqa: S105

StoredRows = Callable[[], list[dict[str, Any]]]


@pytest.fixture
def stored(database: Database) -> StoredRows:
    """Reads the raw rows the test added, without id and created_at."""
    with database.transaction() as tx:
        last_id = tx.scalar(select(func.max(AuditLog.id))) or 0

    def read() -> list[dict[str, Any]]:
        with database.transaction() as tx:
            rows = tx.execute(
                text("SELECT * FROM audit_logs WHERE id > :last_id ORDER BY id"),
                {"last_id": last_id},
            )
            return [
                {k: v for k, v in row.items() if k not in ("id", "created_at")}
                for row in rows.mappings()
            ]

    return read


@pytest.fixture
def actor(database: Database) -> Actor:
    with database.transaction() as tx:
        user_id = add_user(tx, Role.HR_ADMIN)
    return Actor(user_id=user_id, employee_id=1, role=Role.HR_ADMIN)


@pytest.fixture
def mcp_actor(database: Database, actor: Actor) -> Actor:
    with database.transaction() as tx:
        tx.add(
            AccessToken(
                id=TOKEN_ID,
                user_id=actor.user_id,
                name="test",
                token_hash="0" * 64,
                scopes=["read"],
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
    return Actor(
        user_id=actor.user_id,
        employee_id=1,
        role=Role.HR_ADMIN,
        source=AuditSource.MCP,
        token_id=TOKEN_ID,
    )


def update(actor: Actor | None, before: str, after: str) -> AuditEvent:
    return AuditEvent(
        actor=actor,
        action=AuditAction.UPDATE,
        target_type=AuditTargetType.EMPLOYEE,
        target_id=7,
        before={"firstName": before},
        after={"firstName": after},
    )


def test_diff_keeps_only_changed_fields() -> None:
    assert diff_snapshots(
        {"firstName": "Ann", "lastName": "Lee", "email": None},
        {"firstName": "Ann", "lastName": "Smith", "email": "a@x.io"},
    ) == {
        "lastName": {"before": "Lee", "after": "Smith"},
        "email": {"before": None, "after": "a@x.io"},
    }


def test_diff_of_a_create_leaves_out_empty_fields() -> None:
    assert diff_snapshots(None, {"role": Role.EMPLOYEE, "disabledAt": None}) == {
        "role": {"before": None, "after": "EMPLOYEE"}
    }


def test_diff_stores_instants_as_utc_with_milliseconds() -> None:
    at = datetime(2026, 12, 1, 12, 0, 0, 1999, tzinfo=timezone(timedelta(hours=2)))
    assert diff_snapshots({"terminatedAt": None}, {"terminatedAt": at}) == {
        "terminatedAt": {"before": None, "after": "2026-12-01T10:00:00.001Z"}
    }


def test_diff_tells_true_from_one() -> None:
    assert diff_snapshots({"x": True}, {"x": 1}) == {"x": {"before": True, "after": 1}}


def test_writes_the_row(database: Database, actor: Actor, stored: StoredRows) -> None:
    with database.transaction() as tx:
        assert record_audit(
            tx,
            AuditEvent(
                actor=actor,
                action=AuditAction.TERMINATE,
                target_type=AuditTargetType.EMPLOYEE,
                target_id=7,
                before={"employmentStatus": EmploymentStatus.ACTIVE},
                after={"employmentStatus": EmploymentStatus.TERMINATED},
            ),
        )
    assert stored() == [
        {
            "actor_user_id": actor.user_id,
            "action": "TERMINATE",
            "source": "WEB",
            "target_type": "EMPLOYEE",
            "target_id": "7",
            "changes": {"employmentStatus": {"before": "ACTIVE", "after": "TERMINATED"}},
            "token_id": None,
            "details": None,
        }
    ]


def test_system_and_mcp_actors(database: Database, mcp_actor: Actor, stored: StoredRows) -> None:
    with database.transaction() as tx:
        assert record_audit_many(tx, [update(None, "a", "b"), update(mcp_actor, "a", "b")]) == 2
    system, mcp = stored()
    assert (system["actor_user_id"], system["source"], system["token_id"]) == (None, "WEB", None)
    assert (mcp["actor_user_id"], mcp["source"], mcp["token_id"]) == (
        mcp_actor.user_id,
        "MCP",
        TOKEN_ID,
    )


def test_an_update_without_changes_writes_nothing(
    database: Database, actor: Actor, stored: StoredRows
) -> None:
    with database.transaction() as tx:
        assert not record_audit(tx, update(actor, "Ann", "Ann"))
    assert stored() == []


def test_rolls_back_with_the_callers_transaction(
    database: Database, actor: Actor, stored: StoredRows
) -> None:
    def write_then_fail() -> None:
        with database.transaction() as tx:
            record_audit(tx, update(actor, "a", "b"))
            raise RuntimeError

    with pytest.raises(RuntimeError):
        write_then_fail()
    assert stored() == []


def test_dataset_event(database: Database, actor: Actor, stored: StoredRows) -> None:
    with database.transaction() as tx:
        record_dataset_event(
            tx,
            actor=actor,
            action=AuditAction.EXPORT,
            dataset="employees",
            details={"format": "csv", "rows": 3},
        )
    assert stored() == [
        {
            "actor_user_id": actor.user_id,
            "action": "EXPORT",
            "source": "WEB",
            "target_type": "DATASET",
            "target_id": "employees",
            "changes": {},
            "token_id": None,
            "details": {"format": "csv", "rows": 3},
        }
    ]


def test_mcp_tool_call_caps_the_ids(
    database: Database, mcp_actor: Actor, stored: StoredRows
) -> None:
    at = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    with database.transaction() as tx:
        record_mcp_tool_call(
            tx,
            actor_user_id=mcp_actor.user_id,
            token_id=TOKEN_ID,
            tool="list_employees",
            outcome="OK",
            target_type="Employee",
            target_ids=range(1, 601),
            target_ids_truncated=False,
            at=at,
        )
        created_at = tx.scalar(select(AuditLog.created_at).where(AuditLog.token_id == TOKEN_ID))
    assert created_at == at
    assert stored() == [
        {
            "actor_user_id": mcp_actor.user_id,
            "action": "TOOL_CALL",
            "source": "MCP",
            "target_type": "MCP_TOOL",
            "target_id": "list_employees",
            "changes": {},
            "token_id": TOKEN_ID,
            "details": {
                "outcome": "OK",
                "targetType": "Employee",
                "targetIds": list(range(1, 501)),
                "targetIdsTruncated": True,
            },
        }
    ]
