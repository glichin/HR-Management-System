"""Background work for logins (ADR-0013 section 6), one thread per API process.

Several processes may run it at once. A job is claimed with a row lock and done
under the user's lock, an event is recorded under its unique id, and the
reconciliation only repeats what is already true.
"""

import logging
import time
from dataclasses import dataclass
from threading import Event, Thread

from sqlalchemy import select

from hr_api.clock import utc_now
from hr_api.db import Database
from hr_api.identity.accounts import RETRY_ERRORS, Accounts, describe, retry_at
from hr_api.identity.password_changes import handle_password_changes
from hr_api.identity.reconciliation import reconcile
from hr_api.models import IdentityJob, IdentityJobKind
from hr_api.sign_in.keycloak import KeycloakUnavailableError

logger = logging.getLogger(__name__)

_POLL_SECONDS = 5
_RECONCILE_SECONDS = 24 * 60 * 60
_RECONCILE_RETRY_SECONDS = 5 * 60
# As long as Keycloak keeps events (eventsExpiration in realm.json).
_EVENTS_KEPT_MS = 30 * 24 * 60 * 60 * 1000
# Events are read again for this long, in case one was committed late or the
# clocks differ. Handled ones are skipped by their id.
_EVENTS_OVERLAP_MS = 10 * 60 * 1000


@dataclass(frozen=True, slots=True, kw_only=True)
class _Job:
    id: int
    user_id: str


class IdentityWorker:
    def __init__(self, database: Database, accounts: Accounts) -> None:
        self._database = database
        self._accounts = accounts
        self._stop = Event()
        self._thread = Thread(target=self._run, name="identity-worker", daemon=True)
        self._events_since = 0
        self._reconcile_at = 0.0
        self._was_down = False

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        # One call to Keycloak may still be running. Whatever is cut off is repeated.
        self._thread.join(timeout=15)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.run_once()
            except Exception as exc:  # noqa: BLE001
                # Nothing may end this thread. The text could contain row values.
                logger.error("The identity worker failed: %s", type(exc).__name__)
            self._stop.wait(_POLL_SECONDS)

    def run_once(self) -> None:
        try:
            self._run_jobs()
            self._read_events()
            self._reconcile()
        except RETRY_ERRORS as exc:
            if not self._was_down:
                logger.warning("The identity worker is waiting: %s", describe(exc))
            self._was_down = True
        else:
            if self._was_down:
                logger.info("The identity worker continues")
            self._was_down = False

    def _run_jobs(self) -> None:
        while not self._stop.is_set() and (job := self._claim()) is not None:
            try:
                self._accounts.repeat(job.id, job.user_id)
            except RETRY_ERRORS as exc:
                self._note_error(job, exc)
                if isinstance(exc, KeycloakUnavailableError):
                    raise

    def _claim(self) -> _Job | None:
        """The most overdue job. Moving its next attempt keeps other processes off it."""
        with self._database.transaction() as tx:
            job = tx.scalar(
                select(IdentityJob)
                .where(
                    IdentityJob.completed_at.is_(None),
                    IdentityJob.next_attempt_at <= utc_now(),
                    IdentityJob.kind != IdentityJobKind.PASSWORD_CHANGED,
                )
                .order_by(IdentityJob.next_attempt_at, IdentityJob.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is None:
                return None
            job.attempts += 1
            job.next_attempt_at = retry_at(job.attempts)
            return _Job(id=job.id, user_id=job.user_id)

    def _note_error(self, job: _Job, exc: Exception) -> None:
        logger.warning("Identity job %s will be repeated: %s", job.id, describe(exc))
        with self._database.transaction() as tx:
            row = tx.get(IdentityJob, job.id)
            if row is not None:
                row.last_error = describe(exc)

    def _read_events(self) -> None:
        now = int(time.time() * 1000)
        since = self._events_since or now - _EVENTS_KEPT_MS
        if handle_password_changes(self._database, self._accounts.keycloak, since):
            self._events_since = now - _EVENTS_OVERLAP_MS

    def _reconcile(self) -> None:
        if time.monotonic() < self._reconcile_at:
            return
        self._reconcile_at = time.monotonic() + _RECONCILE_RETRY_SECONDS
        reconcile(self._database, self._accounts)
        self._reconcile_at = time.monotonic() + _RECONCILE_SECONDS
