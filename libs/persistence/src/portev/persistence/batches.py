"""Keeping what a simulation worker hands over: one batch, one transaction.

The third rule of the roadmap ("三个最容易卡壳的环节"): the API keeps a decision
point whole and at once, and not event by event. Everything a batch carries is
kept in one transaction, and the job it ends is ended in that transaction too,
so that a run in the database never stands between two of its parts:

- the events, numbered as the worker numbered them: the database refuses a
  number it already has (migration 0002), and a gap is refused here;
- the vehicles and the tasks as they stand, and the chargers kept for them,
  as the worker read them off its records. A row is written when it is new
  or when something in it changed, and then it says which event changed it;
- the decisions and, for each decision point, the plan they belong to;
- the state of the run as the worker saved it, with the last event it includes.

What follows from the events alone is written from them: the charges that took
place, and the charge of each battery as it was read at each stop.

What is refused is refused whole, with a ``BatchRefused`` that says what is
the matter; nothing of the batch is then kept.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as upsert

from portev.contracts import EVENT_INFO, Batch, SimEvent, the_events
from portev.persistence import jobs, master_data, receipts
from portev.persistence.decision import DispatchDecision, Plan
from portev.persistence.runtime import (
    ChargeReservation,
    ChargeSession,
    SimRun,
    SimSnapshot,
    TaskState,
    VehicleSocLog,
    VehicleState,
)
from portev.persistence.runtime import SimEvent as EventRow

type Row = Mapping[str, Any]

CHANNEL = "portev_sim_event"
"""The PostgreSQL channel on which the API says that a run has said more."""
SOURCE = "worker"
"""Where the events of a run come from."""
ENDED_BY = {"completed": "finished", "cancelled": "cancelled", "failed": "failed"}
"""The status of a run by how its last event says it ended."""
SAID_BY_A_DECISION = ("task.assigned", "task.unassigned")
"""The events a decision gives rise to at once.

What was said before them is what the decision point was decided on.
"""
FIRST_READING = "vehicle.idle"
"""An event that tells how far a battery is without changing it.

It is kept the first time a vehicle is told of, as the first reading of its battery.
"""
READ_THE_CHARGE = ("vehicle.departed", "vehicle.arrived", "charge.ended")
"""The events after which a battery is not where it was."""


class BatchRefused(ValueError):
    """What a batch says cannot be kept; nothing of it was."""


@dataclass(frozen=True, slots=True)
class Kept:
    """What keeping a batch came to."""

    run_id: str
    events: int
    last_seq: int
    snapshot_seq: int


type Ending = tuple[str, str | None, str | None]
"""How a job ends with the batch: its end, and the failure and the words if it failed."""


def keep(
    connection: Connection,
    batch: Batch,
    *,
    command_id: str | None = None,
    counted_for: Sequence[str] = (),
    ending: Mapping[str, Ending] | None = None,
) -> Kept:
    """Keep `batch` whole through `connection`.

    `command_id` is the command that led to what the batch says, when one did,
    and is kept on its events. Each job in `counted_for` is told of the batch;
    each in `ending` is ended with it.

    The caller owns the transaction: when this raises, or the block that
    opened it raises, nothing of the batch is kept.

    Raises ``BatchRefused`` when what the batch says cannot be kept: an event
    that is not one of the contract, or a number out of turn.
    """
    run_id = batch.run_id
    run = _locked_run(connection, run_id)
    try:
        events = the_events(batch.events)
    except ValueError as caught:
        raise BatchRefused(f"an event of the batch is not of the contract: {caught}") from caught
    _in_turn(batch, events, run)

    _keep_events(connection, run_id, events, command_id)
    last_seq = events[-1].seq if events else run["last_event_seq"]
    _keep_vehicles(connection, run_id, batch.vehicles, last_seq)
    _keep_tasks(connection, run_id, batch.tasks)
    _keep_reservations(connection, run_id, batch.reservations)
    _keep_what_follows(connection, run_id, run["scenario_id"], events)
    _keep_decisions(connection, run_id, batch, revision=run["revision"])
    receipts.write_receipts(connection, run_id, getattr(batch, "receipts", ()))
    snapshot_seq = _keep_snapshot(connection, run_id, batch, last_seq)
    next_status = (
        ENDED_BY[batch.outcome]
        if batch.outcome in ENDED_BY
        else ("running" if run["status"] in ("created", "paused") else run["status"])
    )
    connection.execute(
        update(SimRun)
        .where(SimRun.run_id == run_id)
        .values(sim_time_min=batch.sim_time_min, status=next_status)
    )
    for job_id in counted_for:
        jobs.progressed(connection, job_id, batches=1, sim_time_min=batch.sim_time_min)
    for job_id, (end, failure, error) in (ending or {}).items():
        jobs.end(connection, job_id, end, failure=failure, error=error)
    # Said after everything is in place, and delivered when the transaction
    # commits: whoever hears it finds the batch in the database.
    connection.execute(
        text("SELECT pg_notify(:channel, :said)"),
        {"channel": CHANNEL, "said": json.dumps({"run_id": run_id, "last_seq": last_seq})},
    )
    return Kept(run_id, len(events), last_seq, snapshot_seq)


# --- what the batch says of itself ----------------------------------------------------------


def _locked_run(connection: Connection, run_id: str) -> Row:
    """The run, locked for the transaction: its batches are kept one at a time."""
    found = (
        connection.execute(select(SimRun).where(SimRun.run_id == run_id).with_for_update())
        .mappings()
        .first()
    )
    if found is None:
        raise BatchRefused(f"there is no run {run_id} to keep a batch for")
    return dict(found)


def _in_turn(batch: Batch, events: list[SimEvent], run: Row) -> None:
    """The batch is the next one of its run, and says of its events what they say."""
    if not events:
        if batch.first_seq is not None or batch.last_seq is not None:
            raise BatchRefused(
                f"the batch says its events run from {batch.first_seq} to {batch.last_seq},"
                " and it carries none"
            )
        return
    first, last = events[0].seq, events[-1].seq
    if first != run["last_event_seq"] + 1:
        raise BatchRefused(
            f"the batch begins with event {first}, and run {batch.run_id} has"
            f" {run['last_event_seq']}: a number is repeated or some are missing"
        )
    if (batch.first_seq, batch.last_seq) != (first, last):
        raise BatchRefused(
            f"the batch says its events run from {batch.first_seq} to {batch.last_seq},"
            f" and they run from {first} to {last}"
        )
    if [event.seq for event in events] != list(range(first, last + 1)):
        raise BatchRefused("the numbers of the events of the batch do not follow one another")


def _keep_events(
    connection: Connection, run_id: str, events: list[SimEvent], command_id: str | None
) -> None:
    rows = []
    for event in events:
        said = event.model_dump()
        rows.append(
            {
                "run_id": run_id,
                "seq": said["seq"],
                "sim_time_min": said["t"],
                "type": said["type"],
                "entity_type": EVENT_INFO[said["type"]].subject,
                "entity_id": said["entity"],
                "payload": said["payload"],
                "plan_version": said["payload"].get("plan_version"),
                "command_id": command_id,
                "source": SOURCE,
            }
        )
    if rows:
        connection.execute(insert(EventRow), rows)


# --- what stands after the batch --------------------------------------------------------------


VEHICLE_COLUMNS = (
    "node_id",
    "activity",
    "current_task_id",
    "target_node",
    "path",
    "move_t0",
    "move_t1",
    "soc_pct",
    "free_from_min",
    "quality_status",
)
TASK_COLUMNS = (
    "vehicle_id",
    "status",
    "plan_version",
    "planned_start_min",
    "planned_finish_min",
    "actual_start_min",
    "actual_finish_min",
    "tardiness_min",
    "on_time",
)


def _keep_vehicles(
    connection: Connection, run_id: str, records: Sequence[Any], updated_seq: int
) -> None:
    """The vehicles as they stand: written when new or changed, saying what changed them."""
    table = VehicleState.__table__
    standing = _standing(connection, table, run_id, "vehicle_id")
    fresh, changed = [], []
    for record in records:
        row = {"run_id": run_id, **record.model_dump(), "updated_seq": updated_seq}
        _filed(standing.get(record.vehicle_id), row, VEHICLE_COLUMNS, fresh, changed)
    _write(connection, table, fresh, changed)


def _keep_tasks(connection: Connection, run_id: str, records: Sequence[Any]) -> None:
    table = TaskState.__table__
    standing = _standing(connection, table, run_id, "task_id")
    fresh, changed = [], []
    for record in records:
        row = {"run_id": run_id, **record.model_dump()}
        _filed(standing.get(record.task_id), row, TASK_COLUMNS, fresh, changed)
    _write(connection, table, fresh, changed)


def _filed(
    before: Row | None, row: dict[str, Any], columns: tuple[str, ...], fresh: list, changed: list
) -> None:
    """A row is new, or changed in something the batch says, or left as it is."""
    if before is None:
        fresh.append(row)
    elif any(before[column] != row[column] for column in columns):
        changed.append(row)


def _keep_reservations(connection: Connection, run_id: str, records: Sequence[Any]) -> None:
    """The chargers kept for the vehicles, as the worker's records have them.

    A reservation is known by its number. A later batch may say of one that it
    is over, and the row then says so.
    """
    if not records:
        return
    rows = []
    for record in records:
        said = record.model_dump()
        rows.append(
            {
                "run_id": run_id,
                # The worker numbers bookings per run (R1, R2, ...); the table's primary
                # key is across all runs, so it is scoped by the run id here.
                "reservation_id": f"{run_id}:{said['reservation_id']}",
                "vehicle_id": said["vehicle_id"],
                "charger_id": said["charger_id"],
                "period": f"[{said['start_min']!r}, {said['end_min']!r})",
                "status": said["status"],
                "energy_kwh": said["energy_kwh"],
                "plan_version": said["plan_version"],
            }
        )
    kept = (
        "run_id",
        "vehicle_id",
        "charger_id",
        "period",
        "status",
        "energy_kwh",
        "plan_version",
    )
    statement = upsert(ChargeReservation).values(rows)
    connection.execute(
        statement.on_conflict_do_update(
            index_elements=["reservation_id"],
            set_={name: statement.excluded[name] for name in kept},
        )
    )


def _standing(connection: Connection, table: Any, run_id: str, key: str) -> dict[str, Row]:
    found = connection.execute(select(table).where(table.c.run_id == run_id)).mappings()
    return {row[key]: dict(row) for row in found}


def _write(
    connection: Connection, table: Any, fresh: list[dict[str, Any]], changed: list[dict[str, Any]]
) -> None:
    if fresh:
        connection.execute(insert(table), fresh)
    if changed:
        pk = [column.name for column in table.primary_key.columns]
        statement = upsert(table).values(changed)
        connection.execute(
            statement.on_conflict_do_update(
                index_elements=pk,
                set_={
                    column.name: statement.excluded[column.name]
                    for column in table.columns
                    if column.name not in pk
                },
            )
        )


# --- what follows from the events ------------------------------------------------------------


def _keep_what_follows(
    connection: Connection, run_id: str, scenario_id: str, events: list[SimEvent]
) -> None:
    """The charges that took place, and the charge of each battery as each stop read it."""
    said = [event.model_dump() for event in events]
    if not any(row["type"] in (*READ_THE_CHARGE, FIRST_READING) for row in said):
        return
    capacities = dict(
        connection.execute(
            select(master_data.Vehicle.vehicle_id, master_data.Vehicle.battery_capacity_kwh).where(
                master_data.Vehicle.scenario_id == scenario_id
            )
        ).all()
    )
    read_before: dict[str, float] = {}
    if any(row["type"] in READ_THE_CHARGE for row in said):
        found = connection.execute(
            text(
                "SELECT DISTINCT ON (vehicle_id) vehicle_id, soc_pct FROM vehicle_soc_log"
                " WHERE run_id = :run ORDER BY vehicle_id, seq DESC"
            ),
            {"run": run_id},
        )
        read_before = dict(found.all())
    sessions: list[dict[str, Any]] = []
    readings: list[dict[str, Any]] = []
    for row in said:
        payload, kind = row["payload"], row["type"]
        if kind not in (*READ_THE_CHARGE, FIRST_READING):
            continue
        if kind == "charge.ended":
            gained = (
                payload["energy_kwh"] > 0.0 and payload["soc_after_pct"] > payload["soc_before_pct"]
            )
            if gained:
                sessions.append(
                    {
                        "run_id": run_id,
                        # Named by the event that ended it: one event, one session, for good.
                        "session_id": f"S{row['seq']}",
                        "vehicle_id": payload["vehicle_id"],
                        "charger_id": payload["charger_id"],
                        "arrive_min": max(0.0, payload["start_min"] - payload["wait_min"]),
                        "start_min": payload["start_min"],
                        "end_min": payload["end_min"],
                        "wait_min": payload["wait_min"],
                        "energy_kwh": payload["energy_kwh"],
                        "soc_before_pct": payload["soc_before_pct"],
                        "soc_after_pct": payload["soc_after_pct"],
                    }
                )
            vehicle_id, soc = payload["vehicle_id"], payload["soc_after_pct"]
        else:
            vehicle_id, soc = payload["vehicle_id"], payload["soc_pct"]
        before = read_before.get(vehicle_id)
        if kind == FIRST_READING and before is not None:
            continue
        readings.append(
            {
                "run_id": run_id,
                "vehicle_id": vehicle_id,
                "seq": row["seq"],
                "sim_time_min": row["t"],
                "soc_pct": soc,
                "energy_delta_kwh": (
                    0.0 if before is None else (soc - before) * capacities[vehicle_id] / 100.0
                ),
            }
        )
        read_before[vehicle_id] = soc
    if sessions:
        connection.execute(insert(ChargeSession), sessions)
    if readings:
        connection.execute(insert(VehicleSocLog), readings)


# --- decisions, and the plans they belong to -------------------------------------------------


def _keep_decisions(connection: Connection, run_id: str, batch: Batch, *, revision: int) -> None:
    if not batch.decisions:
        return
    policy = connection.execute(
        select(SimRun.policy_id).where(SimRun.run_id == run_id)
    ).scalar_one()
    for point in sorted({decision.decision for decision in batch.decisions}):
        # One plan for all that was asked for at a decision point. Both plan_id
        # (primary key across runs) and (run_id, plan_version) are unique.
        connection.execute(
            upsert(Plan)
            .values(
                plan_id=f"{run_id}:P{point}",
                run_id=run_id,
                plan_version=point,
                base_revision=revision,
                policy_id=policy,
                status="executing",
                objective_value=None,
                kpi_predicted=None,
            )
            .on_conflict_do_nothing(index_elements=["plan_id"])
        )
    inputs = _inputs_hash(connection, run_id, batch)
    connection.execute(
        insert(DispatchDecision),
        [
            {
                "run_id": run_id,
                "decision_seq": decision.seq,
                "plan_id": f"{run_id}:P{decision.decision}",
                "sim_time_min": decision.t,
                "trigger": decision.trigger,
                "action_type": decision.action.kind,
                "task_id": decision.action.task_id,
                "vehicle_id": decision.action.vehicle_id,
                "charger_id": decision.action.charger_id,
                "rationale": decision.action.rationale,
                "candidates": [
                    {
                        "action": candidate.action.model_dump(),
                        "outcome": candidate.outcome,
                        "score": candidate.score,
                    }
                    for candidate in decision.candidates
                ],
                "objective_value": None,
                "compute_ms": decision.compute_ms,
                "inputs_hash": inputs,
            }
            for decision in batch.decisions
        ],
    )


def _inputs_hash(connection: Connection, run_id: str, batch: Batch) -> str:
    """SHA-256 of what the decision point was decided on: all the run had said by then.

    The state of a run is what its scenario and its events make, so the events
    before a decision point name the state the policy was shown there. A
    decision point says of itself with the events it gives rise to; all that
    was said before them, in this batch and the ones before, is its input.
    """
    said_by_it = [event.seq for event in batch.events if event.type in SAID_BY_A_DECISION]
    before = min(said_by_it) if said_by_it else _last_seq(connection, run_id) + 1
    earlier = connection.execute(
        select(
            EventRow.seq,
            EventRow.sim_time_min,
            EventRow.type,
            EventRow.entity_id,
            EventRow.payload,
        )
        .where(EventRow.run_id == run_id, EventRow.seq < before)
        .order_by(EventRow.seq)
    ).mappings()
    said = [
        {
            "seq": row["seq"],
            "t": row["sim_time_min"],
            "type": row["type"],
            "entity": row["entity_id"],
            "payload": row["payload"],
        }
        for row in earlier
    ]
    return hashlib.sha256(
        json.dumps(said, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def _last_seq(connection: Connection, run_id: str) -> int:
    return connection.execute(
        select(SimRun.last_event_seq).where(SimRun.run_id == run_id)
    ).scalar_one()


# --- the state of the run --------------------------------------------------------------------


def _keep_snapshot(connection: Connection, run_id: str, batch: Batch, last_seq: int) -> int:
    """Keep the state of the run as the worker saved it, and say which snapshot it is."""
    so_far = connection.execute(
        select(func.max(SimSnapshot.snapshot_seq)).where(SimSnapshot.run_id == run_id)
    ).scalar_one()
    snapshot_seq = 1 if so_far is None else so_far + 1
    connection.execute(
        insert(SimSnapshot).values(
            run_id=run_id,
            snapshot_seq=snapshot_seq,
            sim_time_min=batch.sim_time_min,
            last_event_seq=last_seq,
            state=batch.state,
        )
    )
    return snapshot_seq
