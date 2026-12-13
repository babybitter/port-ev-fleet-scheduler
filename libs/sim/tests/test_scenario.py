"""The scenario as the simulation sees it: what a run is given besides the entities of the
domain, and how all of it is read from the scenario contract.

The contract is where the API and the worker meet. If the kernel read a field
other than the one the contract names, a run would be made on something else
than what was asked for. So the loading is held to the example of the contract
field by field, and to all thirty scenarios of the data set.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from enum import Enum
from pathlib import Path
from typing import Any, cast

import pytest

from portev.domain import (
    EdgeDirection,
    InvariantBroken,
    KilowattHours,
    KilowattHoursPerKilometre,
    Kilowatts,
    LoadClass,
    LoadRegime,
    Minutes,
    Percent,
    Scenario,
    Window,
    ZoneType,
)
from portev.sim import (
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    FaultType,
    QualityCase,
    Severity,
    SimScenario,
    TariffPeriod,
    TariffType,
    load_scenario,
)
from portev.sim.scenario import RECORD_OF_FAULT, UNIT_OF_DISTURBANCE
from tests.support.broken import MISSING, break_at
from tests.support.broken import Path as Where
from tests.support.scenarios import SCENARIO_IDS, build_scenario, contract_of

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "contracts" / "examples" / "scenario.v1.json"

FLAT = TariffPeriod(Window(Minutes(0.0), Minutes(240.0)), 0.62, TariffType.FLAT)
PEAK = TariffPeriod(Window(Minutes(240.0), Minutes(480.0)), 1.18, TariffType.PEAK)


def the_example() -> dict[str, Any]:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def the_example_where(path: Where, value: object) -> dict[str, Any]:
    """The example of the contract with one thing changed in it."""
    data = the_example()
    break_at(data, path, value)
    return data


def just(domain: Scenario) -> SimScenario:
    """A domain scenario on its own: no tariff, nothing scheduled to go wrong, nothing planted."""
    return SimScenario(domain, None, (), (), ())


def an_outage(target: str = "S003-C01") -> Disturbance:
    return Disturbance(
        "S003-D01",
        DisturbanceType.CHARGER_OUTAGE,
        Minutes(121.051),
        Minutes(64.932),
        target,
        1.0,
        DisturbanceUnit.CHARGER_COUNT,
    )


def a_quality_case(
    fault: FaultType = FaultType.MISSING_SOC,
    entity_type: str = "vehicle",
    entity_id: str = "S003-V02",
) -> QualityCase:
    return QualityCase(
        "S003-Q101",
        fault,
        entity_type,
        entity_id,
        "initial_soc_pct",
        None,
        "set the vehicle aside; never read a missing value as zero",
        Severity.HIGH,
    )


# --- what a run is given besides the entities ------------------------------------------------


def test_a_tariff_period_is_checked_as_the_database_keeps_it() -> None:
    period = TariffPeriod(Window(Minutes(0.0), Minutes(240.0)), 0.62, TariffType.FLAT)

    assert (period.start_min, period.end_min, period.price_per_kwh) == (0.0, 240.0, 0.62)
    assert period.name == "tariff period 0.0-240.0"

    with pytest.raises(InvariantBroken) as caught:
        TariffPeriod(Window(Minutes(0.0), Minutes(240.0)), -0.1, TariffType.FLAT)
    assert caught.value.rule == "price_non_negative"
    assert "tariff period 0.0-240.0" in str(caught.value)

    with pytest.raises(InvariantBroken) as caught:
        TariffPeriod(Window(Minutes(240.0), Minutes(120.0)), 0.62, TariffType.FLAT)
    assert caught.value.rule == "window"


def outages() -> dict[str, tuple[Callable[[], Disturbance], str, str]]:
    def made(**changes: Any) -> Disturbance:
        fields: dict[str, Any] = {
            "event_id": "S003-D01",
            "event_type": DisturbanceType.CHARGER_OUTAGE,
            "start_min": Minutes(121.051),
            "duration_min": Minutes(64.932),
            "target_id": "S003-C01",
            "magnitude": 1.0,
            "unit": DisturbanceUnit.CHARGER_COUNT,
        }
        return Disturbance(**(fields | changes))

    # What is made, the rule it breaks, and what is said of it: how the
    # disturbance is named, the rule, and the detail.
    named = "disturbance S003-D01"
    return {
        "no identifier": (
            lambda: made(event_id=""),
            "id_not_blank",
            "disturbance  breaks id_not_blank: event_id is blank",
        ),
        "it starts before the shift": (
            lambda: made(start_min=Minutes(-1.0)),
            "times_non_negative",
            f"{named} breaks times_non_negative: it starts at -1.0 and lasts 64.932;"
            " both are 0 or more",
        ),
        "it lasts less than nothing": (
            lambda: made(duration_min=Minutes(-1.0)),
            "times_non_negative",
            f"{named} breaks times_non_negative: it starts at 121.051 and lasts -1.0;"
            " both are 0 or more",
        ),
        "it is of no size": (
            lambda: made(magnitude=0.0),
            "magnitude_positive",
            f"{named} breaks magnitude_positive: magnitude is 0.0; it has to be more than 0",
        ),
        "its size is not a number": (
            lambda: made(magnitude=float("nan")),
            "magnitude_positive",
            f"{named} breaks magnitude_positive: magnitude is nan; it has to be more than 0",
        ),
        "it comes in another unit": (
            lambda: made(unit=DisturbanceUnit.ADDITIONAL_TASKS),
            "event_type_and_unit",
            f"{named} breaks event_type_and_unit: a charger_outage comes in charger_count"
            " and not in additional_tasks",
        ),
    }


@pytest.mark.parametrize("what", sorted(outages()))
def test_a_disturbance_is_refused_by_the_name_of_the_rule_it_breaks(what: str) -> None:
    make, rule, said = outages()[what]

    with pytest.raises(InvariantBroken) as caught:
        make()

    assert caught.value.rule == rule
    assert str(caught.value) == said


def test_a_disturbance_tells_when_it_ends_and_may_name_no_one() -> None:
    outage = Disturbance(
        "S003-D03",
        DisturbanceType.TRAVEL_TIME_SURGE,
        Minutes(5.0),
        Minutes(0.0),
        "",
        1.25,
        DisturbanceUnit.TRAVEL_TIME_MULTIPLIER,
    )

    assert outage.end_min == 5.0 and outage.target_id == ""
    assert an_outage().end_min == pytest.approx(185.983)


def a_case(**changes: Any) -> QualityCase:
    fields: dict[str, Any] = {
        "case_id": "S003-Q101",
        "fault_type": FaultType.MISSING_SOC,
        "entity_type": "vehicle",
        "entity_id": "S003-V02",
        "field_name": "initial_soc_pct",
        "injected_value": None,
        "expected_handling": "set the vehicle aside; never read a missing value as zero",
        "severity": Severity.HIGH,
    }
    return QualityCase(**(fields | changes))


CASES: dict[str, tuple[Callable[[], QualityCase], str, str]] = {
    "no identifier": (
        lambda: a_case(case_id=""),
        "id_not_blank",
        "quality case  breaks id_not_blank: case_id is blank",
    ),
    "no record to be planted on": (
        lambda: a_case(entity_id=""),
        "id_not_blank",
        "quality case S003-Q101 breaks id_not_blank: entity_id is blank",
    ),
    "an outlier on a charger": (
        lambda: a_case(fault_type=FaultType.SOC_OUTLIER, entity_type="charger"),
        "fault_type_and_entity_type",
        "quality case S003-Q101 breaks fault_type_and_entity_type:"
        " a soc_outlier is planted on a vehicle"
        " and not on a charger",
    ),
    "a duplicate on a vehicle": (
        lambda: a_case(fault_type=FaultType.DUPLICATE_TASK, entity_type="vehicle"),
        "fault_type_and_entity_type",
        "quality case S003-Q101 breaks fault_type_and_entity_type:"
        " a duplicate_task is planted on a task"
        " and not on a vehicle",
    ),
    "nothing said of what is expected": (
        lambda: a_case(expected_handling=" "),
        "expected_handling_not_blank",
        "quality case S003-Q101 breaks expected_handling_not_blank: expected_handling is blank",
    ),
}


@pytest.mark.parametrize("what", sorted(CASES))
def test_a_quality_case_is_refused_by_the_name_of_the_rule_it_breaks(what: str) -> None:
    make, rule, said = CASES[what]

    with pytest.raises(InvariantBroken) as caught:
        make()

    assert caught.value.rule == rule
    assert str(caught.value) == said


def test_a_quality_case_keeps_what_was_planted() -> None:
    case = a_quality_case()

    assert case.name == "quality case S003-Q101"
    assert case.field_name == "initial_soc_pct" and case.injected_value is None
    assert case.severity is Severity.HIGH


def a_sim_scenario(
    domain: Scenario, profile: str | None, tariff: Any, disturbances: Any, cases: Any
) -> SimScenario:
    """A simulation scenario from what is given as it is given.

    The lists are given as lists on purpose: what is given in any shape is kept
    as a tuple.
    """
    return SimScenario(domain, profile, tariff, disturbances, cases)


def test_a_scenario_takes_what_it_is_given_as_it_is(scenario_of: Callable[[str], Scenario]) -> None:
    outage = an_outage()
    case = a_quality_case()

    sim = a_sim_scenario(scenario_of("S003"), "waves", [FLAT], [outage], [case])

    assert sim.release_profile == "waves"
    assert sim.tariff == (FLAT,)
    assert sim.disturbances == (outage,)
    assert sim.quality_cases == (case,)


def test_what_the_simulation_scenario_tells_of_itself_is_what_the_domain_scenario_tells(
    scenario_of: Callable[[str], Scenario],
) -> None:
    domain = scenario_of("S003")

    sim = just(domain)

    assert sim.scenario_id == domain.scenario_id == "S003"
    assert sim.seed == domain.seed == 20261212
    assert sim.load_regime is domain.load_regime
    assert sim.shift_length_min == domain.shift_length_min == 480.0
    assert sim.generation_version == domain.generation_version
    assert sim.shift == domain.shift
    for name in ("nodes", "edges", "tasks", "vehicles", "stations", "chargers"):
        assert getattr(sim, name) is getattr(domain, name)
    assert sim.travel is domain.travel


def test_two_disturbances_or_two_cases_do_not_share_an_identifier(
    scenario_of: Callable[[str], Scenario],
) -> None:
    with pytest.raises(InvariantBroken) as caught:
        SimScenario(scenario_of("S003"), None, (), (an_outage(), an_outage()), ())
    assert caught.value.rule == "primary-key"
    assert "two disturbances" in str(caught.value)

    with pytest.raises(InvariantBroken) as caught:
        SimScenario(scenario_of("S003"), None, (), (), (a_quality_case(), a_quality_case()))
    assert caught.value.rule == "primary-key"
    assert "two quality cases" in str(caught.value)


NAMING_NOTHING: dict[str, tuple[Callable[[], Any], str]] = {
    "an outage of a charger that is not there": (
        lambda: an_outage("S003-C09"),
        "disturbance S003-D01 is out for S003-C09",
    ),
    "a delay of a vehicle that is not there": (
        lambda: Disturbance(
            "S003-D04",
            DisturbanceType.VEHICLE_DELAY,
            Minutes(5.0),
            Minutes(5.0),
            "S003-V99",
            10.0,
            DisturbanceUnit.VEHICLE_UNAVAILABLE,
        ),
        "disturbance S003-D04 is out for S003-V99",
    ),
    "a fault on a vehicle that is not there": (
        lambda: a_quality_case(entity_id="S003-V99"),
        "quality case S003-Q101 is planted on S003-V99",
    ),
    "a duplicate of a task that is not there": (
        lambda: a_quality_case(FaultType.DUPLICATE_TASK, "task", "S003-T99"),
        "quality case S003-Q101 is planted on S003-T99",
    ),
    "a stale charger that is not there": (
        lambda: a_quality_case(FaultType.STALE_CHARGER_STATUS, "charger", "S003-C99"),
        "quality case S003-Q101 is planted on S003-C99",
    ),
}


@pytest.mark.parametrize("what", sorted(NAMING_NOTHING))
def test_what_names_something_that_is_not_in_the_scenario_is_refused(
    scenario_of: Callable[[str], Scenario], what: str
) -> None:
    make, said = NAMING_NOTHING[what]
    thing = make()

    with pytest.raises(InvariantBroken) as caught:
        disturbances: tuple[Disturbance, ...] = (thing,) if isinstance(thing, Disturbance) else ()
        cases: tuple[QualityCase, ...] = () if isinstance(thing, Disturbance) else (thing,)
        SimScenario(scenario_of("S003"), None, (), disturbances, cases)

    assert caught.value.rule == "reference"
    assert said in str(caught.value)


def test_a_disturbance_out_for_the_whole_scenario_names_nothing_that_has_to_be_there(
    scenario_of: Callable[[str], Scenario],
) -> None:
    surge = Disturbance(
        "S003-D02",
        DisturbanceType.URGENT_TASK_SURGE,
        Minutes(158.205),
        Minutes(25.0),
        "task_arrival_stream",
        5.0,
        DisturbanceUnit.ADDITIONAL_TASKS,
    )
    slow = Disturbance(
        "S003-D03",
        DisturbanceType.TRAVEL_TIME_SURGE,
        Minutes(200.0),
        Minutes(20.0),
        "all_edges",
        1.2,
        DisturbanceUnit.TRAVEL_TIME_MULTIPLIER,
    )

    sim = SimScenario(scenario_of("S003"), None, (), (surge, slow), ())

    assert sim.disturbances == (surge, slow)


# --- read from the scenario contract ---------------------------------------------------------


def test_the_example_of_the_contract_is_read_field_by_field() -> None:
    sim = load_scenario(the_example())

    assert sim.scenario_id == "EX01" and sim.seed == 20261210
    assert sim.load_regime == "normal" and sim.release_profile is None
    assert sim.shift_length_min == 480.0 and sim.generation_version == "1.0.0"

    assert sorted(sim.nodes) == ["N00", "N01"]
    node = sim.nodes["N01"]
    assert (node.grid_row, node.grid_col, node.x_km, node.y_km, node.zone_type) == (
        0,
        1,
        0.6845,
        0.0,
        "transfer",
    )
    edge = sim.edges["EX01-E01"]
    assert (edge.from_node, edge.to_node) == ("N00", "N01")
    assert (edge.distance_km, edge.travel_min_empty, edge.traffic_factor) == (0.6845, 2.804, 1.0842)
    assert edge.direction == "bidirectional"
    assert len(sim.travel) == 4
    empty = sim.travel.empty("N00", "N01")
    loaded = sim.travel.loaded("N00", "N01")
    assert (empty.distance_km, empty.travel_min) == (0.6845, 2.804)
    assert (loaded.distance_km, loaded.travel_min) == (1.8262, 9.18)

    task = sim.tasks["EX01-T001"]
    assert (task.release_min, task.deadline_min, task.priority) == (0.374, 36.201, 1)
    assert (task.origin_node, task.destination_node, task.load_class) == ("N00", "N01", "standard")
    assert (task.loaded_distance_km, task.loaded_travel_min, task.handling_min) == (
        1.8262,
        9.18,
        17.937,
    )
    assert task.loaded_kwh_per_km == KilowattHoursPerKilometre(3.3053)
    assert task.handling_energy_kwh == KilowattHours(4.459)

    vehicle = sim.vehicles["EX01-V01"]
    assert (vehicle.vehicle_id, vehicle.initial_node) == ("EX01-V01", "N00")
    assert vehicle.initial_soc_pct == Percent(33.111)
    assert vehicle.battery_capacity_kwh == KilowattHours(130.663)
    assert (vehicle.reserve_soc_pct, vehicle.charge_threshold_pct, vehicle.charge_target_pct) == (
        Percent(15.0),
        Percent(35.0),
        Percent(80.0),
    )
    assert vehicle.empty_kwh_per_km == KilowattHoursPerKilometre(2.1258)

    station = sim.stations["EX01-ST01"]
    assert (station.node_id, station.max_power_kw) == ("N00", Kilowatts(120.0))
    charger = sim.chargers["EX01-C01"]
    assert (charger.station_id, charger.node_id, charger.power_kw) == (
        "EX01-ST01",
        "N00",
        Kilowatts(60.0),
    )
    assert (charger.available_from_min, charger.available_to_min) == (0.0, 480.0)

    assert sim.tariff == (FLAT, PEAK)
    (disturbance,) = sim.disturbances
    assert (disturbance.event_id, disturbance.event_type, disturbance.unit) == (
        "EX01-D01",
        "charger_outage",
        "charger_count",
    )
    assert (disturbance.start_min, disturbance.duration_min) == (121.051, 64.932)
    assert (disturbance.target_id, disturbance.magnitude) == ("EX01-C01", 1.0)
    (case,) = sim.quality_cases
    assert (case.case_id, case.fault_type, case.entity_type, case.entity_id) == (
        "EX01-Q101",
        "missing_soc",
        "vehicle",
        "EX01-V01",
    )
    assert (case.field_name, case.injected_value, case.severity) == (
        "initial_soc_pct",
        None,
        "high",
    )
    assert case.expected_handling == "reject candidate or use safe fallback; never coerce to zero"


@pytest.mark.parametrize("scenario_id", SCENARIO_IDS)
def test_every_scenario_of_the_data_set_is_read_as_it_is(
    scenario_id: str,
    tables: Mapping[str, list[dict[str, str]]],
    scenario_of: Callable[[str], Scenario],
) -> None:
    """What the contract carries is what the files of the data set say, entity for entity."""
    sim = load_scenario(contract_of(scenario_id, tables))
    domain = build_scenario(scenario_id, tables)

    assert sim.scenario_id == scenario_id and sim.seed == domain.seed
    assert sim.load_regime == domain.load_regime
    assert sim.shift_length_min == domain.shift_length_min
    for name in ("nodes", "edges", "tasks", "vehicles", "stations", "chargers"):
        assert dict(getattr(sim, name)) == dict(getattr(domain, name))
    assert list(sim.travel) == list(domain.travel)

    rows = [row for row in tables["scenario_events"] if row["scenario_id"] == scenario_id]
    assert len(sim.disturbances) == len(rows) == 4
    for disturbance, row in zip(sim.disturbances, rows, strict=True):
        assert disturbance.event_id == row["event_id"]
        assert disturbance.event_type == row["event_type"] and disturbance.unit == row["unit"]
        assert disturbance.start_min == float(row["start_min"])
        assert disturbance.duration_min == float(row["duration_min"])
        assert disturbance.target_id == row["target_id"]
        assert disturbance.magnitude == float(row["magnitude"])

    rows = [row for row in tables["data_quality_cases"] if row["scenario_id"] == scenario_id]
    assert len(sim.quality_cases) == len(rows) == 16
    for case, row in zip(sim.quality_cases, rows, strict=True):
        assert (case.case_id, case.fault_type, case.entity_type) == (
            row["case_id"],
            row["fault_type"],
            row["entity_type"],
        )
        assert case.entity_id == row["entity_id"]
        assert case.field_name == (row["field_name"] or None)
        assert case.injected_value == (row["injected_value"] or None)
        assert case.expected_handling == row["expected_handling"]
        assert case.severity == row["severity"]


def test_the_data_set_brings_no_tariff_and_says_how_its_tasks_are_released(
    tables: Mapping[str, list[dict[str, str]]],
) -> None:
    sim = load_scenario(contract_of("S001", tables))

    assert sim.tariff == ()
    assert sim.release_profile is not None and "normal" in sim.release_profile


# --- what is not of the shape the contract has ------------------------------------------------

# Every field the loader reads: by the kind of value it has to be, and where
# one of it lies in the example of the contract.
WHOLE_NUMBERS = ("seed", "grid_row", "grid_col", "priority")
NUMBERS = (
    "shift_length_min",
    "x_km",
    "y_km",
    "distance_km",
    "travel_min_empty",
    "traffic_factor",
    "empty_distance_km",
    "empty_travel_min",
    "loaded_distance_km",
    "loaded_travel_min",
    "release_min",
    "deadline_min",
    "loaded_kwh_per_km",
    "handling_min",
    "handling_energy_kwh",
    "initial_soc_pct",
    "battery_capacity_kwh",
    "reserve_soc_pct",
    "charge_threshold_pct",
    "charge_target_pct",
    "empty_kwh_per_km",
    "max_power_kw",
    "power_kw",
    "available_from_min",
    "available_to_min",
    "start_min",
    "end_min",
    "price_per_kwh",
    "duration_min",
    "magnitude",
)
TEXTS = (
    "scenario_id",
    "generation_version",
    "node_id",
    "edge_id",
    "from_node",
    "to_node",
    "task_id",
    "origin_node",
    "destination_node",
    "vehicle_id",
    "initial_node",
    "station_id",
    "charger_id",
    "event_id",
    "case_id",
    "entity_type",
    "entity_id",
    "expected_handling",
)
TEXT_OR_NOTHING = ("release_profile", "field_name", "injected_value")
MAY_BE_EMPTY = "target_id"
ENUMS = (
    "load_regime",
    "zone_type",
    "direction",
    "load_class",
    "period_type",
    "event_type",
    "unit",
    "fault_type",
    "severity",
)
ARRAYS = (
    "nodes",
    "edges",
    "travel_matrix",
    "tasks",
    "vehicles",
    "stations",
    "chargers",
    "tariff",
    "disturbances",
    "quality_cases",
)
WHERE: dict[str, Where] = {
    "scenario_id": ("scenario_id",),
    "seed": ("seed",),
    "load_regime": ("load_regime",),
    "shift_length_min": ("shift_length_min",),
    "release_profile": ("release_profile",),
    "generation_version": ("generation_version",),
    "node_id": ("nodes", 0, "node_id"),
    "grid_row": ("nodes", 0, "grid_row"),
    "grid_col": ("nodes", 0, "grid_col"),
    "x_km": ("nodes", 0, "x_km"),
    "y_km": ("nodes", 0, "y_km"),
    "zone_type": ("nodes", 0, "zone_type"),
    "edge_id": ("edges", 0, "edge_id"),
    "from_node": ("edges", 0, "from_node"),
    "to_node": ("edges", 0, "to_node"),
    "distance_km": ("edges", 0, "distance_km"),
    "travel_min_empty": ("edges", 0, "travel_min_empty"),
    "traffic_factor": ("edges", 0, "traffic_factor"),
    "direction": ("edges", 0, "direction"),
    "empty_distance_km": ("travel_matrix", 0, "empty_distance_km"),
    "empty_travel_min": ("travel_matrix", 0, "empty_travel_min"),
    "loaded_distance_km": ("travel_matrix", 0, "loaded_distance_km"),
    "loaded_travel_min": ("travel_matrix", 0, "loaded_travel_min"),
    "task_id": ("tasks", 0, "task_id"),
    "release_min": ("tasks", 0, "release_min"),
    "deadline_min": ("tasks", 0, "deadline_min"),
    "priority": ("tasks", 0, "priority"),
    "origin_node": ("tasks", 0, "origin_node"),
    "destination_node": ("tasks", 0, "destination_node"),
    "load_class": ("tasks", 0, "load_class"),
    "loaded_kwh_per_km": ("tasks", 0, "loaded_kwh_per_km"),
    "handling_min": ("tasks", 0, "handling_min"),
    "handling_energy_kwh": ("tasks", 0, "handling_energy_kwh"),
    "vehicle_id": ("vehicles", 0, "vehicle_id"),
    "initial_node": ("vehicles", 0, "initial_node"),
    "initial_soc_pct": ("vehicles", 0, "initial_soc_pct"),
    "battery_capacity_kwh": ("vehicles", 0, "battery_capacity_kwh"),
    "reserve_soc_pct": ("vehicles", 0, "reserve_soc_pct"),
    "charge_threshold_pct": ("vehicles", 0, "charge_threshold_pct"),
    "charge_target_pct": ("vehicles", 0, "charge_target_pct"),
    "empty_kwh_per_km": ("vehicles", 0, "empty_kwh_per_km"),
    "station_id": ("stations", 0, "station_id"),
    "max_power_kw": ("stations", 0, "max_power_kw"),
    "charger_id": ("chargers", 0, "charger_id"),
    "power_kw": ("chargers", 0, "power_kw"),
    "available_from_min": ("chargers", 0, "available_from_min"),
    "available_to_min": ("chargers", 0, "available_to_min"),
    "price_per_kwh": ("tariff", 0, "price_per_kwh"),
    "period_type": ("tariff", 0, "period_type"),
    "start_min": ("tariff", 0, "start_min"),
    "end_min": ("tariff", 0, "end_min"),
    "event_id": ("disturbances", 0, "event_id"),
    "event_type": ("disturbances", 0, "event_type"),
    "duration_min": ("disturbances", 0, "duration_min"),
    "target_id": ("disturbances", 0, "target_id"),
    "magnitude": ("disturbances", 0, "magnitude"),
    "unit": ("disturbances", 0, "unit"),
    "case_id": ("quality_cases", 0, "case_id"),
    "fault_type": ("quality_cases", 0, "fault_type"),
    "entity_type": ("quality_cases", 0, "entity_type"),
    "entity_id": ("quality_cases", 0, "entity_id"),
    "field_name": ("quality_cases", 0, "field_name"),
    "injected_value": ("quality_cases", 0, "injected_value"),
    "expected_handling": ("quality_cases", 0, "expected_handling"),
    "severity": ("quality_cases", 0, "severity"),
}
KINDS: dict[str, type[Enum]] = {
    "load_regime": LoadRegime,
    "zone_type": ZoneType,
    "direction": EdgeDirection,
    "load_class": LoadClass,
    "period_type": TariffType,
    "event_type": DisturbanceType,
    "unit": DisturbanceUnit,
    "fault_type": FaultType,
    "severity": Severity,
}
TYPE_OF_UNIT = {unit: kind for kind, unit in UNIT_OF_DISTURBANCE.items()}
# What a disturbance of each type is out for in the example, and a record of each kind.
TARGET_OF: dict[DisturbanceType, str] = {
    DisturbanceType.CHARGER_OUTAGE: "EX01-C01",
    DisturbanceType.TRAVEL_TIME_SURGE: "",
    DisturbanceType.URGENT_TASK_SURGE: "",
    DisturbanceType.VEHICLE_DELAY: "EX01-V01",
}
ONE_OF: dict[str, str] = {"task": "EX01-T001", "vehicle": "EX01-V01", "charger": "EX01-C01"}


def refused(data: Mapping[str, object], said: str) -> None:
    """The loader says of the data exactly `said`, and nothing else."""
    with pytest.raises(ValueError) as caught:
        load_scenario(data)

    assert str(caught.value) == said


def test_every_field_the_loader_reads_is_sorted_below_by_the_kind_of_value_it_is() -> None:
    """A field added to the loader and not to these lists would be read without being looked at."""
    source = (ROOT / "libs" / "sim" / "src" / "portev" / "sim" / "loading.py").read_text(
        encoding="utf-8"
    )
    named = set(re.findall(r'_need\(\w+, "([a-z_]+)"\)', source)) | set(
        re.findall(r'_rows\(data, "([a-z_]+)"\)', source)
    )
    by_kind = (
        set(WHOLE_NUMBERS)
        | set(NUMBERS)
        | set(TEXTS)
        | set(TEXT_OR_NOTHING)
        | set(ENUMS)
        | {MAY_BE_EMPTY}
    )

    assert named == set(WHERE) | set(ARRAYS), named ^ (set(WHERE) | set(ARRAYS))
    assert set(WHERE) == by_kind, set(WHERE) ^ by_kind


@pytest.mark.parametrize("field", sorted(WHERE))
def test_a_field_the_contract_always_has_cannot_be_missing(field: str) -> None:
    refused(
        the_example_where(WHERE[field], MISSING),
        f"{field} of a record of the scenario is missing",
    )


@pytest.mark.parametrize("name", ARRAYS)
def test_a_list_of_records_that_is_not_there_is_refused(name: str) -> None:
    refused(
        the_example_where((name,), MISSING),
        f"{name} of the scenario is None; it has to be an array",
    )


@pytest.mark.parametrize("name", ARRAYS)
def test_a_list_of_records_has_to_be_an_array(name: str) -> None:
    refused(
        the_example_where((name,), {}), f"{name} of the scenario is {{}}; it has to be an array"
    )


@pytest.mark.parametrize("name", ARRAYS)
def test_every_record_of_a_list_has_to_be_an_object(name: str) -> None:
    refused(
        the_example_where((name,), [1]),
        f"{name}[0] of the scenario is 1; it has to be an object",
    )


@pytest.mark.parametrize("field", sorted(WHOLE_NUMBERS))
def test_a_whole_number_is_read_only_as_one(field: str) -> None:
    for value in (1.5, "1", True, None):
        refused(
            the_example_where(WHERE[field], value),
            f"{field} of the scenario is {value!r}; it has to be an integer",
        )


@pytest.mark.parametrize("field", sorted(NUMBERS))
def test_a_number_is_read_only_as_one(field: str) -> None:
    for value in ("1", True, None):
        refused(
            the_example_where(WHERE[field], value),
            f"{field} of the scenario is {value!r}; it has to be a number",
        )


def test_a_whole_number_is_a_number_too() -> None:
    """The JSON of a scenario writes a coordinate that is whole without a point."""
    sim = load_scenario(the_example_where(("nodes", 0, "y_km"), 3))

    assert sim.nodes["N00"].y_km == 3.0


@pytest.mark.parametrize("field", sorted(TEXTS))
def test_a_text_is_read_only_as_one_that_says_something(field: str) -> None:
    for value in ("", 3, None):
        refused(
            the_example_where(WHERE[field], value),
            f"{field} of the scenario is {value!r}; it has to be a text",
        )


@pytest.mark.parametrize("field", sorted(TEXT_OR_NOTHING))
def test_a_text_that_may_be_nothing_is_still_only_a_text(field: str) -> None:
    assert load_scenario(the_example_where(WHERE[field], None)) is not None

    for value in ("", 3):
        refused(
            the_example_where(WHERE[field], value),
            f"{field} of the scenario is {value!r}; it has to be a text",
        )


def test_a_target_is_a_text_that_may_say_nothing() -> None:
    """A surge names no one in particular; what it says of it is read as it is."""
    data = the_example_where(
        ("disturbances", 0, "event_type"), DisturbanceType.TRAVEL_TIME_SURGE.value
    )
    break_at(data, ("disturbances", 0, "unit"), DisturbanceUnit.TRAVEL_TIME_MULTIPLIER.value)
    break_at(data, WHERE[MAY_BE_EMPTY], "")
    assert load_scenario(data).disturbances[0].target_id == ""

    for value in (2, None):
        refused(
            the_example_where(WHERE[MAY_BE_EMPTY], value),
            f"{MAY_BE_EMPTY} of the scenario is {value!r}; it has to be a text",
        )


@pytest.mark.parametrize("field", sorted(ENUMS))
def test_a_name_of_an_enumeration_is_read_only_as_one_of_them(field: str) -> None:
    listed = ", ".join(repr(member.value) for member in KINDS[field])

    for value in ("nope", "", None, 3):
        refused(
            the_example_where(WHERE[field], value),
            f"{field} of the scenario is {value!r}; it has to be one of {listed}",
        )


WHERE_IT_LANDS: dict[str, Callable[[SimScenario], object]] = {
    "load_regime": lambda sim: sim.load_regime,
    "zone_type": lambda sim: sim.nodes["N00"].zone_type,
    "direction": lambda sim: sim.edges["EX01-E01"].direction,
    "load_class": lambda sim: sim.tasks["EX01-T001"].load_class,
    "period_type": lambda sim: sim.tariff[0].period_type,
    "event_type": lambda sim: sim.disturbances[0].event_type,
    "unit": lambda sim: sim.disturbances[0].unit,
    "fault_type": lambda sim: sim.quality_cases[0].fault_type,
    "severity": lambda sim: sim.quality_cases[0].severity,
}


def as_it_goes(data: dict[str, Any], field: str, member: Enum) -> None:
    """Put beside a name of an enumeration the names that go with it in the scenario."""
    outage = ("disturbances", 0)
    if field == "event_type":
        type_of = cast(DisturbanceType, member)
        break_at(data, (*outage, "unit"), UNIT_OF_DISTURBANCE[type_of].value)
        break_at(data, (*outage, "target_id"), TARGET_OF[type_of])
    elif field == "unit":
        type_of = TYPE_OF_UNIT[cast(DisturbanceUnit, member)]
        break_at(data, (*outage, "event_type"), type_of.value)
        break_at(data, (*outage, "target_id"), TARGET_OF[type_of])
    elif field == "fault_type":
        fault = cast(FaultType, member)
        break_at(data, ("quality_cases", 0, "entity_type"), RECORD_OF_FAULT[fault])
        break_at(data, ("quality_cases", 0, "entity_id"), ONE_OF[RECORD_OF_FAULT[fault]])


@pytest.mark.parametrize("field", sorted(ENUMS))
def test_every_name_of_an_enumeration_is_read_as_its_own(field: str) -> None:
    for member in KINDS[field]:
        data = the_example_where(WHERE[field], member.value)
        as_it_goes(data, field, member)

        assert WHERE_IT_LANDS[field](load_scenario(data)) == member


# --- a rule of the domain broken by what the contract carries ---------------------------------


def test_a_value_that_breaks_a_rule_of_the_domain_is_refused_by_its_name() -> None:
    with pytest.raises(InvariantBroken) as caught:
        load_scenario(the_example_where(("tasks", 0, "deadline_min"), 0.1))

    assert caught.value.rule == "time_window"
    assert "task EX01-T001" in str(caught.value)


def test_a_charger_at_a_node_that_is_not_in_the_scenario_is_refused() -> None:
    with pytest.raises(InvariantBroken) as caught:
        load_scenario(the_example_where(("chargers", 0, "node_id"), "N09"))

    assert caught.value.rule == "reference"


def test_a_disturbance_out_for_a_charger_that_is_not_in_the_scenario_is_refused() -> None:
    with pytest.raises(InvariantBroken) as caught:
        load_scenario(the_example_where(("disturbances", 0, "target_id"), "EX01-C09"))

    assert caught.value.rule == "reference"
    assert "EX01-C09" in str(caught.value)
