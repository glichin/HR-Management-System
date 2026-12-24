"""Runs in the API image: each SSL mode with psycopg, see modes.txt."""

import os
import sys

from sqlalchemy.exc import OperationalError

from hr_api.db import Database
from hr_api.settings import Settings

failed = False
with open("/test/modes.txt", encoding="utf-8") as lines:
    for line in lines.read().splitlines():
        host, mode, ca, expected = line.split()
        os.environ["APP_DB_HOST"] = host
        os.environ["APP_DB_SSLMODE"] = mode
        os.environ["APP_DB_SSL_CA"] = "/tls/ca.pem" if ca == "ca" else ""
        if host == "db":
            os.environ["APP_DB_NAME"] = os.environ["APP_DB_USER"] = "app"
        database = Database(Settings().sqlalchemy_url)
        why = ""
        try:
            database.ping()
            result = "ok"
        except OperationalError as error:
            result, why = "refused", f"\n{error}"
        passed = result == expected
        failed |= not passed
        print(f"{'PASS' if passed else 'FAIL'}  psycopg: {line}{'' if passed else why}")
sys.exit(failed)
