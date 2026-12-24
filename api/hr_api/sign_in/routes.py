"""Sign-in and sign-out (ADR-0013 section 4).

The browser navigates to these routes, so failures of a sign-in go back to
/login?error=<SignInFailure> instead of showing JSON.
"""

import logging
from enum import StrEnum
from typing import Annotated
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse

from hr_api.auth import DatabaseDep, SignedIn
from hr_api.errors import ERROR_RESPONSES, ErrorCode, ServiceError
from hr_api.sign_in import service
from hr_api.sign_in.flow import (
    REAUTHENTICATE_COOKIE,
    SESSION_COOKIE,
    SESSION_SECONDS,
    SignIn,
    SignInAttempt,
    clear_cookie,
    safe_return_path,
    set_cookie,
)
from hr_api.sign_in.keycloak import InvalidTokenError, KeycloakUnavailableError
from hr_api.sign_in.schemas import Me

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"], responses=ERROR_RESPONSES)


class SignInFailure(StrEnum):
    # Expired, repeated or tampered with. Trying again helps.
    FAILED = "failed"
    # The password was right, but the login is unknown here, pending or disabled.
    NOT_ALLOWED = "not_allowed"
    UNAVAILABLE = "unavailable"


def get_sign_in(request: Request) -> SignIn:
    sign_in = request.app.state.sign_in
    if not isinstance(sign_in, SignIn):
        raise ServiceError(ErrorCode.UNAUTHENTICATED, "Sign-in is not set up.")
    return sign_in


SignInDep = Annotated[SignIn, Depends(get_sign_in)]
ReturnTo = Annotated[
    str | None,
    Query(alias="returnTo", description="Path in the app to open afterwards"),
]


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, 303, {"Cache-Control": "no-store"})


def _start(sign_in: SignIn, return_to: str | None, extra: dict[str, str]) -> RedirectResponse:
    if not sign_in.keycloak.is_available():
        return _failure(sign_in, SignInFailure.UNAVAILABLE)
    response = _redirect("")
    url = sign_in.begin(response, safe_return_path(return_to), extra)
    response.headers["Location"] = url
    return response


def _failure(sign_in: SignIn, failure: SignInFailure) -> RedirectResponse:
    return _redirect(f"{sign_in.app_url}/login?error={failure}")


@router.get("/login", response_class=RedirectResponse, status_code=303)
def login(request: Request, sign_in: SignInDep, return_to: ReturnTo = None) -> Response:
    # Set by a sign-out that could not reach Keycloak, whose session would
    # otherwise sign the next person at this browser in without a password.
    ask = REAUTHENTICATE_COOKIE in request.cookies
    return _start(sign_in, return_to, {"prompt": "login"} if ask else {})


@router.get("/change-password", response_class=RedirectResponse, status_code=303)
def change_password(_actor: SignedIn, sign_in: SignInDep, return_to: ReturnTo = None) -> Response:
    """Opens Keycloak's page, which asks for the current password first."""
    # max_age=0 alone skips the question within a second of signing in.
    return _start(
        sign_in,
        return_to,
        {"kc_action": "UPDATE_PASSWORD", "max_age": "0", "prompt": "login"},
    )


@router.get("/callback", include_in_schema=False)
def callback(
    request: Request,
    sign_in: SignInDep,
    database: DatabaseDep,
    state: str = "",
    code: str = "",
    iss: str | None = None,
) -> Response:
    """Keycloak sends the browser here. Without a code it reports an error."""
    attempt = sign_in.resume(request, state)
    if attempt is None:
        logger.warning("Sign-in refused: unknown state")
        return _failure(sign_in, SignInFailure.FAILED)
    response = _finish(request, sign_in, database, attempt, code, iss)
    sign_in.forget(response, state)
    return response


def _finish(
    request: Request,
    sign_in: SignIn,
    database: DatabaseDep,
    attempt: SignInAttempt,
    code: str,
    iss: str | None,
) -> RedirectResponse:
    if not code or iss not in (None, sign_in.keycloak.issuer):
        logger.warning("Sign-in refused: no code, or another issuer")
        return _failure(sign_in, SignInFailure.FAILED)
    try:
        login = sign_in.keycloak.exchange_code(
            code, nonce=attempt.nonce, code_verifier=attempt.code_verifier
        )
    except InvalidTokenError as exc:
        logger.warning("Sign-in refused: %s", exc)
        return _failure(sign_in, SignInFailure.FAILED)
    except KeycloakUnavailableError as exc:
        logger.error("Keycloak is unavailable: %s", exc)
        return _failure(sign_in, SignInFailure.UNAVAILABLE)

    token = service.start_session(
        database,
        keycloak_user_id=login.user_id,
        keycloak_session_id=login.session_id,
        sealed_id_token=sign_in.seal_id_token(login.id_token),
        replaces=request.cookies.get(SESSION_COOKIE),
    )
    if token is None:
        logger.warning("Sign-in refused: login unknown, pending, disabled or terminated")
        response = _failure(sign_in, SignInFailure.NOT_ALLOWED)
        # Else Keycloak keeps them signed in, and they could not try another login.
        _end_keycloak_session(sign_in, response, login.id_token)
        return response
    response = _redirect(sign_in.app_url + attempt.return_path)
    set_cookie(response, SESSION_COOKIE, token, SESSION_SECONDS)
    clear_cookie(response, REAUTHENTICATE_COOKIE)
    return response


@router.post("/logout", response_class=RedirectResponse, status_code=303)
def logout(request: Request, sign_in: SignInDep, database: DatabaseDep) -> Response:
    """Ends our session, then Keycloak's. Works without a session too."""
    # Always checked: the browser would accept the cleared cookie from a
    # cross-site form even though it sends no cookie with it.
    service.check_origin(request, sign_in.app_url)
    token = request.cookies.get(SESSION_COOKIE)
    sealed = service.end_session(database, token) if token else None
    response = _redirect(f"{sign_in.app_url}/login")
    clear_cookie(response, SESSION_COOKIE)
    _end_keycloak_session(sign_in, response, sign_in.open_id_token(sealed) if sealed else None)
    return response


def _end_keycloak_session(sign_in: SignIn, response: Response, id_token: str | None) -> None:
    if id_token is None or not sign_in.keycloak.end_session(id_token):
        set_cookie(response, REAUTHENTICATE_COOKIE, "1", SESSION_SECONDS)


async def _logout_token(request: Request) -> str:
    """Read by hand: FastAPI's Form needs another package."""
    values = parse_qs((await request.body()).decode("ascii", "replace")).get("logout_token", [])
    if len(values) != 1:
        raise ServiceError(ErrorCode.VALIDATION, "One logout_token is required.")
    return values[0]


@router.post("/backchannel-logout", include_in_schema=False)
def backchannel_logout(
    sign_in: SignInDep,
    database: DatabaseDep,
    logout_token: Annotated[str, Depends(_logout_token)],
) -> Response:
    """Keycloak reports a session that ended on its side. The signed token is the
    only proof of who is calling. Repeating one has no effect: a Keycloak session
    id is never used again."""
    try:
        session_id = sign_in.keycloak.logged_out_session(logout_token)
    except InvalidTokenError as exc:
        logger.warning("Back-channel logout refused: %s", exc)
        raise ServiceError(ErrorCode.VALIDATION, "The logout token is not valid.") from None
    except KeycloakUnavailableError as exc:
        logger.error("Back-channel logout failed, no signing keys: %s", exc)
        raise ServiceError(ErrorCode.INTERNAL) from None
    service.end_keycloak_session(database, session_id)
    return Response(headers={"Cache-Control": "no-store"})


@router.get("/me")
def get_me(actor: SignedIn, database: DatabaseDep, response: Response) -> Me:
    """The signed-in user."""
    response.headers["Cache-Control"] = "no-store"
    return service.get_me(actor, database)
