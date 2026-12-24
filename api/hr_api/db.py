from contextlib import AbstractContextManager

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker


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

    def ping(self) -> None:
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    def close(self) -> None:
        self.engine.dispose()
