"""A transport task: what goes from where to where, by when, and what it costs in energy.

Ported from the prototype: ``_task_energy`` of ``prototype/engine.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from portev.domain._values import require_measure, require_text
from portev.domain.errors import InvariantBroken
from portev.domain.network import Leg
from portev.domain.units import (
    Kilometres,
    KilowattHours,
    KilowattHoursPerKilometre,
    Minutes,
)


class LoadClass(StrEnum):
    STANDARD = "standard"
    HEAVY = "heavy"


@dataclass(frozen=True, slots=True)
class Task:
    """One container to carry from `origin_node` to `destination_node`.

    A vehicle may start it at or after `release_min`, and it is on time when it
    is finished by `deadline_min`, the deadline itself included.
    """

    task_id: str
    release_min: Minutes
    deadline_min: Minutes
    priority: int
    """1 is the most urgent, 3 the least."""
    origin_node: str
    destination_node: str
    load_class: LoadClass
    loaded_distance_km: Kilometres
    loaded_travel_min: Minutes
    handling_min: Minutes
    """Picking the container up and setting it down."""
    loaded_kwh_per_km: KilowattHoursPerKilometre
    handling_energy_kwh: KilowattHours

    def __post_init__(self) -> None:
        require_text(self.name, "id_not_blank", "task_id", self.task_id)
        require_text(self.name, "id_not_blank", "origin_node", self.origin_node)
        require_text(self.name, "id_not_blank", "destination_node", self.destination_node)
        if not (self.release_min >= 0.0 and self.deadline_min > self.release_min):
            raise InvariantBroken(
                self.name,
                "time_window",
                f"it is released at {self.release_min} and due at {self.deadline_min};"
                " it has to be released at 0 or later and due after that",
            )
        if self.priority not in (1, 2, 3):
            raise InvariantBroken(
                self.name, "priority", f"its priority is {self.priority}; it is 1, 2 or 3"
            )
        for field, value in (
            ("loaded_distance_km", self.loaded_distance_km),
            ("loaded_travel_min", self.loaded_travel_min),
            ("handling_min", self.handling_min),
            ("loaded_kwh_per_km", self.loaded_kwh_per_km),
            ("handling_energy_kwh", self.handling_energy_kwh),
        ):
            require_measure(self.name, "measures_non_negative", field, value)
        if self.origin_node == self.destination_node:
            raise InvariantBroken(
                self.name,
                "endpoints_differ",
                f"it goes from {self.origin_node} to {self.destination_node}",
            )

    @property
    def name(self) -> str:
        """How the task is named in what the kernel says of it."""
        return f"task {self.task_id}"

    @property
    def loaded(self) -> Leg:
        """The way from the origin to the destination, driven loaded."""
        return Leg(self.loaded_distance_km, self.loaded_travel_min)

    @property
    def energy_kwh(self) -> KilowattHours:
        """Energy of doing the task: driving it loaded, and handling its container."""
        return KilowattHours(
            self.loaded_distance_km * self.loaded_kwh_per_km + self.handling_energy_kwh
        )

    def is_released_at(self, at_min: Minutes) -> bool:
        return at_min >= self.release_min

    def tardiness_at(self, finish_min: Minutes) -> Minutes:
        """How late the task is when it is finished at `finish_min`; nothing when it is on time."""
        return Minutes(max(0.0, finish_min - self.deadline_min))

    def is_on_time_at(self, finish_min: Minutes) -> bool:
        return finish_min <= self.deadline_min
