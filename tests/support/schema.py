"""What the tests of the schema share.

A schema test module lists a row that breaks every constraint of its tables and,
where triggers keep a rule, a statement the trigger refuses. The lists are
compared with what a migrated database holds in tests/test_schema_coverage.py,
so that a constraint or a trigger added later without a case that breaks it
fails the suite.
"""

import re
from typing import Any

from sqlalchemy import Connection, Engine, inspect, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable

# The kinds of pg_constraint: primary key, foreign key, unique, check and
# exclusion constraint. NOT NULL is left out. This PostgreSQL records it as a
# constraint of its own, reported as a CHECK by the information schema, with a
# system-made name and nothing that a row could break.
KINDS = ("p", "f", "u", "c", "x")

# A row that breaks constraints: the names of those it may break (PostgreSQL
# names one when a row breaks several), its table, and the row.
Case = tuple[tuple[str, ...], str, dict[str, Any]]


def constraint_names(
    connection: Connection, table: str, kinds: tuple[str, ...] = KINDS
) -> set[str]:
    """The names of the constraints of `table` of the given kinds."""
    rows = connection.execute(
        text(
            "SELECT c.conname FROM pg_constraint c"
            " JOIN pg_class t ON t.oid = c.conrelid"
            " JOIN pg_namespace n ON n.oid = t.relnamespace"
            " WHERE n.nspname = 'public' AND t.relname = :table"
            " AND c.contype = ANY(:kinds)"
        ),
        {"table": table, "kinds": list(kinds)},
    )
    return set(rows.scalars())


def every_constraint_name(connection: Connection) -> set[str]:
    """The names of all the constraints of every table of the project, in the kinds above.

    The table in which Alembic records the revision is not one of the project.
    """
    rows = connection.execute(
        text(
            "SELECT conname FROM pg_constraint"
            " WHERE connamespace = 'public'::regnamespace AND contype = ANY(:kinds)"
            " AND conrelid <> 'alembic_version'::regclass"
        ),
        {"kinds": list(KINDS)},
    )
    return set(rows.scalars())


def trigger_names(connection: Connection) -> set[str]:
    """The names of the triggers on the tables of the project that are not PostgreSQL's own."""
    rows = connection.execute(
        text(
            "SELECT t.tgname FROM pg_trigger t"
            " JOIN pg_class c ON c.oid = t.tgrelid"
            " WHERE c.relnamespace = 'public'::regnamespace AND NOT t.tgisinternal"
        )
    )
    return set(rows.scalars())


def model_constraint_names(table: Any) -> set[str]:
    """The names that the naming rules of the models give to the constraints of `table`."""
    ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
    return set(re.findall(r"CONSTRAINT\s+(\w+)", ddl))


def broken(error: IntegrityError) -> str | None:
    """The name of the constraint a refused statement names, when it names one.

    The triggers of the migrations raise like a constraint does and name a rule
    of their own, in the style of the CHECK constraints.
    """
    diagnosis = getattr(error.orig, "diag", None)
    return getattr(diagnosis, "constraint_name", None)


def rows_in(connection: Connection, table: str) -> int:
    count = connection.execute(text(f'SELECT count(*) FROM "{table}"'))
    return count.scalar_one()


def tables_of(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names(schema="public"))


def revision_of(engine: Engine) -> str | None:
    """The revision recorded in the database; None when nothing is recorded."""
    if "alembic_version" not in tables_of(engine):
        return None
    with engine.connect() as connection:
        recorded = connection.execute(text("SELECT version_num FROM alembic_version"))
        return recorded.scalar_one_or_none()
