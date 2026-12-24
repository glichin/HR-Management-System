import pytest
from fastapi.testclient import TestClient

from hr_api.auth import Actor
from hr_api.db import Database
from hr_api.errors import ErrorCode, ServiceError
from hr_api.models import Department, Role
from hr_api.org.service import list_departments
from tests.support import add_employee, add_user, signed_in


def test_lists_departments_with_counts(client: TestClient, database: Database) -> None:
    with database.transaction() as tx:
        staffed, empty = Department(name="Test staffed"), Department(name="Test empty")
        tx.add_all([staffed, empty])
        tx.flush()
        add_employee(tx, department_id=staffed.id)
        add_employee(tx, department_id=staffed.id, terminated=True)
        user_id = add_user(tx, Role.HR_ADMIN)
    response = client.get("/api/departments", headers=signed_in(user_id))
    assert response.status_code == 200
    # The newest ids come last.
    assert response.json()[-2:] == [
        {
            "id": staffed.id,
            "name": "Test staffed",
            "employeeCount": 1,
            "totalEmployeeCount": 2,
        },
        {"id": empty.id, "name": "Test empty", "employeeCount": 0, "totalEmployeeCount": 0},
    ]


def test_the_service_checks_the_role_itself(database: Database) -> None:
    employee = Actor(user_id="u", employee_id=1, role=Role.EMPLOYEE)
    with pytest.raises(ServiceError) as error:
        list_departments(employee, database)
    assert error.value.code is ErrorCode.FORBIDDEN
