from hr_api.schema import ApiModel


class Department(ApiModel):
    id: int
    name: str
    # Active employees only.
    employee_count: int
    # Terminated employees included.
    total_employee_count: int
