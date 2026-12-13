"""A scenario: everything a run starts from, checked against itself.

Each entity is checked when it is made. What is checked here is what no entity
can see on its own: that two of a kind do not share an identifier, that what an
entity names exists, and that the travel matrix knows every way between the
nodes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from portev.domain._values import require_positive, require_text
from portev.domain.chargers import Charger, ChargingStation
from portev.domain.errors import InvariantBroken
from portev.domain.network import Edge, Node, TravelLeg, TravelMatrix
from portev.domain.tasks import Task
from portev.domain.units import Minutes
from portev.domain.vehicles import Vehicle
from portev.domain.windows import Window

# How many offenders a message names before it only counts the rest.
SHOWN = 5


class LoadRegime(StrEnum):
    NORMAL = "normal"
    PEAK = "peak"
    STRESS = "stress"


def _indexed[V](items: Iterable[V], key: Callable[[V], str], kind: str) -> dict[str, V]:
    """The items by their identifier; two with the same one is refused."""
    indexed: dict[str, V] = {}
    for item in items:
        name = key(item)
        if name in indexed:
            raise InvariantBroken(kind, "primary-key", f"{name} appears twice")
        indexed[name] = item
    return indexed


def _listed(offenders: list[str]) -> str:
    """The first few offenders, and how many more there are."""
    said = "; ".join(offenders[:SHOWN])
    rest = len(offenders) - SHOWN
    return said + (f"; and {rest} more" if rest > 0 else "")


@dataclass(frozen=True, slots=True, init=False)
class Scenario:
    """One scenario as the kernel sees it: what a run starts from."""

    scenario_id: str
    seed: int
    load_regime: LoadRegime
    shift_length_min: Minutes
    generation_version: str
    nodes: Mapping[str, Node]
    edges: Mapping[str, Edge]
    travel: TravelMatrix
    tasks: Mapping[str, Task]
    vehicles: Mapping[str, Vehicle]
    stations: Mapping[str, ChargingStation]
    chargers: Mapping[str, Charger]

    def __init__(
        self,
        *,
        scenario_id: str,
        seed: int,
        load_regime: LoadRegime,
        shift_length_min: Minutes,
        generation_version: str,
        nodes: Iterable[Node],
        edges: Iterable[Edge],
        legs: Iterable[TravelLeg],
        tasks: Iterable[Task],
        vehicles: Iterable[Vehicle],
        stations: Iterable[ChargingStation],
        chargers: Iterable[Charger],
    ) -> None:
        me = f"scenario {scenario_id}"
        require_text(me, "id_not_blank", "scenario_id", scenario_id)
        require_text(me, "generation_version_not_blank", "generation_version", generation_version)
        if seed < 0:
            raise InvariantBroken(me, "seed_non_negative", f"its seed is {seed}")
        require_positive(me, "shift_length_positive", "shift_length_min", shift_length_min)

        node_map = _indexed(nodes, lambda node: node.node_id, "node")
        edge_map = _indexed(edges, lambda edge: edge.edge_id, "edge")
        task_map = _indexed(tasks, lambda task: task.task_id, "task")
        vehicle_map = _indexed(vehicles, lambda vehicle: vehicle.vehicle_id, "vehicle")
        station_map = _indexed(stations, lambda station: station.station_id, "station")
        charger_map = _indexed(chargers, lambda charger: charger.charger_id, "charger")
        travel = TravelMatrix(legs)

        node_ids = set(node_map)
        naming: list[str] = []
        for edge in edge_map.values():
            for node_id in (edge.from_node, edge.to_node):
                if node_id not in node_ids:
                    naming.append(f"{edge.name} reaches {node_id}")
        for task in task_map.values():
            for node_id in (task.origin_node, task.destination_node):
                if node_id not in node_ids:
                    naming.append(f"{task.name} is at {node_id}")
        for vehicle in vehicle_map.values():
            if vehicle.initial_node not in node_ids:
                naming.append(f"{vehicle.name} starts at {vehicle.initial_node}")
        for station in station_map.values():
            if station.node_id not in node_ids:
                naming.append(f"{station.name} stands at {station.node_id}")
        for charger in charger_map.values():
            if charger.node_id not in node_ids:
                naming.append(f"{charger.name} stands at {charger.node_id}")
            if charger.station_id not in station_map:
                naming.append(f"{charger.name} belongs to station {charger.station_id}")
        if naming:
            raise InvariantBroken(me, "reference", _listed(naming))

        lost: list[str] = []
        for leg in travel:
            for node_id in (leg.from_node, leg.to_node):
                if node_id not in node_ids:
                    lost.append(f"{leg.name}")
        lost.extend(f"no way from {a} to {b}" for a, b in travel.missing(node_ids))
        if lost:
            raise InvariantBroken(me, "travel-complete", _listed(lost))

        for name, value in (
            ("scenario_id", scenario_id),
            ("seed", seed),
            ("load_regime", load_regime),
            ("shift_length_min", shift_length_min),
            ("generation_version", generation_version),
            ("nodes", MappingProxyType(node_map)),
            ("edges", MappingProxyType(edge_map)),
            ("travel", travel),
            ("tasks", MappingProxyType(task_map)),
            ("vehicles", MappingProxyType(vehicle_map)),
            ("stations", MappingProxyType(station_map)),
            ("chargers", MappingProxyType(charger_map)),
        ):
            object.__setattr__(self, name, value)

    @property
    def shift(self) -> Window:
        """The whole shift, from its first minute to its last."""
        return Window(Minutes(0.0), self.shift_length_min)
