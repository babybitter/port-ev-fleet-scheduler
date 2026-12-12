"""That the tests of the schema leave nothing out.

Every constraint of a migrated database has a row that breaks it, and every
trigger has a statement it refuses, in one of the modules that test the schema:
tests/test_schema.py for the master data and tests/test_runtime_schema.py for
the rest. A constraint or a trigger added later without a case fails here.
"""

from types import ModuleType

from sqlalchemy import Connection, text

from tests import test_runtime_schema, test_schema
from tests.support.schema import Case, every_constraint_name, trigger_names

MODULES: tuple[ModuleType, ...] = (test_schema, test_runtime_schema)


def test_every_constraint_of_the_database_has_a_row_that_breaks_it(db: Connection) -> None:
    violations: list[Case] = [case for module in MODULES for case in module.VIOLATIONS]
    broken = {name for case in violations for name in case[0]}
    cannot = {name for module in MODULES for name in getattr(module, "CANNOT_BE_VIOLATED", ())}
    assert every_constraint_name(db) == broken | cannot
    assert not broken & cannot


def test_every_trigger_keeps_a_rule_that_a_statement_tests(db: Connection) -> None:
    rules = test_runtime_schema.TRIGGER_RULES
    refused = {refusal.rule for refusal in test_runtime_schema.REFUSED}
    assert set(rules) == refused
    assert trigger_names(db) == {name for names in rules.values() for name in names}


def test_every_table_that_goes_with_a_run_is_seen_to_go_with_it(db: Connection) -> None:
    rows = db.execute(
        text(
            "SELECT conrelid::regclass::text, confdeltype FROM pg_constraint"
            " WHERE confrelid = 'sim_run'::regclass AND contype = 'f'"
        )
    )
    on_delete = dict(rows.all())
    # A run is removed with what belongs to it, or not at all: no other rule.
    assert set(on_delete.values()) == {"a", "c"}
    cascades = {table for table, action in on_delete.items() if action == "c"}
    goes = set(test_runtime_schema.GOES_WITH_THE_RUN) - {"command_outbox"}
    # The events go with their run too, but they are never removed, so no test
    # removes a run that has them.
    assert cascades - {"sim_event"} == goes
    assert "command_outbox" not in on_delete
