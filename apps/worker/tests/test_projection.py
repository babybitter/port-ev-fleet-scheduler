"""The vehicles, the tasks and the chargers of a run as its tables hold them.

After every stop of a run the worker hands them on to the API, which writes
them as the projection of the run. They are read off what the world keeps, so
that nothing is worked out twice. The yard's numbers are round, so each of
them can be checked by hand.

V1 at N1 with 60% doing T0 from N0 to N3: it leaves at once, is at N0 at 2,
handles from 2 to 12, and carries the container from 12 to 19.5. V0 at N0
with 20% does a task from N2 by way of the charger C2 at N2: on the way from
0 to 4, charged there from 4 to 68.
"""

from __future__ import annotations

from typing import cast

from portev.contracts import TaskStateRecord, VehicleStateRecord
from portev.domain import Minutes, Vehicle
from portev.sim import Action, Assign, FleetWorld, GiveUp, SimScenario
from portev.worker.projection import reservations_of, tasks_of, vehicles_of
from tests.support.fleet_run import Scripted, load
from tests.support.yard import FLEET, a_task, a_vehicle, yard

THE_TASK = a_task("T0", "N0", "N3")
V1 = a_vehicle("V1", "N1", 60.0)
THE_LATE_TASK = a_task("T1", "N0", "N3", deadline_min=15.0)
BY_THE_CHARGER = a_task("T0", "N2", "N3")


def the_world(scenario: SimScenario, asks: tuple[Action, ...], *at: float) -> FleetWorld:
    """The world of a run on `scenario` after its first decision point and the minutes `at`.

    It asked for `asks` there, and was then stepped on to each minute in `at`.
    """
    engine = load(scenario, Scripted({1: asks}))
    engine.step_to()
    for minute in at:
        engine.step_to(Minutes(minute), stop_at_decision_point=False)
    return cast(FleetWorld, engine.world)


def one_vehicle(which: Vehicle) -> SimScenario:
    """The yard with the one task and `which` of its vehicles."""
    return yard((THE_TASK,), vehicles=(which,))


def the_vehicle(world: FleetWorld, vehicle_id: str) -> VehicleStateRecord:
    return next(record for record in vehicles_of(world) if record.vehicle_id == vehicle_id)


def the_task(world: FleetWorld, task_id: str) -> TaskStateRecord:
    return next(record for record in tasks_of(world) if record.task_id == task_id)


# --- the vehicles ------------------------------------------------------------------------------


def test_a_vehicle_going_empty_to_its_task_is_said_to_be_on_its_way_to_the_origin() -> None:
    world = the_world(one_vehicle(V1), (Assign("V1", "T0"),), 1.0)

    vehicle = the_vehicle(world, "V1")

    assert (
        vehicle.vehicle_id,
        vehicle.node_id,
        vehicle.activity,
        vehicle.current_task_id,
        vehicle.target_node,
        vehicle.path,
        vehicle.move_t0,
        vehicle.move_t1,
        vehicle.free_from_min,
        vehicle.quality_status,
    ) == (
        "V1",
        "N1",
        "moving_empty",
        "T0",
        "N0",
        ["N1", "N0"],
        0.0,
        2.0,
        19.5,
        "valid",
    )
    assert 0.0 < vehicle.soc_pct <= 60.0


def test_a_vehicle_carrying_its_task_is_said_to_pass_every_node_on_the_way() -> None:
    world = the_world(one_vehicle(V1), (Assign("V1", "T0"),), 15.0)

    vehicle = the_vehicle(world, "V1")

    assert (vehicle.activity, vehicle.target_node, vehicle.path) == (
        "moving_loaded",
        "N3",
        ["N0", "N1", "N2", "N3"],
    )
    assert (vehicle.move_t0, vehicle.move_t1) == (12.0, 19.5)


def test_a_vehicle_that_must_charge_first_is_said_to_be_on_its_way_to_the_charger() -> None:
    world = the_world(yard((BY_THE_CHARGER,), vehicles=FLEET[:1]), (Assign("V0", "T0", "C2"),), 1.0)

    vehicle = the_vehicle(world, "V0")

    assert (vehicle.activity, vehicle.current_task_id, vehicle.target_node) == (
        "moving_empty",
        "T0",
        "N2",
    )
    assert (vehicle.path, vehicle.move_t0, vehicle.move_t1) == (["N0", "N1", "N2"], 0.0, 4.0)


def test_a_vehicle_that_stands_is_said_to_be_on_no_way_and_hold_no_task() -> None:
    world = the_world(one_vehicle(V1), ())

    vehicle = the_vehicle(world, "V1")

    assert (vehicle.activity, vehicle.current_task_id) == ("idle", None)
    assert (vehicle.target_node, vehicle.path, vehicle.move_t0, vehicle.move_t1) == (None,) * 4
    assert (vehicle.node_id, vehicle.soc_pct, vehicle.free_from_min) == ("N1", 60.0, 0.0)


def test_every_vehicle_is_said_once_in_the_order_of_its_name() -> None:
    world = the_world(yard((THE_TASK,), vehicles=FLEET), ())

    assert [record.vehicle_id for record in vehicles_of(world)] == ["V0", "V1", "V2"]
    assert [record.soc_pct for record in vehicles_of(world)] == [20.0, 60.0, 18.0]


# --- the tasks ---------------------------------------------------------------------------------


def test_a_task_given_to_a_vehicle_is_said_with_it_and_what_was_planned_for_it() -> None:
    world = the_world(one_vehicle(V1), (Assign("V1", "T0"),), 1.0)

    task = the_task(world, "T0")

    assert (
        task.vehicle_id,
        task.status,
        task.plan_version,
        task.planned_start_min,
        task.planned_finish_min,
    ) == ("V1", "assigned", 1, 2.0, 19.5)
    assert (task.actual_start_min, task.actual_finish_min, task.tardiness_min, task.on_time) == (
        None,
    ) * 4


def test_a_task_that_has_begun_is_said_with_when() -> None:
    world = the_world(one_vehicle(V1), (Assign("V1", "T0"),), 3.0)

    task = the_task(world, "T0")

    assert (task.status, task.actual_start_min) == ("started", 2.0)
    assert (task.actual_finish_min, task.tardiness_min, task.on_time) == (None,) * 3


def test_a_task_that_is_done_in_time_is_said_with_when_and_that_it_was() -> None:
    world = the_world(one_vehicle(V1), (Assign("V1", "T0"),), 20.0)

    task = the_task(world, "T0")

    assert (task.status, task.actual_finish_min, task.tardiness_min, task.on_time) == (
        "completed",
        19.5,
        0.0,
        True,
    )


def test_a_task_that_is_done_late_is_said_with_how_late() -> None:
    world = the_world(yard((THE_LATE_TASK,), vehicles=(V1,)), (Assign("V1", "T1"),), 20.0)

    task = the_task(world, "T1")

    assert (task.actual_finish_min, task.tardiness_min, task.on_time) == (19.5, 4.5, False)


def test_a_task_that_no_vehicle_was_given_yet_is_said_with_none_and_no_plan() -> None:
    world = the_world(one_vehicle(V1), ())

    task = the_task(world, "T0")

    assert (task.vehicle_id, task.status, task.plan_version) == (None, "released", None)


def test_a_task_left_without_a_vehicle_is_said_with_none_and_no_plan() -> None:
    world = the_world(one_vehicle(V1), (GiveUp("T0", "no_feasible_vehicle"),))

    task = the_task(world, "T0")

    assert task.status == "unassigned_no_feasible_vehicle"
    assert task.vehicle_id is None and task.plan_version is None


def test_every_task_is_said_once_in_the_order_of_its_name() -> None:
    world = the_world(yard((THE_TASK, THE_LATE_TASK), vehicles=(V1,)), ())

    assert [record.task_id for record in tasks_of(world)] == ["T0", "T1"]


# --- the chargers ------------------------------------------------------------------------------


def test_a_charger_kept_for_a_vehicle_is_said_with_its_window_and_what_it_will_give() -> None:
    world = the_world(yard((BY_THE_CHARGER,), vehicles=FLEET[:1]), (Assign("V0", "T0", "C2"),), 1.0)

    (kept,) = reservations_of(world)

    assert (kept.vehicle_id, kept.charger_id, kept.status, kept.plan_version) == (
        "V0",
        "C2",
        "active",
        1,
    )
    assert (kept.start_min, kept.end_min) == (4.0, 68.0)
    # 20% less the 4 kWh of the way there, charged up to 80%: 64 kWh in an hour.
    assert kept.energy_kwh == 64.0
    assert kept.reservation_id


def test_a_charge_that_is_over_is_said_as_completed() -> None:
    world = the_world(
        yard((BY_THE_CHARGER,), vehicles=FLEET[:1]), (Assign("V0", "T0", "C2"),), 69.0
    )

    (kept,) = reservations_of(world)

    assert kept.status == "completed"


def test_nothing_is_said_of_chargers_when_none_was_kept() -> None:
    world = the_world(one_vehicle(V1), (Assign("V1", "T0"),), 1.0)

    assert reservations_of(world) == []
