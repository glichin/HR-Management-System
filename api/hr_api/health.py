import logging
from typing import Literal

from fastapi import APIRouter, Response
from sqlalchemy.exc import SQLAlchemyError

from hr_api.auth import DatabaseDep
from hr_api.schema import ApiModel

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


class Health(ApiModel):
    status: Literal["ok", "unavailable"]


@router.get(
    "/health",
    responses={503: {"model": Health, "description": "The database cannot be reached"}},
)
def get_health(database: DatabaseDep, response: Response) -> Health:
    try:
        database.ping()
    except SQLAlchemyError as exc:
        logger.warning("Health check failed: %s", type(exc).__name__)
        response.status_code = 503
        return Health(status="unavailable")
    return Health(status="ok")
