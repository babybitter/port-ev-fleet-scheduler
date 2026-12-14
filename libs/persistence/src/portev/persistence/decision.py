"""Group C of the database design: what was planned, commanded and observed.

These tables are the record of how a run was steered: the plans proposed for it
and the decisions inside them, the commands sent to it and how each one was
delivered, what became of the observations fed into it, and what the users
approved, changed or refused. `command` and `command_outbox` keep the shape
that port-logic gives them, so that its processing loop can be ported as it is.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from portev.persistence.base import Base
from portev.persistence.runtime import IS_HASH, one_of

PLAN_STATUSES = ("proposed", "approved", "rejected", "superseded", "executing")
# The last three are final: nothing more happens to a command in one of them.
COMMAND_STATUSES = ("queued", "acknowledged", "rejected", "failed")
OUTBOX_STATUSES = ("queued", "delivered", "rejected", "failed")
# What became of an observation that a source fed into a run.
RECEIPT_OUTCOMES = ("applied", "duplicate", "stale", "quarantined")
USER_ACTIONS = ("approve", "modify", "reject")


class Plan(Base):
    """A plan for the rest of the shift, proposed at one revision of the run."""

    __tablename__ = "plan"

    plan_id: Mapped[str] = mapped_column(Text, primary_key=True)
    run_id: Mapped[str] = mapped_column(Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"))
    plan_version: Mapped[int] = mapped_column(Integer)
    # The revision of the run the plan was computed from. Approving it is
    # refused when the run has moved on since.
    base_revision: Mapped[int] = mapped_column(Integer)
    policy_id: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    objective_value: Mapped[float | None] = mapped_column(Double)
    kpi_predicted: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    __table_args__ = (
        UniqueConstraint("run_id", "plan_version", name="uq_plan_run_id_plan_version"),
        CheckConstraint("plan_version >= 1", name="plan_version_positive"),
        CheckConstraint("base_revision >= 0", name="base_revision_non_negative"),
        CheckConstraint("policy_id <> ''", name="policy_not_blank"),
        CheckConstraint(one_of("status", PLAN_STATUSES), name="status"),
    )


class DispatchDecision(Base):
    """One decision: what was chosen, why, and what else was considered."""

    __tablename__ = "dispatch_decision"

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    decision_seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_id: Mapped[str | None] = mapped_column(Text, ForeignKey("plan.plan_id"))
    sim_time_min: Mapped[float] = mapped_column(Double)
    trigger: Mapped[str] = mapped_column(Text)
    action_type: Mapped[str] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(Text)
    vehicle_id: Mapped[str | None] = mapped_column(Text)
    charger_id: Mapped[str | None] = mapped_column(Text)
    # Why this was chosen; the best candidates that were not, and why not.
    rationale: Mapped[str] = mapped_column(Text)
    candidates: Mapped[list[Any]] = mapped_column(JSONB)
    objective_value: Mapped[float | None] = mapped_column(Double)
    compute_ms: Mapped[float] = mapped_column(Double)
    inputs_hash: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("decision_seq >= 1", name="decision_seq_positive"),
        CheckConstraint("sim_time_min >= 0", name="sim_time_non_negative"),
        CheckConstraint("trigger <> '' AND action_type <> ''", name="cause_not_blank"),
        CheckConstraint("rationale <> ''", name="rationale_not_blank"),
        CheckConstraint("compute_ms >= 0", name="compute_ms_non_negative"),
        CheckConstraint(f"inputs_hash {IS_HASH}", name="inputs_hash"),
    )


class Command(Base):
    """A command sent to a run: what was asked, on whose behalf, and how it ended."""

    __tablename__ = "command"

    command_id: Mapped[str] = mapped_column(Text, primary_key=True)
    run_id: Mapped[str] = mapped_column(Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"))
    actor: Mapped[str] = mapped_column(Text)
    # The revision of the run the sender saw. A command that names a revision
    # the run has left behind is rejected instead of applied to a state its
    # sender never saw.
    expected_revision: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text)
    # What came of it: the new revision, or why it was rejected or failed.
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("actor <> ''", name="actor_not_blank"),
        CheckConstraint("expected_revision >= 0", name="expected_revision_non_negative"),
        CheckConstraint(one_of("status", COMMAND_STATUSES), name="status"),
    )


class CommandOutbox(Base):
    """How the delivery of a command stands, and when to try it next."""

    __tablename__ = "command_outbox"

    outbox_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    # One delivery for one command; the outbox id is the order the commands came in.
    command_id: Mapped[str] = mapped_column(
        Text, ForeignKey("command.command_id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[str] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer)
    # Not before this moment; a failed delivery moves it ahead by a growing wait.
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(one_of("status", OUTBOX_STATUSES), name="status"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        # The loop that delivers commands asks for the queued ones that are due.
        Index(
            "ix_command_outbox_available_at",
            "available_at",
            postgresql_where=text("status = 'queued'"),
        ),
    )


class ObservationReceipt(Base):
    """What became of one observation that a source fed into a run."""

    __tablename__ = "observation_receipt"

    receipt_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    run_id: Mapped[str] = mapped_column(Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(Text)
    # The id the source gave the observation.
    event_id: Mapped[str] = mapped_column(Text)
    entity_id: Mapped[str] = mapped_column(Text)
    field: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text)
    before_value: Mapped[Any | None] = mapped_column(JSONB)
    after_value: Mapped[Any | None] = mapped_column(JSONB)

    __table_args__ = (
        CheckConstraint(
            "source <> '' AND event_id <> '' AND entity_id <> '' AND field <> ''",
            name="identifiers_not_blank",
        ),
        CheckConstraint(one_of("outcome", RECEIPT_OUTCOMES), name="outcome"),
        Index("ix_observation_receipt_run_source_event", "run_id", "source", "event_id"),
    )


class UserAction(Base):
    """A user approving, changing or refusing something: the audit trail."""

    __tablename__ = "user_action"

    action_id: Mapped[str] = mapped_column(Text, primary_key=True)
    run_id: Mapped[str] = mapped_column(Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"))
    actor: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    # What it was done to: the id of a plan, a command, a reservation.
    target: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    diff: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("actor <> '' AND target <> ''", name="identifiers_not_blank"),
        CheckConstraint(one_of("action", USER_ACTIONS), name="action"),
        # A refusal says why; an approval does not have to.
        CheckConstraint("action <> 'reject' OR reason IS NOT NULL", name="reject_has_reason"),
    )
