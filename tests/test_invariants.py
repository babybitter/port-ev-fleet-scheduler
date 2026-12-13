"""Invariants, tried on numbers of Hypothesis's own choosing.

The unit tests of the kernel look at the worked example and at the rows of the
fixed baseline, and all of those numbers are plausible. Here the kernel is
asked to keep its promises for whatever numbers it is handed: that an amount
of energy is the same told in kWh and in percent of the battery, that charging
takes longer for more energy, that a vehicle is left with its reserve exactly
when an estimate says so, and that an entity made of numbers within the rules
is accepted while one number outside them is refused, by the name of its rule.

The last two tests hold the kernel against the database. Both refuse a row for
the same reasons, and a rule of the kernel is a CHECK constraint of the table
under the same name. A row of the data set with one number changed is handed to
both.

The profile of Hypothesis is set in the conftest of the repository root.
"""

import math
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st
from sqlalchemy import Connection, Double, Integer, insert
from sqlalchemy.exc import IntegrityError

import portev.persistence.models  # noqa: F401  (the tables are looked up by name)
from portev.domain import (
    Charger,
    DomainError,
    InvariantBroken,
    Kilometres,
    KilowattHours,
    KilowattHoursPerKilometre,
    Kilowatts,
    LoadClass,
    Minutes,
    Percent,
    Scenario,
    Task,
    TravelLeg,
    TravelMatrix,
    Vehicle,
    VehicleState,
    Window,
    charge_minutes,
    charged_kwh,
    departure_for,
    empty_trip,
    estimate,
    kwh_to_soc,
    leg_energy_kwh,
    soc_to_kwh,
)
from portev.persistence.base import Base
from tests.support.scenarios import SCENARIO_IDS
from tests.support.schema import broken, checks_broken

# --- numbers ---------------------------------------------------------------------------------

# What is computed is tried on numbers of the sizes a terminal knows: minutes,
# kilometres, energy, power. What is refused is tried on every finite number,
# from the smallest there is to the largest.
A_MILLION = 1e6
MEASURE = st.floats(0.0, A_MILLION, allow_nan=False, allow_infinity=False)
POSITIVE = st.floats(1e-6, A_MILLION, allow_nan=False, allow_infinity=False)
# A battery holds whole kilowatt hours: below that a percent of it is too small
# to be told apart.
CAPACITY = st.floats(1.0, A_MILLION, allow_nan=False, allow_infinity=False)
# What has to be more than nothing because something ends after it begins: a
# time window, the hours of a charger.
LENGTH = st.floats(1e-6, A_MILLION, allow_nan=False, allow_infinity=False)
PERCENT = st.floats(0.0, 100.0, allow_nan=False, allow_infinity=False)
FINITE = st.floats(allow_nan=False, allow_infinity=False)
BELOW_ZERO = st.floats(max_value=0.0, exclude_max=True, allow_nan=False, allow_infinity=False)
AT_MOST_ZERO = st.floats(max_value=0.0, allow_nan=False, allow_infinity=False)
OUTSIDE_PERCENT = st.floats(
    max_value=0.0, exclude_max=True, allow_nan=False, allow_infinity=False
) | st.floats(min_value=100.0, exclude_min=True, allow_nan=False, allow_infinity=False)


def close(first: float, second: float) -> bool:
    """Equal to the twelfth digit, or to 1e-12: as far as a rounding may part them."""
    return math.isclose(first, second, rel_tol=1e-12, abs_tol=1e-12)


Entity = Task | Vehicle | Charger


def task_of(release: float, after: float, distance: float, travel: float, handling: float) -> Task:
    """A task from A to B, released at `release` and due after that, by more than nothing."""
    return Task(
        "T",
        Minutes(release),
        Minutes(release + after),
        2,
        "A",
        "B",
        LoadClass.STANDARD,
        Kilometres(distance),
        Minutes(travel),
        Minutes(handling),
        KilowattHoursPerKilometre(3.5),
        KilowattHours(4.0),
    )


def vehicle_of(capacity: float, socs: list[float], consumption: float) -> Vehicle:
    """A vehicle with the three SOCs of its rules in order: reserve, threshold, target."""
    reserve, threshold, target = sorted(socs)
    return Vehicle(
        "V",
        "A",
        Percent(50.0),
        KilowattHours(capacity),
        Percent(reserve),
        Percent(threshold),
        Percent(target),
        KilowattHoursPerKilometre(consumption),
    )


def charger_of(power: float, start: float, length: float) -> Charger:
    return Charger("C", "ST", "A", Kilowatts(power), Minutes(start), Minutes(start + length))


def state_of(vehicle: Vehicle, node: str, soc: float, free: float) -> VehicleState:
    return VehicleState(vehicle, node, Percent(soc), Minutes(free))


def window_of(start: float, length: float) -> Window:
    return Window(Minutes(start), Minutes(start + length))


TASKS = st.builds(task_of, MEASURE, LENGTH, MEASURE, MEASURE, MEASURE)
VEHICLES = st.builds(vehicle_of, POSITIVE, st.lists(PERCENT, min_size=3, max_size=3), MEASURE)
CHARGERS = st.builds(charger_of, POSITIVE, MEASURE, LENGTH)
STATES = st.builds(state_of, VEHICLES, st.sampled_from(("A", "B", "C")), PERCENT, MEASURE)
WINDOWS = st.builds(window_of, MEASURE, LENGTH)
NODES = ("A", "B", "C")
WAYS_BETWEEN = tuple((a, b) for a in NODES for b in NODES if a != b)


def roads(ways: list[tuple[float, float]]) -> TravelMatrix:
    """Every way between three nodes: a node to itself is nowhere, the rest is `ways`."""
    legs = [
        TravelLeg(node, node, Kilometres(0.0), Minutes(0.0), Kilometres(0.0), Minutes(0.0))
        for node in NODES
    ]
    legs += [
        TravelLeg(a, b, Kilometres(km), Minutes(long), Kilometres(km), Minutes(long))
        for (a, b), (km, long) in zip(WAYS_BETWEEN, ways, strict=True)
    ]
    return TravelMatrix(legs)


ROADS = st.lists(st.tuples(MEASURE, MEASURE), min_size=6, max_size=6).map(roads)
# Where the vehicle stands, where the task starts and where it ends: every case,
# the vehicle standing at the start of the task included.
PLACES = st.sampled_from([(a, b, c) for a in NODES for b in NODES for c in NODES if b != c])


# --- energy ----------------------------------------------------------------------------------


@given(capacity=CAPACITY, soc=PERCENT)
def test_an_amount_of_energy_is_the_same_told_in_kwh_and_in_percent_of_the_battery(
    capacity: float, soc: float
) -> None:
    energy = soc_to_kwh(Percent(soc), KilowattHours(capacity))

    assert close(kwh_to_soc(energy, KilowattHours(capacity)), soc)
    assert close(
        soc_to_kwh(kwh_to_soc(energy, KilowattHours(capacity)), KilowattHours(capacity)), energy
    )


@given(energy=MEASURE, power=POSITIVE, length=MEASURE)
def test_the_length_of_a_charge_and_the_energy_it_delivers_say_the_same_thing(
    energy: float, power: float, length: float
) -> None:
    minutes = charge_minutes(KilowattHours(energy), Kilowatts(power))
    delivered = charged_kwh(Kilowatts(power), Minutes(length))

    assert close(charged_kwh(Kilowatts(power), minutes), energy)
    assert close(charge_minutes(delivered, Kilowatts(power)), length)
    # An hour at a power delivers that power's worth.
    assert close(charged_kwh(Kilowatts(power), Minutes(60.0)), power)


@given(first=MEASURE, second=MEASURE, weak=POSITIVE, strong=POSITIVE)
def test_charging_takes_longer_for_more_energy_and_less_time_at_more_power(
    first: float, second: float, weak: float, strong: float
) -> None:
    less, more = sorted((first, second))
    lower, higher = sorted((weak, strong))

    assert charge_minutes(KilowattHours(less), Kilowatts(lower)) <= charge_minutes(
        KilowattHours(more), Kilowatts(lower)
    )
    assert charge_minutes(KilowattHours(more), Kilowatts(higher)) <= charge_minutes(
        KilowattHours(more), Kilowatts(lower)
    )


# --- the state of a vehicle ------------------------------------------------------------------


@given(vehicle=VEHICLES, soc=PERCENT, spent=MEASURE)
def test_a_vehicle_can_spend_exactly_what_leaves_it_its_reserve(
    vehicle: Vehicle, soc: float, spent: float
) -> None:
    state = state_of(vehicle, "A", soc, 0.0)
    energy = KilowattHours(spent)

    if state.can_use(energy) != (state.soc_after_using(energy) >= vehicle.reserve_soc_pct):
        # One is decided in kWh, the other in percent, and they part ways only
        # where the reserve is met to the last digit.
        gap = abs((state.soc_kwh - energy) - state.reserve_kwh)
        assert gap <= 1e-9 * vehicle.battery_capacity_kwh


@given(state=STATES, asked=PERCENT)
def test_the_energy_to_reach_a_charge_is_never_negative_and_gets_there(
    state: VehicleState, asked: float
) -> None:
    to_charge = state.energy_to_reach(Percent(asked))
    level = state.vehicle.soc_kwh_at(Percent(asked))
    # A vehicle is charged up to a level by naming the energy of that level.
    after = state.charged_to(level, free_at_min=state.available_from_min)

    assert to_charge >= 0.0
    assert after.available_from_min == state.available_from_min
    if asked <= state.soc_pct:
        # It is there already: nothing is charged, and nothing changes.
        assert to_charge == 0.0
        assert after.soc_pct == state.soc_pct
    else:
        # What has to be delivered lies between what the battery holds and the
        # level, to within a rounding.
        assert close(state.soc_kwh + to_charge, level)
        # A level so close to the present one that its energy is nothing to speak
        # of is reached without charging anything.
        assert close(after.soc_pct, asked)


# --- windows and chargers --------------------------------------------------------------------


@given(first=WINDOWS, second=WINDOWS)
def test_two_windows_overlap_whichever_is_asked_and_share_a_minute_when_they_do(
    first: Window, second: Window
) -> None:
    together = Minutes(max(first.start_min, second.start_min))

    assert first.overlaps(second) == second.overlaps(first)
    assert first.overlaps(second) == (first.contains(together) and second.contains(together))
    assert first.length_min > 0.0


@given(first=WINDOWS, second=WINDOWS, at=MEASURE)
def test_a_window_that_covers_another_holds_its_minutes_and_two_that_touch_do_not_overlap(
    first: Window, second: Window, at: float
) -> None:
    if first.covers(second):
        assert first.overlaps(second)
        assert first.contains(second.start_min)
        if second.contains(Minutes(at)):
            assert first.contains(Minutes(at))
    if second.start_min >= first.end_min or first.start_min >= second.end_min:
        assert not first.overlaps(second)


@given(charger=CHARGERS, energy=MEASURE, session=WINDOWS)
def test_a_charger_takes_the_time_its_power_takes_and_serves_what_lies_within_its_hours(
    charger: Charger, energy: float, session: Window
) -> None:
    assert close(
        charger.minutes_to_deliver(KilowattHours(energy)),
        charge_minutes(KilowattHours(energy), charger.power_kw),
    )
    # The hours of the charger are its window. A session is served when its first
    # minute is one of them and it is over by the minute the charger leaves, that
    # minute included.
    within = charger.window.contains(session.start_min) and (
        charger.window.contains(session.end_min) or charger.window.end_min == session.end_min
    )
    assert charger.can_serve(session) == within


# --- on the road -----------------------------------------------------------------------------


@given(free=MEASURE, release=MEASURE, way=MEASURE)
def test_a_vehicle_leaves_as_late_as_gets_it_there_by_the_release(
    free: float, release: float, way: float
) -> None:
    leaves = departure_for(Minutes(free), Minutes(release), Minutes(way))

    assert leaves >= free
    # There by the release, give or take the last digit of a subtraction and an addition.
    assert leaves + way >= release - 1e-9 * max(1.0, release)
    # And no later than it has to: as soon as it is free, or to arrive exactly on time.
    assert leaves == free or close(leaves + way, release)


@given(state=STATES, places=PLACES, ways=ROADS, task=TASKS)
def test_an_estimate_keeps_the_order_of_time_the_energy_and_the_reserve(
    state: VehicleState, places: tuple[str, str, str], ways: TravelMatrix, task: Task
) -> None:
    _, origin, destination = places
    going = replace(task, origin_node=origin, destination_node=destination)
    done = estimate(state, going, ways)
    empty = ways.empty(state.node_id, origin)

    assert done.departure_min >= state.available_from_min
    assert done.departure_min == departure_for(
        state.available_from_min, going.release_min, empty.travel_min
    )
    assert done.start_min == max(going.release_min, done.departure_min + empty.travel_min)
    assert close(done.finish_min, done.start_min + going.loaded_travel_min + going.handling_min)
    assert close(
        done.energy_kwh,
        KilowattHours(
            leg_energy_kwh(empty.distance_km, state.vehicle.empty_kwh_per_km) + going.energy_kwh
        ),
    )
    assert done.energy_kwh >= 0.0
    assert done.keeps_reserve == state.can_use(done.energy_kwh)
    assert done.soc_after_pct == state.soc_after_using(done.energy_kwh)
    assert done.on_time == (done.finish_min <= going.deadline_min)
    assert done.on_time == (done.tardiness_min == 0.0)
    # What a vehicle has to start with to keep its reserve is never below the reserve.
    assert done.soc_required_before_pct >= state.vehicle.reserve_soc_pct - 1e-9

    if 0.0 <= done.soc_after_pct <= 100.0:
        after = done.state_after()
        assert after.node_id == destination
        assert after.available_from_min == done.finish_min
        assert after.soc_pct == done.soc_after_pct
    else:
        # The battery could not have paid for it, and no vehicle is ever in such a state.
        with pytest.raises(InvariantBroken) as refused:
            done.state_after()
        assert refused.value.rule == "soc_range"


@given(state=STATES, to=st.sampled_from(NODES), ways=ROADS, holds=MEASURE | st.none())
def test_an_empty_trip_leaves_when_it_may_and_costs_the_way(
    state: VehicleState, to: str, ways: TravelMatrix, holds: float | None
) -> None:
    leaves_at = None if holds is None else Minutes(holds)
    if holds is not None and holds < state.available_from_min:
        # A vehicle cannot leave before it is free.
        with pytest.raises(DomainError):
            empty_trip(state, to, ways, leaves_at=leaves_at)
        return
    going = empty_trip(state, to, ways, leaves_at=leaves_at)
    way = ways.empty(state.node_id, to)

    assert going.departure_min == (state.available_from_min if leaves_at is None else leaves_at)
    assert close(going.arrival_min, going.departure_min + way.travel_min)
    assert close(going.energy_kwh, leg_energy_kwh(way.distance_km, state.vehicle.empty_kwh_per_km))
    assert going.keeps_reserve == state.can_use(going.energy_kwh)
    assert going.soc_after_pct == state.soc_after_using(going.energy_kwh)


# --- entities made of numbers ----------------------------------------------------------------

WELL_MADE: dict[type, st.SearchStrategy[Any]] = {
    Task: TASKS,
    Vehicle: VEHICLES,
    Charger: CHARGERS,
}

# For a field whose range is its own: the numbers outside it, and the rule that
# refuses them.
RANGES: dict[type, list[tuple[str, st.SearchStrategy[Any], str]]] = {
    Task: [
        ("release_min", BELOW_ZERO, "time_window"),
        ("loaded_distance_km", BELOW_ZERO, "measures_non_negative"),
        ("loaded_travel_min", BELOW_ZERO, "measures_non_negative"),
        ("handling_min", BELOW_ZERO, "measures_non_negative"),
        ("loaded_kwh_per_km", BELOW_ZERO, "measures_non_negative"),
        ("handling_energy_kwh", BELOW_ZERO, "measures_non_negative"),
        ("priority", st.integers(-5, 0) | st.integers(4, 9), "priority"),
    ],
    Vehicle: [
        ("battery_capacity_kwh", AT_MOST_ZERO, "capacity_positive"),
        ("initial_soc_pct", OUTSIDE_PERCENT, "soc_range"),
        ("reserve_soc_pct", OUTSIDE_PERCENT, "soc_range"),
        ("charge_threshold_pct", OUTSIDE_PERCENT, "soc_range"),
        ("charge_target_pct", OUTSIDE_PERCENT, "soc_range"),
        ("empty_kwh_per_km", BELOW_ZERO, "consumption_non_negative"),
    ],
    Charger: [
        ("power_kw", AT_MOST_ZERO, "power_positive"),
        ("available_from_min", BELOW_ZERO, "window"),
    ],
}

# For a field whose range depends on another: what to put in place of what, and
# the rule that refuses it.
RELATIVE: dict[type, list[tuple[dict[str, Callable[[Any], Any]], str]]] = {
    Task: [({"deadline_min": lambda task: task.release_min}, "time_window")],
    Vehicle: [
        (
            {
                "reserve_soc_pct": lambda vehicle: vehicle.charge_target_pct,
                "charge_target_pct": lambda vehicle: vehicle.reserve_soc_pct,
            },
            "soc_order",
        )
    ],
    Charger: [({"available_to_min": lambda charger: charger.available_from_min}, "window")],
}

KINDS = [Task, Vehicle, Charger]


@given(data=st.data())
def test_an_entity_made_of_numbers_anywhere_within_the_rules_is_accepted(
    data: st.DataObject,
) -> None:
    entity = data.draw(st.one_of(*WELL_MADE.values()), "entity")

    assert entity.name


@pytest.mark.parametrize("kind", KINDS)
@given(data=st.data())
def test_one_number_outside_its_range_is_refused_by_the_name_of_its_rule(
    data: st.DataObject, kind: type
) -> None:
    entity = data.draw(WELL_MADE[kind], "entity")
    field, outside, rule = data.draw(st.sampled_from(RANGES[kind]), "change")

    with pytest.raises(InvariantBroken) as refused:
        replace(entity, **{field: data.draw(outside)})

    assert refused.value.rule == rule
    assert refused.value.entity == entity.name


@pytest.mark.parametrize("kind", KINDS)
@given(data=st.data())
def test_a_number_that_crosses_another_is_refused_by_the_name_of_their_rule(
    data: st.DataObject, kind: type
) -> None:
    entity = data.draw(WELL_MADE[kind], "entity")
    changes, rule = data.draw(st.sampled_from(RELATIVE[kind]), "change")
    if kind is Vehicle:
        vehicle = entity
        assume(
            len({vehicle.reserve_soc_pct, vehicle.charge_threshold_pct, vehicle.charge_target_pct})
            > 1
        )

    with pytest.raises(InvariantBroken) as refused:
        replace(entity, **{field: other(entity) for field, other in changes.items()})

    assert refused.value.rule == rule


# --- the kernel against the database ---------------------------------------------------------

TABLES: dict[str, Any] = Base.metadata.tables
# The tables the kernel has an entity for, and the file of the data set that holds their rows.
FILES = {"task": "tasks", "vehicle": "vehicles", "charger": "chargers"}
KINDS_WITH_A_TABLE = ("task", "vehicle", "charger")
# A station for the chargers of a scenario, which the data set has no file for.
STATION = "-ST"

# Where a CHECK of the database does not stop a number that is not a number.
# PostgreSQL ranks NaN above every number. So "0 or more" holds for it, and so
# does "later than" when NaN is the later one; "between 0 and 100" does not,
# nor "later than" when NaN is the earlier one. The kernel refuses it everywhere.
NOT_STOPPED_BY_THE_DATABASE = {
    ("task", "deadline_min"),
    ("task", "loaded_distance_km"),
    ("task", "loaded_travel_min"),
    ("task", "handling_min"),
    ("task", "loaded_kwh_per_km"),
    ("task", "handling_energy_kwh"),
    ("vehicle", "battery_capacity_kwh"),
    ("vehicle", "empty_kwh_per_km"),
    ("charger", "power_kw"),
    ("charger", "available_to_min"),
}


def measured(table: str) -> tuple[str, ...]:
    """The columns of `table` that hold a measurement."""
    return tuple(column.name for column in TABLES[table].columns if isinstance(column.type, Double))


def as_written(table: str, row: Mapping[str, str]) -> dict[str, Any]:
    """What `row` says of the columns of `table`, its numbers as numbers."""
    values: dict[str, Any] = {}
    for column in TABLES[table].columns:
        if column.name not in row:
            continue
        value = row[column.name]
        values[column.name] = (
            float(value)
            if isinstance(column.type, Double)
            else int(value)
            if isinstance(column.type, Integer)
            else value
        )
    return values


def entity_of(scenario: Scenario, table: str, identifier: str) -> Entity:
    """The entity the kernel made of a row of the data set, by its table and its id."""
    return getattr(scenario, f"{table}s")[identifier]


def what_the_kernel_says(entity: Entity, field: str, value: float) -> str | None:
    """The rule the kernel names when `entity` is made with `value` in `field`.

    Nothing when the kernel takes it.
    """
    try:
        replace(entity, **{field: value})
    except InvariantBroken as refused:
        return refused.rule
    return None


def what_the_database_says(
    db: Connection, table: str, written: Mapping[str, Any]
) -> tuple[str | None, set[str]]:
    """What the database says of a row, in a savepoint that is undone afterwards.

    The constraint it names when it refuses the row, nothing when it takes it;
    and every CHECK the row breaks.
    """
    broken_here = checks_broken(db, table, written)
    with undone(db):
        try:
            db.execute(insert(TABLES[table]).values(written))
        except IntegrityError as error:
            return broken(error), broken_here
    return None, broken_here


@contextmanager
def undone(connection: Connection) -> Iterator[None]:
    """Work in a savepoint that is undone at the end, whether the work held or failed."""
    savepoint = connection.begin_nested()
    try:
        yield
    finally:
        savepoint.rollback()


@pytest.fixture
def scenarios_written() -> set[str]:
    """The scenarios whose rows have been written, so that each is written once."""
    return set()


def put_scenario(
    db: Connection, tables: Mapping[str, list[dict[str, str]]], written: set[str], scenario_id: str
) -> None:
    """Write what a row of a scenario refers to: the scenario, its nodes, a station."""
    if scenario_id in written:
        return
    header = next(row for row in tables["scenarios"] if row["scenario_id"] == scenario_id)
    nodes = [row for row in tables["nodes"] if row["scenario_id"] == scenario_id]
    db.execute(
        insert(TABLES["scenario"]).values(
            as_written("scenario", header) | {"source_kind": "dataset", "pack_hash": None}
        )
    )
    db.execute(insert(TABLES["network_node"]), [as_written("network_node", row) for row in nodes])
    db.execute(
        insert(TABLES["charging_station"]).values(
            station_id=scenario_id + STATION,
            scenario_id=scenario_id,
            node_id=nodes[0]["node_id"],
            max_power_kw=120.0,
        )
    )
    written.add(scenario_id)


def row_to_write(table: str, row: Mapping[str, str], field: str, value: float) -> dict[str, Any]:
    """The row of the data set with `value` in `field`, ready for the database."""
    written = as_written(table, row) | {field: value}
    if table == "charger":
        written["station_id"] = row["scenario_id"] + STATION
    return written


# Every example shares the connection of the fixture: what one writes is undone
# before the next, or stays on purpose, for the scenarios the rows belong to.
AGAINST_THE_DATABASE = settings(suppress_health_check=[HealthCheck.function_scoped_fixture])


@given(data=st.data())
@AGAINST_THE_DATABASE
def test_the_kernel_and_the_database_refuse_the_same_rows_and_name_the_same_rule(
    data: st.DataObject,
    db: Connection,
    tables: dict[str, list[dict[str, str]]],
    scenario_of: Callable[[str], Scenario],
    scenarios_written: set[str],
) -> None:
    table = data.draw(st.sampled_from(KINDS_WITH_A_TABLE), "table")
    row = data.draw(st.sampled_from(tables[FILES[table]]), "row")
    field = data.draw(st.sampled_from(measured(table)), "field")
    value = data.draw(FINITE, "value")
    scenario_id = row["scenario_id"]
    said = f"{table} {row[f'{table}_id']}: {field} = {value}"
    put_scenario(db, tables, scenarios_written, scenario_id)

    kernel = what_the_kernel_says(
        entity_of(scenario_of(scenario_id), table, row[f"{table}_id"]), field, value
    )
    database, broken_here = what_the_database_says(
        db, table, row_to_write(table, row, field, value)
    )

    assert (kernel is None) == (database is None), said
    if kernel is not None:
        # The rule of the kernel is the constraint of the table under the same
        # name, and what the database names is a constraint the row breaks.
        assert f"ck_{table}_{kernel}" in broken_here, said
        assert database in broken_here, said


@pytest.mark.parametrize(
    ("table", "field"),
    sorted((table, field) for table in KINDS_WITH_A_TABLE for field in measured(table)),
)
def test_a_number_that_is_not_a_number_is_stopped_by_the_kernel_and_only_sometimes_by_the_database(
    db: Connection,
    tables: dict[str, list[dict[str, str]]],
    scenario_of: Callable[[str], Scenario],
    scenarios_written: set[str],
    table: str,
    field: str,
) -> None:
    scenario_id = SCENARIO_IDS[0]
    row = next(r for r in tables[FILES[table]] if r["scenario_id"] == scenario_id)
    entity = entity_of(scenario_of(scenario_id), table, row[f"{table}_id"])
    put_scenario(db, tables, scenarios_written, scenario_id)

    refused = what_the_kernel_says(entity, field, math.nan)
    # It is refused as a negative number is, by the same rule.
    assert refused is not None
    assert refused == what_the_kernel_says(entity, field, -1.0)

    database, broken_here = what_the_database_says(
        db, table, row_to_write(table, row, field, math.nan)
    )
    assert database is None or database in broken_here
    assert (database is None) == ((table, field) in NOT_STOPPED_BY_THE_DATABASE)
