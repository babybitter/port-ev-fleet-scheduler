"""The data set under docs/, read where it lies and handed to the kernels in the shapes they take.

The kernels read nothing. This reads the files of the data set once and gives
the domain kernel what it takes (entities, built row by row under the names of
the columns, so that nothing has to be looked up in a table of
correspondences), and gives the simulation kernel what it takes (one scenario
as the scenario contract writes it).

The literal values are those of the worked example of the chain document, which
is taken from scenario S003.
"""

import csv
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from portev.contracts import Scenario as ScenarioContract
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
    ZoneType,
)

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "docs" / "数据集"
FILES = (
    "scenarios",
    "nodes",
    "network_edges",
    "travel_matrix",
    "tasks",
    "vehicles",
    "chargers",
    "scenario_events",
    "data_quality_cases",
    "baseline_task_results",
    "baseline_summary",
)
SCENARIO_IDS = [f"S{number:03d}" for number in range(1, 31)]
# Columns of scenarios.csv that only count what the other files hold.
COUNTS = {"vehicle_count", "charger_count", "task_count", "node_count", "edge_count"}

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


def read_tables() -> dict[str, list[dict[str, str]]]:
    """Every row of every file of the data set that holds a scenario or the reference results."""
    tables: dict[str, list[dict[str, str]]] = {}
    for name in FILES:
        with (DATASET / f"{name}.csv").open(encoding="utf-8-sig", newline="") as handle:
            tables[name] = list(csv.DictReader(handle))
    return tables


def power_at_nodes(
    scenario_id: str, tables: Mapping[str, list[dict[str, str]]]
) -> dict[str, float]:
    """The charging power at every node that has chargers, by the node."""
    power: dict[str, float] = {}
    for row in tables["chargers"]:
        if row["scenario_id"] == scenario_id:
            power[row["node_id"]] = power.get(row["node_id"], 0.0) + float(row["power_kw"])
    return power


def station_ids(scenario_id: str, tables: Mapping[str, list[dict[str, str]]]) -> dict[str, str]:
    """The station made for every node that has chargers, by the node.

    The data set has no file for stations. As the importer does, a station is
    made for every node that has chargers, numbered by node.
    """
    nodes = sorted(power_at_nodes(scenario_id, tables))
    return {node_id: f"{scenario_id}-ST{index:02d}" for index, node_id in enumerate(nodes, 1)}


def contract_of(scenario_id: str, tables: Mapping[str, list[dict[str, str]]]) -> dict[str, Any]:
    """One scenario of the data set, as the scenario contract writes it.

    It is what the API assembles for a run: the rows of the files with the
    types of their columns, a station for every node that has chargers, the
    disturbances and the quality cases of the scenario, and no tariff. The
    contract model does the typing: it reads the text of the CSV the way the
    schema says, and an empty cell is a value that is not there.
    """

    def rows(name: str) -> list[dict[str, str]]:
        return [row for row in tables[name] if row["scenario_id"] == scenario_id]

    def records(name: str, station: bool = False) -> list[dict[str, Any]]:
        found = []
        for row in rows(name):
            record: dict[str, Any] = {
                key: (None if value == "" else value)
                for key, value in row.items()
                if key != "scenario_id"
            }
            if station:
                record["station_id"] = station_ids(scenario_id, tables)[row["node_id"]]
            found.append(record)
        return found

    header = rows("scenarios")[0]
    power_of = power_at_nodes(scenario_id, tables)
    station_of = station_ids(scenario_id, tables)
    stations = [
        {
            "station_id": station_of[node_id],
            "node_id": node_id,
            "max_power_kw": power_of[node_id],
        }
        for node_id in sorted(station_of)
    ]
    raw: dict[str, Any] = {
        key: value for key, value in header.items() if key != "scenario_id" and key not in COUNTS
    }
    raw |= {
        "scenario_id": scenario_id,
        "nodes": records("nodes"),
        "edges": records("network_edges"),
        "travel_matrix": records("travel_matrix"),
        "tasks": records("tasks"),
        "vehicles": records("vehicles"),
        "stations": stations,
        "chargers": records("chargers", station=True),
        "tariff": [],
        "disturbances": records("scenario_events"),
        "quality_cases": records("data_quality_cases"),
    }
    return ScenarioContract.model_validate(raw).model_dump()


def build_scenario(scenario_id: str, tables: Mapping[str, list[dict[str, str]]]) -> Scenario:
    """The scenario as the kernel sees it, built row by row from the files of the data set."""

    def rows(name: str) -> list[dict[str, str]]:
        return [row for row in tables[name] if row["scenario_id"] == scenario_id]

    header = rows("scenarios")[0]
    # A station for every node that has chargers, sized by the power of its chargers.
    power_of = power_at_nodes(scenario_id, tables)
    station_of_node = station_ids(scenario_id, tables)
    stations = [
        ChargingStation(station_of_node[node_id], node_id, Kilowatts(power_of[node_id]))
        for node_id in sorted(station_of_node)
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
