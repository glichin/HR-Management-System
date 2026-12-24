"""Writes openapi.json: python -m hr_api.openapi"""

import json
from pathlib import Path

from pydantic import SecretStr

from hr_api.app import create_app
from hr_api.settings import Settings

OUTPUT = Path(__file__).parent.parent / "openapi.json"


def main() -> None:
    # Nothing connects to this database.
    settings = Settings(database_url=SecretStr("postgresql://localhost/unused"))
    document = json.dumps(create_app(settings).openapi(), indent=2, ensure_ascii=False)
    OUTPUT.write_text(document + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
