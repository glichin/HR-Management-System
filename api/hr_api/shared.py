"""Rules that several areas share, the same as web/src/server/shared.ts."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

# Also taken by web/src/server/shared.ts. Serialises every change to the set of
# active HR admins with every check that depends on it.
HR_ADMIN_SET_LOCK_KEY = 72_001


def lock_hr_admin_set(tx: Session) -> None:
    tx.execute(select(func.pg_advisory_xact_lock(HR_ADMIN_SET_LOCK_KEY)))


def full_name(first_name: str | None, middle_name: str | None, last_name: str | None) -> str:
    names = (first_name, middle_name, last_name)
    return " ".join(name.strip() for name in names if name and name.strip())
