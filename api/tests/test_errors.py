import json
import logging
from typing import Annotated, Any

import pytest
from fastapi import FastAPI, Query
from fastapi.testclient import TestClient
from sqlalchemy import select

from hr_api.db import Database
from hr_api.errors import ErrorCode, ServiceError, install_error_handling
from hr_api.log import JsonFormatter
from hr_api.models import Department, Employee
from hr_api.schema import ApiModel


class Body(ApiModel):
    start_date: str


@pytest.fixture
def failing(database: Database) -> TestClient:
    """An app whose routes fail in every way the handlers know."""
    app = FastAPI()
    install_error_handling(app)

    @app.get("/service")
    def service() -> None:
        raise ServiceError(ErrorCode.CONFLICT, "Taken", {"name": ["Taken"]})

    @app.post("/validation")
    def validation(body: Body, limit: Annotated[int, Query(le=5)] = 1) -> None:
        del body, limit

    @app.get("/duplicate")
    def duplicate() -> None:
        with database.transaction() as tx:
            tx.add_all([Department(name="Sales"), Department(name="SALES")])

    @app.get("/foreign-key")
    def foreign_key() -> None:
        with database.transaction() as tx:
            tx.add(Employee(first_name="Secretname", last_name="x", department_id=0))

    @app.get("/check")
    def check() -> None:
        with database.transaction() as tx:
            tx.add(Employee(first_name="Secretname", last_name="x", employee_number=" "))

    @app.get("/missing")
    def missing() -> None:
        with database.transaction() as tx:
            tx.scalars(select(Department).where(Department.id == 0)).one()

    @app.get("/bug")
    def bug() -> None:
        raise RuntimeError("the cause")

    return TestClient(app)


def test_service_error(failing: TestClient) -> None:
    response = failing.get("/service")
    assert response.status_code == 409
    assert response.json() == {
        "code": "CONFLICT",
        "message": "Taken",
        "fieldErrors": {"name": ["Taken"]},
    }


def test_invalid_input_names_the_fields(failing: TestClient) -> None:
    response = failing.post("/validation?limit=9", json={})
    assert response.status_code == 400
    assert response.json() == {
        "code": "VALIDATION",
        "message": "Please correct the highlighted fields.",
        "fieldErrors": {
            "limit": ["Input should be less than or equal to 5"],
            "startDate": ["Field required"],
        },
    }


def test_known_unique_index_names_the_field(failing: TestClient) -> None:
    response = failing.get("/duplicate")
    message = "A department with this name already exists"
    assert response.status_code == 409
    assert response.json() == {
        "code": "CONFLICT",
        "message": message,
        "fieldErrors": {"name": [message]},
    }


def test_missing_record(failing: TestClient) -> None:
    response = failing.get("/missing")
    assert (response.status_code, response.json()["code"]) == (404, "NOT_FOUND")


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [("GET", "/nowhere", 404, "NOT_FOUND"), ("PUT", "/service", 405, "VALIDATION")],
)
def test_framework_errors_use_the_same_format(
    failing: TestClient, method: str, path: str, status: int, code: str
) -> None:
    response = failing.request(method, path)
    assert (response.status_code, response.json()["code"]) == (status, code)


@pytest.mark.parametrize(
    ("path", "logged"),
    [
        ("/bug", "the cause"),
        ("/foreign-key", "employees_department_id_fkey"),
        ("/check", "employees_employee_number_trimmed_check"),
    ],
)
def test_unexpected_errors_are_logged_not_shown(
    failing: TestClient, caplog: pytest.LogCaptureFixture, path: str, logged: str
) -> None:
    response = failing.get(path)
    assert response.status_code == 500
    assert response.json() == {
        "code": "INTERNAL",
        "message": "Something went wrong. Please try again.",
    }
    [record] = [r for r in caplog.records if r.levelno == logging.ERROR]
    entry: dict[str, Any] = json.loads(JsonFormatter().format(record))
    assert entry["requestId"]
    assert logged in entry["error"]["message"]
    # Postgres puts the failing row in its error details.
    assert "Secretname" not in entry["error"]["message"]
