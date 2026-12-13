"""A vehicle on the road: going empty to a node, and going empty to where a task
starts and doing it.

Ported from the prototype: ``_direct_candidate`` of ``prototype/engine.py``.

Disturbances are not in it. They change how long a trip takes, and so belong
to the simulation, which knows when they happen.
"""

from __future__ import annotations

from dataclasses import dataclass

from portev.domain.energy import leg_energy_kwh
from portev.domain.errors import DomainError
from portev.domain.network import Leg, TravelMatrix
from portev.domain.tasks import Task
from portev.domain.units import Kilometres, KilowattHours, Minutes, Percent
from portev.domain.vehicles import Vehicle, VehicleState


def departure_for(
    available_from_min: Minutes, release_min: Minutes, travel_min: Minutes
) -> Minutes:
    """When a vehicle leaves for somewhere it has to be at `release_min`.

    As late as gets it there for then, and never before it is free. A vehicle
    that is free early enough sets out in time to arrive just as the task is
    released; it does not stand waiting at the origin.
    """
    return max(available_from_min, Minutes(release_min - travel_min))


@dataclass(frozen=True, slots=True)
class Trip:
    """A vehicle going empty from where it stands to one node."""

    vehicle: Vehicle
    to_node: str
    leg: Leg
    departure_min: Minutes
    arrival_min: Minutes
    energy_kwh: KilowattHours
    soc_before_pct: Percent
    soc_after_pct: float
    """Told as it is: also below the reserve, also below 0."""
    keeps_reserve: bool

    @property
    def travel_min(self) -> Minutes:
        return self.leg.travel_min

    def state_after(self) -> VehicleState:
        """The vehicle as it arrives, free from the moment it does.

        Refused when the battery could not have paid for the way: the SOC would
        be below 0, and no vehicle is ever in such a state.
        """
        return VehicleState(
            self.vehicle, self.to_node, Percent(self.soc_after_pct), self.arrival_min
        )


def empty_trip(
    state: VehicleState,
    to_node: str,
    travel: TravelMatrix,
    *,
    leaves_at: Minutes | None = None,
) -> Trip:
    """The vehicle of `state` going empty to `to_node`, as soon as it is free.

    `leaves_at` names another minute to leave, for a vehicle that holds back so
    as to arrive on time.
    """
    departure = state.available_from_min if leaves_at is None else leaves_at
    return _go_empty(state, to_node, travel.empty(state.node_id, to_node), departure)


def _go_empty(state: VehicleState, to_node: str, leg: Leg, departure_min: Minutes) -> Trip:
    if departure_min < state.available_from_min:
        raise DomainError(
            f"{state.name} is free from {state.available_from_min}"
            f" and cannot leave at {departure_min}."
        )
    vehicle = state.vehicle
    energy_kwh = leg_energy_kwh(leg.distance_km, vehicle.empty_kwh_per_km)
    soc_kwh = KilowattHours(state.soc_kwh - energy_kwh)
    return Trip(
        vehicle,
        to_node,
        leg,
        departure_min,
        Minutes(departure_min + leg.travel_min),
        energy_kwh,
        state.soc_pct,
        vehicle.soc_pct_at(soc_kwh),
        soc_kwh >= state.reserve_kwh,
    )


@dataclass(frozen=True, slots=True)
class Execution:
    """What it takes a vehicle to go empty to where a task starts and to do it."""

    vehicle: Vehicle
    task: Task
    empty: Leg
    """The way from where the vehicle stands to the origin of the task."""
    departure_min: Minutes
    start_min: Minutes
    """When the task begins: never before the task is released."""
    finish_min: Minutes
    energy_kwh: KilowattHours
    """Energy of driving empty and of doing the task."""
    soc_before_pct: Percent
    soc_after_pct: float
    """Told as it is: also below the reserve, also below 0."""
    keeps_reserve: bool

    @property
    def empty_distance_km(self) -> Kilometres:
        return self.empty.distance_km

    @property
    def tardiness_min(self) -> Minutes:
        return self.task.tardiness_at(self.finish_min)

    @property
    def on_time(self) -> bool:
        return self.task.is_on_time_at(self.finish_min)

    def finishes_by(self, end_min: Minutes) -> bool:
        """True when the task is finished by `end_min`, that minute included."""
        return self.finish_min <= end_min

    @property
    def soc_required_before_pct(self) -> float:
        """The SOC the vehicle has to start with to keep its reserve after all of this.

        It is said to explain a refusal. Whether the reserve is kept is decided
        by `keeps_reserve`, which takes the way the numbers are added into account.
        """
        return self.vehicle.soc_pct_at(KilowattHours(self.energy_kwh + self.vehicle.reserve_kwh))

    def state_after(self) -> VehicleState:
        """The vehicle when it is done: where the task left it, with what is left,
        free from the finish.

        Refused when the battery could not have paid for it all: the SOC would
        be below 0, and no vehicle is ever in such a state.
        """
        return VehicleState(
            self.vehicle,
            self.task.destination_node,
            Percent(self.soc_after_pct),
            self.finish_min,
        )


def estimate(state: VehicleState, task: Task, travel: TravelMatrix) -> Execution:
    """What it takes the vehicle of `state` to go empty to where `task` starts and to do it."""
    empty = travel.empty(state.node_id, task.origin_node)
    departure = departure_for(state.available_from_min, task.release_min, empty.travel_min)
    there = _go_empty(state, task.origin_node, empty, departure)
    start = max(task.release_min, there.arrival_min)
    finish = Minutes(start + task.loaded_travel_min + task.handling_min)
    energy_kwh = KilowattHours(there.energy_kwh + task.energy_kwh)
    soc_kwh = KilowattHours(state.soc_kwh - energy_kwh)
    return Execution(
        state.vehicle,
        task,
        empty,
        departure,
        start,
        finish,
        energy_kwh,
        state.soc_pct,
        state.vehicle.soc_pct_at(soc_kwh),
        soc_kwh >= state.reserve_kwh,
    )
