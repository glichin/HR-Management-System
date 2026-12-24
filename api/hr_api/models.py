"""The existing schema, mapped as is.

Prisma owns the schema until the last migration phase (ADR-0013). To change a
table, change web/prisma first and then this file; tests/test_schema.py fails
while the two differ. The append-only trigger on audit_logs is not mapped.
"""

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    Enum,
    ForeignKey,
    Index,
    MetaData,
    SmallInteger,
    Text,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from hr_api.clock import utc_now


class Role(StrEnum):
    EMPLOYEE = "EMPLOYEE"
    HR_ADMIN = "HR_ADMIN"


class Gender(StrEnum):
    MALE = "MALE"
    FEMALE = "FEMALE"
    NON_BINARY = "NON_BINARY"
    PREFER_NOT_TO_SAY = "PREFER_NOT_TO_SAY"


class MaritalStatus(StrEnum):
    SINGLE = "SINGLE"
    MARRIED = "MARRIED"
    DIVORCED = "DIVORCED"


class EmploymentType(StrEnum):
    FULL_TIME = "FULL_TIME"
    PART_TIME = "PART_TIME"
    CONTRACTOR = "CONTRACTOR"


class EmploymentStatus(StrEnum):
    ACTIVE = "ACTIVE"
    TERMINATED = "TERMINATED"


class LeaveStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class LeaveType(StrEnum):
    SICK = "SICK"
    ANNUAL = "ANNUAL"
    CASUAL = "CASUAL"
    MATERNITY = "MATERNITY"
    UNPAID = "UNPAID"


class NoticeType(StrEnum):
    GENERAL = "GENERAL"
    URGENT = "URGENT"
    HOLIDAY = "HOLIDAY"


class AuditAction(StrEnum):
    CREATE = "CREATE"
    UPDATE = "UPDATE"
    TERMINATE = "TERMINATE"
    DECIDE = "DECIDE"
    REVOKE = "REVOKE"
    TOOL_CALL = "TOOL_CALL"
    IMPORT = "IMPORT"
    EXPORT = "EXPORT"


class AuditSource(StrEnum):
    WEB = "WEB"
    MCP = "MCP"


class AuditTargetType(StrEnum):
    EMPLOYEE = "EMPLOYEE"
    ACCOUNT = "ACCOUNT"
    LEAVE_REQUEST = "LEAVE_REQUEST"
    ACCESS_TOKEN = "ACCESS_TOKEN"  # noqa: S105
    ORG_SETTINGS = "ORG_SETTINGS"
    MCP_TOOL = "MCP_TOOL"
    DATASET = "DATASET"


class LoginState(StrEnum):
    ACTIVE = "ACTIVE"
    # Account changed here but not yet in Keycloak (ADR-0013 section 6).
    PENDING = "PENDING"


class IdentityJobKind(StrEnum):
    CREATE = "CREATE"
    RESET = "RESET"
    TERMINATE = "TERMINATE"
    PASSWORD_CHANGED = "PASSWORD_CHANGED"  # noqa: S105


Instant = TIMESTAMP(timezone=True, precision=3)

# As with Prisma, both timestamps are set by the app, not by the database.
CreatedAt = Annotated[
    datetime,
    mapped_column(Instant, default=utc_now, server_default=func.current_timestamp()),
]
UpdatedAt = Annotated[datetime, mapped_column(Instant, default=utc_now, onupdate=utc_now)]


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "pk": "%(table_name)s_pkey",
            "fk": "%(table_name)s_%(column_0_N_name)s_fkey",
        }
    )
    type_annotation_map = {  # noqa: RUF012
        str: Text,
        date: Date,
        datetime: Instant,
        Role: Enum(Role, name="role"),
        Gender: Enum(Gender, name="gender"),
        MaritalStatus: Enum(MaritalStatus, name="marital_status"),
        EmploymentType: Enum(EmploymentType, name="employment_type"),
        EmploymentStatus: Enum(EmploymentStatus, name="employment_status"),
        LeaveStatus: Enum(LeaveStatus, name="leave_status"),
        LeaveType: Enum(LeaveType, name="leave_type"),
        NoticeType: Enum(NoticeType, name="notice_type"),
        AuditAction: Enum(AuditAction, name="audit_action"),
        AuditSource: Enum(AuditSource, name="audit_source"),
        AuditTargetType: Enum(AuditTargetType, name="audit_target_type"),
        LoginState: Enum(LoginState, name="login_state"),
        IdentityJobKind: Enum(IdentityJobKind, name="identity_job_kind"),
    }


def _references(column: str, *, on_delete: str = "RESTRICT") -> ForeignKey:
    return ForeignKey(column, ondelete=on_delete, onupdate="CASCADE")


class Department(Base):
    __tablename__ = "departments"
    __table_args__ = (Index("departments_name_lower_key", text("lower(name)"), unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class Position(Base):
    __tablename__ = "positions"
    __table_args__ = (Index("positions_name_lower_key", text("lower(name)"), unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class Employee(Base):
    __tablename__ = "employees"
    __table_args__ = (
        Index("employees_employee_number_key", "employee_number", unique=True),
        Index("employees_department_id_idx", "department_id"),
        Index("employees_position_id_idx", "position_id"),
        Index("employees_employment_status_idx", "employment_status"),
        Index("employees_email_idx", "email"),
        Index("employees_last_name_first_name_idx", "last_name", "first_name"),
        CheckConstraint(
            "(employment_status = 'TERMINATED') = (terminated_at IS NOT NULL)",
            name="employees_terminated_chk",
        ),
        CheckConstraint(
            "employee_number IS NULL"
            " OR (employee_number <> '' AND employee_number = btrim(employee_number))",
            name="employees_employee_number_trimmed_check",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str]
    middle_name: Mapped[str | None]
    last_name: Mapped[str]
    email: Mapped[str | None]
    contact_no: Mapped[str | None]
    country: Mapped[str | None]
    home_town: Mapped[str | None]
    gender: Mapped[Gender | None]
    marital_status: Mapped[MaritalStatus | None]
    date_of_birth: Mapped[date | None]
    department_id: Mapped[int | None] = mapped_column(_references("departments.id"))
    position_id: Mapped[int | None] = mapped_column(_references("positions.id"))
    employment_type: Mapped[EmploymentType] = mapped_column(server_default="FULL_TIME")
    hire_date: Mapped[date | None]
    employee_number: Mapped[str | None]
    employment_status: Mapped[EmploymentStatus] = mapped_column(server_default="ACTIVE")
    terminated_at: Mapped[datetime | None]
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class LeaveRequest(Base):
    __tablename__ = "leave_requests"
    __table_args__ = (
        Index("leave_requests_employee_id_status_idx", "employee_id", "status"),
        Index("leave_requests_status_id_idx", "status", "id"),
        CheckConstraint(
            "start_date IS NULL OR end_date IS NULL OR end_date >= start_date",
            name="leave_requests_dates_chk",
        ),
        CheckConstraint(
            "NOT self_approved OR status <> 'PENDING'",
            name="leave_requests_self_approved_decided_chk",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(_references("employees.id"))
    leave_type: Mapped[LeaveType]
    start_date: Mapped[date | None]
    end_date: Mapped[date | None]
    reason: Mapped[str | None]
    status: Mapped[LeaveStatus] = mapped_column(server_default="PENDING")
    seen_by_employee: Mapped[bool] = mapped_column(server_default=true())
    decided_at: Mapped[datetime | None]
    decided_by_id: Mapped[str | None] = mapped_column(_references("users.id", on_delete="SET NULL"))
    self_approved: Mapped[bool] = mapped_column(server_default=false())
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class Notice(Base):
    __tablename__ = "notices"
    __table_args__ = (Index("notices_created_at_idx", text("created_at DESC")),)

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    body: Mapped[str]
    type: Mapped[NoticeType] = mapped_column(server_default="GENERAL")
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class Appraisal(Base):
    __tablename__ = "appraisals"
    __table_args__ = (
        Index("appraisals_employee_id_idx", "employee_id"),
        CheckConstraint(
            "project_start IS NULL OR project_end IS NULL OR project_end >= project_start",
            name="appraisals_dates_chk",
        ),
        CheckConstraint("rating IS NULL OR rating BETWEEN 1 AND 5", name="appraisals_rating_chk"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(_references("employees.id"))
    project_name: Mapped[str | None]
    project_start: Mapped[date | None]
    project_end: Mapped[date | None]
    rating: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("users_email_key", "email", unique=True),
        Index("users_username_key", "username", unique=True),
        Index("users_employee_id_key", "employee_id", unique=True),
        Index("users_keycloak_user_id_key", "keycloak_user_id", unique=True),
        Index("users_role_idx", "role"),
        CheckConstraint("username = lower(username)", name="users_username_lower_chk"),
        CheckConstraint(
            "email_is_placeholder = (lower(email) LIKE '%@users.invalid')",
            name="users_email_placeholder_chk",
        ),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    email: Mapped[str]
    email_is_placeholder: Mapped[bool] = mapped_column(server_default=false())
    email_verified: Mapped[bool] = mapped_column(server_default=false())
    image: Mapped[str | None]
    username: Mapped[str]
    display_username: Mapped[str | None]
    role: Mapped[Role] = mapped_column(server_default="EMPLOYEE")
    # Only v1.0.x reads this. For the API, Keycloak enforces the change (see auth.py).
    must_change_password: Mapped[bool] = mapped_column(server_default=false())
    employee_id: Mapped[int | None] = mapped_column(_references("employees.id"))
    disabled_at: Mapped[datetime | None]
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]
    keycloak_user_id: Mapped[str | None]
    login_state: Mapped[LoginState] = mapped_column(server_default="ACTIVE")


class BetterAuthSession(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        Index("sessions_token_key", "token", unique=True),
        Index("sessions_user_id_idx", "user_id"),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    token: Mapped[str]
    expires_at: Mapped[datetime]
    ip_address: Mapped[str | None]
    user_agent: Mapped[str | None]
    user_id: Mapped[str] = mapped_column(_references("users.id", on_delete="CASCADE"))
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class BetterAuthAccount(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        Index("accounts_provider_id_account_id_key", "provider_id", "account_id", unique=True),
        Index("accounts_user_id_idx", "user_id"),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    account_id: Mapped[str]
    provider_id: Mapped[str]
    user_id: Mapped[str] = mapped_column(_references("users.id", on_delete="CASCADE"))
    access_token: Mapped[str | None]
    refresh_token: Mapped[str | None]
    id_token: Mapped[str | None]
    access_token_expires_at: Mapped[datetime | None]
    refresh_token_expires_at: Mapped[datetime | None]
    scope: Mapped[str | None]
    password: Mapped[str | None]
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class BetterAuthVerification(Base):
    __tablename__ = "verifications"
    __table_args__ = (Index("verifications_identifier_idx", "identifier"),)

    id: Mapped[str] = mapped_column(primary_key=True)
    identifier: Mapped[str]
    value: Mapped[str]
    expires_at: Mapped[datetime]
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]


class AppSession(Base):
    """A browser session of this API. Written only by hr_api.sign_in."""

    __tablename__ = "app_sessions"
    __table_args__ = (
        Index("app_sessions_user_id_idx", "user_id"),
        Index("app_sessions_keycloak_session_id_idx", "keycloak_session_id"),
        Index("app_sessions_expires_at_idx", "expires_at"),
        CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="app_sessions_token_hash_chk"),
        CheckConstraint(
            "expires_at > created_at AND expires_at <= created_at + interval '7 days'",
            name="app_sessions_expiry_chk",
        ),
    )

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(_references("users.id", on_delete="CASCADE"))
    keycloak_session_id: Mapped[str]
    # Encrypted. Only used to end the Keycloak session at sign-out.
    id_token: Mapped[str]
    created_at: Mapped[CreatedAt]
    expires_at: Mapped[datetime]


class IdentityJob(Base):
    """Work that keeps Keycloak in step with this database (ADR-0013 section 6)."""

    __tablename__ = "identity_jobs"
    __table_args__ = (
        Index("identity_jobs_keycloak_event_id_key", "keycloak_event_id", unique=True),
        Index("identity_jobs_completed_at_next_attempt_at_idx", "completed_at", "next_attempt_at"),
        Index("identity_jobs_user_id_idx", "user_id"),
        CheckConstraint(
            "(kind = 'PASSWORD_CHANGED') = (keycloak_event_id IS NOT NULL)",
            name="identity_jobs_event_chk",
        ),
        CheckConstraint("attempts >= 0", name="identity_jobs_attempts_chk"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(_references("users.id"))
    kind: Mapped[IdentityJobKind]
    keycloak_event_id: Mapped[str | None]
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(
        default=utc_now, server_default=func.current_timestamp()
    )
    last_error: Mapped[str | None]
    created_at: Mapped[CreatedAt]
    completed_at: Mapped[datetime | None]


class AccessToken(Base):
    __tablename__ = "access_tokens"
    __table_args__ = (
        Index("access_tokens_token_hash_key", "token_hash", unique=True),
        Index("access_tokens_user_id_revoked_at_idx", "user_id", "revoked_at"),
        CheckConstraint(
            "scopes IS NOT NULL AND scopes IN (ARRAY['read']::text[],"
            " ARRAY['read_write']::text[], ARRAY['read', 'pii']::text[],"
            " ARRAY['read_write', 'pii']::text[])",
            name="access_tokens_scopes_chk",
        ),
        CheckConstraint("id ~ '^[a-z2-7]{8}$'", name="access_tokens_id_chk"),
        CheckConstraint("token_hash ~ '^[0-9a-f]{64}$'", name="access_tokens_token_hash_chk"),
        CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="access_tokens_name_chk"),
        CheckConstraint(
            "expires_at > created_at AND expires_at <= created_at + interval '90 days'",
            name="access_tokens_expiry_chk",
        ),
    )

    id: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[str] = mapped_column(_references("users.id"))
    name: Mapped[str]
    token_hash: Mapped[str]
    # NOT NULL is enforced by the check constraint, not by the column.
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=True)
    created_at: Mapped[CreatedAt]
    expires_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class OrgSettings(Base):
    """One row, id 1. Treat a missing row as the defaults."""

    __tablename__ = "org_settings"
    __table_args__ = (CheckConstraint("id = 1", name="org_settings_single_row_chk"),)

    id: Mapped[int] = mapped_column(
        primary_key=True, autoincrement=False, default=1, server_default=text("1")
    )
    mcp_enabled: Mapped[bool] = mapped_column(server_default=false())
    updated_at: Mapped[UpdatedAt] = mapped_column(server_default=func.current_timestamp())
    updated_by: Mapped[str | None] = mapped_column(_references("users.id"))


class AuditLog(Base):
    """Append-only: a trigger rejects UPDATE and DELETE. Write through hr_api.audit."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("audit_logs_created_at_id_idx", text("created_at DESC"), text("id DESC")),
        Index("audit_logs_target_type_target_id_idx", "target_type", "target_id"),
        Index("audit_logs_actor_user_id_idx", "actor_user_id"),
        Index("audit_logs_token_id_idx", "token_id"),
        CheckConstraint("jsonb_typeof(changes) = 'object'", name="audit_logs_changes_object_chk"),
        CheckConstraint("token_id IS NULL OR source = 'MCP'", name="audit_logs_token_source_chk"),
        CheckConstraint(
            "details IS NULL OR jsonb_typeof(details) = 'object'",
            name="audit_logs_details_object_chk",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    actor_user_id: Mapped[str | None] = mapped_column(_references("users.id"))
    action: Mapped[AuditAction]
    source: Mapped[AuditSource] = mapped_column(server_default="WEB")
    target_type: Mapped[AuditTargetType]
    target_id: Mapped[str]
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB)
    token_id: Mapped[str | None] = mapped_column(_references("access_tokens.id"))
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[CreatedAt]
