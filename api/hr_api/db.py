from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from copy import copy

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

# First of two keys, so these locks never meet the single-key ones in hr_api.shared.
_EXCLUSIVE_LOCKS = 72_013
_EXCLUSIVE_WAIT = "20s"


class Database:
    """The connection pool. Service functions get it and open one transaction each."""

    def __init__(self, url: URL) -> None:
        self.engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_timeout=10,
            # Bound values are personal data; keep them out of exception messages.
            hide_parameters=True,
            connect_args={"connect_timeout": 5, "options": "-c timezone=UTC"},
        )
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    def transaction(self) -> AbstractContextManager[Session]:
        """Commits when the block ends, rolls back when it raises.

        Open it once per service function and pass the session to helpers and to
        other services (ADR-0003 rule 6). Nesting would use a second connection.
        """
        return self._sessions.begin()

    @contextmanager
    def exclusive(self, name: str) -> Iterator[Database]:
        """One holder per name at a time, across all processes and any number of
        transactions. Use the yielded database inside: it works on the connection
        that holds the lock, so a holder never waits for a second one.
        """
        key = func.hashtext(name)
        with self.engine.connect() as connection:
            connection.execute(select(func.set_config("lock_timeout", _EXCLUSIVE_WAIT, True)))
            connection.execute(select(func.pg_advisory_lock(_EXCLUSIVE_LOCKS, key)))
            connection.commit()
            holder = copy(self)
            holder._sessions = sessionmaker(connection, expire_on_commit=False)
            try:
                yield holder
            finally:
                try:
                    connection.rollback()
                    connection.execute(select(func.pg_advisory_unlock(_EXCLUSIVE_LOCKS, key)))
                    connection.commit()
                except DBAPIError:
                    # Postgres drops the lock with the connection.
                    connection.invalidate()

    def ping(self) -> None:
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    def close(self) -> None:
        self.engine.dispose()
