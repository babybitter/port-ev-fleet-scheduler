"""A scenario as the simulation sees it.

It is the scenario of the domain kernel, and what a run needs besides it.

The domain kernel's scenario holds what a node, a road, a task, a vehicle and
a charger are. A run is given three more things with it, and none of them is of
the domain: what energy costs by period of the shift, the disturbances the
scenario has scheduled, and the faulty values planted in it to see that the run
sets them aside. They are kept here as plain values. Each is checked when it is
made, by the names of the constraints that keep the same rules on the tables of
the database.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from portev.domain import (
    Charger,
    ChargingStation,
    Edge,
    LoadRegime,
    Minutes,
    Node,
    Scenario,
    Task,
    TravelMatrix,
    Vehicle,
    Window,
)
from portev.domain._values import require_measure, require_positive, require_text
from portev.domain.errors import InvariantBroken


class TariffType(StrEnum):
    VALLEY = "valley"
    FLAT = "flat"
    PEAK = "peak"
    SHARP = "sharp"


class DisturbanceType(StrEnum):
    CHARGER_OUTAGE = "charger_outage"
    TRAVEL_TIME_SURGE = "travel_time_surge"
    URGENT_TASK_SURGE = "urgent_task_surge"
    VEHICLE_DELAY = "vehicle_delay"


class DisturbanceUnit(StrEnum):
    CHARGER_COUNT = "charger_count"
    TRAVEL_TIME_MULTIPLIER = "travel_time_multiplier"
    ADDITIONAL_TASKS = "additional_tasks"
    VEHICLE_UNAVAILABLE = "vehicle_unavailable"


class FaultType(StrEnum):
    DUPLICATE_TASK = "duplicate_task"
    MISSING_SOC = "missing_soc"
    SOC_OUTLIER = "soc_outlier"
    STALE_CHARGER_STATUS = "stale_charger_status"


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# Each disturbance comes in one unit, and each fault is planted on one kind of
# record. The data set never mixes them, and the database keeps it so.
UNIT_OF_DISTURBANCE: Mapping[DisturbanceType, DisturbanceUnit] = {
    DisturbanceType.CHARGER_OUTAGE: DisturbanceUnit.CHARGER_COUNT,
    DisturbanceType.TRAVEL_TIME_SURGE: DisturbanceUnit.TRAVEL_TIME_MULTIPLIER,
    DisturbanceType.URGENT_TASK_SURGE: DisturbanceUnit.ADDITIONAL_TASKS,
    DisturbanceType.VEHICLE_DELAY: DisturbanceUnit.VEHICLE_UNAVAILABLE,
}
RECORD_OF_FAULT: Mapping[FaultType, str] = {
    FaultType.DUPLICATE_TASK: "task",
    FaultType.MISSING_SOC: "vehicle",
    FaultType.SOC_OUTLIER: "vehicle",
    FaultType.STALE_CHARGER_STATUS: "charger",
}
# The kind of record a disturbance is out for. Two are out for the whole
# scenario: every road, the stream of tasks.
RECORD_OF_DISTURBANCE: Mapping[DisturbanceType, str | None] = {
    DisturbanceType.CHARGER_OUTAGE: "charger",
    DisturbanceType.TRAVEL_TIME_SURGE: None,
    DisturbanceType.URGENT_TASK_SURGE: None,
    DisturbanceType.VEHICLE_DELAY: "vehicle",
}


@dataclass(frozen=True, slots=True)
class TariffPeriod:
    """What energy costs over one stretch of the shift."""

    window: Window
    price_per_kwh: float
    """Price of a kilowatt hour, in whatever money the tariff is written in."""
    period_type: TariffType

    def __post_init__(self) -> None:
        require_measure(self.name, "price_non_negative", "price_per_kwh", self.price_per_kwh)

    @property
    def name(self) -> str:
        """How the period is named in what the simulation says of it."""
        return f"tariff period {self.window.start_min}-{self.window.end_min}"

    @property
    def start_min(self) -> Minutes:
        return self.window.start_min

    @property
    def end_min(self) -> Minutes:
        return self.window.end_min


@dataclass(frozen=True, slots=True)
class Disturbance:
    """Something that goes wrong from one minute of the shift on, for a while."""

    event_id: str
    event_type: DisturbanceType
    start_min: Minutes
    duration_min: Minutes
    target_id: str
    """What it is out for: a charger, a vehicle; empty when it is out for no one in particular."""
    magnitude: float
    """How big it is, in the unit that goes with its type."""
    unit: DisturbanceUnit

    def __post_init__(self) -> None:
        require_text(self.name, "id_not_blank", "event_id", self.event_id)
        if not (self.start_min >= 0.0 and self.duration_min >= 0.0):
            raise InvariantBroken(
                self.name,
                "times_non_negative",
                f"it starts at {self.start_min} and lasts {self.duration_min}; both are 0 or more",
            )
        require_positive(self.name, "magnitude_positive", "magnitude", self.magnitude)
        if UNIT_OF_DISTURBANCE[self.event_type] is not self.unit:
            raise InvariantBroken(
                self.name,
                "event_type_and_unit",
                f"a {self.event_type} comes in {UNIT_OF_DISTURBANCE[self.event_type]}"
                f" and not in {self.unit}",
            )

    @property
    def name(self) -> str:
        """How the disturbance is named in what the simulation says of it."""
        return f"disturbance {self.event_id}"

    @property
    def end_min(self) -> Minutes:
        """The first minute after the disturbance."""
        return Minutes(self.start_min + self.duration_min)


@dataclass(frozen=True, slots=True)
class QualityCase:
    """A faulty value planted in the scenario, and what the run is expected to do with it."""

    case_id: str
    fault_type: FaultType
    entity_type: str
    entity_id: str
    field_name: str | None
    injected_value: str | None
    """The faulty value as planted; none when the value is missing."""
    expected_handling: str
    severity: Severity

    def __post_init__(self) -> None:
        require_text(self.name, "id_not_blank", "case_id", self.case_id)
        require_text(self.name, "id_not_blank", "entity_id", self.entity_id)
        if RECORD_OF_FAULT[self.fault_type] != self.entity_type:
            raise InvariantBroken(
                self.name,
                "fault_type_and_entity_type",
                f"a {self.fault_type} is planted on a {RECORD_OF_FAULT[self.fault_type]}"
                f" and not on a {self.entity_type}",
            )
        require_text(
            self.name, "expected_handling_not_blank", "expected_handling", self.expected_handling
        )

    @property
    def name(self) -> str:
        """How the case is named in what the simulation says of it."""
        return f"quality case {self.case_id}"


@dataclass(frozen=True, slots=True)
class SimScenario:
    """A scenario with all a run is started from."""

    domain: Scenario
    release_profile: str | None
    tariff: tuple[TariffPeriod, ...]
    disturbances: tuple[Disturbance, ...]
    quality_cases: tuple[QualityCase, ...]

    def __post_init__(self) -> None:
        me = f"scenario {self.scenario_id}"
        object.__setattr__(self, "tariff", tuple(self.tariff))
        object.__setattr__(self, "disturbances", tuple(self.disturbances))
        object.__setattr__(self, "quality_cases", tuple(self.quality_cases))

        for kind, identifiers in (
            ("disturbance", [one.event_id for one in self.disturbances]),
            ("quality case", [one.case_id for one in self.quality_cases]),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise InvariantBroken(me, "primary-key", f"two {kind}s share an identifier")

        # What no disturbance or case can see on its own: that what it names is in the scenario.
        named: list[str] = []
        for disturbance in self.disturbances:
            kind = RECORD_OF_DISTURBANCE[disturbance.event_type]
            if kind is not None and disturbance.target_id not in self._records(kind):
                named.append(f"{disturbance.name} is out for {disturbance.target_id}")
        for case in self.quality_cases:
            if case.entity_id not in self._records(case.entity_type):
                named.append(f"{case.name} is planted on {case.entity_id}")
        if named:
            raise InvariantBroken(me, "reference", "; ".join(named))

    def _records(self, kind: str) -> Mapping[str, object]:
        """The records of the scenario of one kind, by their identifier."""
        records: Mapping[str, Mapping[str, object]] = {
            "task": self.tasks,
            "vehicle": self.vehicles,
            "charger": self.chargers,
        }
        return records[kind]

    @property
    def scenario_id(self) -> str:
        return self.domain.scenario_id

    @property
    def seed(self) -> int:
        return self.domain.seed

    @property
    def load_regime(self) -> LoadRegime:
        return self.domain.load_regime

    @property
    def shift_length_min(self) -> Minutes:
        return self.domain.shift_length_min

    @property
    def generation_version(self) -> str:
        return self.domain.generation_version

    @property
    def shift(self) -> Window:
        return self.domain.shift

    @property
    def nodes(self) -> Mapping[str, Node]:
        return self.domain.nodes

    @property
    def edges(self) -> Mapping[str, Edge]:
        return self.domain.edges

    @property
    def travel(self) -> TravelMatrix:
        return self.domain.travel

    @property
    def tasks(self) -> Mapping[str, Task]:
        return self.domain.tasks

    @property
    def vehicles(self) -> Mapping[str, Vehicle]:
        return self.domain.vehicles

    @property
    def stations(self) -> Mapping[str, ChargingStation]:
        return self.domain.stations

    @property
    def chargers(self) -> Mapping[str, Charger]:
        return self.domain.chargers
