"""Employees over HTTP, ported from web/tests/integration/server/employee.test.ts and
audit.test.ts."""

import json
import logging
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from hr_api.db import Database
from hr_api.employees.service import username_base
from hr_api.models import (
    AccessToken,
    AppSession,
    AuditLog,
    BetterAuthAccount,
    BetterAuthSession,
    Department,
    Employee,
    IdentityJob,
    LeaveRequest,
    LeaveStatus,
    LeaveType,
    LoginState,
    Position,
    Role,
    User,
)
from tests.fake_keycloak_admin import FakeKeycloakAdmin
from tests.support import NOW, add_employee, add_user, signed_in

pytestmark = pytest.mark.usefixtures("accounts")


@dataclass
class World:
    client: TestClient
    database: Database
    keycloak: FakeKeycloakAdmin
    hr: str
    emp: str
    emp_id: int
    hr_id: int
    form: dict[str, Any]

    def call(
        self, method: str, path: str, body: Any = None, *, user: str | None = None
    ) -> httpx2.Response:
        return self.client.request(
            method, f"/api/employees{path}", json=body, headers=signed_in(user or self.hr)
        )

    def ok(self, method: str, path: str, body: Any = None, *, user: str | None = None) -> Any:
        response = self.call(method, path, body, user=user)
        assert response.is_success, response.text
        return response.json()

    def error(
        self, method: str, path: str, body: Any = None, *, user: str | None = None
    ) -> dict[str, Any]:
        response = self.call(method, path, body, user=user)
        assert response.is_error
        error: dict[str, Any] = response.json()
        return error

    def count(self, table: type[Any]) -> int:
        with self.database.transaction() as tx:
            return tx.scalar(select(func.count()).select_from(table)) or 0

    def user(self, employee_id: int) -> User:
        with self.database.transaction() as tx:
            return tx.scalars(select(User).where(User.employee_id == employee_id)).one()

    def audit(self) -> list[AuditLog]:
        with self.database.transaction() as tx:
            return list(tx.scalars(select(AuditLog).order_by(AuditLog.id)))

    def add_employee(self, **columns: Any) -> int:
        with self.database.transaction() as tx:
            return add_employee(tx, **columns).id


@pytest.fixture
def world(
    client: TestClient,
    database: Database,
    keycloak: FakeKeycloakAdmin,
) -> World:
    with database.transaction() as tx:
        hr_employee = add_employee(tx, first_name="Hr", last_name="Admin").id
        employee = add_employee(tx, first_name="Emp", last_name="One").id
        hr = add_user(tx, Role.HR_ADMIN, employee_id=hr_employee)
        emp = add_user(tx, Role.EMPLOYEE, employee_id=employee, username="emp.one")
        department, position = Department(name="Engineering"), Position(name="Developer")
        tx.add_all([department, position])
        tx.flush()
        form = {
            "firstName": "José",
            "middleName": "",
            "lastName": "Ñúñez",
            "departmentId": str(department.id),
            "positionId": str(position.id),
            "employmentType": "FULL_TIME",
            "hireDate": "",
            "employeeNumber": "",
            "country": "Germany",
            "homeTown": "Berlin",
            "contactNo": "+49 30 1234567",
            "email": "Jose@Example.com",
            "gender": "MALE",
            "maritalStatus": "SINGLE",
            "dateOfBirth": "1990-05-01",
        }
    return World(client, database, keycloak, hr, emp, employee, hr_employee, form)


@pytest.mark.parametrize(
    ("first", "last", "expected"),
    [
        ("José", "Ñúñez", "jose.nunez"),
        ("Al", "", "al.user"),
        ("", "", "user"),
        ("Mary-Jane", "O'Neil", "maryjane.oneil"),
        ("A" * 40, "B", "a" * 27),
    ],
)
def test_username_base(first: str, last: str, expected: str) -> None:
    assert username_base(first, last) == expected


class TestCreate:
    def test_an_employee_with_a_ready_login(self, world: World) -> None:
        response = world.call("POST", "", world.form)
        assert response.status_code == 201
        assert response.headers["cache-control"] == "no-store"
        result = response.json()
        credentials, employee = result["credentials"], result["employee"]
        assert credentials["username"] == "jose.nunez"
        assert len(credentials["temporaryPassword"]) == 16
        assert employee["createdAt"].endswith("Z")
        assert employee | {"id": 0, "createdAt": ""} == {
            "id": 0,
            "firstName": "José",
            "middleName": None,
            "lastName": "Ñúñez",
            "fullName": "José Ñúñez",
            "department": {"id": int(world.form["departmentId"]), "label": "Engineering"},
            "position": {"id": int(world.form["positionId"]), "label": "Developer"},
            "employmentType": "FULL_TIME",
            "hireDate": None,
            "employeeNumber": None,
            "country": "Germany",
            "homeTown": "Berlin",
            "contactNo": "+49 30 1234567",
            "email": "jose@example.com",
            "emailIsPlaceholder": False,
            "gender": "MALE",
            "maritalStatus": "SINGLE",
            "dateOfBirth": "1990-05-01",
            "username": "jose.nunez",
            "loginState": "ACTIVE",
            "status": "ACTIVE",
            "terminatedAt": None,
            "createdAt": "",
        }
        user = world.user(employee["id"])
        assert (user.name, user.email, user.role) == ("José Ñúñez", "jose@example.com", "EMPLOYEE")
        assert user.must_change_password
        in_keycloak = world.keycloak.named("jose.nunez")
        assert in_keycloak.id == user.keycloak_user_id
        assert in_keycloak.password == credentials["temporaryPassword"]
        assert in_keycloak.required_actions == ["UPDATE_PASSWORD"]

    def test_a_rolled_back_v1_can_reset_the_login(self, world: World) -> None:
        employee = world.ok("POST", "", world.form)["employee"]
        with world.database.transaction() as tx:
            account = tx.scalars(
                select(BetterAuthAccount).where(
                    BetterAuthAccount.user_id == world.user(employee["id"]).id
                )
            ).one()
        assert (account.provider_id, account.password) == ("credential", None)

    def test_audit(self, world: World) -> None:
        result = world.ok("POST", "", world.form)
        employee, account = world.audit()
        assert (employee.action, employee.target_type) == ("CREATE", "EMPLOYEE")
        assert employee.target_id == str(result["employee"]["id"])
        assert employee.changes["firstName"] == {"before": None, "after": "José"}
        assert employee.changes["dateOfBirth"] == {"before": None, "after": "1990-05-01"}
        assert employee.changes["employmentStatus"] == {"before": None, "after": "ACTIVE"}
        assert "terminatedAt" not in employee.changes
        assert (account.action, account.target_type) == ("CREATE", "ACCOUNT")
        assert account.target_id == world.user(result["employee"]["id"]).id
        assert account.changes == {
            "username": {"before": None, "after": "jose.nunez"},
            "name": {"before": None, "after": "José Ñúñez"},
            "email": {"before": None, "after": "jose@example.com"},
            "role": {"before": None, "after": "EMPLOYEE"},
            "employeeId": {"before": None, "after": result["employee"]["id"]},
            "mustChangePassword": {"before": None, "after": True},
        }
        assert {employee.actor_user_id, account.actor_user_id} == {world.hr}

    def test_the_password_is_nowhere_else(
        self, world: World, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.DEBUG):
            password = world.ok("POST", "", world.form)["credentials"]["temporaryPassword"]
        assert password not in caplog.text
        assert password not in json.dumps([entry.changes for entry in world.audit()])
        with world.database.transaction() as tx:
            jobs = tx.scalars(select(IdentityJob)).all()
        assert password not in str([vars(job) for job in jobs])

    def test_default_usernames_count_up(self, world: World) -> None:
        with world.database.transaction() as tx:
            add_user(tx, Role.EMPLOYEE, username="jose.nunez")
        names = [world.ok("POST", "", world.form)["credentials"]["username"] for _ in range(2)]
        assert names == ["jose.nunez2", "jose.nunez3"]

    def test_a_taken_username(self, world: World) -> None:
        error = world.error("POST", "", world.form | {"username": "Emp.One"})
        assert error == {
            "code": "CONFLICT",
            "message": "This username is already taken",
            "fieldErrors": {"username": ["This username is already taken"]},
        }

    def test_a_taken_email_gives_a_placeholder(self, world: World) -> None:
        world.ok("POST", "", world.form)
        second = world.ok("POST", "", world.form)["employee"]
        assert second["email"] == "jose@example.com"
        assert second["emailIsPlaceholder"] is True
        assert world.user(second["id"]).email == "jose.nunez2@users.invalid"

    def test_unknown_department_and_position(self, world: World) -> None:
        before = world.count(Employee)
        error = world.error("POST", "", world.form | {"departmentId": 999, "positionId": 998})
        assert error["code"] == "VALIDATION"
        assert error["fieldErrors"] == {
            "departmentId": ["Select an existing department"],
            "positionId": ["Select an existing position"],
        }
        assert world.count(Employee) == before
        assert world.keycloak.calls == []

    def test_a_duplicate_employee_number_writes_nothing(self, world: World) -> None:
        world.ok("POST", "", world.form | {"employeeNumber": "EMP-1"})
        before = [world.count(table) for table in (Employee, User, AuditLog, IdentityJob)]
        error = world.error("POST", "", world.form | {"employeeNumber": " EMP-1 "})
        assert error["code"] == "CONFLICT"
        assert error["fieldErrors"] == {
            "employeeNumber": ["This employee number is already in use"]
        }
        after = [world.count(table) for table in (Employee, User, AuditLog, IdentityJob)]
        assert after == before
        assert len(world.keycloak.users) == 1

    def test_job_fields(self, world: World) -> None:
        fields = {
            "gender": "NON_BINARY",
            "employmentType": "CONTRACTOR",
            "hireDate": "2026-03-02",
        }
        form = world.form | fields | {"employeeNumber": "  EMP-0042 "}
        employee = world.ok("POST", "", form)["employee"]
        assert {key: employee[key] for key in fields} == fields
        assert employee["employeeNumber"] == "EMP-0042"
        with world.database.transaction() as tx:
            row = tx.get_one(Employee, employee["id"])
            assert row.hire_date == date(2026, 3, 2)

    def test_an_employee_may_not(self, world: World) -> None:
        assert world.error("POST", "", {}, user=world.emp)["code"] == "FORBIDDEN"


@pytest.mark.parametrize("number", ["", " A1", "A1 "])
def test_the_database_rejects_an_untrimmed_employee_number(database: Database, number: str) -> None:
    with pytest.raises(IntegrityError), database.transaction() as tx:
        add_employee(tx, employee_number=number)


class TestReads:
    def test_list(self, world: World) -> None:
        gone = world.add_employee(first_name="Gone", last_name="Away", terminated=True)
        active = world.ok("GET", "")
        assert [(e["fullName"], e["role"]) for e in active] == [
            ("Hr Admin", "HR_ADMIN"),
            ("Emp One", "EMPLOYEE"),
        ]
        [terminated] = world.ok("GET", "?status=TERMINATED")
        assert terminated == {
            "id": gone,
            "fullName": "Gone Away",
            "positionName": None,
            "departmentName": None,
            "email": None,
            "role": None,
            "status": "TERMINATED",
            "terminatedAt": "2026-12-01T10:00:00.000Z",
        }
        assert len(world.ok("GET", "?status=ALL")) == 3
        # As today, an unknown filter is the default one.
        assert world.ok("GET", "?status=nonsense") == active

    def test_options_are_active_and_by_first_name(self, world: World) -> None:
        world.add_employee(first_name="Aaron", last_name="Z")
        world.add_employee(first_name="Abe", terminated=True)
        labels = [option["label"] for option in world.ok("GET", "/options")]
        assert labels == ["Aaron Z", "Emp One", "Hr Admin"]

    def test_form_options(self, world: World) -> None:
        with world.database.transaction() as tx:
            tx.add(Department(name="Accounts"))
        options = world.ok("GET", "/form-options")
        assert [d["label"] for d in options["departments"]] == ["Accounts", "Engineering"]
        assert [p["label"] for p in options["positions"]] == ["Developer"]
        assert "Bangladesh" in options["countries"]
        assert options["genders"] == ["MALE", "FEMALE", "NON_BINARY", "PREFER_NOT_TO_SAY"]
        assert options["maritalStatuses"] == ["SINGLE", "MARRIED", "DIVORCED"]
        assert options["employmentTypes"] == ["FULL_TIME", "PART_TIME", "CONTRACTOR"]

    def test_employees_see_only_themselves(self, world: World) -> None:
        own = world.ok("GET", f"/{world.emp_id}", user=world.emp)
        assert own["id"] == world.emp_id
        assert world.ok("GET", "/me", user=world.emp) == own
        other = world.error("GET", f"/{world.hr_id}", user=world.emp)
        unknown = world.error("GET", "/999999", user=world.emp)
        assert other == unknown == {"code": "NOT_FOUND", "message": "Employee not found."}
        assert world.ok("GET", f"/{world.emp_id}")["id"] == world.emp_id

    def test_a_login_without_an_employee_has_no_profile(self, world: World) -> None:
        with world.database.transaction() as tx:
            ghost = add_user(tx, Role.HR_ADMIN, employee_id=None)
        assert world.error("GET", "/me", user=ghost) == {
            "code": "NOT_FOUND",
            "message": "Your account is not linked to an employee record.",
        }

    @pytest.mark.parametrize("employee_id", ["0", "abc", "2147483648", "-1"])
    def test_a_bad_id(self, world: World, employee_id: str) -> None:
        error = world.error("GET", f"/{employee_id}")
        assert error["code"] == "VALIDATION"
        assert error["fieldErrors"] == {"id": ["Invalid id"]}


class TestUpdate:
    def test_a_rename_changes_the_display_name_only(self, world: World) -> None:
        form = world.form | {"firstName": "Grace", "middleName": "B", "lastName": "Hopper"}
        updated = world.ok("PUT", f"/{world.emp_id}", form)
        assert (updated["fullName"], updated["username"]) == ("Grace B Hopper", "emp.one")
        assert world.user(world.emp_id).name == "Grace B Hopper"
        employee, account = world.audit()
        assert (employee.action, employee.target_type) == ("UPDATE", "EMPLOYEE")
        assert employee.changes["firstName"] == {"before": "Emp", "after": "Grace"}
        assert "employmentStatus" not in employee.changes
        assert (account.action, account.target_type) == ("UPDATE", "ACCOUNT")
        assert account.changes == {"name": {"before": "emp.one", "after": "Grace B Hopper"}}
        # Keycloak knows no names.
        assert world.keycloak.calls == []

    def test_an_update_that_changes_nothing_writes_nothing(self, world: World) -> None:
        form = world.form | {"firstName": "Emp", "lastName": "One"}
        world.ok("PUT", f"/{world.emp_id}", form)
        assert len(world.audit()) == 1
        world.ok("PUT", f"/{world.emp_id}", form)
        assert len(world.audit()) == 1

    def test_optional_fields_can_be_set_and_cleared(self, world: World) -> None:
        fields = {
            "gender": "PREFER_NOT_TO_SAY",
            "employmentType": "PART_TIME",
            "hireDate": "2021-07-19",
            "employeeNumber": "P-9",
        }
        for _ in range(2):
            updated = world.ok("PUT", f"/{world.emp_id}", world.form | fields)
            assert {key: updated[key] for key in fields} == fields
        cleared = world.ok(
            "PUT",
            f"/{world.emp_id}",
            world.form | {"gender": "", "hireDate": "", "employeeNumber": " "},
        )
        assert (cleared["gender"], cleared["hireDate"], cleared["employeeNumber"]) == (None,) * 3

    def test_a_duplicate_employee_number_changes_nothing(self, world: World) -> None:
        world.add_employee(employee_number="TAKEN-1")
        form = world.form | {"firstName": "Changed", "employeeNumber": "TAKEN-1"}
        error = world.error("PUT", f"/{world.emp_id}", form)
        assert (error["code"], list(error["fieldErrors"])) == ("CONFLICT", ["employeeNumber"])
        assert world.ok("GET", f"/{world.emp_id}")["firstName"] == "Emp"

    def test_a_display_name_that_is_too_long_changes_nothing(self, world: World) -> None:
        form = world.form | {"firstName": "a" * 100, "middleName": "b" * 100}
        error = world.error("PUT", f"/{world.emp_id}", form)
        assert error["fieldErrors"] == {"name": ["Use at most 200 characters."]}
        assert world.ok("GET", f"/{world.emp_id}")["firstName"] == "Emp"

    def test_who_and_whom(self, world: World) -> None:
        gone = world.add_employee(terminated=True)
        assert world.error("PUT", f"/{gone}", world.form) == {
            "code": "CONFLICT",
            "message": "Terminated employees can't be edited.",
        }
        assert world.error("PUT", "/999999", world.form)["code"] == "NOT_FOUND"
        assert world.error("PUT", f"/{world.emp_id}", world.form, user=world.emp)["code"] == (
            "FORBIDDEN"
        )
        # The username is not part of an update.
        error = world.error("PUT", f"/{world.emp_id}", world.form | {"username": "x.y"})
        assert set(error["fieldErrors"]) == {"username"}


def add_sessions_and_token(world: World, user_id: str) -> None:
    with world.database.transaction() as tx:
        tx.add_all(
            [
                AppSession(
                    token_hash="0" * 64,
                    user_id=user_id,
                    keycloak_session_id="old",
                    id_token="sealed",
                    created_at=NOW,
                    expires_at=NOW.replace(day=5),
                ),
                BetterAuthSession(id="s", token="t", expires_at=NOW, user_id=user_id),
                AccessToken(
                    id="abcdefgh",
                    user_id=user_id,
                    name="token",
                    token_hash="1" * 64,
                    scopes=["read"],
                    created_at=NOW,
                    expires_at=NOW.replace(day=30),
                ),
            ]
        )


def assert_cut_off(world: World) -> None:
    assert world.count(AppSession) == 0
    assert world.count(BetterAuthSession) == 0
    with world.database.transaction() as tx:
        assert tx.get_one(AccessToken, "abcdefgh").revoked_at is not None


class TestTerminate:
    def test_everything_at_once(self, world: World) -> None:
        user = world.keycloak.add("emp.one", sessions={"old": 1})
        add_sessions_and_token(world, world.emp)
        with world.database.transaction() as tx:
            leaves = [
                LeaveRequest(employee_id=world.emp_id, leave_type=LeaveType.SICK, status=status)
                for status in (LeaveStatus.PENDING, LeaveStatus.APPROVED, LeaveStatus.PENDING)
            ]
            tx.add_all(leaves)
        result = world.ok("POST", f"/{world.emp_id}/terminate")
        assert result["status"] == "TERMINATED"
        assert result["terminatedAt"].endswith("Z")
        assert_cut_off(world)
        assert world.user(world.emp_id).disabled_at is not None
        assert (user.enabled, user.sessions) == (False, {})
        with world.database.transaction() as tx:
            rows = [tx.get_one(LeaveRequest, leave.id) for leave in leaves]
            assert [row.status for row in rows] == ["REJECTED", "APPROVED", "REJECTED"]
            assert rows[0].decided_by_id == world.hr
            assert rows[0].decided_at is not None
            assert rows[0].seen_by_employee is False
        entries = world.audit()
        assert [(e.action, e.target_type, e.target_id) for e in entries] == [
            ("TERMINATE", "EMPLOYEE", str(world.emp_id)),
            ("TERMINATE", "ACCOUNT", world.emp),
            ("REVOKE", "ACCESS_TOKEN", "abcdefgh"),
            ("DECIDE", "LEAVE_REQUEST", str(leaves[0].id)),
            ("DECIDE", "LEAVE_REQUEST", str(leaves[2].id)),
        ]
        assert set(entries[0].changes) == {"employmentStatus", "terminatedAt"}
        assert set(entries[1].changes) == {"disabledAt"}
        assert set(entries[2].changes) == {"revokedAt"}
        assert entries[3].changes["status"] == {"before": "PENDING", "after": "REJECTED"}
        assert set(entries[3].changes) == {"status", "decidedAt", "decidedById"}
        again = world.error("POST", f"/{world.emp_id}/terminate")
        assert again == {"code": "CONFLICT", "message": "This employee is already terminated."}

    def test_without_a_login(self, world: World) -> None:
        employee = world.add_employee()
        assert world.ok("POST", f"/{employee}/terminate")["status"] == "TERMINATED"
        assert world.keycloak.calls == []

    def test_not_yourself(self, world: World) -> None:
        assert world.error("POST", f"/{world.hr_id}/terminate") == {
            "code": "CONFLICT",
            "message": "You can't terminate your own account.",
        }

    def test_not_the_last_hr_admin(self, world: World) -> None:
        with world.database.transaction() as tx:
            ghost = add_user(tx, Role.HR_ADMIN, employee_id=None)
            disabled = add_user(tx, Role.HR_ADMIN, disabled_at=NOW)
            terminated = add_user(tx, Role.HR_ADMIN, terminated=True)
        assert ghost
        assert disabled
        assert terminated
        assert world.error("POST", f"/{world.hr_id}/terminate", user=ghost) == {
            "code": "CONFLICT",
            "message": "You can't terminate the last active HR admin.",
        }
        with world.database.transaction() as tx:
            add_user(tx, Role.HR_ADMIN)
        world.ok("POST", f"/{world.hr_id}/terminate", user=ghost)

    def test_who_and_whom(self, world: World) -> None:
        assert world.error("POST", "/999999/terminate")["code"] == "NOT_FOUND"
        error = world.error("POST", f"/{world.emp_id}/terminate", user=world.emp)
        assert error["code"] == "FORBIDDEN"


class TestCreateLogin:
    def test_the_login_that_create_would_make(self, world: World) -> None:
        employee = world.add_employee(
            first_name="Ivy", middle_name="M", last_name="Import", email="ivy@example.com"
        )
        assert world.ok("GET", f"/{employee}")["loginState"] is None
        response = world.call("POST", f"/{employee}/login", {})
        assert response.headers["cache-control"] == "no-store"
        credentials = response.json()["credentials"]
        assert credentials["username"] == "ivy.import"
        assert world.keycloak.named("ivy.import").password == credentials["temporaryPassword"]
        user = world.user(employee)
        assert (user.name, user.email, user.role) == (
            "Ivy M Import",
            "ivy@example.com",
            "EMPLOYEE",
        )
        assert user.login_state is LoginState.ACTIVE
        [entry] = world.audit()
        assert (entry.action, entry.target_type, entry.target_id) == ("CREATE", "ACCOUNT", user.id)

    def test_a_chosen_username_and_no_email(self, world: World) -> None:
        employee = world.add_employee()
        result = world.ok("POST", f"/{employee}/login", {"username": " Chosen.Name "})
        assert result["credentials"]["username"] == "chosen.name"
        assert world.user(employee).email == "chosen.name@users.invalid"

    def test_who_and_whom(self, world: World) -> None:
        gone = world.add_employee(terminated=True)
        employee = world.add_employee()
        assert world.error("POST", "/999999/login", {})["code"] == "NOT_FOUND"
        assert world.error("POST", f"/{gone}/login", {}) == {
            "code": "CONFLICT",
            "message": "Terminated employees can't be given a login.",
        }
        assert world.error("POST", f"/{world.emp_id}/login", {}) == {
            "code": "CONFLICT",
            "message": "This employee already has a login account.",
        }
        taken = world.error("POST", f"/{employee}/login", {"username": "EMP.ONE"})
        assert taken["fieldErrors"] == {"username": ["This username is already taken"]}
        own = world.error("POST", f"/{world.emp_id}/login", {}, user=world.emp)
        assert own["code"] == "FORBIDDEN"
        assert world.audit() == []
        assert world.keycloak.calls == []


class TestResetPassword:
    def test_locks_out_and_issues_a_new_password(self, world: World) -> None:
        user = world.keycloak.add("emp.one", password="old", sessions={"old": 1})
        add_sessions_and_token(world, world.emp)
        response = world.call("POST", f"/{world.emp_id}/reset-password")
        assert response.headers["cache-control"] == "no-store"
        credentials = response.json()["credentials"]
        assert credentials["username"] == "emp.one"
        assert user.password == credentials["temporaryPassword"] != "old"
        assert user.required_actions == ["UPDATE_PASSWORD"]
        assert user.sessions == {}
        assert_cut_off(world)
        row = world.user(world.emp_id)
        assert (row.login_state, row.must_change_password) == ("ACTIVE", True)
        token, account = world.audit()
        assert (token.action, token.target_type) == ("REVOKE", "ACCESS_TOKEN")
        assert (account.action, account.target_type) == ("UPDATE", "ACCOUNT")
        assert account.changes == {
            "mustChangePassword": {"before": False, "after": True},
            "password": {"before": "[redacted]", "after": "[redacted, changed]"},
        }

    def test_who_and_whom(self, world: World) -> None:
        gone, without = world.add_employee(terminated=True), world.add_employee()
        assert world.error("POST", f"/{gone}/reset-password") == {
            "code": "CONFLICT",
            "message": "Terminated employees can't have their password reset.",
        }
        assert world.error("POST", f"/{without}/reset-password") == {
            "code": "NOT_FOUND",
            "message": "This employee has no login account.",
        }
        assert world.error("POST", "/999999/reset-password")["code"] == "NOT_FOUND"
        error = world.error("POST", f"/{world.emp_id}/reset-password", user=world.emp)
        assert error["code"] == "FORBIDDEN"
