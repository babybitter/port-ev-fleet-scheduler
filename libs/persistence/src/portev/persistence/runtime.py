"""Group B of the database design: what a run holds while it goes, and afterwards.

Every row here belongs to one run and goes when the run goes. The rows name
the vehicles, tasks and chargers of the scenario by their ids. Those ids are
unique only within a scenario and the run fixes the scenario, so they are not
foreign keys (docs/adr/0011).

Two rules of the design are kept by the database itself and not by whoever
writes: the periods of the active reservations of one charger in one run never
overlap (an exclusion constraint), and the sequence number of an event is
greater than every number the run already has (a trigger, migration 0002). The
same trigger makes the events of a run append-only.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, NUMRANGE, ExcludeConstraint, Range
from sqlalchemy.orm import Mapped, mapped_column

from portev.contracts import EVENT_INFO, EVENT_TYPES
from portev.persistence.base import Base

RUN_STATUSES = ("created", "running", "paused", "finished", "failed", "cancelled")
TASK_STATUSES = (
    "pending",
    "released",
    "assigned",
    "started",
    "completed",
    "completed_after_shift",
    "unassigned_no_feasible_vehicle",
    "cancelled",
)
RESERVATION_STATUSES = ("active", "completed", "cancelled")
# How the charging problem contract calls what is known about the data of a vehicle.
QUALITY_STATUSES = ("valid", "missing_soc", "soc_outlier", "stale")
# What a job asks of a simulation worker, and how it can stand and fail.
JOB_OPS = ("run.start", "run.advance", "run.inject", "run.observe", "run.cancel", "run.snapshot")
# The jobs that change what a run is doing while another job drives it, and so
# are handed to that job's worker at once.
CONTROL_OPS = ("run.inject", "run.observe", "run.cancel")
JOB_STATUSES = ("queued", "running", "completed", "failed", "cancelled")
JOB_FAILURES = ("refused", "worker_died", "timeout", "abandoned", "not_kept")
RETRYABLE_FAILURES = ("worker_died", "timeout", "abandoned")
# What an event is about, in the order of the catalog.
EVENT_SUBJECTS = tuple(dict.fromkeys(info.subject for info in EVENT_INFO.values()))
# A SHA-256 written as 64 lowercase hexadecimal characters.
IS_HASH = "~ '^[0-9a-f]{64}$'"


def one_of(column: str, values: tuple[str, ...]) -> str:
    """A CHECK expression that allows the given values of a column and no others."""
    listed = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({listed})"


def or_null(condition: str) -> str:
    """A CHECK expression for a column that may be empty, as SQL spells it."""
    column = condition.split()[0]
    return f"({column} IS NULL OR {condition})"


def window(start: str, end: str) -> str:
    """A CHECK expression: both times or neither, neither negative, the end not first."""
    return (
        f"(({start} IS NULL) = ({end} IS NULL))"
        f" AND {start} >= 0 AND ({start} IS NULL OR {start} <= {end})"
    )


def actual_window(start: str, end: str) -> str:
    """A CHECK expression for actual task timestamps: unstarted, started, or finished."""
    return (
        f"({start} IS NULL AND {end} IS NULL)"
        f" OR ({start} IS NOT NULL AND {start} >= 0 AND ({end} IS NULL OR {end} >= {start}))"
    )


class SimRun(Base):
    __tablename__ = "sim_run"

    run_id: Mapped[str] = mapped_column(Text, primary_key=True)
    scenario_id: Mapped[str] = mapped_column(Text, ForeignKey("scenario.scenario_id"))
    # A run that continues another one from one of its snapshots, to ask "what if".
    parent_run_id: Mapped[str | None] = mapped_column(Text, ForeignKey("sim_run.run_id"))
    policy_id: Mapped[str] = mapped_column(Text)
    algorithm_version: Mapped[str] = mapped_column(Text)
    config_version_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("config_profile.config_version_id")
    )
    seed: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text)
    sim_time_min: Mapped[float] = mapped_column(Double)
    # Goes up by one with every command that changes the run; a command names
    # the revision it was written against, and is refused when that is past.
    revision: Mapped[int] = mapped_column(Integer)
    speed: Mapped[float] = mapped_column(Double)
    running: Mapped[bool] = mapped_column(Boolean)
    input_hash: Mapped[str] = mapped_column(Text)
    code_fingerprint: Mapped[str] = mapped_column(Text)
    # The sequence number of the last event written; the trigger on sim_event keeps it.
    last_event_seq: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint(one_of("status", RUN_STATUSES), name="status"),
        CheckConstraint("sim_time_min >= 0", name="sim_time_non_negative"),
        CheckConstraint("revision >= 0 AND last_event_seq >= 0", name="revisions_non_negative"),
        CheckConstraint("speed > 0", name="speed_positive"),
        CheckConstraint(f"input_hash {IS_HASH}", name="input_hash"),
        CheckConstraint(
            "policy_id <> '' AND algorithm_version <> '' AND code_fingerprint <> ''",
            name="identifiers_not_blank",
        ),
        CheckConstraint("parent_run_id IS NULL OR parent_run_id <> run_id", name="parent_differs"),
    )


class VehicleState(Base):
    """Where a vehicle is and what it does; rewritten at every decision point."""

    __tablename__ = "vehicle_state"

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    vehicle_id: Mapped[str] = mapped_column(Text, primary_key=True)
    node_id: Mapped[str | None] = mapped_column(Text)
    activity: Mapped[str] = mapped_column(Text)
    current_task_id: Mapped[str | None] = mapped_column(Text)
    target_node: Mapped[str | None] = mapped_column(Text)
    path: Mapped[list[Any] | None] = mapped_column(JSONB)
    move_t0: Mapped[float | None] = mapped_column(Double)
    move_t1: Mapped[float | None] = mapped_column(Double)
    soc_pct: Mapped[float] = mapped_column(Double)
    free_from_min: Mapped[float] = mapped_column(Double)
    quality_status: Mapped[str] = mapped_column(Text)
    # The event through which the row last changed.
    updated_seq: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        CheckConstraint("activity <> ''", name="activity_not_blank"),
        CheckConstraint(
            "(move_t0 IS NULL AND move_t1 IS NULL)"
            " OR (move_t0 IS NOT NULL AND move_t1 IS NOT NULL AND move_t0 <= move_t1)",
            name="move",
        ),
        CheckConstraint("soc_pct >= 0 AND soc_pct <= 100", name="soc_range"),
        CheckConstraint("free_from_min >= 0", name="free_from_non_negative"),
        CheckConstraint(one_of("quality_status", QUALITY_STATUSES), name="quality_status"),
        CheckConstraint("updated_seq >= 0", name="updated_seq_non_negative"),
    )


class VehicleSocLog(Base):
    """The SOC of a vehicle over the shift, one row per event that changes it."""

    __tablename__ = "vehicle_soc_log"

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    vehicle_id: Mapped[str] = mapped_column(Text, primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    sim_time_min: Mapped[float] = mapped_column(Double)
    soc_pct: Mapped[float] = mapped_column(Double)
    # Negative while driving or handling, positive while charging.
    energy_delta_kwh: Mapped[float] = mapped_column(Double)

    __table_args__ = (
        CheckConstraint("seq >= 1", name="seq_positive"),
        CheckConstraint("sim_time_min >= 0", name="sim_time_non_negative"),
        CheckConstraint("soc_pct >= 0 AND soc_pct <= 100", name="soc_range"),
    )


class TaskState(Base):
    """A task of the run: whether it is assigned, started or done, and how late."""

    __tablename__ = "task_state"

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    task_id: Mapped[str] = mapped_column(Text, primary_key=True)
    vehicle_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    plan_version: Mapped[int | None] = mapped_column(Integer)
    planned_start_min: Mapped[float | None] = mapped_column(Double)
    planned_finish_min: Mapped[float | None] = mapped_column(Double)
    actual_start_min: Mapped[float | None] = mapped_column(Double)
    actual_finish_min: Mapped[float | None] = mapped_column(Double)
    tardiness_min: Mapped[float | None] = mapped_column(Double)
    on_time: Mapped[bool | None] = mapped_column(Boolean)

    __table_args__ = (
        CheckConstraint(one_of("status", TASK_STATUSES), name="status"),
        CheckConstraint(or_null("plan_version >= 1"), name="plan_version_positive"),
        CheckConstraint(window("planned_start_min", "planned_finish_min"), name="planned_window"),
        CheckConstraint(
            actual_window("actual_start_min", "actual_finish_min"), name="actual_window"
        ),
        CheckConstraint(or_null("tardiness_min >= 0"), name="tardiness_non_negative"),
    )


class ChargeReservation(Base):
    """A charger kept for a vehicle over a period of the shift."""

    __tablename__ = "charge_reservation"

    reservation_id: Mapped[str] = mapped_column(Text, primary_key=True)
    run_id: Mapped[str] = mapped_column(Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"))
    vehicle_id: Mapped[str] = mapped_column(Text)
    charger_id: Mapped[str] = mapped_column(Text)
    # The minutes of the shift the charger is kept for: from the lower bound
    # up to, but not including, the upper bound.
    period: Mapped[Range[Decimal]] = mapped_column(NUMRANGE)
    status: Mapped[str] = mapped_column(Text)
    energy_kwh: Mapped[float] = mapped_column(Double)
    plan_version: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        # One charger of one run has at most one active reservation at any minute.
        ExcludeConstraint(
            (text("run_id"), "="),
            (text("charger_id"), "="),
            (text("period"), "&&"),
            where=text("status = 'active'"),
            name="active_period",
        ),
        CheckConstraint(
            "lower_inc(period) AND NOT upper_inc(period)"
            " AND NOT isempty(period) AND lower(period) >= 0",
            name="period",
        ),
        CheckConstraint(one_of("status", RESERVATION_STATUSES), name="status"),
        CheckConstraint("energy_kwh >= 0", name="energy_non_negative"),
        CheckConstraint("plan_version >= 1", name="plan_version_positive"),
    )


class ChargeSession(Base):
    """A charge that took place: the vehicle arrived, waited and was charged."""

    __tablename__ = "charge_session"

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    session_id: Mapped[str] = mapped_column(Text, primary_key=True)
    vehicle_id: Mapped[str] = mapped_column(Text)
    charger_id: Mapped[str] = mapped_column(Text)
    arrive_min: Mapped[float] = mapped_column(Double)
    start_min: Mapped[float] = mapped_column(Double)
    end_min: Mapped[float] = mapped_column(Double)
    wait_min: Mapped[float] = mapped_column(Double)
    energy_kwh: Mapped[float] = mapped_column(Double)
    soc_before_pct: Mapped[float] = mapped_column(Double)
    soc_after_pct: Mapped[float] = mapped_column(Double)

    __table_args__ = (
        CheckConstraint(
            "arrive_min >= 0 AND arrive_min <= start_min AND start_min < end_min", name="order"
        ),
        CheckConstraint("wait_min >= 0", name="wait_non_negative"),
        CheckConstraint(
            "soc_before_pct >= 0 AND soc_before_pct <= 100"
            " AND soc_after_pct >= 0 AND soc_after_pct <= 100",
            name="soc_range",
        ),
        CheckConstraint("soc_after_pct > soc_before_pct AND energy_kwh > 0", name="gains"),
    )


class SimEvent(Base):
    """An event of the run, in the order the run produced them. Never changed or removed."""

    __tablename__ = "sim_event"

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    sim_time_min: Mapped[float] = mapped_column(Double)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    type: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    plan_version: Mapped[int | None] = mapped_column(Integer)
    # The command that led to the event, when a command did.
    command_id: Mapped[str | None] = mapped_column(Text, ForeignKey("command.command_id"))
    source: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("seq >= 1", name="seq_positive"),
        CheckConstraint("sim_time_min >= 0", name="sim_time_non_negative"),
        CheckConstraint(one_of("type", EVENT_TYPES), name="type"),
        CheckConstraint(one_of("entity_type", EVENT_SUBJECTS), name="entity_type"),
        CheckConstraint("entity_id <> ''", name="entity_id_not_blank"),
        CheckConstraint(or_null("plan_version >= 1"), name="plan_version_positive"),
        CheckConstraint("source <> ''", name="source_not_blank"),
        # Events are read by time of the shift; a BRIN index is small and fits
        # a column that grows with the physical order of the rows.
        Index(
            "ix_sim_event_run_id_sim_time_min",
            "run_id",
            "sim_time_min",
            postgresql_using="brin",
        ),
    )


class SimSnapshot(Base):
    """The whole state of the run at one stop, for replay and recovery."""

    __tablename__ = "sim_snapshot"

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    snapshot_seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    sim_time_min: Mapped[float] = mapped_column(Double)
    state: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The last event the state includes: what comes after it is applied on top.
    # Added by migration 0003, and so after the state it tells of.
    last_event_seq: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        CheckConstraint("snapshot_seq >= 1", name="snapshot_seq_positive"),
        CheckConstraint("sim_time_min >= 0", name="sim_time_non_negative"),
        CheckConstraint("last_event_seq >= 0", name="last_event_seq_non_negative"),
    )


class SimJob(Base):
    """A job: one request to the simulation worker, kept from the queue to its end.

    A job that failed for a reason of the worker can be taken up again; one
    that was refused cannot. ``failure`` names which, and is kept only by a
    job that failed.
    """

    __tablename__ = "sim_job"

    job_id: Mapped[str] = mapped_column(Text, primary_key=True)
    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"), nullable=False
    )
    op: Mapped[str] = mapped_column(Text, nullable=False)
    args: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    # The command that asked for the job, when one did.
    command_id: Mapped[str | None] = mapped_column(Text, ForeignKey("command.command_id"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    batches: Mapped[int] = mapped_column(Integer, nullable=False)
    sim_time_min: Mapped[float] = mapped_column(Double, nullable=False)
    failure: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(one_of("op", JOB_OPS), name="op"),
        CheckConstraint(one_of("status", JOB_STATUSES), name="status"),
        CheckConstraint(or_null(one_of("failure", JOB_FAILURES)), name="failure"),
        CheckConstraint("attempts >= 0 AND batches >= 0", name="counts"),
        CheckConstraint("sim_time_min >= 0", name="sim_time"),
        # A job ends once: one of the three ends has a moment, and only they do.
        CheckConstraint(
            "(status IN ('completed', 'failed', 'cancelled')) = (finished_at IS NOT NULL)",
            name="ended",
        ),
        # Only a job that failed says why, and it always does.
        CheckConstraint(
            "(status = 'failed') = (failure IS NOT NULL) AND (failure IS NULL) = (error IS NULL)",
            name="failure_says_why",
        ),
        # The scheduler asks for the queued jobs, the oldest first.
        Index(
            "ix_sim_job_status_created_at",
            "status",
            "created_at",
            postgresql_where=text("status = 'queued'"),
        ),
    )
