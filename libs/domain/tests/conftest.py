"""The data set under docs/, read where it lies and handed to the kernel as entities.

The kernel reads nothing. These fixtures read once for a test session and give
the kernel what it takes: entities. The literal values are those of the worked
example of the chain document, which is taken from scenario S003.
"""

import csv
from collections import defaultdict
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from portev.domain import (
    Charger,
    ChargingStation,
    Edge,
    EdgeDirection,
    InvariantBroken,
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
    VehicleState,
    ZoneType,
)

ROOT = Path(__file__).resolve().parents[3]
DATASET = ROOT / "docs" / "数据集"
FILES = (
    "scenarios",
    "nodes",
    "network_edges",
    "travel_matrix",
    "tasks",
    "vehicles",
    "chargers",
    "baseline_task_results",
)
SCENARIO_IDS = [f"S{number:03d}" for number in range(1, 31)]

# The worked example: V01 going from N08 to do T018 (N06 -> N05) at charger C02.
TASK = dict[str, Any](
    task_id="S003-T018",
    release_min=70.723,
    deadline_min=96.073,
    priority=1,
    origin_node="N06",
    destination_node="N05",
    load_class=LoadClass.STANDARD,
    loaded_distance_km=0.6659,
    loaded_travel_min=3.025,
    handling_min=17.057,
    loaded_kwh_per_km=4.1426,
    handling_energy_kwh=3.3291,
)
VEHICLE = dict[str, Any](
    vehicle_id="S003-V01",
    initial_node="N08",
    initial_soc_pct=32.651,
    battery_capacity_kwh=137.41,
    reserve_soc_pct=15.0,
    charge_threshold_pct=35.0,
    charge_target_pct=80.0,
    empty_kwh_per_km=2.2726,
)


def build(scenario_id: str, tables: Mapping[str, list[dict[str, str]]]) -> Scenario:
    """The scenario as the kernel sees it, built row by row from the files of the data set."""

    def rows(name: str) -> list[dict[str, str]]:
        return [row for row in tables[name] if row["scenario_id"] == scenario_id]

    header = rows("scenarios")[0]
    # The data set has no file for stations. As the importer does, a station is
    # made for every node that has chargers, sized by the power of its chargers.
    chargers_at: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows("chargers"):
        chargers_at[row["node_id"]].append(row)
    station_of_node = {
        node_id: f"{scenario_id}-ST{index:02d}"
        for index, node_id in enumerate(sorted(chargers_at), start=1)
    }
    stations = [
        ChargingStation(
            station_of_node[node_id],
            node_id,
            Kilowatts(sum(float(row["power_kw"]) for row in chargers)),
        )
        for node_id, chargers in sorted(chargers_at.items())
    ]
    return Scenario(
        scenario_id=scenario_id,
        seed=int(header["seed"]),
        load_regime=LoadRegime(header["load_regime"]),
        shift_length_min=Minutes(float(header["shift_length_min"])),
        generation_version=header["generation_version"],
        nodes=[
            Node(
                row["node_id"],
                int(row["grid_row"]),
                int(row["grid_col"]),
                Kilometres(float(row["x_km"])),
                Kilometres(float(row["y_km"])),
                ZoneType(row["zone_type"]),
            )
            for row in rows("nodes")
        ],
        edges=[
            Edge(
                row["edge_id"],
                row["from_node"],
                row["to_node"],
                Kilometres(float(row["distance_km"])),
                Minutes(float(row["travel_min_empty"])),
                float(row["traffic_factor"]),
                EdgeDirection(row["direction"]),
            )
            for row in rows("network_edges")
        ],
        legs=[
            TravelLeg(
                row["from_node"],
                row["to_node"],
                Kilometres(float(row["empty_distance_km"])),
                Minutes(float(row["empty_travel_min"])),
                Kilometres(float(row["loaded_distance_km"])),
                Minutes(float(row["loaded_travel_min"])),
            )
            for row in rows("travel_matrix")
        ],
        tasks=[
            Task(
                row["task_id"],
                Minutes(float(row["release_min"])),
                Minutes(float(row["deadline_min"])),
                int(row["priority"]),
                row["origin_node"],
                row["destination_node"],
                LoadClass(row["load_class"]),
                Kilometres(float(row["loaded_distance_km"])),
                Minutes(float(row["loaded_travel_min"])),
                Minutes(float(row["handling_min"])),
                KilowattHoursPerKilometre(float(row["loaded_kwh_per_km"])),
                KilowattHours(float(row["handling_energy_kwh"])),
            )
            for row in rows("tasks")
        ],
        vehicles=[
            Vehicle(
                row["vehicle_id"],
                row["initial_node"],
                Percent(float(row["initial_soc_pct"])),
                KilowattHours(float(row["battery_capacity_kwh"])),
                Percent(float(row["reserve_soc_pct"])),
                Percent(float(row["charge_threshold_pct"])),
                Percent(float(row["charge_target_pct"])),
                KilowattHoursPerKilometre(float(row["empty_kwh_per_km"])),
            )
            for row in rows("vehicles")
        ],
        stations=stations,
        chargers=[
            Charger(
                row["charger_id"],
                station_of_node[row["node_id"]],
                row["node_id"],
                Kilowatts(float(row["power_kw"])),
                Minutes(float(row["available_from_min"])),
                Minutes(float(row["available_to_min"])),
            )
            for row in rows("chargers")
        ],
    )


@pytest.fixture(scope="session")
def tables() -> dict[str, list[dict[str, str]]]:
    """Every row of the files the kernel has an entity for, and of the reference results."""
    read: dict[str, list[dict[str, str]]] = {}
    for name in FILES:
        with (DATASET / f"{name}.csv").open(encoding="utf-8-sig", newline="") as handle:
            read[name] = list(csv.DictReader(handle))
    return read


@pytest.fixture(scope="session")
def scenario_of(tables: dict[str, list[dict[str, str]]]) -> Callable[[str], Scenario]:
    """Build a scenario of the data set as the kernel sees it; each one is built once."""
    built: dict[str, Scenario] = {}

    def make(scenario_id: str) -> Scenario:
        if scenario_id not in built:
            built[scenario_id] = build(scenario_id, tables)
        return built[scenario_id]

    return make


@pytest.fixture(scope="session")
def s003(scenario_of: Callable[[str], Scenario]) -> Scenario:
    return scenario_of("S003")


@pytest.fixture
def t018(s003: Scenario) -> Task:
    return s003.tasks["S003-T018"]


@pytest.fixture
def v01(s003: Scenario) -> Vehicle:
    return s003.vehicles["S003-V01"]


@pytest.fixture
def c02(s003: Scenario) -> Charger:
    return s003.chargers["S003-C02"]


@pytest.fixture(scope="session")
def scenario_ids() -> list[str]:
    return list(SCENARIO_IDS)


@pytest.fixture
def refuses() -> Callable[[Callable[[], object], str], None]:
    """`refuses(make, rule)`: `make` breaks `rule`, and the kernel says so by its name."""

    def check(make: Callable[[], object], rule: str) -> None:
        with pytest.raises(InvariantBroken) as caught:
            make()
        assert caught.value.rule == rule
        assert caught.value.entity in str(caught.value)

    return check


@pytest.fixture
def a_task() -> Task:
    """The task of the worked example, on its own, apart from any scenario."""
    return Task(**TASK)


@pytest.fixture
def a_vehicle() -> Vehicle:
    """The vehicle of the worked example, on its own."""
    return Vehicle(**VEHICLE)


@pytest.fixture
def a_state(a_vehicle: Vehicle) -> VehicleState:
    return a_vehicle.initial_state()


@pytest.fixture
def a_charger() -> Charger:
    return Charger("S003-C02", "S003-ST02", "N06", Kilowatts(60.0), Minutes(0.0), Minutes(480.0))


@pytest.fixture
def a_station() -> ChargingStation:
    return ChargingStation("S003-ST02", "N06", Kilowatts(60.0))


@pytest.fixture
def a_node() -> Node:
    return Node("N06", 1, 2, Kilometres(1.3), Kilometres(0.75), ZoneType.TRANSFER)
