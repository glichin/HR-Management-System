import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.routing import APIRoute
from pydantic.alias_generators import to_camel

from hr_api import __version__, health
from hr_api.auth import SessionProvider
from hr_api.db import Database
from hr_api.employees import routes as employees
from hr_api.errors import install_error_handling
from hr_api.identity.accounts import Accounts
from hr_api.identity.keycloak_admin import KeycloakAdmin
from hr_api.identity.worker import IdentityWorker
from hr_api.org import routes as org
from hr_api.settings import Settings
from hr_api.sign_in import routes as sign_in
from hr_api.sign_in.flow import SignIn
from hr_api.sign_in.service import CookieSessionProvider

logger = logging.getLogger(__name__)


def _operation_id(route: APIRoute) -> str:
    """Names the function in the generated client, so keep route names unique."""
    return to_camel(route.name)


def create_app(
    settings: Settings,
    *,
    session_provider: SessionProvider | None = None,
    identity_worker: bool = False,
) -> FastAPI:
    database = Database(settings.sqlalchemy_url)
    keycloak = KeycloakAdmin(settings.keycloak) if settings.keycloak else None
    accounts = Accounts(database, keycloak) if keycloak else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        worker = IdentityWorker(database, accounts) if identity_worker and accounts else None
        if worker:
            worker.start()
        yield
        if worker:
            worker.stop()
        if keycloak:
            keycloak.close()
        database.close()

    app = FastAPI(
        title="HR Management System API",
        version=__version__,
        openapi_url="/openapi.json" if settings.api_docs else None,
        generate_unique_id_function=_operation_id,
        lifespan=lifespan,
    )
    app.state.database = database
    app.state.sign_in = None
    app.state.accounts = accounts
    if settings.keycloak is None:
        logger.warning("Keycloak settings are missing. Nobody can sign in.")
    else:
        app.state.sign_in = SignIn(settings.keycloak)
        if session_provider is None:
            session_provider = CookieSessionProvider(database, settings.keycloak.app_url)
    app.state.session_provider = session_provider
    install_error_handling(app)
    for router in (health.router, sign_in.router, org.router, employees.router):
        app.include_router(router, prefix="/api")
    return app
