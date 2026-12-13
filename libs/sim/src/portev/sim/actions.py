"""What a policy asks of the run, and what would come of it.

A policy does not change the run. It asks, with actions, and the world says
what would come of each one before it is done: whether it can be done at all,
and if not why. That is an answer and not an error, so a policy can look at
every possibility and choose. What is chosen is then committed, and the plan it
was found to be is what the run holds the vehicle to.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from portev.domain import Kilometres, KilowattHours, Minutes, Percent


class Action(Protocol):
    """What a policy asks of the run at one decision point."""

    @property
    def kind(self) -> str:
        """Which kind of action it is: ``assign`` or ``give_up``."""
        ...

    @property
    def task_id(self) -> str | None:
        """The task it is about; none when it is about none."""
        ...

    @property
    def vehicle_id(self) -> str | None:
        """The vehicle it is about; none when it is about none."""
        ...

    @property
    def charger_id(self) -> str | None:
        """The charger it names; none when it names none."""
        ...

    @property
    def rationale(self) -> str:
        """Why the policy asks for it, in a sentence."""
        ...

    def to_json(self) -> dict[str, object]:
        """The action as the worker sends it on to the API."""
        ...


@dataclass(frozen=True, slots=True)
class Assign:
    """A vehicle is given a task, and charges first when a charger is named.

    `charge_to_kwh` is the level in the battery the vehicle is charged up to
    before it sets out, and not what is added. Left out, the vehicle is charged
    to its target, or to what the task needs on top of its reserve, whichever
    is more.
    """

    vehicle_id: str
    task_id: str
    charger_id: str | None = None
    charge_to_kwh: KilowattHours | None = None
    rationale: str = ""

    @property
    def kind(self) -> str:
        return "assign"

    def to_json(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "vehicle_id": self.vehicle_id,
            "task_id": self.task_id,
            "charger_id": self.charger_id,
            "charge_to_kwh": self.charge_to_kwh,
            "rationale": self.rationale,
        }


@dataclass(frozen=True, slots=True)
class GiveUp:
    """A task is left without a vehicle: none can do it."""

    task_id: str
    reason: str
    """Why no vehicle can do it."""
    rationale: str = ""

    @property
    def kind(self) -> str:
        return "give_up"

    @property
    def vehicle_id(self) -> str | None:
        return None

    @property
    def charger_id(self) -> str | None:
        return None

    def to_json(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "task_id": self.task_id,
            "reason": self.reason,
            "rationale": self.rationale,
        }


@dataclass(frozen=True, slots=True)
class ChargePlan:
    """A charge as planned.

    When the vehicle gets to the charger, how long it waits there, and what it gets.
    """

    charger_id: str
    arrive_min: Minutes
    start_min: Minutes
    end_min: Minutes
    wait_min: Minutes
    energy_kwh: KilowattHours
    soc_before_pct: Percent
    soc_after_pct: Percent

    def to_json(self) -> dict[str, object]:
        return {
            "charger_id": self.charger_id,
            "arrive_min": self.arrive_min,
            "start_min": self.start_min,
            "end_min": self.end_min,
            "wait_min": self.wait_min,
            "energy_kwh": self.energy_kwh,
            "soc_before_pct": self.soc_before_pct,
            "soc_after_pct": self.soc_after_pct,
        }


@dataclass(frozen=True, slots=True)
class Assignment:
    """What it takes a vehicle to do a task, as planned when the task is given to it.

    The fields are those of a row of ``baseline_task_results.csv``, before
    they are rounded to its three decimals.
    """

    vehicle_id: str
    task_id: str
    charge: ChargePlan | None
    """The charge before the task; none when the vehicle sets out as it is."""
    depart_min: Minutes
    """When the vehicle leaves where it stands."""
    start_min: Minutes
    """When the task begins: never before the task is released."""
    finish_min: Minutes
    soc_before_pct: Percent
    """The charge of the vehicle when the task is given, before anything is charged."""
    soc_after_pct: Percent
    """The charge when the task is done."""
    energy_kwh: KilowattHours
    """Driving empty, also to the charger, and doing the task."""
    empty_distance_km: Kilometres
    """The way to the charger and from it to the origin, or straight to the origin."""
    on_time: bool
    tardiness_min: Minutes

    @property
    def charger_id(self) -> str | None:
        return None if self.charge is None else self.charge.charger_id

    @property
    def charge_wait_min(self) -> Minutes:
        return Minutes(0.0) if self.charge is None else self.charge.wait_min

    def to_json(self) -> dict[str, object]:
        return {
            "vehicle_id": self.vehicle_id,
            "task_id": self.task_id,
            "charge": None if self.charge is None else self.charge.to_json(),
            "depart_min": self.depart_min,
            "start_min": self.start_min,
            "finish_min": self.finish_min,
            "soc_before_pct": self.soc_before_pct,
            "soc_after_pct": self.soc_after_pct,
            "energy_kwh": self.energy_kwh,
            "empty_distance_km": self.empty_distance_km,
            "on_time": self.on_time,
            "tardiness_min": self.tardiness_min,
        }


@dataclass(frozen=True, slots=True)
class Refused:
    """An action cannot be carried out on the run as it stands, and why."""

    reason: str

    def to_json(self) -> dict[str, object]:
        return {"refused": self.reason}


Outcome = Assignment | Refused
"""What the world answers of an ``Assign``: the plan, or why there is none."""
