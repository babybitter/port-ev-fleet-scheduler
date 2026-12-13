"""The road network: the nodes, the roads between them, and the shortest way from
any node to any other.

Ported from the prototype: ``_build_travel_index`` and ``_travel`` of
``prototype/engine.py``, which find a row of the travel matrix by its two nodes.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import StrEnum

from portev.domain._values import require_measure, require_positive, require_text
from portev.domain.errors import InvariantBroken, NoRoute
from portev.domain.units import Kilometres, Minutes


class ZoneType(StrEnum):
    YARD = "yard"
    TRANSFER = "transfer"


class EdgeDirection(StrEnum):
    BIDIRECTIONAL = "bidirectional"
    ONEWAY = "oneway"


@dataclass(frozen=True, slots=True)
class Node:
    node_id: str
    grid_row: int
    grid_col: int
    x_km: Kilometres
    y_km: Kilometres
    zone_type: ZoneType

    def __post_init__(self) -> None:
        require_text(self.name, "id_not_blank", "node_id", self.node_id)
        if self.grid_row < 0 or self.grid_col < 0:
            raise InvariantBroken(
                self.name,
                "grid_position",
                f"it stands at row {self.grid_row}, column {self.grid_col}",
            )
        require_measure(self.name, "position", "x_km", self.x_km)
        require_measure(self.name, "position", "y_km", self.y_km)

    @property
    def name(self) -> str:
        """How the node is named in what the kernel says of it."""
        return f"node {self.node_id}"


@dataclass(frozen=True, slots=True)
class Edge:
    edge_id: str
    from_node: str
    to_node: str
    distance_km: Kilometres
    travel_min_empty: Minutes
    traffic_factor: float
    direction: EdgeDirection

    def __post_init__(self) -> None:
        require_text(self.name, "id_not_blank", "edge_id", self.edge_id)
        require_text(self.name, "id_not_blank", "from_node", self.from_node)
        require_text(self.name, "id_not_blank", "to_node", self.to_node)
        require_measure(self.name, "measures_non_negative", "distance_km", self.distance_km)
        require_measure(
            self.name, "measures_non_negative", "travel_min_empty", self.travel_min_empty
        )
        require_positive(
            self.name, "traffic_factor_positive", "traffic_factor", self.traffic_factor
        )
        if self.from_node == self.to_node:
            raise InvariantBroken(
                self.name, "endpoints_differ", f"it goes from {self.from_node} to {self.to_node}"
            )

    @property
    def name(self) -> str:
        return f"edge {self.edge_id}"


@dataclass(frozen=True, slots=True)
class Leg:
    """Going from one node to another: how far it is and how long it takes."""

    distance_km: Kilometres
    travel_min: Minutes

    def __post_init__(self) -> None:
        require_measure("leg", "measures_non_negative", "distance_km", self.distance_km)
        require_measure("leg", "measures_non_negative", "travel_min", self.travel_min)


@dataclass(frozen=True, slots=True)
class TravelLeg:
    """One row of the travel matrix: the shortest way between two nodes, empty and loaded."""

    from_node: str
    to_node: str
    empty_distance_km: Kilometres
    empty_travel_min: Minutes
    loaded_distance_km: Kilometres
    loaded_travel_min: Minutes

    def __post_init__(self) -> None:
        require_text(self.name, "id_not_blank", "from_node", self.from_node)
        require_text(self.name, "id_not_blank", "to_node", self.to_node)
        for field, value in (
            ("empty_distance_km", self.empty_distance_km),
            ("empty_travel_min", self.empty_travel_min),
            ("loaded_distance_km", self.loaded_distance_km),
            ("loaded_travel_min", self.loaded_travel_min),
        ):
            require_measure(self.name, "measures_non_negative", field, value)

    @property
    def name(self) -> str:
        return f"leg {self.from_node}-{self.to_node}"

    @property
    def empty(self) -> Leg:
        return Leg(self.empty_distance_km, self.empty_travel_min)

    @property
    def loaded(self) -> Leg:
        return Leg(self.loaded_distance_km, self.loaded_travel_min)

    @property
    def is_nowhere(self) -> bool:
        """True when going this leg takes nothing: it is a node to itself."""
        return (
            self.empty_distance_km == 0.0
            and self.empty_travel_min == 0.0
            and self.loaded_distance_km == 0.0
            and self.loaded_travel_min == 0.0
        )


class TravelMatrix:
    """The shortest way between every pair of nodes of a scenario, empty and loaded."""

    __slots__ = ("_legs",)

    def __init__(self, legs: Iterable[TravelLeg]) -> None:
        self._legs: dict[tuple[str, str], TravelLeg] = {}
        for leg in legs:
            key = (leg.from_node, leg.to_node)
            if key in self._legs:
                raise InvariantBroken(
                    "travel matrix",
                    "primary-key",
                    f"two legs from {leg.from_node} to {leg.to_node}",
                )
            if leg.from_node == leg.to_node and not leg.is_nowhere:
                raise InvariantBroken(
                    leg.name,
                    "self_leg_is_zero",
                    "a node is where it already is: the leg has to be 0",
                )
            self._legs[key] = leg

    def leg(self, from_node: str, to_node: str) -> TravelLeg:
        try:
            return self._legs[from_node, to_node]
        except KeyError:
            raise NoRoute(f"No way is known from {from_node} to {to_node}.") from None

    def empty(self, from_node: str, to_node: str) -> Leg:
        return self.leg(from_node, to_node).empty

    def loaded(self, from_node: str, to_node: str) -> Leg:
        return self.leg(from_node, to_node).loaded

    def missing(self, node_ids: Iterable[str]) -> list[tuple[str, str]]:
        """The pairs of `node_ids` between which nothing is known."""
        ids = sorted(set(node_ids))
        return [(a, b) for a in ids for b in ids if (a, b) not in self._legs]

    def __contains__(self, key: object) -> bool:
        return isinstance(key, tuple) and key in self._legs

    def __iter__(self) -> Iterator[TravelLeg]:
        return iter(self._legs.values())

    def __len__(self) -> int:
        return len(self._legs)
