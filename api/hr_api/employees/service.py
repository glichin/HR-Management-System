"""Employees, the same rules as web/src/server/employee/service.ts."""

import re
import unicodedata
from collections.abc import Mapping
from datetime import date
from typing import Any

from sqlalchemy import exists, select, update
from sqlalchemy.orm import Session

from hr_api.audit import AuditEvent, AuditValue, record_audit
from hr_api.auth import Actor, assert_role
from hr_api.clock import utc_now
from hr_api.db import Database
from hr_api.employees.schemas import (
    Country,
    CreateEmployee,
    CreateEmployeeResult,
    CreateLogin,
    CredentialsResult,
    EmployeeDetail,
    EmployeeFormOptions,
    EmployeeListItem,
    EmployeeStatusFilter,
    IssuedCredentials,
    Option,
    UpdateEmployee,
)
from hr_api.errors import ErrorCode, ServiceError
from hr_api.identity.accounts import Accounts, LoginChangedError
from hr_api.identity.logins import (
    LoginJob,
    create_login,
    disable_login,
    rename_login,
    reset_login,
)
from hr_api.identity.passwords import temporary_password
from hr_api.models import (
    AuditAction,
    AuditTargetType,
    Department,
    Employee,
    EmploymentStatus,
    EmploymentType,
    Gender,
    LeaveRequest,
    LeaveStatus,
    MaritalStatus,
    Position,
    Role,
    User,
)
from hr_api.shared import full_name, lock_hr_admin_set

NOT_FOUND = "Employee not found."
USERNAME_TAKEN = "This username is already taken"
LOGIN_CHANGED = "Someone else changed this login at the same time. Reload the page."

_AUDITED = {
    "firstName": Employee.first_name,
    "middleName": Employee.middle_name,
    "lastName": Employee.last_name,
    "email": Employee.email,
    "contactNo": Employee.contact_no,
    "country": Employee.country,
    "homeTown": Employee.home_town,
    "gender": Employee.gender,
    "maritalStatus": Employee.marital_status,
    "dateOfBirth": Employee.date_of_birth,
    "departmentId": Employee.department_id,
    "positionId": Employee.position_id,
    "employmentType": Employee.employment_type,
    "hireDate": Employee.hire_date,
    "employeeNumber": Employee.employee_number,
    "employmentStatus": Employee.employment_status,
    "terminatedAt": Employee.terminated_at,
}
_USERNAME_BASE_MAX = 27


def _conflict(message: str, field: str | None = None) -> ServiceError:
    return ServiceError(ErrorCode.CONFLICT, message, {field: [message]} if field else None)


def _option(option_id: int | None, label: str | None) -> Option | None:
    return None if option_id is None or label is None else Option(id=option_id, label=label)


def _detail(tx: Session, employee_id: int) -> EmployeeDetail:
    row = tx.execute(
        select(
            Employee,
            Department.name.label("department"),
            Position.name.label("position"),
            User.username,
            User.email_is_placeholder,
            User.login_state,
        )
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(Position, Position.id == Employee.position_id)
        .outerjoin(User, User.employee_id == Employee.id)
        .where(Employee.id == employee_id)
        # Rows changed earlier in the same transaction are read again.
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise ServiceError(ErrorCode.NOT_FOUND, NOT_FOUND)
    e: Employee = row.Employee
    return EmployeeDetail(
        id=e.id,
        first_name=e.first_name,
        middle_name=e.middle_name,
        last_name=e.last_name,
        full_name=full_name(e.first_name, e.middle_name, e.last_name),
        department=_option(e.department_id, row.department),
        position=_option(e.position_id, row.position),
        employment_type=e.employment_type,
        hire_date=e.hire_date,
        employee_number=e.employee_number,
        country=e.country,
        home_town=e.home_town,
        contact_no=e.contact_no,
        email=e.email,
        email_is_placeholder=row.email_is_placeholder or False,
        gender=e.gender,
        marital_status=e.marital_status,
        date_of_birth=e.date_of_birth,
        username=row.username,
        login_state=row.login_state,
        status=e.employment_status,
        terminated_at=e.terminated_at,
        created_at=e.created_at,
    )


def employee_snapshot(tx: Session, employee_id: int) -> dict[str, Any]:
    columns = [column.label(name) for name, column in _AUDITED.items()]
    row = tx.execute(select(*columns).where(Employee.id == employee_id)).one()
    return {
        name: value.isoformat() if type(value) is date else value
        for name, value in row._mapping.items()
    }


def _audit(
    tx: Session,
    actor: Actor | None,
    action: AuditAction,
    employee_id: int,
    before: Mapping[str, AuditValue] | None,
) -> None:
    record_audit(
        tx,
        AuditEvent(
            actor=actor,
            action=action,
            target_type=AuditTargetType.EMPLOYEE,
            target_id=employee_id,
            before=before,
            after=employee_snapshot(tx, employee_id),
        ),
    )


def add_employee(tx: Session, actor: Actor | None, values: Mapping[str, Any]) -> int:
    """An ACTIVE employee with its audit entry. Returns the id."""
    employee = Employee(**values, employment_status=EmploymentStatus.ACTIVE)
    tx.add(employee)
    tx.flush()
    _audit(tx, actor, AuditAction.CREATE, employee.id, None)
    return employee.id


def _columns(form: UpdateEmployee) -> dict[str, Any]:
    return {name: getattr(form, name) for name in UpdateEmployee.model_fields}


def _check_org(tx: Session, form: UpdateEmployee) -> None:
    errors = {}
    if tx.get(Department, form.department_id) is None:
        errors["departmentId"] = ["Select an existing department"]
    if tx.get(Position, form.position_id) is None:
        errors["positionId"] = ["Select an existing position"]
    if errors:
        raise ServiceError(ErrorCode.VALIDATION, None, errors)


def _slug(name: str) -> str:
    decomposed = unicodedata.normalize("NFKD", name)
    letters = "".join(c for c in decomposed if not unicodedata.category(c).startswith("M"))
    return re.sub(r"[^a-z0-9]", "", letters.lower())


def username_base(first_name: str, last_name: str) -> str:
    base = ".".join(filter(None, (_slug(first_name), _slug(last_name)))) or "user"
    base = base[:_USERNAME_BASE_MAX].rstrip(".")
    return base if len(base) >= 3 else f"{base}.user"


def _choose_username(tx: Session, requested: str | None, first_name: str, last_name: str) -> str:
    """The requested username if it is free, or the next free default."""
    if requested is not None:
        if tx.scalar(select(User.id).where(User.username == requested)) is not None:
            raise _conflict(USERNAME_TAKEN, "username")
        return requested
    base = username_base(first_name, last_name)
    taken = set(
        tx.scalars(select(User.username).where(User.username.startswith(base, autoescape=True)))
    )
    username, number = base, 2
    while username in taken:
        username, number = f"{base}{number}", number + 1
    return username


def _lock_employee(tx: Session, employee_id: int) -> Employee:
    employee = tx.scalar(select(Employee).where(Employee.id == employee_id).with_for_update())
    if employee is None:
        raise ServiceError(ErrorCode.NOT_FOUND, NOT_FOUND)
    return employee


def _login_of(tx: Session, employee_id: int) -> User | None:
    return tx.scalar(select(User).where(User.employee_id == employee_id))


def _issue(accounts: Accounts, job: LoginJob) -> IssuedCredentials | None:
    password = temporary_password()
    if not accounts.issue_password(job, password):
        return None
    return IssuedCredentials(username=job.username, temporary_password=password)


def list_employees(
    actor: Actor, database: Database, status: EmployeeStatusFilter
) -> list[EmployeeListItem]:
    assert_role(actor, Role.HR_ADMIN)
    query = (
        select(
            Employee.id,
            Employee.first_name,
            Employee.middle_name,
            Employee.last_name,
            Employee.email,
            Employee.employment_status,
            Employee.terminated_at,
            Department.name.label("department_name"),
            Position.name.label("position_name"),
            User.role,
        )
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(Position, Position.id == Employee.position_id)
        .outerjoin(User, User.employee_id == Employee.id)
        .order_by(Employee.id)
    )
    if status is not EmployeeStatusFilter.ALL:
        query = query.where(Employee.employment_status == EmploymentStatus(status))
    with database.transaction() as tx:
        rows = tx.execute(query).all()
    return [
        EmployeeListItem(
            id=row.id,
            full_name=full_name(row.first_name, row.middle_name, row.last_name),
            position_name=row.position_name,
            department_name=row.department_name,
            email=row.email,
            role=row.role,
            status=row.employment_status,
            terminated_at=row.terminated_at,
        )
        for row in rows
    ]


def list_employee_options(actor: Actor, database: Database) -> list[Option]:
    assert_role(actor, Role.HR_ADMIN)
    query = (
        select(Employee.id, Employee.first_name, Employee.middle_name, Employee.last_name)
        .where(Employee.employment_status == EmploymentStatus.ACTIVE)
        .order_by(Employee.first_name, Employee.last_name, Employee.id)
    )
    with database.transaction() as tx:
        rows = tx.execute(query).all()
    return [
        Option(id=row.id, label=full_name(row.first_name, row.middle_name, row.last_name))
        for row in rows
    ]


def get_employee_form_options(actor: Actor, database: Database) -> EmployeeFormOptions:
    assert_role(actor, Role.HR_ADMIN)
    with database.transaction() as tx:
        departments, positions = (
            [
                Option(id=row.id, label=row.name)
                for row in tx.execute(select(table.id, table.name).order_by(table.name, table.id))
            ]
            for table in (Department, Position)
        )
    return EmployeeFormOptions(
        departments=departments,
        positions=positions,
        countries=list(Country),
        genders=list(Gender),
        marital_statuses=list(MaritalStatus),
        employment_types=list(EmploymentType),
    )


def get_employee(actor: Actor, database: Database, employee_id: int) -> EmployeeDetail:
    assert_role(actor, Role.HR_ADMIN, Role.EMPLOYEE)
    if actor.role is not Role.HR_ADMIN and employee_id != actor.employee_id:
        raise ServiceError(ErrorCode.NOT_FOUND, NOT_FOUND)
    with database.transaction() as tx:
        return _detail(tx, employee_id)


def get_my_profile(actor: Actor, database: Database) -> EmployeeDetail:
    assert_role(actor, Role.HR_ADMIN, Role.EMPLOYEE)
    if actor.employee_id is None:
        raise ServiceError(ErrorCode.NOT_FOUND, "Your account is not linked to an employee record.")
    with database.transaction() as tx:
        return _detail(tx, actor.employee_id)


def create_employee(
    actor: Actor, database: Database, accounts: Accounts, form: CreateEmployee
) -> CreateEmployeeResult:
    assert_role(actor, Role.HR_ADMIN)
    with database.transaction() as tx:
        _check_org(tx, form)
        username = _choose_username(tx, form.username, form.first_name, form.last_name)
        employee_id = add_employee(tx, actor, _columns(form))
        job = create_login(
            tx,
            actor,
            employee_id=employee_id,
            username=username,
            display_name=full_name(form.first_name, form.middle_name, form.last_name),
            email=form.email,
            role=Role.EMPLOYEE,
        )
    try:
        credentials = _issue(accounts, job)
    except LoginChangedError:
        # The employee exists all the same, and the page shows the login's state.
        credentials = None
    with database.transaction() as tx:
        return CreateEmployeeResult(employee=_detail(tx, employee_id), credentials=credentials)


def update_employee(
    actor: Actor, database: Database, employee_id: int, form: UpdateEmployee
) -> EmployeeDetail:
    assert_role(actor, Role.HR_ADMIN)
    with database.transaction() as tx:
        current = _lock_employee(tx, employee_id)
        if current.employment_status is EmploymentStatus.TERMINATED:
            raise _conflict("Terminated employees can't be edited.")
        _check_org(tx, form)
        before = employee_snapshot(tx, employee_id)
        old_name = full_name(current.first_name, current.middle_name, current.last_name)
        tx.execute(update(Employee).where(Employee.id == employee_id).values(**_columns(form)))
        _audit(tx, actor, AuditAction.UPDATE, employee_id, before)
        new_name = full_name(form.first_name, form.middle_name, form.last_name)
        login = _login_of(tx, employee_id)
        if login is not None and new_name != old_name:
            rename_login(tx, actor, login.id, new_name)
        return _detail(tx, employee_id)


def terminate_employee(
    actor: Actor, database: Database, accounts: Accounts, employee_id: int
) -> EmployeeDetail:
    assert_role(actor, Role.HR_ADMIN)
    with database.transaction() as tx:
        lock_hr_admin_set(tx)
        target = _lock_employee(tx, employee_id)
        if employee_id == actor.employee_id:
            raise _conflict("You can't terminate your own account.")
        if target.employment_status is EmploymentStatus.TERMINATED:
            raise _conflict("This employee is already terminated.")
        login = _login_of(tx, employee_id)
        if login is not None and login.role is Role.HR_ADMIN:
            _check_another_hr_admin(tx, employee_id)

        before = employee_snapshot(tx, employee_id)
        now = utc_now()
        tx.execute(
            update(Employee)
            .where(Employee.id == employee_id)
            .values(employment_status=EmploymentStatus.TERMINATED, terminated_at=now)
        )
        _audit(tx, actor, AuditAction.TERMINATE, employee_id, before)
        job = disable_login(tx, actor, login.id) if login is not None else None
        _reject_pending_leave(tx, actor, employee_id)
        detail = _detail(tx, employee_id)
    if job is not None:
        accounts.finish_termination(job)
    return detail


def _check_another_hr_admin(tx: Session, employee_id: int) -> None:
    another = exists().where(
        User.employee_id == Employee.id,
        User.role == Role.HR_ADMIN,
        User.disabled_at.is_(None),
        Employee.id != employee_id,
        Employee.employment_status == EmploymentStatus.ACTIVE,
    )
    if not tx.scalar(select(another)):
        raise _conflict("You can't terminate the last active HR admin.")


def _reject_pending_leave(tx: Session, actor: Actor, employee_id: int) -> None:
    now = utc_now()
    rejected = tx.scalars(
        update(LeaveRequest)
        .where(LeaveRequest.employee_id == employee_id, LeaveRequest.status == LeaveStatus.PENDING)
        .values(
            status=LeaveStatus.REJECTED,
            decided_at=now,
            decided_by_id=actor.user_id,
            seen_by_employee=False,
        )
        .returning(LeaveRequest.id)
    ).all()
    for leave_id in sorted(rejected):
        record_audit(
            tx,
            AuditEvent(
                actor=actor,
                action=AuditAction.DECIDE,
                target_type=AuditTargetType.LEAVE_REQUEST,
                target_id=leave_id,
                before={
                    "status": LeaveStatus.PENDING,
                    "decidedAt": None,
                    "decidedById": None,
                    "selfApproved": False,
                },
                after={
                    "status": LeaveStatus.REJECTED,
                    "decidedAt": now,
                    "decidedById": actor.user_id,
                    "selfApproved": False,
                },
            ),
        )


def create_employee_login(
    actor: Actor, database: Database, accounts: Accounts, employee_id: int, form: CreateLogin
) -> CredentialsResult:
    assert_role(actor, Role.HR_ADMIN)
    with database.transaction() as tx:
        # Locked: a concurrent create or termination waits, then sees this result.
        target = _lock_employee(tx, employee_id)
        if target.employment_status is EmploymentStatus.TERMINATED:
            raise _conflict("Terminated employees can't be given a login.")
        if _login_of(tx, employee_id) is not None:
            raise _conflict("This employee already has a login account.")
        username = _choose_username(tx, form.username, target.first_name, target.last_name)
        job = create_login(
            tx,
            actor,
            employee_id=employee_id,
            username=username,
            display_name=full_name(target.first_name, target.middle_name, target.last_name),
            email=target.email,
            role=Role.EMPLOYEE,
        )
    return _credentials(accounts, job)


def reset_employee_password(
    actor: Actor, database: Database, accounts: Accounts, employee_id: int
) -> CredentialsResult:
    assert_role(actor, Role.HR_ADMIN)
    with database.transaction() as tx:
        target = _lock_employee(tx, employee_id)
        if target.employment_status is EmploymentStatus.TERMINATED:
            raise _conflict("Terminated employees can't have their password reset.")
        login = _login_of(tx, employee_id)
        if login is None:
            raise ServiceError(ErrorCode.NOT_FOUND, "This employee has no login account.")
        job = reset_login(tx, actor, login.id)
    return _credentials(accounts, job)


def _credentials(accounts: Accounts, job: LoginJob) -> CredentialsResult:
    try:
        return CredentialsResult(credentials=_issue(accounts, job))
    except LoginChangedError:
        raise _conflict(LOGIN_CHANGED) from None
