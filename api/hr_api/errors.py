"""ADR-0006 errors: services raise ServiceError, the API answers with AppError."""

import logging
import traceback
import uuid
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError, ValidationException
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError, IntegrityError, NoResultFound
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from hr_api.schema import ApiModel

logger = logging.getLogger(__name__)


class ErrorCode(StrEnum):
    VALIDATION = "VALIDATION"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    INTERNAL = "INTERNAL"


HTTP_STATUS = {
    ErrorCode.VALIDATION: 400,
    ErrorCode.UNAUTHENTICATED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.INTERNAL: 500,
}

# Same texts as web/src/server/errors-core.ts.
DEFAULT_MESSAGES = {
    ErrorCode.VALIDATION: "Please correct the highlighted fields.",
    ErrorCode.UNAUTHENTICATED: "Your session has ended. Please sign in again.",
    ErrorCode.FORBIDDEN: "You do not have permission to do that.",
    ErrorCode.NOT_FOUND: "The requested record was not found.",
    ErrorCode.CONFLICT: "This change conflicts with the current state of the record.",
    ErrorCode.INTERNAL: "Something went wrong. Please try again.",
}

FieldErrors = Mapping[str, Sequence[str]]


class AppError(ApiModel):
    """Body of every error response."""

    code: ErrorCode
    message: str
    field_errors: dict[str, list[str]] | None = None


class ServiceError(Exception):
    """An expected failure. `message` and `field_errors` are shown to the user."""

    def __init__(
        self,
        code: ErrorCode,
        message: str | None = None,
        field_errors: FieldErrors | None = None,
    ) -> None:
        self.code = code
        self.message = message or DEFAULT_MESSAGES[code]
        self.field_errors = field_errors
        super().__init__(self.message)


# Unique indexes a user can run into: (field, message).
KNOWN_UNIQUE_CONSTRAINTS = {
    "departments_name_lower_key": ("name", "A department with this name already exists"),
    "positions_name_lower_key": ("name", "A position with this name already exists"),
    "users_username_key": ("username", "This username is already taken"),
    "employees_employee_number_key": (
        "employeeNumber",
        "This employee number is already in use",
    ),
}


def _app_error(
    code: ErrorCode, message: str | None = None, fields: FieldErrors | None = None
) -> AppError:
    return AppError(
        code=code,
        message=message or DEFAULT_MESSAGES[code],
        field_errors=None if fields is None else {k: list(v) for k, v in fields.items()},
    )


def _request_validation_error(exc: RequestValidationError) -> AppError:
    fields: dict[str, list[str]] = {}
    form_errors: list[str] = []
    for error in exc.errors():
        # hr_api.fields reports several messages in one error.
        messages = error.get("ctx", {}).get("messages") or [
            str(error["msg"]).removeprefix("Value error, ")
        ]
        # loc is (source, field, ...), e.g. ("body", "name").
        location = error["loc"]
        if len(location) > 1 and isinstance(location[1], str):
            fields.setdefault(location[1], []).extend(messages)
        else:
            form_errors.extend(messages)
    return _app_error(ErrorCode.VALIDATION, form_errors[0] if form_errors else None, fields)


def _unique_violation(exc: IntegrityError) -> AppError | None:
    if not isinstance(exc.orig, psycopg.errors.UniqueViolation):
        return None
    known = KNOWN_UNIQUE_CONSTRAINTS.get(exc.orig.diag.constraint_name or "")
    if known is None:
        return _app_error(ErrorCode.CONFLICT, "A record with these details already exists.")
    field, message = known
    return _app_error(ErrorCode.CONFLICT, message, {field: [message]})


def _safe_message(exc: Exception) -> str:
    """The exception text without row values, which may be personal data."""
    if isinstance(exc, DBAPIError):
        if isinstance(exc.orig, psycopg.Error) and exc.orig.sqlstate:
            return f"{exc.orig.sqlstate} {exc.orig.diag.message_primary}"
        return str(exc.orig)
    if isinstance(exc, ValidationError | ValidationException):
        return "Data did not match its model"
    return str(exc)


def _internal_error(exc: Exception) -> AppError:
    logger.error(
        "Unhandled error in request",
        extra={
            "fields": {
                "requestId": str(uuid.uuid4()),
                "error": {
                    "name": type(exc).__name__,
                    "message": _safe_message(exc),
                    "stack": "".join(traceback.format_tb(exc.__traceback__)),
                },
            }
        },
    )
    return _app_error(ErrorCode.INTERNAL)


def to_app_error(exc: Exception) -> AppError:
    if isinstance(exc, ServiceError):
        return _app_error(exc.code, exc.message, exc.field_errors)
    if isinstance(exc, RequestValidationError):
        return _request_validation_error(exc)
    if isinstance(exc, NoResultFound):
        return _app_error(ErrorCode.NOT_FOUND)
    if isinstance(exc, IntegrityError) and (conflict := _unique_violation(exc)):
        return conflict
    # Includes foreign-key violations: unexpected ones are bugs (ADR-0006).
    return _internal_error(exc)


def _response(
    error: AppError, status: int | None = None, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        error.model_dump(mode="json", by_alias=True, exclude_none=True),
        status_code=status or HTTP_STATUS[error.code],
        headers=headers,
    )


def _handle(_request: Request, exc: Exception) -> JSONResponse:
    return _response(to_app_error(exc))


def _handle_http_exception(_request: Request, exc: Exception) -> JSONResponse:
    """Raised by the framework itself: unknown path, wrong method, unreadable body."""
    if not isinstance(exc, HTTPException):
        raise exc
    by_status = {status: code for code, status in HTTP_STATUS.items()}
    fallback = ErrorCode.INTERNAL if exc.status_code >= 500 else ErrorCode.VALIDATION
    code = by_status.get(exc.status_code, fallback)
    message = exc.detail if code is ErrorCode.VALIDATION else None
    return _response(_app_error(code, message), exc.status_code, exc.headers)


class UnhandledErrorMiddleware:
    """Turns anything unexpected into INTERNAL.

    An exception handler for Exception would do the same, but Starlette then
    raises the error again and the server logs its full text.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracked_send(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, tracked_send)
        except Exception as exc:  # noqa: BLE001
            error = to_app_error(exc)
            if not started:
                await _response(error)(scope, receive, send)


def install_error_handling(app: FastAPI) -> None:
    for exception in (ServiceError, RequestValidationError, NoResultFound, IntegrityError):
        app.add_exception_handler(exception, _handle)
    app.add_exception_handler(HTTPException, _handle_http_exception)
    app.add_middleware(UnhandledErrorMiddleware)


# For APIRouter(responses=...): documents AppError and replaces FastAPI's own 422.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    "default": {"model": AppError, "description": "Error"}
}
