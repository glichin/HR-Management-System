"""Requests and responses, the same rules as web/src/lib/validation/employee.ts."""

import re
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BeforeValidator, Field

from hr_api.fields import (
    FormModel,
    Instant,
    fail,
    is_blank,
    length,
    optional_choice,
    optional_date,
    optional_text,
    required_choice,
    required_date,
    required_id,
    required_text,
    trim,
)
from hr_api.models import (
    EmploymentStatus,
    EmploymentType,
    Gender,
    LoginState,
    MaritalStatus,
    Role,
)
from hr_api.schema import ApiModel


class Country(StrEnum):
    BANGLADESH = "Bangladesh"
    NEPAL = "Nepal"
    INDIA = "India"
    PAKISTAN = "Pakistan"
    USA = "USA"
    GERMANY = "Germany"
    CANADA = "Canada"
    AUSTRALIA = "Australia"


class EmployeeStatusFilter(StrEnum):
    ACTIVE = "ACTIVE"
    TERMINATED = "TERMINATED"
    ALL = "ALL"


NAME_MAX = 100
EMAIL_MAX = 254
_USERNAME = re.compile(r"[a-z0-9._]{3,30}")
# The rule of zod's z.email().
_EMAIL = re.compile(
    r"(?:[A-Za-z0-9_'+\-]+\.)*[A-Za-z0-9_'+\-]*[A-Za-z0-9_+-]"
    r"@(?:[A-Za-z0-9][A-Za-z0-9\-]*\.)+[A-Za-z]{2,}"
)


def clean_username(value: Any) -> str | None:
    if is_blank(value):
        return None
    if not isinstance(value, str):
        fail("Username must be text")
    username = trim(value).lower()
    if not _USERNAME.fullmatch(username):
        fail("Username must be 3-30 characters: lower-case letters, digits, dots or underscores")
    return username


def _email(value: Any) -> str:
    if not isinstance(value, str) or is_blank(value):
        fail("Email is required")
    email = trim(value)
    if length(email) > EMAIL_MAX:
        fail(f"Email must be at most {EMAIL_MAX} characters")
    email = email.lower()
    if not _EMAIL.fullmatch(email):
        fail("Enter a valid email address")
    return email


def _is_past(value: date) -> bool:
    """A day of grace, because the user's time zone is unknown (ADR-0007 rule 4)."""
    return value <= datetime.now(UTC).date() + timedelta(days=1)


_contact_no = required_text(
    "Contact number",
    20,
    (lambda v: length(v) >= 5, "Contact number must be at least 5 characters"),
    (
        lambda v: re.fullmatch(r"[0-9+\-() ]+", v) is not None,
        "Contact number may only contain digits, spaces and the characters + - ( )",
    ),
    (lambda v: re.search(r"[0-9]", v) is not None, "Contact number must contain digits"),
)

Username = Annotated[
    str | None,
    BeforeValidator(clean_username),
    Field(description="Default: first.last, with a number if taken"),
]


class UpdateEmployee(FormModel):
    first_name: Annotated[str, required_text("First name", NAME_MAX)]
    middle_name: Annotated[str | None, optional_text("Middle name", NAME_MAX)] = None
    last_name: Annotated[str, required_text("Last name", NAME_MAX)]
    department_id: Annotated[int, required_id("Select a department")]
    position_id: Annotated[int, required_id("Select a position")]
    employment_type: Annotated[
        EmploymentType, required_choice(EmploymentType, "Select an employment type")
    ]
    hire_date: Annotated[date | None, optional_date("Hire date")] = None
    employee_number: Annotated[str | None, optional_text("Employee number", 50)] = None
    country: Annotated[Country, required_choice(Country, "Select a country")]
    home_town: Annotated[str, required_text("Home town", NAME_MAX)]
    contact_no: Annotated[str, _contact_no]
    email: Annotated[str, BeforeValidator(_email)]
    gender: Annotated[Gender | None, optional_choice(Gender, "Select a gender")] = None
    marital_status: Annotated[
        MaritalStatus, required_choice(MaritalStatus, "Select a marital status")
    ]
    date_of_birth: Annotated[
        date, required_date("Date of birth", (_is_past, "Date of birth must be in the past"))
    ]


class CreateEmployee(UpdateEmployee):
    username: Username = None


class CreateLogin(FormModel):
    username: Username = None


class Option(ApiModel):
    id: int
    label: str


class EmployeeListItem(ApiModel):
    id: int
    full_name: str
    position_name: str | None
    department_name: str | None
    email: str | None
    # None without a login.
    role: Role | None
    status: EmploymentStatus
    terminated_at: Instant | None


class EmployeeDetail(ApiModel):
    id: int
    first_name: str
    middle_name: str | None
    last_name: str
    full_name: str
    department: Option | None
    position: Option | None
    employment_type: EmploymentType
    hire_date: date | None
    employee_number: str | None
    country: str | None
    home_town: str | None
    contact_no: str | None
    email: str | None
    email_is_placeholder: bool
    gender: Gender | None
    marital_status: MaritalStatus | None
    date_of_birth: date | None
    username: str | None
    login_state: Annotated[
        LoginState | None,
        Field(
            description="Null without a login. PENDING: the user cannot sign in until HR"
            " resets the password."
        ),
    ]
    status: EmploymentStatus
    terminated_at: Instant | None
    created_at: Instant


class EmployeeFormOptions(ApiModel):
    departments: list[Option]
    positions: list[Option]
    countries: list[Country]
    genders: list[Gender]
    marital_statuses: list[MaritalStatus]
    employment_types: list[EmploymentType]


class IssuedCredentials(ApiModel):
    username: str
    temporary_password: Annotated[
        str, Field(description="Only in this response. Never stored or logged.", repr=False)
    ]


_Credentials = Annotated[
    IssuedCredentials | None,
    Field(
        description="Null if Keycloak could not be reached. The change is saved and the login"
        " is PENDING. Resetting the password makes it ready."
    ),
]


class CreateEmployeeResult(ApiModel):
    employee: EmployeeDetail
    credentials: _Credentials


class CredentialsResult(ApiModel):
    credentials: _Credentials
