"""Makes Keycloak match a freshly seeded database: python -m hr_api.dev_logins

For development and end-to-end tests only. Every login with a password hash gets
a new Keycloak user with that password, whatever was changed there before. It
refuses to run unless the app is on localhost.
"""

import sys
from urllib.parse import urlsplit

from sqlalchemy import select, update

from hr_api.commands import connected, fail, load_settings
from hr_api.db import Database
from hr_api.identity.keycloak_admin import KeycloakAdmin
from hr_api.identity.user_import import ImportResult, import_users
from hr_api.models import BetterAuthAccount, LoginState, User

COMMAND = "dev-logins"


def recreate_logins(database: Database, keycloak: KeycloakAdmin) -> ImportResult:
    with database.transaction() as tx:
        users = tx.execute(
            select(User.id, User.username)
            .join(BetterAuthAccount, BetterAuthAccount.user_id == User.id)
            .where(BetterAuthAccount.password.is_not(None))
        ).all()
    for user in users:
        existing = keycloak.find_user(user.username)
        if existing is not None:
            keycloak.delete_user(existing.id)
    with database.transaction() as tx:
        tx.execute(
            update(User)
            .where(User.id.in_([user.id for user in users]))
            .values(keycloak_user_id=None, login_state=LoginState.ACTIVE)
        )
    return import_users(database, keycloak)


def main() -> None:
    settings = load_settings(COMMAND)
    if urlsplit(settings.better_auth_url or "").hostname not in ("localhost", "127.0.0.1"):
        fail(COMMAND, "refused, because BETTER_AUTH_URL is not on localhost.")
    with connected(COMMAND, settings) as (database, keycloak):
        result = recreate_logins(database, keycloak)
    sys.stdout.write(f"{COMMAND}: {result.created} logins created in Keycloak\n")


if __name__ == "__main__":
    main()
