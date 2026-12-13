"""The scenario of a run as the contract writes it, turned into what the kernel takes.

The API assembles a run's input under the scenario contract and hands it to
the worker as JSON. This reads it where it lies, as plain values, and gives the
kernel its entities. The kernel itself imports nothing of the contracts: the
data has been validated against the schema before it comes here, and what is
done here is only to put the units on the numbers and the names on the
enumerations. Field by field the names are those of the contract, so that
nothing is looked up in a table of correspondences.

What is not of the domain kernel (the tariff, the disturbances, the data
quality cases) is read here too, and kept by the simulation's scenario.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum

from portev.domain import (
    Charger,
    ChargingStation,
    Edge,
    EdgeDirection,
    Kilometres,
    KilowattHours,
    KilowattHoursPerKilometre,
    Kilowatts,
    LoadClass,
    LoadRegime,
    Minutes,
    Node,
    Percent,
    Scenario,
    Task,
    TravelLeg,
    Vehicle,
    Window,
    ZoneType,
)
from portev.sim._json import a_number, a_table, an_array, an_integer
from portev.sim.scenario import (
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    FaultType,
    QualityCase,
    Severity,
    SimScenario,
    TariffPeriod,
    TariffType,
)


def load_scenario(data: Mapping[str, object]) -> SimScenario:
    """The scenario the kernel is started from, read from the scenario contract.

    `data` is the contract as JSON writes it: what ``Scenario.model_dump()``
    gives, or the parsed body of a request. It is read as it is trusted to be:
    a value of the wrong shape is refused with a ``ValueError``, and a value
    that breaks a rule of the domain with an ``InvariantBroken`` that names it.
    """
    return SimScenario(
        domain=Scenario(
            scenario_id=_text(_need(data, "scenario_id"), "scenario_id"),
            seed=_whole(_need(data, "seed"), "seed"),
            load_regime=_one_of(LoadRegime, _need(data, "load_regime"), "load_regime"),
            shift_length_min=Minutes(_measure(_need(data, "shift_length_min"), "shift_length_min")),
            generation_version=_text(_need(data, "generation_version"), "generation_version"),
            nodes=[
                Node(
                    _text(_need(row, "node_id"), "node_id"),
                    _whole(_need(row, "grid_row"), "grid_row"),
                    _whole(_need(row, "grid_col"), "grid_col"),
                    Kilometres(_measure(_need(row, "x_km"), "x_km")),
                    Kilometres(_measure(_need(row, "y_km"), "y_km")),
                    _one_of(ZoneType, _need(row, "zone_type"), "zone_type"),
                )
                for row in _rows(data, "nodes")
            ],
            edges=[
                Edge(
                    _text(_need(row, "edge_id"), "edge_id"),
                    _text(_need(row, "from_node"), "from_node"),
                    _text(_need(row, "to_node"), "to_node"),
                    Kilometres(_measure(_need(row, "distance_km"), "distance_km")),
                    Minutes(_measure(_need(row, "travel_min_empty"), "travel_min_empty")),
                    _measure(_need(row, "traffic_factor"), "traffic_factor"),
                    _one_of(EdgeDirection, _need(row, "direction"), "direction"),
                )
                for row in _rows(data, "edges")
            ],
            legs=[
                TravelLeg(
                    _text(_need(row, "from_node"), "from_node"),
                    _text(_need(row, "to_node"), "to_node"),
                    Kilometres(_measure(_need(row, "empty_distance_km"), "empty_distance_km")),
                    Minutes(_measure(_need(row, "empty_travel_min"), "empty_travel_min")),
                    Kilometres(_measure(_need(row, "loaded_distance_km"), "loaded_distance_km")),
                    Minutes(_measure(_need(row, "loaded_travel_min"), "loaded_travel_min")),
                )
                for row in _rows(data, "travel_matrix")
            ],
            tasks=[
                Task(
                    _text(_need(row, "task_id"), "task_id"),
                    Minutes(_measure(_need(row, "release_min"), "release_min")),
                    Minutes(_measure(_need(row, "deadline_min"), "deadline_min")),
                    _whole(_need(row, "priority"), "priority"),
                    _text(_need(row, "origin_node"), "origin_node"),
                    _text(_need(row, "destination_node"), "destination_node"),
                    _one_of(LoadClass, _need(row, "load_class"), "load_class"),
                    Kilometres(_measure(_need(row, "loaded_distance_km"), "loaded_distance_km")),
                    Minutes(_measure(_need(row, "loaded_travel_min"), "loaded_travel_min")),
                    Minutes(_measure(_need(row, "handling_min"), "handling_min")),
                    KilowattHoursPerKilometre(
                        _measure(_need(row, "loaded_kwh_per_km"), "loaded_kwh_per_km")
                    ),
                    KilowattHours(
                        _measure(_need(row, "handling_energy_kwh"), "handling_energy_kwh")
                    ),
                )
                for row in _rows(data, "tasks")
            ],
            vehicles=[
                Vehicle(
                    _text(_need(row, "vehicle_id"), "vehicle_id"),
                    _text(_need(row, "initial_node"), "initial_node"),
                    Percent(_measure(_need(row, "initial_soc_pct"), "initial_soc_pct")),
                    KilowattHours(
                        _measure(_need(row, "battery_capacity_kwh"), "battery_capacity_kwh")
                    ),
                    Percent(_measure(_need(row, "reserve_soc_pct"), "reserve_soc_pct")),
                    Percent(_measure(_need(row, "charge_threshold_pct"), "charge_threshold_pct")),
                    Percent(_measure(_need(row, "charge_target_pct"), "charge_target_pct")),
                    KilowattHoursPerKilometre(
                        _measure(_need(row, "empty_kwh_per_km"), "empty_kwh_per_km")
                    ),
                )
                for row in _rows(data, "vehicles")
            ],
            stations=[
                ChargingStation(
                    _text(_need(row, "station_id"), "station_id"),
                    _text(_need(row, "node_id"), "node_id"),
                    Kilowatts(_measure(_need(row, "max_power_kw"), "max_power_kw")),
                )
                for row in _rows(data, "stations")
            ],
            chargers=[
                Charger(
                    _text(_need(row, "charger_id"), "charger_id"),
                    _text(_need(row, "station_id"), "station_id"),
                    _text(_need(row, "node_id"), "node_id"),
                    Kilowatts(_measure(_need(row, "power_kw"), "power_kw")),
                    Minutes(_measure(_need(row, "available_from_min"), "available_from_min")),
                    Minutes(_measure(_need(row, "available_to_min"), "available_to_min")),
                )
                for row in _rows(data, "chargers")
            ],
        ),
        release_profile=(
            None
            if _need(data, "release_profile") is None
            else _text(_need(data, "release_profile"), "release_profile")
        ),
        tariff=tuple(_tariff_period(row) for row in _rows(data, "tariff")),
        disturbances=tuple(_disturbance(row) for row in _rows(data, "disturbances")),
        quality_cases=tuple(_quality_case(row) for row in _rows(data, "quality_cases")),
    )


def _tariff_period(row: Mapping[str, object]) -> TariffPeriod:
    return TariffPeriod(
        Window(
            Minutes(_measure(_need(row, "start_min"), "start_min")),
            Minutes(_measure(_need(row, "end_min"), "end_min")),
        ),
        _measure(_need(row, "price_per_kwh"), "price_per_kwh"),
        _one_of(TariffType, _need(row, "period_type"), "period_type"),
    )


def _disturbance(row: Mapping[str, object]) -> Disturbance:
    return Disturbance(
        _text(_need(row, "event_id"), "event_id"),
        _one_of(DisturbanceType, _need(row, "event_type"), "event_type"),
        Minutes(_measure(_need(row, "start_min"), "start_min")),
        Minutes(_measure(_need(row, "duration_min"), "duration_min")),
        _text_or_nothing(_need(row, "target_id"), "target_id"),
        _measure(_need(row, "magnitude"), "magnitude"),
        _one_of(DisturbanceUnit, _need(row, "unit"), "unit"),
    )


def _quality_case(row: Mapping[str, object]) -> QualityCase:
    return QualityCase(
        _text(_need(row, "case_id"), "case_id"),
        _one_of(FaultType, _need(row, "fault_type"), "fault_type"),
        _text(_need(row, "entity_type"), "entity_type"),
        _text(_need(row, "entity_id"), "entity_id"),
        _text_or_none(_need(row, "field_name"), "field_name"),
        _text_or_none(_need(row, "injected_value"), "injected_value"),
        _text(_need(row, "expected_handling"), "expected_handling"),
        _one_of(Severity, _need(row, "severity"), "severity"),
    )


# --- reading the values of the contract, one kind at a time ---------------------------------


def _rows(data: Mapping[str, object], name: str) -> list[Mapping[str, object]]:
    value = data.get(name)
    if not an_array(value):
        raise _misshape(name, value, "an array")
    rows: list[Mapping[str, object]] = []
    for index, row in enumerate(value):
        if not a_table(row):
            raise _misshape(f"{name}[{index}]", row, "an object")
        rows.append(row)
    return rows


def _measure(value: object, name: str) -> float:
    if not a_number(value):
        raise _misshape(name, value, "a number")
    return float(value)


def _whole(value: object, name: str) -> int:
    if not an_integer(value):
        raise _misshape(name, value, "an integer")
    return value


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise _misshape(name, value, "a text")
    return value


def _text_or_none(value: object, name: str) -> str | None:
    return None if value is None else _text(value, name)


def _text_or_nothing(value: object, name: str) -> str:
    """A text that may be empty: the contract lets a disturbance name no target."""
    if not isinstance(value, str):
        raise _misshape(name, value, "a text")
    return value


def _one_of[E: Enum](kind: type[E], value: object, name: str) -> E:
    for member in kind:
        if member.value == value:
            return member
    listed = ", ".join(repr(member.value) for member in kind)
    raise _misshape(name, value, f"one of {listed}")


def _misshape(name: str, value: object, expected: str) -> ValueError:
    """The error for a value of the contract that is not of the shape the contract has."""
    return ValueError(f"{name} of the scenario is {value!r}; it has to be {expected}")


def _need(record: Mapping[str, object], name: str) -> object:
    """The field `name` of a record of the contract.

    The contract has the field on every record where it is read. One that is
    not there is not a value that breaks a rule: the record is not one.
    """
    try:
        return record[name]
    except KeyError:
        raise ValueError(f"{name} of a record of the scenario is missing") from None
