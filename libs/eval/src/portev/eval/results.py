"""What came of the tasks and the charges of a run, read off what the run said.

A run says everything as events, numbered in the order they happen. From them
each task is followed, as the columns of ``baseline_task_results.csv`` have it,
and each charge that was plugged in. These are what the KPI of a run are
computed from, and what is written beside them.

A task is followed from its last giving. What a giving cost before the task
was taken back is kept apart: it is energy the shift used, though no task's
result carries it. A vehicle is followed as it goes. The arrival at the end of
a way says which task the way is for; the departure before it says whether the
way is empty, to a charger or to the task, and what was in the battery as the
vehicle set out. The charge events say nothing of the task: a charge that ran
its course is left with the vehicle until its next stop says which task it was
for. What is in the battery is read where the events tell it, and never worked
out again.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from portev.domain import (
    Kilometres,
    KilowattHours,
    Kilowatts,
    Minutes,
    Percent,
    Vehicle,
    leg_energy_kwh,
)
from portev.sim.events import Event, on_the_clock
from portev.sim.fleet import (
    ARRIVED,
    ASSIGNED,
    CHARGE_ENDED,
    CHARGE_STARTED,
    COMPLETED,
    DEPARTED,
    IDLE,
    RELEASED,
    STARTED,
    UNASSIGNED,
)
from portev.sim.scenario import SimScenario

DONE = "completed"
DONE_AFTER_SHIFT = "completed_after_shift"
LEFT_ALONE = "unassigned_no_feasible_vehicle"
"""How a task came out, as the result contract names it."""

TO_CHARGER = "to_charger"
EMPTY = "empty"
LOADED = "loaded"
"""Why a vehicle set out, as its departure says."""

OVER = frozenset({"target_reached", "need_covered"})
"""Why a charge ends when nothing cut it short."""

WITHIN_A_ROUNDING_KWH = 1e-9
"""What a charge read in percentages may fall short of the reserve by and still be at it."""

WRITTEN_AT = 3
"""The decimals a result is written to, as the result files of the data set are."""
KM_WRITTEN_AT = 4
"""The decimals a distance is written to."""


@dataclass(frozen=True, slots=True)
class ChargeSession:
    """A charge that was plugged in: what the charger gave and how long the vehicle waited.

    `task_id` is the task the vehicle charged for, once it went on to it and
    the charge ran its course; none for a charge cut short, which belongs to a
    giving that was taken back.
    """

    session_id: str
    vehicle_id: str
    charger_id: str
    arrive_min: Minutes
    start_min: Minutes
    end_min: Minutes | None
    """None when the run ended with the vehicle still plugged in."""
    wait_min: Minutes
    energy_kwh: KilowattHours
    soc_before_pct: Percent
    soc_after_pct: Percent | None
    power_kw: Kilowatts
    ended_with: str | None
    """Why the charge ended; none while it is still going."""
    task_id: str | None

    def to_json(self) -> dict[str, object]:
        return {
            "session_id": self.session_id,
            "vehicle_id": self.vehicle_id,
            "charger_id": self.charger_id,
            "arrive_min": self.arrive_min,
            "start_min": self.start_min,
            "end_min": self.end_min,
            "wait_min": self.wait_min,
            "energy_kwh": self.energy_kwh,
            "soc_before_pct": self.soc_before_pct,
            "soc_after_pct": self.soc_after_pct,
            "power_kw": self.power_kw,
            "ended_with": self.ended_with,
            "task_id": self.task_id,
        }


@dataclass(frozen=True, slots=True)
class TaskResult:
    """How one task of a run went.

    The fields are those of a row of ``baseline_task_results.csv``, under the
    names of the KPI contract, before they are rounded to the decimals of the
    file.
    """

    scenario_id: str
    task_id: str
    status: str
    vehicle_id: str | None
    release_min: Minutes
    deadline_min: Minutes
    task_start_min: Minutes | None
    task_finish_min: Minutes | None
    tardiness_min: Minutes | None
    on_time: bool
    charger_id: str | None
    charge_wait_min: Minutes
    charge_kwh: KilowattHours
    soc_before_pct: Percent | None
    soc_after_pct: Percent | None
    energy_kwh: KilowattHours
    empty_distance_km: Kilometres
    reserve_kept: bool
    """False when the battery was under its reserve as the task was done."""

    @property
    def is_done(self) -> bool:
        """The task was done, in the shift or after it."""
        return self.status in (DONE, DONE_AFTER_SHIFT)

    @property
    def is_done_in_the_shift(self) -> bool:
        return self.status == DONE

    def to_json(self) -> dict[str, object]:
        """The result as the contract writes it: numbers to the decimals of the result files."""
        return {
            "scenario_id": self.scenario_id,
            "task_id": self.task_id,
            "status": self.status,
            "vehicle_id": self.vehicle_id,
            "release_min": self.release_min,
            "deadline_min": self.deadline_min,
            "task_start_min": _written(self.task_start_min),
            "task_finish_min": _written(self.task_finish_min),
            "tardiness_min": _written(self.tardiness_min),
            "on_time": self.on_time,
            "charger_id": self.charger_id,
            "charge_wait_min": round(self.charge_wait_min, WRITTEN_AT),
            "charge_kwh": round(self.charge_kwh, WRITTEN_AT),
            "soc_before_pct": _written(self.soc_before_pct),
            "soc_after_pct": _written(self.soc_after_pct),
            "energy_kwh": round(self.energy_kwh, WRITTEN_AT),
            "empty_distance_km": round(self.empty_distance_km, KM_WRITTEN_AT),
        }


@dataclass(frozen=True, slots=True)
class WhatCameOfIt:
    """The tasks and the charges of a run as it ended, and what else the shift spent."""

    tasks: tuple[TaskResult, ...]
    """In the order of the scenario."""
    sessions: tuple[ChargeSession, ...]
    """In the order they were plugged in."""
    uncarried_kwh: KilowattHours
    """Energy of ways and of work that no task's result carries.

    A giving that was taken back, or one of a task that never began.
    """
    working_min: Minutes
    """Minutes of the shift vehicles spent on tasks: driving empty for them, taking them up,
    carrying them. A task done on paper after the shift counts to the end of the shift only."""

    @property
    def energy_used_kwh(self) -> KilowattHours:
        """Energy the run used for driving and handling, whoever it was for."""
        return KilowattHours(
            self.uncarried_kwh + sum(task.energy_kwh for task in self.tasks if task.is_done)
        )


def _written(value: float | None) -> float | None:
    return None if value is None else round(value, WRITTEN_AT)


# --- following the run ------------------------------------------------------------------------


@dataclass
class _Giving:
    """What has come of a task since it was last given.

    A task that was never given is a giving that nothing was done for.
    """

    given_at: int = -1
    """The number of the event that gave the task."""
    vehicle_id: str | None = None
    came_out: str | None = None
    """None until the task is done, or left without a vehicle."""
    start_min: Minutes | None = None
    finish_min: Minutes | None = None
    tardiness_min: Minutes | None = None
    on_time: bool = False
    soc_before_pct: Percent | None = None
    soc_after_pct: Percent | None = None
    empty_km: float = 0.0
    way_kwh: float = 0.0
    task_kwh: float = 0.0
    charge: tuple[str, Minutes, float] | None = None
    spent_min: float = 0.0

    @property
    def driving_kwh(self) -> float:
        return self.way_kwh + self.task_kwh


@dataclass(frozen=True, slots=True)
class _SetOut:
    """A vehicle on a way: why it set out, with what, and when."""

    purpose: str
    soc_pct: Percent
    depart_min: Minutes
    set_out_at: int
    """The number of the event of its departure."""


@dataclass
class _Vehicle:
    """A vehicle as it is followed: what it set out for, and what it has at rest."""

    vehicle: Vehicle
    resting_soc_pct: Percent | None = None
    set_out: _SetOut | None = None
    plugged: tuple[int, ChargeSession] | None = None
    """A charge that ran its course and has not been said to be for a task yet."""
    session: ChargeSession | None = None


def _number(payload: Mapping[str, object], key: str) -> float:
    found = payload.get(key)
    if not isinstance(found, (int, float)) or isinstance(found, bool):
        raise ValueError(f"an event says {found!r} where a number is looked for: {key}")
    return float(found)


def _text(payload: Mapping[str, object], key: str) -> str:
    found = payload.get(key)
    if not isinstance(found, str):
        raise ValueError(f"an event says {found!r} where a text is looked for: {key}")
    return found


def keeps_its_reserve(vehicle: Vehicle, soc_pct: Percent | None) -> bool:
    """Whether the battery is at its reserve, read in kilowatt hours as the reserve is.

    The event tells the charge in percentages. Back in kilowatt hours it can be
    short of the reserve by a rounding of that telling, which is no violation.
    """
    if soc_pct is None:
        return True
    return soc_pct / 100.0 * vehicle.battery_capacity_kwh >= (
        vehicle.reserve_kwh - WITHIN_A_ROUNDING_KWH
    )


def _claim(road: _Vehicle, giving: _Giving, task_id: str, sessions: list[ChargeSession]) -> None:
    """The charge the vehicle was unplugged from is the charge of the task it has come to.

    A charge that ran its course was for the task the vehicle goes on to; the
    vehicle's next stop is that task's. What it had as it was plugged in is
    what it had when the task was given, when it charged where it stood.
    """
    if road.plugged is None:
        return
    at, session = road.plugged
    road.plugged = None
    sessions[at] = replace(session, task_id=task_id)
    giving.charge = (session.charger_id, session.wait_min, session.energy_kwh)
    if giving.soc_before_pct is None:
        giving.soc_before_pct = session.soc_before_pct


def read_off(scenario: SimScenario, events: Sequence[Event]) -> WhatCameOfIt:
    """The tasks and the charges of a run, read off everything it said, in order.

    A task is done, or left without a vehicle, as the run said. One that had
    not begun when the run stopped, whether it waited for a vehicle or had one
    that never came to it, is left without one as far as the result goes: the
    contract has that one status for a task that was not done.
    """
    givens = {task_id: _Giving() for task_id in scenario.tasks}
    dynamic_windows: dict[str, tuple[Minutes, Minutes]] = {}
    vehicles = {vehicle_id: _Vehicle(vehicle) for vehicle_id, vehicle in scenario.vehicles.items()}
    shift_end = scenario.shift_length_min
    sessions: list[ChargeSession] = []
    uncarried_kwh = 0.0
    spent_min = 0.0

    for event in events:
        payload = event.payload
        road = vehicles.get(event.entity)
        if event.type == RELEASED and event.entity not in scenario.tasks:
            givens.setdefault(event.entity, _Giving())
            dynamic_windows[event.entity] = (
                Minutes(_number(payload, "release_min")),
                Minutes(_number(payload, "deadline_min")),
            )
            continue
        if event.type == ASSIGNED:
            # Given again after it was taken back: what the last giving cost is the shift's now.
            giving = givens.setdefault(event.entity, _Giving())
            uncarried_kwh += giving.driving_kwh
            spent_min += giving.spent_min
            givens[event.entity] = _Giving(given_at=event.seq)
        elif event.type == IDLE and road is not None:
            road.resting_soc_pct = Percent(_number(payload, "soc_pct"))
        elif event.type == DEPARTED and road is not None:
            road.set_out = _SetOut(
                _text(payload, "purpose"),
                Percent(_number(payload, "soc_pct")),
                Minutes(_number(payload, "depart_min")),
                event.seq,
            )
        elif event.type == ARRIVED and road is not None:
            set_out = road.set_out
            if set_out is None:
                raise ValueError(f"{event.entity} is said to arrive without having set out")
            road.set_out = None
            road.resting_soc_pct = Percent(_number(payload, "soc_pct"))
            task_id = _text(payload, "task_id")
            giving = givens[task_id]
            distance_km = _number(payload, "distance_km")
            if set_out.set_out_at < giving.given_at:
                # An outage lets a vehicle finish the way to the charger it was on, and takes
                # back what it was to do there. The way was for a giving that is over.
                uncarried_kwh += _way_kwh(distance_km, road)
                continue
            if set_out.purpose == LOADED:
                # Carried to where it goes: what is left is what is left when the task is done.
                giving.soc_after_pct = road.resting_soc_pct
                continue
            # Come for the task, or for the charger it charges at first: what the vehicle set
            # out with is what it had when the task was given.
            _claim(road, giving, task_id, sessions)
            if giving.soc_before_pct is None:
                giving.soc_before_pct = set_out.soc_pct
            giving.empty_km += distance_km
            giving.way_kwh += _way_kwh(distance_km, road)
            if set_out.purpose == EMPTY:
                giving.spent_min += _number(payload, "arrive_min") - set_out.depart_min
        elif event.type == CHARGE_STARTED and road is not None:
            charger_id = _text(payload, "charger_id")
            start_min = _number(payload, "start_min")
            # How long a vehicle waited for a charger is the time between its coming there and
            # its being plugged in: what the waiting is, to the kernel.
            wait_min = _number(payload, "wait_min")
            road.session = ChargeSession(
                f"CS{len(sessions) + 1}",
                event.entity,
                charger_id,
                Minutes(start_min - wait_min),
                Minutes(start_min),
                None,
                Minutes(wait_min),
                KilowattHours(0.0),
                Percent(_number(payload, "soc_before_pct")),
                None,
                scenario.chargers[charger_id].power_kw,
                None,
                None,
            )
            sessions.append(road.session)
        elif event.type == CHARGE_ENDED and road is not None:
            opened = road.session
            if opened is None:
                raise ValueError(f"{event.entity} is said to be unplugged without being plugged in")
            ended = replace(
                opened,
                end_min=Minutes(_number(payload, "end_min")),
                energy_kwh=KilowattHours(_number(payload, "energy_kwh")),
                soc_after_pct=Percent(_number(payload, "soc_after_pct")),
                ended_with=_text(payload, "reason"),
            )
            at = sessions.index(opened)
            sessions[at] = ended
            road.session = None
            road.resting_soc_pct = ended.soc_after_pct
            if ended.ended_with in OVER:
                road.plugged = (at, ended)
        elif event.type == STARTED and event.entity in givens:
            giving = givens[event.entity]
            vehicle_id = _text(payload, "vehicle_id")
            _claim(vehicles[vehicle_id], giving, event.entity, sessions)
            giving.vehicle_id = vehicle_id
            giving.start_min = Minutes(_number(payload, "start_min"))
            if giving.soc_before_pct is None:
                giving.soc_before_pct = vehicles[vehicle_id].resting_soc_pct
        elif event.type == COMPLETED and event.entity in givens:
            giving = givens[event.entity]
            vehicle_id = _text(payload, "vehicle_id")
            start_min = _number(payload, "start_min")
            finish_min = _number(payload, "finish_min")
            found = payload.get("on_time")
            if not isinstance(found, bool):
                raise ValueError(f"an event says {found!r} of whether {event.entity} is on time")
            giving.vehicle_id = vehicle_id
            giving.start_min = Minutes(start_min)
            giving.finish_min = Minutes(finish_min)
            giving.tardiness_min = Minutes(_number(payload, "tardiness_min"))
            giving.on_time = found
            giving.task_kwh = _number(payload, "energy_kwh")
            # Past the end of the shift the vehicle worked no minute the shift had.
            giving.spent_min += min(finish_min, shift_end) - start_min
            # On the clock, as the kernel tells minutes apart.
            after_the_shift = on_the_clock(Minutes(finish_min)) > on_the_clock(shift_end)
            giving.came_out = DONE_AFTER_SHIFT if after_the_shift else DONE
            if giving.soc_after_pct is None:
                giving.soc_after_pct = vehicles[vehicle_id].resting_soc_pct
        elif event.type == UNASSIGNED and event.entity in givens:
            givens[event.entity].came_out = LEFT_ALONE

    windows: list[tuple[str, Minutes, Minutes]] = [
        (task_id, task.release_min, task.deadline_min) for task_id, task in scenario.tasks.items()
    ]
    windows.extend(
        (task_id, rel_min, dl_min) for task_id, (rel_min, dl_min) in dynamic_windows.items()
    )
    results: list[TaskResult] = []
    for task_id, release_min, deadline_min in windows:
        giving = givens[task_id]
        spent_min += giving.spent_min
        done = giving.came_out in (DONE, DONE_AFTER_SHIFT)
        if not done:
            # Left without a vehicle, as far as the result goes: nothing of what was done
            # towards it is a task's result.
            uncarried_kwh += giving.driving_kwh
        road = None if giving.vehicle_id is None else vehicles[giving.vehicle_id]
        charge = giving.charge if done else None
        results.append(
            TaskResult(
                scenario_id=scenario.scenario_id,
                task_id=task_id,
                status=LEFT_ALONE if giving.came_out is None else giving.came_out,
                vehicle_id=giving.vehicle_id if done else None,
                release_min=release_min,
                deadline_min=deadline_min,
                task_start_min=giving.start_min if done else None,
                task_finish_min=giving.finish_min if done else None,
                tardiness_min=giving.tardiness_min if done else None,
                on_time=giving.on_time if done else False,
                charger_id=None if charge is None else charge[0],
                charge_wait_min=Minutes(0.0 if charge is None else charge[1]),
                charge_kwh=KilowattHours(0.0 if charge is None else charge[2]),
                soc_before_pct=giving.soc_before_pct if done else None,
                soc_after_pct=giving.soc_after_pct if done else None,
                energy_kwh=KilowattHours(giving.driving_kwh if done else 0.0),
                empty_distance_km=Kilometres(giving.empty_km if done else 0.0),
                reserve_kept=road is None or keeps_its_reserve(road.vehicle, giving.soc_after_pct),
            )
        )
    return WhatCameOfIt(
        tuple(results), tuple(sessions), KilowattHours(uncarried_kwh), Minutes(spent_min)
    )


def _way_kwh(distance_km: float, road: _Vehicle) -> float:
    """What a way of `distance_km` takes out of the battery of the vehicle driving it empty."""
    return leg_energy_kwh(Kilometres(distance_km), road.vehicle.empty_kwh_per_km)
