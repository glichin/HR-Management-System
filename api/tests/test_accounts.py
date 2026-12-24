"""Creates, resets and terminations when Keycloak fails, repeats and overlaps
(ADR-0013 section 6)."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Any

import httpx2
import pytest
from sqlalchemy import func, select, update

from hr_api.auth import Actor, find_actor
from hr_api.clock import utc_now
from hr_api.db import Database
from hr_api.employees import service
from hr_api.employees.schemas import CreateLogin, CredentialsResult
from hr_api.errors import ErrorCode, ServiceError
from hr_api.identity.accounts import Accounts, LoginChangedError, retry_at
from hr_api.identity.keycloak_admin import KeycloakAdmin
from hr_api.identity.logins import LoginJob, disable_login, reset_login
from hr_api.identity.worker import IdentityWorker
from hr_api.models import AppSession, AuditLog, IdentityJob, LoginState, Role, User
from hr_api.sign_in.service import start_session
from tests.fake_keycloak_admin import FakeKeycloakAdmin
from tests.support import KEYCLOAK_CONFIG, add_employee, add_user

CREATE_CALLS = ["GET users", "POST users", "GET users", "PUT reset-password", "POST logout"]
RESET_CALLS = ["GET user", "PUT reset-password", "POST logout"]
TERMINATE_CALLS = ["GET user", "PUT user", "POST logout"]


def _actor(user: User) -> Actor:
    return Actor(user_id=user.id, employee_id=user.employee_id, role=user.role)


class World:
    """Commits for real, so that several connections see each other."""

    def __init__(self, database: Database, keycloak: FakeKeycloakAdmin) -> None:
        self.database = database
        self.keycloak = keycloak
        self.accounts = self.accounts_through(keycloak.handle)
        self.hr = self.add_hr_admin()

    def accounts_through(self, handle: Callable[[httpx2.Request], httpx2.Response]) -> Accounts:
        admin = KeycloakAdmin(KEYCLOAK_CONFIG, httpx2.MockTransport(handle))
        return Accounts(self.database, admin)

    def add_hr_admin(self) -> Actor:
        with self.database.transaction() as tx:
            return _actor(tx.get_one(User, add_user(tx, Role.HR_ADMIN)))

    def employee(self, first_name: str = "Ann") -> int:
        with self.database.transaction() as tx:
            return add_employee(tx, first_name=first_name, last_name="Lee").id

    def employee_with_login(self) -> int:
        """Linked to a Keycloak user with an open session."""
        user = self.keycloak.add("ann.lee", password="old", sessions={"old": 1})
        employee = self.employee()
        with self.database.transaction() as tx:
            add_user(
                tx,
                Role.EMPLOYEE,
                employee_id=employee,
                username="ann.lee",
                keycloak_user_id=user.id,
            )
        return employee

    def create_login(self, employee: int) -> CredentialsResult:
        return service.create_employee_login(
            self.hr, self.database, self.accounts, employee, CreateLogin()
        )

    def reset(self, employee: int) -> CredentialsResult:
        return service.reset_employee_password(self.hr, self.database, self.accounts, employee)

    def terminate(self, employee: int) -> None:
        service.terminate_employee(self.hr, self.database, self.accounts, employee)

    def start_reset(self, employee: int) -> LoginJob:
        """Only the half in our database."""
        with self.database.transaction() as tx:
            return reset_login(tx, self.hr, self.user(employee).id)

    def user(self, employee: int) -> User:
        with self.database.transaction() as tx:
            return tx.scalars(select(User).where(User.employee_id == employee)).one()

    def open_jobs(self) -> list[IdentityJob]:
        with self.database.transaction() as tx:
            return list(tx.scalars(select(IdentityJob).where(IdentityJob.completed_at.is_(None))))

    def may_sign_in(self, employee: int) -> bool:
        with self.database.transaction() as tx:
            return find_actor(tx, User.employee_id == employee) is not None

    def run_worker(self) -> None:
        """Later: every open job is due."""
        self.make_jobs_due()
        IdentityWorker(self.database, self.accounts).run_once()

    def make_jobs_due(self) -> None:
        with self.database.transaction() as tx:
            tx.execute(update(IdentityJob).values(next_attempt_at=utc_now() - timedelta(seconds=1)))


@pytest.fixture
def world(committed: Database, keycloak: FakeKeycloakAdmin) -> World:
    return World(committed, keycloak)


def outages(calls: list[str]) -> pytest.MarkDecorator:
    """Keycloak stops before each call, or after it with the answer lost."""
    cases = [(n, lost) for n in range(len(calls)) for lost in (False, True)]
    ids = [f"{'after' if lost else 'before'} {n} {calls[n]}" for n, lost in cases]
    return pytest.mark.parametrize(("stops_at", "loses_answer"), cases, ids=ids)


@outages(CREATE_CALLS)
def test_create_login_with_keycloak_failing(
    world: World, stops_at: int, loses_answer: bool
) -> None:
    keycloak, employee = world.keycloak, world.employee()
    keycloak.stops_at, keycloak.loses_answer = stops_at, loses_answer
    assert world.create_login(employee).credentials is None
    assert world.user(employee).login_state is LoginState.PENDING
    assert not world.may_sign_in(employee)
    assert len(world.open_jobs()) == 1

    # The worker prepares the user, but nobody knows a password.
    world.run_worker()
    assert len(world.open_jobs()) == 1
    keycloak.start()
    world.run_worker()
    assert world.open_jobs() == []
    assert not world.may_sign_in(employee)
    # Adopted, not created twice.
    assert world.user(employee).keycloak_user_id == keycloak.named("ann.lee").id

    credentials = world.reset(employee).credentials
    assert credentials is not None
    assert keycloak.named("ann.lee").password == credentials.temporary_password
    assert world.may_sign_in(employee)


def test_create_login_calls_keycloak_in_order(world: World) -> None:
    world.create_login(world.employee())
    assert world.keycloak.calls == CREATE_CALLS
    # One token for all of them.
    assert world.keycloak.tokens == 1


@outages(RESET_CALLS)
def test_reset_with_keycloak_failing(world: World, stops_at: int, loses_answer: bool) -> None:
    keycloak, employee = world.keycloak, world.employee_with_login()
    keycloak.stops_at, keycloak.loses_answer = stops_at, loses_answer
    assert world.reset(employee).credentials is None
    # Not even with the old password.
    assert not world.may_sign_in(employee)

    keycloak.start()
    world.run_worker()
    assert world.open_jobs() == []
    assert keycloak.named("ann.lee").sessions == {}
    assert not world.may_sign_in(employee)
    assert world.reset(employee).credentials is not None
    assert world.may_sign_in(employee)


@outages(TERMINATE_CALLS)
def test_terminate_with_keycloak_failing(world: World, stops_at: int, loses_answer: bool) -> None:
    keycloak, employee = world.keycloak, world.employee_with_login()
    keycloak.stops_at, keycloak.loses_answer = stops_at, loses_answer
    world.terminate(employee)
    assert not world.may_sign_in(employee)
    assert len(world.open_jobs()) == 1

    keycloak.start()
    world.run_worker()
    assert world.open_jobs() == []
    user = keycloak.named("ann.lee")
    assert (user.enabled, user.sessions) == (False, {})


def test_the_worker_backs_off_and_notes_why(world: World) -> None:
    employee = world.employee_with_login()
    world.keycloak.stop()
    world.terminate(employee)
    for _ in range(4):
        world.run_worker()
    [job] = world.open_jobs()
    assert job.attempts == 5
    assert job.last_error is not None
    assert "ConnectError" in job.last_error
    assert job.next_attempt_at > utc_now() + timedelta(seconds=60)
    delays = [round((retry_at(n) - utc_now()).total_seconds()) for n in range(8)]
    assert delays == [5, 10, 20, 40, 80, 160, 300, 300]


def test_a_job_keycloak_refuses_does_not_stop_the_others(world: World) -> None:
    first, second = world.employee_with_login(), world.employee("Bob")
    world.keycloak.stop()
    world.create_login(second)
    world.terminate(first)
    world.keycloak.start()
    world.keycloak.refuses_with = 400
    world.run_worker()
    errors = [job.last_error or "" for job in world.open_jobs()]
    assert len(errors) == 2
    assert all("400" in error for error in errors)


def test_a_user_left_in_keycloak_is_adopted(world: World) -> None:
    left = world.keycloak.add("ann.lee", enabled=False, sessions={"x": 1})
    employee = world.employee()
    credentials = world.create_login(employee).credentials
    assert credentials is not None
    assert world.user(employee).keycloak_user_id == left.id
    assert (left.enabled, left.sessions) == (True, {})
    assert left.password == credentials.temporary_password


def test_a_reset_recreates_a_user_missing_in_keycloak(world: World) -> None:
    employee = world.employee_with_login()
    world.keycloak.users.clear()
    assert world.reset(employee).credentials is not None
    assert world.user(employee).keycloak_user_id == world.keycloak.named("ann.lee").id


def test_a_refused_token_is_renewed_once(world: World) -> None:
    refused: list[str] = []

    def refuses_once(request: httpx2.Request) -> httpx2.Response:
        if "/admin/" in request.url.path and not refused:
            refused.append(request.url.path)
            return httpx2.Response(401)
        return world.keycloak.handle(request)

    world.accounts_through(refuses_once).keycloak.check()
    assert world.keycloak.tokens == 2


def test_only_the_latest_reset_counts(world: World) -> None:
    employee = world.employee_with_login()
    first, second = world.start_reset(employee), world.start_reset(employee)
    with pytest.raises(LoginChangedError):
        world.accounts.issue_password(first, "first-password")
    assert not world.may_sign_in(employee)
    assert world.accounts.issue_password(second, "second-password")
    assert world.keycloak.named("ann.lee").password == "second-password"
    assert world.open_jobs() == []

    third, fourth = world.start_reset(employee), world.start_reset(employee)
    assert world.accounts.issue_password(fourth, "fourth-password")
    with pytest.raises(LoginChangedError):
        world.accounts.issue_password(third, "third-password")
    assert world.keycloak.named("ann.lee").password == "fourth-password"
    assert world.may_sign_in(employee)


def test_a_reset_during_the_calls_of_another(world: World) -> None:
    employee = world.employee_with_login()
    first = world.start_reset(employee)
    second: list[LoginJob] = []

    def reset_at_logout(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/logout") and not second:
            second.append(world.start_reset(employee))
        return world.keycloak.handle(request)

    with pytest.raises(LoginChangedError):
        world.accounts_through(reset_at_logout).issue_password(first, "first-password")
    assert not world.may_sign_in(employee)
    assert world.accounts.issue_password(second[0], "second-password")
    assert world.may_sign_in(employee)


def test_a_termination_overtakes_a_reset(world: World) -> None:
    employee = world.employee_with_login()
    job = world.start_reset(employee)
    world.terminate(employee)
    with pytest.raises(LoginChangedError):
        world.accounts.issue_password(job, "too-late-password")
    user = world.keycloak.named("ann.lee")
    assert (user.enabled, user.password) == (False, "old")


def test_a_termination_during_the_calls_of_a_reset(world: World) -> None:
    employee = world.employee_with_login()
    job = world.start_reset(employee)
    terminated: list[LoginJob] = []

    def terminate_at_logout(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/logout") and not terminated:
            with world.database.transaction() as tx:
                terminated.append(disable_login(tx, world.hr, world.user(employee).id))
        return world.keycloak.handle(request)

    with pytest.raises(LoginChangedError):
        world.accounts_through(terminate_at_logout).issue_password(job, "too-late-password")
    world.accounts.finish_termination(terminated[0])
    assert not world.may_sign_in(employee)
    assert world.keycloak.named("ann.lee").enabled is False
    assert world.open_jobs() == []


def together(*calls: Callable[[], Any]) -> list[Any]:
    """Runs the calls at the same moment. Conflicts are returned, not raised."""
    barrier = Barrier(len(calls))

    def run(call: Callable[[], Any]) -> Any:
        barrier.wait(timeout=10)
        try:
            return call()
        except ServiceError as exc:
            return exc

    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(run, calls))


def test_two_terminations_of_the_last_two_hr_admins(world: World) -> None:
    other = world.add_hr_admin()

    def terminate(actor: Actor, target: Actor) -> Callable[[], object]:
        employee = target.employee_id
        assert employee is not None
        return lambda: service.terminate_employee(actor, world.database, world.accounts, employee)

    results = together(terminate(world.hr, other), terminate(other, world.hr))
    [refused] = [result for result in results if isinstance(result, ServiceError)]
    assert refused.message == "You can't terminate the last active HR admin."


def test_two_hr_admins_create_the_same_login(world: World) -> None:
    employee = world.employee()
    results = together(*[lambda: world.create_login(employee)] * 2)
    [refused] = [result for result in results if isinstance(result, ServiceError)]
    assert refused.code is ErrorCode.CONFLICT
    assert refused.message == "This employee already has a login account."
    assert len(world.keycloak.users) == 1
    with world.database.transaction() as tx:
        entries = select(func.count()).where(AuditLog.target_id == world.user(employee).id)
        assert tx.scalar(entries) == 1


def test_many_resets_at_once_leave_one_password_that_works(world: World) -> None:
    employee = world.employee_with_login()
    results = together(*[lambda: world.reset(employee)] * 8)
    issued = [
        result.credentials.temporary_password
        for result in results
        if isinstance(result, CredentialsResult) and result.credentials
    ]
    assert world.keycloak.named("ann.lee").password in issued
    assert world.may_sign_in(employee)
    assert world.open_jobs() == []


def test_resets_and_a_termination_at_once(world: World) -> None:
    employee = world.employee_with_login()
    together(*[lambda: world.reset(employee)] * 3, lambda: world.terminate(employee))
    assert not world.may_sign_in(employee)
    world.run_worker()
    assert world.keycloak.named("ann.lee").enabled is False
    assert world.open_jobs() == []


def test_two_workers_share_the_jobs(world: World) -> None:
    world.keycloak.stop()
    for n in range(10):
        world.create_login(world.employee(f"E{n}"))
    world.keycloak.start()
    world.keycloak.calls.clear()
    world.make_jobs_due()
    together(*[IdentityWorker(world.database, world.accounts).run_once for _ in range(2)])
    assert world.open_jobs() == []
    assert len(world.keycloak.users) == 10
    assert world.keycloak.calls.count("POST users") == 10


def test_a_sign_in_during_a_reset_leaves_no_session(world: World) -> None:
    employee = world.employee_with_login()
    user_id = world.user(employee).id

    def sign_in() -> str | None:
        return start_session(
            world.database,
            keycloak_user_id=world.keycloak.named("ann.lee").id,
            keycloak_session_id="new",
            sealed_id_token="sealed",
            replaces=None,
        )

    for _ in range(10):
        with world.database.transaction() as tx:
            tx.execute(update(User).where(User.id == user_id).values(login_state=LoginState.ACTIVE))
        together(sign_in, lambda: world.start_reset(employee))
        with world.database.transaction() as tx:
            sessions = select(func.count()).where(AppSession.user_id == user_id)
            assert tx.scalar(sessions) == 0
