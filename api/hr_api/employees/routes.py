from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Response
from pydantic import BeforeValidator

from hr_api.auth import DatabaseDep, HrAdmin, SignedIn
from hr_api.employees import service
from hr_api.employees.schemas import (
    CreateEmployee,
    CreateEmployeeResult,
    CreateLogin,
    CredentialsResult,
    EmployeeDetail,
    EmployeeFormOptions,
    EmployeeListItem,
    EmployeeStatusFilter,
    Option,
    UpdateEmployee,
)
from hr_api.errors import ERROR_RESPONSES
from hr_api.fields import EntityId
from hr_api.identity.accounts import AccountsDep

router = APIRouter(prefix="/employees", tags=["employees"], responses=ERROR_RESPONSES)

Id = Annotated[EntityId, Path(alias="id")]


def _known_or_active(value: Any) -> Any:
    """It comes from the address bar, so anything unknown means the default."""
    return value if value in list(EmployeeStatusFilter) else EmployeeStatusFilter.ACTIVE


StatusFilter = Annotated[EmployeeStatusFilter, BeforeValidator(_known_or_active), Query()]


def _no_store(response: Response) -> None:
    """For answers with a temporary password."""
    response.headers["Cache-Control"] = "no-store"


@router.get("")
def list_employees(
    actor: HrAdmin, database: DatabaseDep, status: StatusFilter = EmployeeStatusFilter.ACTIVE
) -> list[EmployeeListItem]:
    return service.list_employees(actor, database, status)


@router.get("/options")
def list_employee_options(actor: HrAdmin, database: DatabaseDep) -> list[Option]:
    """Active employees, for pickers."""
    return service.list_employee_options(actor, database)


@router.get("/form-options")
def get_employee_form_options(actor: HrAdmin, database: DatabaseDep) -> EmployeeFormOptions:
    return service.get_employee_form_options(actor, database)


@router.get("/me")
def get_my_profile(actor: SignedIn, database: DatabaseDep) -> EmployeeDetail:
    """NOT_FOUND for a login without an employee record."""
    return service.get_my_profile(actor, database)


@router.get("/{id}")
def get_employee(actor: SignedIn, database: DatabaseDep, employee_id: Id) -> EmployeeDetail:
    """Employees see only themselves. Everyone else is NOT_FOUND to them."""
    return service.get_employee(actor, database, employee_id)


@router.post("", status_code=201)
def create_employee(
    actor: HrAdmin,
    database: DatabaseDep,
    accounts: AccountsDep,
    body: CreateEmployee,
    response: Response,
) -> CreateEmployeeResult:
    """Adds an employee with a login."""
    _no_store(response)
    return service.create_employee(actor, database, accounts, body)


@router.put("/{id}")
def update_employee(
    actor: HrAdmin, database: DatabaseDep, employee_id: Id, body: UpdateEmployee
) -> EmployeeDetail:
    """Replaces all fields: an optional one that is left out becomes null."""
    return service.update_employee(actor, database, employee_id, body)


@router.post("/{id}/terminate")
def terminate_employee(
    actor: HrAdmin, database: DatabaseDep, accounts: AccountsDep, employee_id: Id
) -> EmployeeDetail:
    """Blocks the login at once and rejects pending leave."""
    return service.terminate_employee(actor, database, accounts, employee_id)


@router.post("/{id}/login", status_code=201)
def create_employee_login(
    actor: HrAdmin,
    database: DatabaseDep,
    accounts: AccountsDep,
    employee_id: Id,
    body: CreateLogin,
    response: Response,
) -> CredentialsResult:
    """For an active employee without a login, e.g. one added by CSV import."""
    _no_store(response)
    return service.create_employee_login(actor, database, accounts, employee_id, body)


@router.post("/{id}/reset-password")
def reset_employee_password(
    actor: HrAdmin,
    database: DatabaseDep,
    accounts: AccountsDep,
    employee_id: Id,
    response: Response,
) -> CredentialsResult:
    """A new temporary password. Ends all sessions and revokes all access tokens."""
    _no_store(response)
    return service.reset_employee_password(actor, database, accounts, employee_id)
