"""The models must describe the database that the Prisma migrations build.

The models are created in a schema of their own and both schemas are read back
from Postgres, so types, defaults, indexes and constraints are compared exactly.
All of it happens in one transaction that is rolled back.
"""

import pytest
from sqlalchemy import Connection, text

from hr_api.db import Database
from hr_api.models import Base

COLUMNS = """
SELECT c.relname || '.' || a.attname,
       concat_ws(' ', format_type(a.atttypid, a.atttypmod),
                 CASE WHEN a.attnotnull THEN 'NOT NULL' END,
                 'DEFAULT ' || pg_get_expr(d.adbin, d.adrelid))
  FROM pg_attribute a
  JOIN pg_class c ON c.oid = a.attrelid
  LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
 WHERE c.relnamespace = CAST(:schema AS regnamespace) AND c.relkind = 'r'
   AND a.attnum > 0 AND NOT a.attisdropped
"""
INDEXES = """
SELECT tablename || '.' || indexname, replace(indexdef, ' ON ' || schemaname || '.', ' ON ')
  FROM pg_indexes WHERE schemaname = :schema
"""
CONSTRAINTS = """
SELECT c.relname || '.' || k.conname, pg_get_constraintdef(k.oid)
  FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid
 WHERE k.connamespace = CAST(:schema AS regnamespace) AND k.contype <> 'n'
"""
ENUMS = """
SELECT t.typname, string_agg(e.enumlabel, ', ' ORDER BY e.enumsortorder)
  FROM pg_type t JOIN pg_enum e ON e.enumtypid = t.oid
 WHERE t.typnamespace = CAST(:schema AS regnamespace)
 GROUP BY t.typname
"""


def read_schema(connection: Connection, schema: str, query: str) -> dict[str, str]:
    # With the schema on the search path, Postgres prints names without it.
    connection.execute(text(f"SET LOCAL search_path TO {schema}"))
    rows = connection.execute(text(query), {"schema": schema})
    return {name: value for name, value in rows if not name.startswith("_prisma_migrations.")}


@pytest.mark.parametrize(
    "query",
    [
        pytest.param(COLUMNS, id="columns"),
        pytest.param(INDEXES, id="indexes"),
        pytest.param(CONSTRAINTS, id="constraints"),
        pytest.param(ENUMS, id="enums"),
    ],
)
def test_models_match_the_migrated_database(database: Database, query: str) -> None:
    with database.engine.connect() as connection:
        connection.execute(text("CREATE SCHEMA models"))
        connection.execute(text("SET LOCAL search_path TO models"))
        Base.metadata.create_all(connection, checkfirst=False)
        models = read_schema(connection, "models", query)
        migrated = read_schema(connection, "public", query)
        connection.rollback()
    assert migrated, "The test database is empty. Run the Prisma migrations first."
    assert models == migrated
