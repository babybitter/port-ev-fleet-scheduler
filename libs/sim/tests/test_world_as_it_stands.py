"""What the world shows of itself as a run stands: the way a vehicle is on, and what came of a task.

Both are read by whoever keeps the run for others to see (the worker, which
hands the vehicles and the tasks of a run on to the API after every decision
point). Neither is kept apart: the way is found from what the vehicle is
doing, and what came of a task from what was planned for it, since a vehicle
is held to the plan it was given. So a world read back from a saved state
shows the same of itself.

The yard here has one vehicle, V1 at N1 with 60%, doing T0 from N0 to N3: it
leaves N1 for N0 at once and is there at 2, handles from 2 to 12, and carries
the container from 12 to 19.5.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from typing import cast

import pytest

from portev.domain import Minutes
from portev.sim import (
    Action,
    Activity,
    Assign,
    Disturbance,
    DisturbanceType,
    DisturbanceUnit,
    FleetWorld,
    SimEngine,
    SimScenario,
    TaskStatus,
)
from portev.sim.fleet import TaskRecord, Way
from tests.support.fleet_run import Scripted, load
from tests.support.yard import FLEET, a_task, a_vehicle, yard

THE_TASK = a_task("T0", "N0", "N3")
"""Loaded from one end of the yard to the other: three hops, two and a half minutes each."""
V1 = a_vehicle("V1", "N1", 60.0)


def driven(scenario: SimScenario, asks: Sequence[Action], *at: float) -> SimEngine:
    """A run on `scenario` asked for `asks` at its first decision point.

    Then stepped on to each minute of `at`, decision points or not.
    """
    engine = load(scenario, Scripted({1: asks}))
    engine.step_to()
    for minute in at:
        engine.step_to(Minutes(minute), stop_at_decision_point=False)
    return engine


def the_world(engine: SimEngine) -> FleetWorld:
    """The world of the run as what it is: the engine keeps it as any world."""
    return cast(FleetWorld, engine.world)


def the_task() -> SimScenario:
    return yard((THE_TASK,), vehicles=(V1,))


def an_outage(charger_id: str, start: float, duration: float) -> Disturbance:
    return Disturbance(
        "D1",
        DisturbanceType.CHARGER_OUTAGE,
        Minutes(start),
        Minutes(duration),
        charger_id,
        1.0,
        DisturbanceUnit.CHARGER_COUNT,
    )


# --- the way a vehicle is on ----------------------------------------------------------------


def the_way(engine: SimEngine, vehicle_id: str) -> tuple[Way, list[str]]:
    world = the_world(engine)
    found = world.move_of(world.vehicles[vehicle_id])
    assert isinstance(found, tuple)
    return found


def test_a_vehicle_that_stands_is_on_no_way() -> None:
    engine = driven(the_task(), ())

    world = the_world(engine)
    assert world.vehicles["V1"].activity is Activity.IDLE
    assert world.move_of(world.vehicles["V1"]) is None


def test_a_vehicle_going_empty_to_its_task_is_on_the_way_to_its_origin() -> None:
    engine = driven(the_task(), (Assign("V1", "T0"),), 1.0)

    way, path = the_way(engine, "V1")

    assert the_world(engine).vehicles["V1"].activity is Activity.MOVING_EMPTY
    assert (way.from_node, way.to_node, way.depart_min, way.arrive_min) == (
        "N1",
        "N0",
        Minutes(0.0),
        Minutes(2.0),
    )
    assert path == ["N1", "N0"]


def test_a_vehicle_carrying_its_task_is_on_the_loaded_way_and_passes_every_node() -> None:
    engine = driven(the_task(), (Assign("V1", "T0"),), 15.0)

    way, path = the_way(engine, "V1")

    assert the_world(engine).vehicles["V1"].activity is Activity.MOVING_LOADED
    assert (way.from_node, way.to_node, way.depart_min, way.arrive_min) == (
        "N0",
        "N3",
        Minutes(12.0),
        Minutes(19.5),
    )
    assert path == ["N0", "N1", "N2", "N3"]


def test_a_vehicle_that_must_charge_first_is_on_its_way_to_the_charger() -> None:
    # V0 at N0 with 20% does a task from N2 by way of C2, at N2: on the way from 0 to 4.
    scenario = yard((a_task("T0", "N2", "N3"),), vehicles=FLEET[:1])
    engine = driven(scenario, (Assign("V0", "T0", "C2"),), 1.0)

    way, path = the_way(engine, "V0")

    assert the_world(engine).vehicles["V0"].activity is Activity.MOVING_EMPTY
    assert (way.from_node, way.to_node, way.arrive_min) == ("N0", "N2", Minutes(4.0))
    assert path == ["N0", "N1", "N2"]


def test_a_vehicle_going_on_from_a_charger_is_on_the_way_to_its_task() -> None:
    # V0 does a task from N1 by way of C2: charged there from 4 to 68, then on to N1 from 68 to 70.
    scenario = yard((a_task("T0", "N1", "N3"),), vehicles=FLEET[:1])
    engine = driven(scenario, (Assign("V0", "T0", "C2"),), 69.0)

    way, path = the_way(engine, "V0")

    assert the_world(engine).vehicles["V0"].activity is Activity.MOVING_EMPTY
    assert the_world(engine).vehicles["V0"].work[0].charge is not None
    assert (way.from_node, way.to_node, way.depart_min, way.arrive_min) == (
        "N2",
        "N1",
        Minutes(68.0),
        Minutes(70.0),
    )
    assert path == ["N2", "N1"]


def test_a_vehicle_left_to_arrive_after_its_charger_was_taken_is_on_that_way() -> None:
    scenario = yard((THE_TASK,), vehicles=FLEET[:1])
    engine = driven(scenario, (Assign("V0", "T0", "C2"),))
    engine.inject(an_outage("C2", 2.0, 8.0))
    engine.step_to(Minutes(3.0), stop_at_decision_point=False)

    world = the_world(engine)
    assert world.vehicles["V0"].work == []
    way, path = the_way(engine, "V0")

    assert (way.from_node, way.to_node, way.arrive_min) == ("N0", "N2", Minutes(4.0))
    assert path == ["N0", "N1", "N2"]


def test_a_world_read_back_shows_the_same_way_and_the_same_task() -> None:
    engine = driven(the_task(), (Assign("V1", "T0"),), 15.0)
    state = json.loads(json.dumps(engine.export_state()))

    taken_up = SimEngine.resume(engine.scenario, FleetWorld(engine.scenario), Scripted({}), state)
    world = the_world(taken_up)

    assert world.move_of(world.vehicles["V1"]) == the_way(engine, "V1")
    assert world.tasks["T0"].actual_start_min == Minutes(2.0)


# --- what came of a task ----------------------------------------------------------------------


def test_nothing_has_come_of_a_task_that_no_vehicle_has_been_given() -> None:
    engine = driven(the_task(), ())

    task = the_world(engine).tasks["T0"]
    assert task.status is TaskStatus.RELEASED
    assert (task.actual_start_min, task.actual_finish_min, task.tardiness_min, task.on_time) == (
        None,
        None,
        None,
        None,
    )


def test_a_task_that_is_given_is_planned_and_not_yet_begun() -> None:
    engine = driven(the_task(), (Assign("V1", "T0"),))

    task = the_world(engine).tasks["T0"]
    assert task.status is TaskStatus.ASSIGNED
    assert (task.planned_start_min, task.planned_finish_min) == (Minutes(2.0), Minutes(19.5))
    assert (task.actual_start_min, task.actual_finish_min, task.tardiness_min, task.on_time) == (
        None,
        None,
        None,
        None,
    )


def test_a_task_that_has_begun_has_begun_when_it_was_to() -> None:
    engine = driven(the_task(), (Assign("V1", "T0"),), 15.0)

    task = the_world(engine).tasks["T0"]
    assert task.status is TaskStatus.STARTED
    assert task.actual_start_min == Minutes(2.0)
    assert (task.actual_finish_min, task.tardiness_min, task.on_time) == (None, None, None)


def test_a_task_that_is_finished_says_when_how_late_and_whether_on_time() -> None:
    scenario = yard(
        (THE_TASK, a_task("T1", "N1", "N3", deadline_min=10.0)),
        vehicles=(V1,),
    )
    engine = driven(scenario, (Assign("V1", "T0"), Assign("V1", "T1")), 100.0)

    on_time, late = the_world(engine).tasks["T0"], the_world(engine).tasks["T1"]
    # T1: back empty from N3 to N1 from 19.5 to 23.5, handled to 33.5, carried to 38.5.
    assert (on_time.status, on_time.actual_start_min, on_time.actual_finish_min) == (
        TaskStatus.COMPLETED,
        Minutes(2.0),
        Minutes(19.5),
    )
    assert (on_time.tardiness_min, on_time.on_time) == (Minutes(0.0), True)
    assert (late.status, late.actual_start_min, late.actual_finish_min) == (
        TaskStatus.COMPLETED,
        Minutes(23.5),
        Minutes(38.5),
    )
    assert (late.tardiness_min, late.on_time) == (Minutes(28.5), False)


def test_a_task_finished_after_the_shift_is_finished_on_paper() -> None:
    # The shift ends at 15, with the task under way since 2: it is done on paper at 19.5.
    scenario = yard(
        (THE_TASK,), vehicles=(V1,), shift_length_min=Minutes(15.0), chargers_until=Minutes(15.0)
    )
    engine = driven(scenario, (Assign("V1", "T0"),), 15.0)

    task = the_world(engine).tasks["T0"]
    assert task.status is TaskStatus.COMPLETED_AFTER_SHIFT
    assert task.actual_finish_min == Minutes(19.5)


@pytest.mark.parametrize("status", sorted(TaskStatus, key=str))
def test_what_came_of_a_task_follows_from_its_status_and_its_plan(status: TaskStatus) -> None:
    known = a_task("T0", "N0", "N3", deadline_min=15.0)
    begun = status in (TaskStatus.STARTED, TaskStatus.COMPLETED, TaskStatus.COMPLETED_AFTER_SHIFT)
    over = status in (TaskStatus.COMPLETED, TaskStatus.COMPLETED_AFTER_SHIFT)
    record = TaskRecord(known, status, "V1" if begun else None, Minutes(2.0), Minutes(19.5))

    assert record.actual_start_min == (Minutes(2.0) if begun else None)
    assert record.actual_finish_min == (Minutes(19.5) if over else None)
    assert record.tardiness_min == (Minutes(4.5) if over else None)
    assert record.on_time is (False if over else None)
    assert replace(record) == record
