"""What a policy is shown at a decision point.

An observation is the run as it stands at one minute, told once: a policy
reads it, and what the policy then asks for changes the run and never the
observation it was given.

A vehicle is told twice over. What it is doing at the minute is where it
stands and how far it has got; and then where it will be, with what, from
which minute it can be given something else. The second is what a policy
computes with: a candidate is what a vehicle would do after what it has
already been given.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from portev.domain import Charger, Minutes, Percent, Task, VehicleState, Window
from portev.domain.units import KilowattHours
from portev.sim.scenario import Disturbance, TariffPeriod


class Activity(StrEnum):
    """What a vehicle is doing at one minute of the shift."""

    IDLE = "idle"
    """Standing at a node with nothing given to it, or waiting for a task to be released."""
    MOVING_EMPTY = "moving_empty"
    """On its way to the origin of its task, or to a charger."""
    MOVING_LOADED = "moving_loaded"
    """Carrying a task to where it goes."""
    HANDLING = "handling"
    """Picking a container up or setting it down."""
    QUEUED = "queued"
    """At a charger, waiting for it."""
    CHARGING = "charging"
    UNAVAILABLE = "unavailable"
    """Out of the shift for a while: delayed, or broken down."""
    QUARANTINED = "quarantined"
    """Not given anything: what is known of its battery cannot be trusted."""


class ChargerStatus(StrEnum):
    AVAILABLE = "available"
    OCCUPIED = "occupied"
    OUT_OF_SERVICE = "out_of_service"
    STALE = "stale"
    """Nothing has been heard of it for too long, so it is not promised to anyone."""


class TaskStatus(StrEnum):
    PENDING = "pending"
    """Known, and not released yet."""
    RELEASED = "released"
    """Waiting to be given to a vehicle."""
    ASSIGNED = "assigned"
    """Given to a vehicle, and not started."""
    STARTED = "started"
    COMPLETED = "completed"
    COMPLETED_AFTER_SHIFT = "completed_after_shift"
    UNASSIGNED = "unassigned_no_feasible_vehicle"
    CANCELLED = "cancelled"


class QualityStatus(StrEnum):
    VALID = "valid"
    MISSING_SOC = "missing_soc"
    SOC_OUTLIER = "soc_outlier"
    STALE = "stale"


@dataclass(frozen=True, slots=True)
class Moment:
    """Where the run stands when a policy is asked."""

    now: Minutes
    decision: int
    """How many decision points the run has come to, this one included; the first is 1."""
    trigger: str
    """Why the policy is asked.

    ``initial``, or the type of the event that made it a decision point.
    """


@dataclass(frozen=True, slots=True)
class Reservation:
    """A charger kept for one vehicle over a stretch of the shift."""

    vehicle_id: str
    window: Window
    energy_kwh: KilowattHours


@dataclass(frozen=True, slots=True)
class VehicleView:
    """A vehicle at the minute, and as it will be when it is free."""

    when_free: VehicleState
    """Where it will be, with what charge, from which minute: what a candidate starts from."""
    activity: Activity
    task_id: str | None
    """The task it has been given and not finished; none when it has none."""
    node_id: str
    """Where it stands at the minute; the node it left when it is on the road."""
    soc_pct: Percent
    quality: QualityStatus

    @property
    def vehicle_id(self) -> str:
        return self.when_free.vehicle.vehicle_id

    @property
    def free_from_min(self) -> Minutes:
        return self.when_free.available_from_min


@dataclass(frozen=True, slots=True)
class ChargerView:
    """A charger at the minute, and what is kept on it."""

    charger: Charger
    status: ChargerStatus
    busy_until_min: Minutes
    """The end of the last stretch kept on it.

    Up to it the charger is taken in the order vehicles were promised to it.
    """
    reservations: tuple[Reservation, ...]
    outages: tuple[Window, ...]

    @property
    def charger_id(self) -> str:
        return self.charger.charger_id


@dataclass(frozen=True, slots=True)
class TaskView:
    """A task and where it stands."""

    task: Task
    status: TaskStatus
    vehicle_id: str | None
    planned_start_min: Minutes | None
    planned_finish_min: Minutes | None

    @property
    def task_id(self) -> str:
        return self.task.task_id

    @property
    def is_released(self) -> bool:
        return self.status not in (TaskStatus.PENDING, TaskStatus.CANCELLED)


@dataclass(frozen=True, slots=True)
class Observation:
    """The run as a policy is shown it at one decision point."""

    moment: Moment
    scenario_id: str
    shift: Window
    vehicles: Mapping[str, VehicleView]
    chargers: Mapping[str, ChargerView]
    tasks: Mapping[str, TaskView]
    tariff: tuple[TariffPeriod, ...]
    disturbances: tuple[Disturbance, ...]
    """The disturbances in effect at the minute."""

    @property
    def now(self) -> Minutes:
        return self.moment.now


@dataclass(frozen=True, slots=True)
class ObservationInput:
    """An incoming telemetry observation or data-quality case fed into the world."""

    source: str
    event_id: str
    entity_type: str
    entity_id: str
    field: str
    value: Any = None
    observed_at_min: float = 0.0
    sequence: int = 0
    fault_type: str | None = None
    case_id: str | None = None
    injected_value: str | None = None


@dataclass(frozen=True, slots=True)
class ObservationOutcome:
    """The recorded outcome of applying or rejecting one observation."""

    source: str
    event_id: str
    entity_id: str
    field: str
    outcome: str
    before_value: Any
    after_value: Any
