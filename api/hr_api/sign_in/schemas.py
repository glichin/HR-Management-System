from hr_api.models import Role
from hr_api.schema import ApiModel


class Me(ApiModel):
    user_id: str
    # None for a login without an employee record.
    employee_id: int | None
    username: str
    display_name: str
    role: Role
