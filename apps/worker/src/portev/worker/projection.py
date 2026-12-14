"""The vehicles, the tasks and the chargers of a run as its tables hold them.

After every stop of a run the worker hands its records on to the API, which
writes them as the projection of the run (``vehicle_state``, ``task_state``,
``charge_reservation``). Nothing is worked out here twice: what the world keeps
of a vehicle, a task or a booking is read off it, and the one thing the world
does not keep apart, the way a vehicle is on, it tells of itself
(``FleetWorld.move_of``).
"""

from __future__ import annotations

from portev.contracts import ReservationRecord, TaskStateRecord, VehicleStateRecord
from portev.sim import FleetWorld, TaskStatus

GIVEN = (
    TaskStatus.ASSIGNED,
    TaskStatus.STARTED,
    TaskStatus.COMPLETED,
    TaskStatus.COMPLETED_AFTER_SHIFT,
)
"""The tasks that a vehicle holds, or held and finished."""
ONE_PLAN = 1
"""The version of every plan: a decision point makes one plan, and never a second version of it."""


def vehicles_of(world: FleetWorld) -> list[VehicleStateRecord]:
    """Every vehicle of the run as it stands."""
    return [_vehicle_of(world, record) for _, record in sorted(world.vehicles.items())]


def _vehicle_of(world: FleetWorld, record) -> VehicleStateRecord:
    on = world.move_of(record)
    way, path = on if on is not None else (None, None)
    return VehicleStateRecord(
        vehicle_id=record.vehicle_id,
        node_id=record.stands.node_id,
        activity=record.activity,
        current_task_id=record.task_id,
        target_node=None if way is None else way.to_node,
        path=path,
        move_t0=None if way is None else way.depart_min,
        move_t1=None if way is None else way.arrive_min,
        soc_pct=record.soc_pct,
        free_from_min=record.when_free.from_min,
        quality_status=record.quality,
    )


def tasks_of(world: FleetWorld) -> list[TaskStateRecord]:
    """Every task of the run as it stands.

    The vehicle is said of a task from the moment it is given: the world
    itself names none for a task before, and takes its name away when the
    task is given back.
    """
    return [_task_of(record) for _, record in sorted(world.tasks.items())]


def _task_of(record) -> TaskStateRecord:
    held = record.status in GIVEN
    return TaskStateRecord(
        task_id=record.task_id,
        vehicle_id=record.vehicle_id if held else None,
        status=record.status,
        plan_version=ONE_PLAN if record.status in GIVEN else None,
        planned_start_min=record.planned_start_min,
        planned_finish_min=record.planned_finish_min,
        actual_start_min=record.actual_start_min,
        actual_finish_min=record.actual_finish_min,
        tardiness_min=record.tardiness_min,
        on_time=record.on_time,
    )


def reservations_of(world: FleetWorld) -> list[ReservationRecord]:
    """Every charger kept for a vehicle of the run, over or not, in the order they were kept."""
    kept = []
    for _, charger in sorted(world.chargers.items()):
        kept.extend(
            ReservationRecord(
                reservation_id=booking.booking_id,
                vehicle_id=booking.vehicle_id,
                charger_id=charger.charger_id,
                start_min=booking.window.start_min,
                end_min=booking.window.end_min,
                status=booking.status.value,
                energy_kwh=booking.energy_kwh,
                plan_version=booking.plan_version,
            )
            for booking in charger.bookings
        )
    return kept
