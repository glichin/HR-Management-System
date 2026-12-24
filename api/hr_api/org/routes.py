from fastapi import APIRouter

from hr_api.auth import DatabaseDep, HrAdmin
from hr_api.errors import ERROR_RESPONSES
from hr_api.org import service
from hr_api.org.schemas import Department

router = APIRouter(tags=["org"], responses=ERROR_RESPONSES)


@router.get("/departments")
def list_departments(actor: HrAdmin, database: DatabaseDep) -> list[Department]:
    return service.list_departments(actor, database)
