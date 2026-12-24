"""Audit entries, the same rows as web/src/server/audit/record.ts.

Every function writes through the caller's session, so an entry commits or
rolls back with the change it describes.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from sqlalchemy import insert
from sqlalchemy.orm import Session

from hr_api.auth import Actor
from hr_api.clock import to_iso_instant, truncate_to_ms, utc_now
from hr_api.errors import ErrorCode
from hr_api.models import AuditAction, AuditLog, AuditSource, AuditTargetType

MAX_TOOL_TARGET_IDS = 500
# In place of a password, which is never written.
SECRET_BEFORE = "[redacted]"  # noqa: S105
SECRET_AFTER = "[redacted, changed]"  # noqa: S105
_BATCH_SIZE = 1_000

AuditValue = str | int | bool | None
# Field name (camelCase, as in the existing rows) to value. Pass calendar dates
# as ISO strings.
Snapshot = Mapping[str, AuditValue | datetime]


@dataclass(frozen=True, slots=True, kw_only=True)
class AuditEvent:
    # None is the system, e.g. create-admin.
    actor: Actor | None
    action: AuditAction
    target_type: AuditTargetType
    target_id: str | int
    # None for a create.
    before: Snapshot | None
    after: Snapshot | None
    # Defaults to the actor's source.
    source: AuditSource | None = None
    # When it happened, if that was before now.
    at: datetime | None = None


def _normalise(value: AuditValue | datetime) -> AuditValue:
    if isinstance(value, datetime):
        return to_iso_instant(value)
    if isinstance(value, StrEnum):
        return value.value
    return value


def _differs(a: AuditValue, b: AuditValue) -> bool:
    # In Python True == 1; in the existing rows they are different values.
    return a != b or isinstance(a, bool) is not isinstance(b, bool)


def diff_snapshots(before: Snapshot | None, after: Snapshot | None) -> dict[str, Any]:
    """{field: {"before": ..., "after": ...}} for the fields that differ."""
    before, after = before or {}, after or {}
    changes: dict[str, Any] = {}
    for field in {**before, **after}:
        old, new = _normalise(before.get(field)), _normalise(after.get(field))
        if _differs(old, new):
            changes[field] = {"before": old, "after": new}
    return changes


def _row(event: AuditEvent) -> dict[str, Any] | None:
    changes = diff_snapshots(event.before, event.after)
    if event.action is AuditAction.UPDATE and not changes:
        return None
    actor = event.actor
    return {
        "actor_user_id": actor.user_id if actor else None,
        "action": event.action,
        "source": event.source or (actor.source if actor else AuditSource.WEB),
        "target_type": event.target_type,
        "target_id": str(event.target_id),
        "changes": changes,
        "token_id": actor.token_id if actor else None,
        "created_at": truncate_to_ms(event.at) if event.at else utc_now(),
    }


def record_audit(tx: Session, event: AuditEvent) -> bool:
    """Writes one entry. An UPDATE that changed nothing writes none and returns False."""
    return record_audit_many(tx, [event]) == 1


def record_audit_many(tx: Session, events: Sequence[AuditEvent]) -> int:
    """record_audit in batches, for bulk imports. Returns the number of entries."""
    rows = [row for event in events if (row := _row(event)) is not None]
    for start in range(0, len(rows), _BATCH_SIZE):
        tx.execute(insert(AuditLog), rows[start : start + _BATCH_SIZE])
    return len(rows)


def record_dataset_event(
    tx: Session,
    *,
    actor: Actor,
    action: Literal[AuditAction.IMPORT, AuditAction.EXPORT],
    dataset: str,
    details: Mapping[str, Any],
) -> None:
    """One data import or export (ADR-0012). `details` holds counts, never row values."""
    tx.execute(
        insert(AuditLog).values(
            actor_user_id=actor.user_id,
            action=action,
            source=actor.source,
            target_type=AuditTargetType.DATASET,
            target_id=dataset,
            changes={},
            token_id=actor.token_id,
            details=dict(details),
        )
    )


def record_mcp_tool_call(
    tx: Session,
    *,
    actor_user_id: str,
    token_id: str,
    tool: str,
    outcome: Literal["OK"] | ErrorCode,
    target_type: str | None,
    target_ids: Sequence[int | str],
    target_ids_truncated: bool,
    at: datetime,
) -> None:
    """One MCP tool call (ADR-0010 section 8): ids and outcome, never arguments or output."""
    tx.execute(
        insert(AuditLog).values(
            actor_user_id=actor_user_id,
            action=AuditAction.TOOL_CALL,
            source=AuditSource.MCP,
            token_id=token_id,
            target_type=AuditTargetType.MCP_TOOL,
            target_id=tool,
            changes={},
            details={
                "outcome": outcome,
                "targetType": target_type,
                "targetIds": list(target_ids[:MAX_TOOL_TARGET_IDS]),
                "targetIdsTruncated": target_ids_truncated or len(target_ids) > MAX_TOOL_TARGET_IDS,
            },
            created_at=truncate_to_ms(at),
        )
    )
