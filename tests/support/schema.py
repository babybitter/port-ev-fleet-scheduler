"""What the tests of the schema share.

A schema test module lists a row that breaks every constraint of its tables and,
where triggers keep a rule, a statement the trigger refuses. The lists are
compared with what a migrated database holds in tests/test_schema_coverage.py,
so that a constraint or a trigger added later without a case that breaks it
fails the suite.

Also here is what a test needs to be two at once: work run in a thread of its
own, and the waiting until the other one waits for a lock. And a way to ask the
database, constraint by constraint, which of its checks a row breaks.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from threading import Thread
from time import monotonic, sleep
from typing import Any

from sqlalchemy import Connection, Engine, inspect, literal, literal_column, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable

from portev.persistence.base import Base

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


def checks_broken(connection: Connection, table: str, row: Mapping[str, Any]) -> set[str]:
    """The names of the CHECK constraints of `table` that `row` breaks, each judged alone.

    PostgreSQL names one constraint of a row that breaks several. This asks it
    for every one, with the condition as it keeps it, so that a row is known to
    break two rules and not only to have been refused by the first one named.
    A condition is broken when PostgreSQL would say so: it holds false. One
    that holds nothing, NULL, is not a broken check.
    """
    checks = connection.execute(
        text(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conrelid = to_regclass(:table) AND contype = 'c'"
        ),
        {"table": table},
    )
    columns = Base.metadata.tables[table].c
    offered = select(
        *(literal(row[name], type_=columns[name].type).label(name) for name in row)
    ).subquery()
    judgements = connection.execute(
        select(
            *(
                literal_column(f"({condition.removeprefix('CHECK (')[:-1]}) IS FALSE").label(name)
                for name, condition in checks
            )
        ).select_from(offered)
    ).one()
    return {name for name, broken in judgements._mapping.items() if broken}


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


@dataclass
class InThread[T]:
    """Work running in a thread of its own, as a second writer would."""

    thread: Thread
    outcome: dict[str, Any] = field(default_factory=dict)

    @property
    def alive(self) -> bool:
        return self.thread.is_alive()

    def ended(self) -> T:
        """Wait for the work to end, then give what it gave or raise what it raised."""
        self.thread.join(timeout=20)
        assert not self.thread.is_alive(), "the work did not end"
        if "error" in self.outcome:
            raise self.outcome["error"]
        return self.outcome["value"]


def in_a_thread[T](work: Callable[[], T]) -> InThread[T]:
    """Run `work` in a thread of its own, as another process or another loop would."""
    outcome: dict[str, Any] = {}

    def run() -> None:
        try:
            outcome["value"] = work()
        except Exception as error:
            outcome["error"] = error

    thread = Thread(target=run, daemon=True)
    thread.start()
    return InThread(thread=thread, outcome=outcome)


def wait_until_a_writer_waits(engine: Engine) -> None:
    """Wait until another connection of the database waits for a lock."""
    deadline = monotonic() + 10
    while monotonic() < deadline:
        with engine.connect() as watcher:
            waiting = watcher.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity"
                    " WHERE datname = current_database() AND pid <> pg_backend_pid()"
                    " AND wait_event_type = 'Lock'"
                )
            ).scalar_one()
        if waiting:
            return
        sleep(0.02)
    raise AssertionError("no other connection waits for a lock")
