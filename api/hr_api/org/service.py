from sqlalchemy import func, select

from hr_api import models
from hr_api.auth import Actor, assert_role
from hr_api.db import Database
from hr_api.org.schemas import Department


def list_departments(actor: Actor, database: Database) -> list[Department]:
    assert_role(actor, models.Role.HR_ADMIN)
    employees = func.count(models.Employee.id)
    is_active = models.Employee.employment_status == models.EmploymentStatus.ACTIVE
    with database.transaction() as tx:
        rows = tx.execute(
            select(
                models.Department.id,
                models.Department.name,
                employees.filter(is_active).label("employee_count"),
                employees.label("total_employee_count"),
            )
            .outerjoin(models.Employee, models.Employee.department_id == models.Department.id)
            .group_by(models.Department.id)
            .order_by(models.Department.id)
        )
        return [Department.model_validate(row) for row in rows]
