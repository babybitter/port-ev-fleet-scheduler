"""Tests of the database schema: the migrations, and the constraints of every table.

The constraint tests are exhaustive by construction. The constraints found in a
migrated database must be exactly the ones a violating row is written for here,
and each of those rows must be rejected with its constraint named.
"""

import re
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import (
    URL,
    Connection,
    Engine,
    create_engine,
    delete,
    insert,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable

from portev.persistence import migrate
from portev.persistence.base import Base
from portev.persistence.master_data import MASTER_DATA_TABLES

TABLES: dict[str, Any] = {table.name: table for table in Base.metadata.sorted_tables}


# --- migrations --------------------------------------------------------------------------


def tables_of(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names(schema="public"))


def revision_of(engine: Engine) -> str | None:
    """The revision recorded in the database; None when nothing is recorded."""
    if "alembic_version" not in tables_of(engine):
        return None
    with engine.connect() as connection:
        recorded = connection.execute(text("SELECT version_num FROM alembic_version"))
        return recorded.scalar_one_or_none()


@pytest.fixture
def engine(database_url: URL) -> Iterator[Engine]:
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


def test_upgrade_takes_an_empty_database_to_the_latest_revision(engine: Engine) -> None:
    migrate.downgrade(engine, "base")  # start from nothing, whatever an earlier test left
    assert tables_of(engine) - {"alembic_version"} == set()

    migrate.upgrade(engine)

    assert tables_of(engine) - {"alembic_version"} == set(TABLES)
    assert revision_of(engine) == migrate.head()
    assert len(MASTER_DATA_TABLES) == 11


def test_downgrade_takes_it_back_to_empty(engine: Engine) -> None:
    migrate.upgrade(engine)
    assert tables_of(engine) - {"alembic_version"} == set(TABLES)

    migrate.downgrade(engine, "base")

    assert tables_of(engine) - {"alembic_version"} == set()
    assert revision_of(engine) is None


def test_upgrade_and_downgrade_can_be_repeated(engine: Engine) -> None:
    for _ in range(2):
        migrate.upgrade(engine)
        migrate.downgrade(engine, "base")
    migrate.upgrade(engine)
    assert revision_of(engine) == migrate.head()
    assert tables_of(engine) - {"alembic_version"} == set(TABLES)


# --- the migrated database against the models ---------------------------------------------


def constraint_names(
    connection: Connection, table: str, kinds: tuple[str, ...] = ("p", "f", "u", "c")
) -> set[str]:
    """The names of the constraints of `table` of the given kinds.

    The kinds are the ones of pg_constraint: primary key, foreign key, unique and
    check by default. NOT NULL is left out. This PostgreSQL records it as a
    constraint of its own, reported as a CHECK by the information schema, with a
    system-made name and nothing that a row could break.
    """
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


def model_constraint_names(table: Any) -> set[str]:
    """The names that the naming rules of the models give to the constraints of `table`."""
    ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))
    return set(re.findall(r"CONSTRAINT\s+(\w+)", ddl))


def test_the_migrated_tables_are_the_models(schema: Engine) -> None:
    inspector = inspect(schema)
    for name, table in TABLES.items():
        columns = inspector.get_columns(name)
        assert [column["name"] for column in columns] == [column.name for column in table.columns]
        assert [column["nullable"] for column in columns] == [
            column.nullable for column in table.columns
        ]
        for reflected, model in zip(columns, table.columns, strict=True):
            assert isinstance(reflected["type"], type(model.type)), (name, model.name)

        with schema.connect() as connection:
            assert constraint_names(connection, name) == model_constraint_names(table), name


# --- every constraint rejects a violating row ---------------------------------------------


S = "S1"
SCENARIO = {
    "scenario_id": S,
    "seed": 20261210,
    "load_regime": "normal",
    "shift_length_min": 480.0,
    "release_profile": "five_task_waves_for_normal; relative_times_are_synthetic",
    "generation_version": "1.0.0",
    "source_kind": "dataset",
    "pack_hash": None,
}
NODE = {
    "scenario_id": S,
    "node_id": "N1",
    "grid_row": 0,
    "grid_col": 1,
    "x_km": 0.6845,
    "y_km": 0.0,
    "zone_type": "transfer",
}
NODES = [
    NODE,
    {**NODE, "node_id": "N2", "grid_col": 2, "x_km": 1.369},
    {**NODE, "node_id": "N3", "grid_col": 3, "x_km": 2.0535},
]
EDGE = {
    "scenario_id": S,
    "edge_id": "E1",
    "from_node": "N1",
    "to_node": "N2",
    "distance_km": 0.6845,
    "travel_min_empty": 2.804,
    "traffic_factor": 1.0842,
    "direction": "bidirectional",
}
LEG = {
    "scenario_id": S,
    "empty_distance_km": 0.6845,
    "empty_travel_min": 2.804,
    "loaded_distance_km": 1.8262,
    "loaded_travel_min": 9.18,
}
LEGS = [
    {**LEG, "from_node": a, "to_node": b}
    for a, b in (("N1", "N2"), ("N2", "N1"), ("N1", "N1"), ("N2", "N2"))
]
TASK = {
    "scenario_id": S,
    "task_id": "T1",
    "release_min": 0.374,
    "deadline_min": 36.201,
    "priority": 1,
    "origin_node": "N2",
    "destination_node": "N1",
    "load_class": "standard",
    "loaded_distance_km": 1.8262,
    "loaded_travel_min": 9.18,
    "handling_min": 17.937,
    "loaded_kwh_per_km": 3.3053,
    "handling_energy_kwh": 4.459,
}
VEHICLE = {
    "scenario_id": S,
    "vehicle_id": "V1",
    "initial_node": "N1",
    "battery_capacity_kwh": 130.663,
    "initial_soc_pct": 33.111,
    "reserve_soc_pct": 15.0,
    "charge_threshold_pct": 35.0,
    "charge_target_pct": 80.0,
    "empty_kwh_per_km": 2.1258,
}
STATION = {"station_id": "ST1", "scenario_id": S, "node_id": "N1", "max_power_kw": 120.0}
CHARGER = {
    "scenario_id": S,
    "charger_id": "C1",
    "station_id": "ST1",
    "node_id": "N1",
    "power_kw": 60.0,
    "available_from_min": 0.0,
    "available_to_min": 480.0,
}
TARIFF = {
    "config_version_id": "CFG1",
    "seq": 0,
    "start_min": 0.0,
    "end_min": 240.0,
    "price_per_kwh": 0.6,
    "period_type": "flat",
}
DISTURBANCE = {
    "scenario_id": S,
    "event_id": "D1",
    "event_type": "charger_outage",
    "start_min": 121.051,
    "duration_min": 64.932,
    "target_id": "C1",
    "magnitude": 1.0,
    "unit": "charger_count",
}
CASE = {
    "scenario_id": S,
    "case_id": "Q1",
    "fault_type": "missing_soc",
    "entity_type": "vehicle",
    "entity_id": "V1",
    "field_name": "initial_soc_pct",
    "injected_value": None,
    "expected_handling": "reject candidate or use safe fallback",
    "severity": "high",
}

# One scenario with rows in every table: three nodes, the edge and the four
# travel legs between the first two, a task, a vehicle, a station with a charger,
# a tariff period, a disturbance and a data quality case. The numbers are the ones
# of the dataset.
VALID = {
    "scenario": [SCENARIO],
    "network_node": NODES,
    "network_edge": [EDGE],
    "travel_matrix": LEGS,
    "task": [TASK],
    "vehicle": [VEHICLE],
    "charging_station": [STATION],
    "charger": [CHARGER],
    "tariff_period": [TARIFF],
    "disturbance_def": [DISTURBANCE],
    "data_quality_case": [CASE],
}

# A second row for every table, valid as it is. The rows that break a constraint
# are derived from these, so a broken row differs from a valid one only in the
# field that breaks the constraint.
OTHER = {
    "scenario": {**SCENARIO, "scenario_id": "S2"},
    "network_node": {**NODE, "node_id": "N4", "grid_col": 4},
    "network_edge": {**EDGE, "edge_id": "E2", "from_node": "N2", "to_node": "N3"},
    "travel_matrix": {**LEG, "from_node": "N2", "to_node": "N3"},
    "task": {**TASK, "task_id": "T2", "origin_node": "N3"},
    "vehicle": {**VEHICLE, "vehicle_id": "V2", "initial_node": "N2"},
    "charging_station": {**STATION, "station_id": "ST2", "node_id": "N2"},
    "charger": {**CHARGER, "charger_id": "C2", "node_id": "N2"},
    "tariff_period": {**TARIFF, "seq": 1, "start_min": 240.0, "end_min": 480.0},
    "disturbance_def": {**DISTURBANCE, "event_id": "D2"},
    "data_quality_case": {**CASE, "case_id": "Q2"},
}


@pytest.fixture
def loaded(db: Connection) -> Connection:
    """The connection of `db` with every valid row written."""
    for name, rows in VALID.items():
        for row in rows:
            db.execute(insert(TABLES[name]).values(row))
    return db


def rows_in(connection: Connection, table: str) -> int:
    count = connection.execute(text(f'SELECT count(*) FROM "{table}"'))
    return count.scalar_one()


def test_the_valid_rows_are_accepted(loaded: Connection) -> None:
    for name, rows in VALID.items():
        assert rows_in(loaded, name) == len(rows), name


def test_the_rows_the_violations_are_derived_from_are_valid_too(loaded: Connection) -> None:
    for name, row in OTHER.items():
        loaded.execute(insert(TABLES[name]).values(row))
    for name, rows in VALID.items():
        assert rows_in(loaded, name) == len(rows) + 1, name


def duplicate(constraint: str, table: str) -> tuple[tuple[str, ...], str, dict[str, Any]]:
    """A row equal to one that is already in the table: it breaks the primary key."""
    return (constraint,), table, VALID[table][0]


def breaking(
    constraints: str | tuple[str, ...], table: str, **fields: Any
) -> tuple[tuple[str, ...], str, dict[str, Any]]:
    """The second valid row of `table` with `fields` changed, which breaks `constraints`."""
    named = (constraints,) if isinstance(constraints, str) else constraints
    return named, table, OTHER[table] | fields


# A row of a scenario that does not exist breaks every foreign key of its table
# at once, because each of them names the scenario. PostgreSQL reports one of
# them, so a case built on this accepts any of the table's foreign keys.
WITHOUT_SCENARIO = {
    "network_edge": (
        "fk_network_edge_scenario_id_scenario",
        "fk_network_edge_from_node_network_node",
        "fk_network_edge_to_node_network_node",
    ),
    "travel_matrix": (
        "fk_travel_matrix_scenario_id_scenario",
        "fk_travel_matrix_from_node_network_node",
        "fk_travel_matrix_to_node_network_node",
    ),
    "task": (
        "fk_task_scenario_id_scenario",
        "fk_task_origin_node_network_node",
        "fk_task_destination_node_network_node",
    ),
    "vehicle": (
        "fk_vehicle_scenario_id_scenario",
        "fk_vehicle_initial_node_network_node",
    ),
    "charging_station": (
        "fk_charging_station_scenario_id_scenario",
        "fk_charging_station_node_id_network_node",
    ),
    "charger": (
        "fk_charger_scenario_id_scenario",
        "fk_charger_station_id_charging_station",
        "fk_charger_node_id_network_node",
    ),
}


# One violating row per constraint, as (constraints broken, table, row). A
# constraint with several conditions gets a row per condition worth telling
# apart. `S0` and `N0` do not exist, so a row that names them breaks a foreign
# key and nothing else.
VIOLATIONS: list[tuple[tuple[str, ...], str, dict[str, Any]]] = [
    duplicate("pk_scenario", "scenario"),
    breaking("ck_scenario_id_not_blank", "scenario", scenario_id=""),
    breaking("ck_scenario_seed_non_negative", "scenario", seed=-1),
    breaking("ck_scenario_load_regime", "scenario", load_regime="busy"),
    breaking("ck_scenario_shift_length_positive", "scenario", shift_length_min=0.0),
    breaking("ck_scenario_generation_version_not_blank", "scenario", generation_version=""),
    breaking("ck_scenario_source_kind", "scenario", source_kind="unknown"),
    breaking("ck_scenario_pack_hash", "scenario", pack_hash="abc"),
    duplicate("pk_network_node", "network_node"),
    breaking("fk_network_node_scenario_id_scenario", "network_node", scenario_id="S0"),
    breaking("ck_network_node_grid_position", "network_node", grid_row=-1),
    breaking("ck_network_node_position", "network_node", y_km=-0.1),
    breaking("ck_network_node_zone_type", "network_node", zone_type="berth"),
    duplicate("pk_network_edge", "network_edge"),
    breaking(WITHOUT_SCENARIO["network_edge"], "network_edge", scenario_id="S0"),
    breaking("fk_network_edge_from_node_network_node", "network_edge", from_node="N0"),
    breaking("fk_network_edge_to_node_network_node", "network_edge", to_node="N0"),
    breaking("ck_network_edge_endpoints_differ", "network_edge", to_node="N2"),
    breaking("ck_network_edge_measures_non_negative", "network_edge", distance_km=-0.1),
    breaking("ck_network_edge_traffic_factor_positive", "network_edge", traffic_factor=0.0),
    breaking("ck_network_edge_direction", "network_edge", direction="both"),
    duplicate("pk_travel_matrix", "travel_matrix"),
    breaking(WITHOUT_SCENARIO["travel_matrix"], "travel_matrix", scenario_id="S0"),
    breaking("fk_travel_matrix_from_node_network_node", "travel_matrix", from_node="N0"),
    breaking("fk_travel_matrix_to_node_network_node", "travel_matrix", to_node="N0"),
    breaking("ck_travel_matrix_measures_non_negative", "travel_matrix", empty_travel_min=-1.0),
    duplicate("pk_task", "task"),
    breaking(WITHOUT_SCENARIO["task"], "task", scenario_id="S0"),
    breaking("fk_task_origin_node_network_node", "task", origin_node="N0"),
    breaking("fk_task_destination_node_network_node", "task", destination_node="N0"),
    breaking("ck_task_time_window", "task", deadline_min=0.374),
    breaking("ck_task_time_window", "task", release_min=-0.1),
    breaking("ck_task_priority", "task", priority=4),
    breaking("ck_task_load_class", "task", load_class="light"),
    breaking("ck_task_measures_non_negative", "task", handling_min=-1.0),
    breaking("ck_task_endpoints_differ", "task", destination_node="N3"),
    duplicate("pk_vehicle", "vehicle"),
    breaking(WITHOUT_SCENARIO["vehicle"], "vehicle", scenario_id="S0"),
    breaking("fk_vehicle_initial_node_network_node", "vehicle", initial_node="N0"),
    breaking("ck_vehicle_capacity_positive", "vehicle", battery_capacity_kwh=0.0),
    breaking("ck_vehicle_soc_range", "vehicle", initial_soc_pct=100.5),
    breaking("ck_vehicle_soc_order", "vehicle", charge_target_pct=20.0),
    breaking("ck_vehicle_consumption_non_negative", "vehicle", empty_kwh_per_km=-0.1),
    duplicate("pk_charging_station", "charging_station"),
    breaking(WITHOUT_SCENARIO["charging_station"], "charging_station", scenario_id="S0"),
    breaking("fk_charging_station_node_id_network_node", "charging_station", node_id="N0"),
    breaking("ck_charging_station_power_positive", "charging_station", max_power_kw=0.0),
    duplicate("pk_charger", "charger"),
    breaking(WITHOUT_SCENARIO["charger"], "charger", scenario_id="S0"),
    breaking("fk_charger_station_id_charging_station", "charger", station_id="ST0"),
    breaking("fk_charger_node_id_network_node", "charger", node_id="N0"),
    breaking("ck_charger_power_positive", "charger", power_kw=0.0),
    breaking("ck_charger_window", "charger", available_to_min=0.0),
    duplicate("pk_tariff_period", "tariff_period"),
    breaking("ck_tariff_period_seq_non_negative", "tariff_period", seq=-1),
    breaking("ck_tariff_period_window", "tariff_period", end_min=0.0),
    breaking("ck_tariff_period_price_non_negative", "tariff_period", price_per_kwh=-0.1),
    breaking("ck_tariff_period_period_type", "tariff_period", period_type="off"),
    duplicate("pk_disturbance_def", "disturbance_def"),
    breaking("fk_disturbance_def_scenario_id_scenario", "disturbance_def", scenario_id="S0"),
    breaking("ck_disturbance_def_times_non_negative", "disturbance_def", duration_min=-1.0),
    breaking("ck_disturbance_def_magnitude_positive", "disturbance_def", magnitude=0.0),
    breaking(
        "ck_disturbance_def_event_type_and_unit", "disturbance_def", unit="vehicle_unavailable"
    ),
    duplicate("pk_data_quality_case", "data_quality_case"),
    breaking("fk_data_quality_case_scenario_id_scenario", "data_quality_case", scenario_id="S0"),
    breaking(
        "ck_data_quality_case_fault_type_and_entity_type", "data_quality_case", entity_type="task"
    ),
    breaking("ck_data_quality_case_severity", "data_quality_case", severity="critical"),
    breaking(
        "ck_data_quality_case_expected_handling_not_blank",
        "data_quality_case",
        expected_handling="",
    ),
]

# The one constraint no row can break: a station is already unique per scenario
# through its primary key. It exists because a charger refers to it.
CANNOT_BE_VIOLATED = {"uq_charging_station_scenario_id"}


def test_every_constraint_of_the_database_has_a_row_that_breaks_it(db: Connection) -> None:
    present = {name for table in TABLES for name in constraint_names(db, table)}
    broken = {name for violation in VIOLATIONS for name in violation[0]}
    assert present == broken | CANNOT_BE_VIOLATED


def test_the_cases_that_break_several_foreign_keys_name_exactly_those(db: Connection) -> None:
    several = {name for name in TABLES if len(constraint_names(db, name, ("f",))) > 1}
    assert set(WITHOUT_SCENARIO) == several
    for name, foreign_keys in WITHOUT_SCENARIO.items():
        assert set(foreign_keys) == constraint_names(db, name, ("f",)), name


# A constraint with several conditions has several rows, so the id carries a number.
VIOLATION_IDS = [f"{violation[0][0]}_{index}" for index, violation in enumerate(VIOLATIONS)]


@pytest.mark.parametrize(("constraints", "table", "row"), VIOLATIONS, ids=VIOLATION_IDS)
def test_a_row_that_breaks_a_constraint_is_rejected(
    loaded: Connection, constraints: tuple[str, ...], table: str, row: dict[str, Any]
) -> None:
    with pytest.raises(IntegrityError, match="|".join(constraints)), loaded.begin_nested():
        loaded.execute(insert(TABLES[table]).values(row))


def test_deleting_a_scenario_deletes_what_belongs_to_it(loaded: Connection) -> None:
    scenario = TABLES["scenario"]
    loaded.execute(delete(scenario).where(scenario.c.scenario_id == S))
    for name in VALID:
        expected = len(VALID[name]) if name == "tariff_period" else 0
        assert rows_in(loaded, name) == expected, name


def test_deleting_a_node_takes_its_edges_and_travel_legs(loaded: Connection) -> None:
    loaded.execute(delete(TABLES["task"]))  # the task starts at N2
    node = TABLES["network_node"]
    loaded.execute(delete(node).where(node.c.node_id == "N2"))
    assert rows_in(loaded, "network_node") == 2
    assert rows_in(loaded, "network_edge") == 0
    assert rows_in(loaded, "travel_matrix") == 1  # the leg from N1 to itself
    assert rows_in(loaded, "vehicle") == 1


def test_deleting_a_node_that_something_still_uses_is_refused(loaded: Connection) -> None:
    # The task ends at N1, and the station and its charger stand at N1. Without
    # those three rows only the vehicle still names N1.
    for name in ("task", "charger", "charging_station"):
        loaded.execute(delete(TABLES[name]))
    node = TABLES["network_node"]
    refused = pytest.raises(IntegrityError, match="fk_vehicle_initial_node_network_node")
    with refused, loaded.begin_nested():
        loaded.execute(delete(node).where(node.c.node_id == "N1"))
    assert rows_in(loaded, "network_node") == 3


def test_measurements_come_back_exactly_as_they_were_written(loaded: Connection) -> None:
    task = TABLES["task"]
    columns = [
        task.c.release_min,
        task.c.deadline_min,
        task.c.handling_min,
        task.c.loaded_kwh_per_km,
    ]
    written = loaded.execute(select(*columns).where(task.c.scenario_id == S)).one()
    assert tuple(written) == (
        TASK["release_min"],
        TASK["deadline_min"],
        TASK["handling_min"],
        TASK["loaded_kwh_per_km"],
    )
