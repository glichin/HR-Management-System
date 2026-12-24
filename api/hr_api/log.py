"""JSON logs on stdout, in the shape the web app uses."""

import json
import logging
from datetime import UTC, datetime
from typing import Any

from hr_api.clock import to_iso_instant
from hr_api.settings import LogLevel

_LEVELS: dict[LogLevel, str] = {
    "fatal": "CRITICAL",
    "error": "ERROR",
    "warn": "WARNING",
    "info": "INFO",
    "debug": "DEBUG",
    "trace": "DEBUG",
}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "level": record.levelname.lower(),
            "time": to_iso_instant(datetime.fromtimestamp(record.created, UTC)),
            "msg": record.getMessage(),
        }
        # Set with logger.error(..., extra={"fields": {...}}).
        entry.update(getattr(record, "fields", {}))
        if record.exc_info:
            entry["stack"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def log_config(level: LogLevel) -> dict[str, Any]:
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"json": {"()": JsonFormatter}},
        "handlers": {
            "stdout": {
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "formatter": "json",
            }
        },
        # Logs every request to Keycloak otherwise, with usernames in the address.
        "loggers": {"httpx2": {"level": "WARNING"}},
        "root": {"level": _LEVELS[level], "handlers": ["stdout"]},
    }
