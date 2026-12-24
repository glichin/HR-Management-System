"""The same inputs and messages as web/src/lib/validation/validation.test.ts."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from hr_api.employees.schemas import CreateEmployee, CreateLogin
from hr_api.errors import to_app_error

FORM: dict[str, Any] = {
    "firstName": " José ",
    "middleName": "",
    "lastName": "Ñúñez",
    "departmentId": "1",
    "positionId": 2,
    "employmentType": "FULL_TIME",
    "hireDate": "",
    "employeeNumber": " ",
    "country": "Germany",
    "homeTown": "Berlin",
    "contactNo": "+49 (30) 123-4567",
    "email": " Jose@Example.com ",
    "gender": "",
    "maritalStatus": "SINGLE",
    "dateOfBirth": "1990-05-01",
}


def errors(form: dict[str, Any]) -> dict[str, list[str]]:
    with pytest.raises(ValidationError) as raised:
        CreateEmployee.model_validate(form)
    located = [{**error, "loc": ("body", *error["loc"])} for error in raised.value.errors()]
    return to_app_error(RequestValidationError(located)).field_errors or {}


def test_cleans_the_values() -> None:
    form = CreateEmployee.model_validate(FORM)
    assert form.model_dump(mode="json", by_alias=True) == FORM | {
        "firstName": "José",
        "middleName": None,
        "departmentId": 1,
        "hireDate": None,
        "employeeNumber": None,
        "email": "jose@example.com",
        "gender": None,
        "username": None,
    }


def test_an_empty_form_names_every_required_field() -> None:
    assert errors({}) == {
        "firstName": ["First name is required"],
        "lastName": ["Last name is required"],
        "departmentId": ["Select a department"],
        "positionId": ["Select a position"],
        "employmentType": ["Select an employment type"],
        "country": ["Select a country"],
        "homeTown": ["Home town is required"],
        "contactNo": ["Contact number is required"],
        "email": ["Email is required"],
        "maritalStatus": ["Select a marital status"],
        "dateOfBirth": ["Date of birth is required"],
    }


@pytest.mark.parametrize(
    ("field", "value", "messages"),
    [
        ("firstName", "a" * 101, ["First name must be at most 100 characters"]),
        ("middleName", 5, ["Middle name must be text"]),
        ("departmentId", "0", ["Select a department"]),
        ("departmentId", 2**31, ["Select a department"]),
        ("departmentId", "9" * 5000, ["Select a department"]),
        ("departmentId", True, ["Select a department"]),
        ("country", "France", ["Select a country"]),
        ("gender", "OTHER", ["Select a gender"]),
        (
            "contactNo",
            "abc",
            [
                "Contact number must be at least 5 characters",
                "Contact number may only contain digits, spaces and the characters + - ( )",
                "Contact number must contain digits",
            ],
        ),
        ("contactNo", "٠١٢٣٤٥", None),
        ("email", "a..b@example.com", ["Enter a valid email address"]),
        ("email", "a@b", ["Enter a valid email address"]),
        ("email", "a" * 250 + "@b.co", ["Email must be at most 254 characters"]),
        ("hireDate", "2023-02-29", ["Hire date must be a valid date (YYYY-MM-DD)"]),
        ("hireDate", "2023-2-1", ["Hire date must be a valid date (YYYY-MM-DD)"]),
        ("hireDate", "1899-12-31", ["Hire date must be between 1900 and 2100"]),
        ("dateOfBirth", "2101-01-01", ["Date of birth must be between 1900 and 2100"]),
        ("employeeNumber", "1" * 51, ["Employee number must be at most 50 characters"]),
        (
            "username",
            "a-b",
            ["Username must be 3-30 characters: lower-case letters, digits, dots or underscores"],
        ),
    ],
)
def test_messages(field: str, value: object, messages: list[str] | None) -> None:
    found = errors(FORM | {field: value})
    assert set(found) == {field}
    if messages is not None:
        assert found[field] == messages


def test_date_of_birth_allows_for_time_zones() -> None:
    today = datetime.now(UTC).date()
    CreateEmployee.model_validate(FORM | {"dateOfBirth": str(today + timedelta(days=1))})
    assert errors(FORM | {"dateOfBirth": str(today + timedelta(days=2))}) == {
        "dateOfBirth": ["Date of birth must be in the past"]
    }


def test_username_is_trimmed_and_lower_case() -> None:
    assert CreateLogin.model_validate({"username": " Taken.Name "}).username == "taken.name"
    assert CreateLogin.model_validate({}).username is None


def test_unknown_fields_are_refused() -> None:
    assert set(errors(FORM | {"role": "HR_ADMIN"})) == {"role"}
