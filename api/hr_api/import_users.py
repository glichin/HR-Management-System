"""Creates the logins of v1.0.x in Keycloak: python -m hr_api.import_users

Runs on every deploy, after the migrations and Keycloak's setup job and before
the API starts. It is quick when there is nothing to do.
"""

import sys

from hr_api.commands import connected, load_settings
from hr_api.identity.user_import import import_users

COMMAND = "import-users"


def main() -> None:
    settings = load_settings(COMMAND)
    with connected(COMMAND, settings) as (database, keycloak):
        keycloak.check()
        result = import_users(database, keycloak)
    sys.stdout.write(
        f"{COMMAND}: {result.created} created, {result.linked} linked,"
        f" {result.skipped} without a usable password\n"
    )


if __name__ == "__main__":
    main()
