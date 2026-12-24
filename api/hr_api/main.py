"""Runs the API: python -m hr_api.main"""

import uvicorn
from fastapi import FastAPI

from hr_api.app import create_app
from hr_api.log import log_config
from hr_api.settings import Settings


def app() -> FastAPI:
    return create_app(Settings(), identity_worker=True)


def main() -> None:
    settings = Settings()
    uvicorn.run(
        create_app(settings, identity_worker=True),
        host=settings.api_host,
        port=settings.api_port,
        log_config=log_config(settings.log_level),
        access_log=False,
        server_header=False,
    )


if __name__ == "__main__":
    main()
