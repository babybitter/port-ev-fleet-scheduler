"""Group D of the database design: configuration versions, KPI and evaluation.

A configuration version is written once and referenced by its id from then on:
every run and every tariff period names the version it was computed with, so a
result can be reproduced with what it was produced by. The trigger of migration
0002 refuses to change or remove a row of `config_profile`.

The columns of the two KPI tables are the columns of the two result files of the
data set (`baseline_summary.csv` and `baseline_task_results.csv`), under the
names of the KPI contracts, plus what the new system adds. The scenario, the
policy and the seed are those of the run and are not repeated here.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Integer,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from portev.persistence.base import Base
from portev.persistence.runtime import IS_HASH, one_of, or_null

# The two kinds of the config contract.
CONFIG_KINDS = ("objective_weights", "solver")
JOB_STATUSES = ("queued", "running", "completed", "failed", "cancelled")
TASK_RESULT_STATUSES = ("completed", "completed_after_shift", "unassigned_no_feasible_vehicle")


class ConfigProfile(Base):
    """One version of a configuration: objective weights, or the settings of a solver."""

    __tablename__ = "config_profile"

    config_version_id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The version of the schema the payload follows, for example "v1".
    schema_version: Mapped[str] = mapped_column(Text)
    # Null for the versions that ship with the system.
    created_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint(one_of("kind", CONFIG_KINDS), name="kind"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("schema_version <> ''", name="schema_version_not_blank"),
    )


def _added_measures() -> str:
    """The columns the new system added: absent, or not negative, rates at most 100."""
    conditions = (
        "unassigned_tasks >= 0",
        "energy_cost >= 0",
        "peak_charge_power_kw >= 0",
        "vehicle_utilization_pct >= 0 AND vehicle_utilization_pct <= 100",
        "quality_handling_rate_pct >= 0 AND quality_handling_rate_pct <= 100",
        "replan_latency_p50_ms >= 0",
        "replan_latency_p95_ms >= 0",
        "replan_latency_max_ms >= 0",
    )
    return " AND ".join(or_null(condition) for condition in conditions)


class KpiResult(Base):
    """The KPI of a run. The shift as a whole has the scope `shift`."""

    __tablename__ = "kpi_result"

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    scope: Mapped[str] = mapped_column(Text, primary_key=True)

    task_count: Mapped[int] = mapped_column(Integer)
    completed_tasks: Mapped[int] = mapped_column(Integer)
    completion_rate_pct: Mapped[float] = mapped_column(Double)
    on_time_tasks: Mapped[int] = mapped_column(Integer)
    on_time_completion_rate_pct: Mapped[float] = mapped_column(Double)
    mean_tardiness_min: Mapped[float] = mapped_column(Double)
    p90_tardiness_min: Mapped[float] = mapped_column(Double)
    charging_sessions: Mapped[int] = mapped_column(Integer)
    mean_charge_wait_min_per_session: Mapped[float] = mapped_column(Double)
    total_charge_queue_min: Mapped[float] = mapped_column(Double)
    total_energy_used_kwh: Mapped[float] = mapped_column(Double)
    energy_per_completed_task_kwh: Mapped[float] = mapped_column(Double)
    total_charge_delivered_kwh: Mapped[float] = mapped_column(Double)
    reserve_violations: Mapped[int] = mapped_column(Integer)
    # Added by the new system; the result files of the data set do not have them.
    unassigned_tasks: Mapped[int | None] = mapped_column(Integer)
    energy_cost: Mapped[float | None] = mapped_column(Double)
    peak_charge_power_kw: Mapped[float | None] = mapped_column(Double)
    vehicle_utilization_pct: Mapped[float | None] = mapped_column(Double)
    quality_handling_rate_pct: Mapped[float | None] = mapped_column(Double)
    replan_latency_p50_ms: Mapped[float | None] = mapped_column(Double)
    replan_latency_p95_ms: Mapped[float | None] = mapped_column(Double)
    replan_latency_max_ms: Mapped[float | None] = mapped_column(Double)

    __table_args__ = (
        CheckConstraint("scope <> ''", name="scope_not_blank"),
        CheckConstraint(
            "task_count >= 0 AND completed_tasks >= 0 AND on_time_tasks >= 0"
            " AND charging_sessions >= 0 AND reserve_violations >= 0",
            name="counts_non_negative",
        ),
        CheckConstraint(
            "completed_tasks <= task_count AND on_time_tasks <= completed_tasks",
            name="completed_within_tasks",
        ),
        CheckConstraint(
            "completion_rate_pct >= 0 AND completion_rate_pct <= 100"
            " AND on_time_completion_rate_pct >= 0 AND on_time_completion_rate_pct <= 100",
            name="rates",
        ),
        CheckConstraint(
            "mean_tardiness_min >= 0 AND p90_tardiness_min >= 0"
            " AND mean_charge_wait_min_per_session >= 0 AND total_charge_queue_min >= 0"
            " AND total_energy_used_kwh >= 0 AND energy_per_completed_task_kwh >= 0"
            " AND total_charge_delivered_kwh >= 0",
            name="measures_non_negative",
        ),
        CheckConstraint(_added_measures(), name="added_measures"),
    )


class KpiTaskResult(Base):
    """How one task of a run went: by which vehicle, when, how late, at what cost."""

    __tablename__ = "kpi_task_result"

    run_id: Mapped[str] = mapped_column(
        Text, ForeignKey("sim_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    task_id: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text)
    # Null when no vehicle took the task.
    vehicle_id: Mapped[str | None] = mapped_column(Text)
    release_min: Mapped[float] = mapped_column(Double)
    deadline_min: Mapped[float] = mapped_column(Double)
    task_start_min: Mapped[float | None] = mapped_column(Double)
    task_finish_min: Mapped[float | None] = mapped_column(Double)
    tardiness_min: Mapped[float | None] = mapped_column(Double)
    on_time: Mapped[bool] = mapped_column(Boolean)
    # The charger the vehicle used while doing the task, if it did.
    charger_id: Mapped[str | None] = mapped_column(Text)
    charge_wait_min: Mapped[float] = mapped_column(Double)
    charge_kwh: Mapped[float] = mapped_column(Double)
    soc_before_pct: Mapped[float | None] = mapped_column(Double)
    soc_after_pct: Mapped[float | None] = mapped_column(Double)
    energy_kwh: Mapped[float] = mapped_column(Double)
    empty_distance_km: Mapped[float] = mapped_column(Double)

    __table_args__ = (
        CheckConstraint(one_of("status", TASK_RESULT_STATUSES), name="status"),
        CheckConstraint("release_min >= 0 AND deadline_min > release_min", name="window"),
        CheckConstraint(
            "(task_start_min IS NULL) = (task_finish_min IS NULL)"
            " AND task_start_min >= 0"
            " AND (task_start_min IS NULL OR task_start_min <= task_finish_min)",
            name="times",
        ),
        CheckConstraint(or_null("tardiness_min >= 0"), name="tardiness_non_negative"),
        CheckConstraint(
            "charge_wait_min >= 0 AND charge_kwh >= 0 AND energy_kwh >= 0"
            " AND empty_distance_km >= 0",
            name="measures_non_negative",
        ),
        CheckConstraint(
            or_null("soc_before_pct >= 0 AND soc_before_pct <= 100")
            + " AND "
            + or_null("soc_after_pct >= 0 AND soc_after_pct <= 100"),
            name="soc_range",
        ),
    )


class EvaluationJob(Base):
    """A batch evaluation: which scenarios, with which seeds, and who holds it."""

    __tablename__ = "evaluation_job"

    job_id: Mapped[str] = mapped_column(Text, primary_key=True)
    suite: Mapped[str] = mapped_column(Text)
    seeds: Mapped[list[Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(Text)
    # Until when the process that took the job may keep it; a job whose lease
    # ran out can be taken by another process.
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    baseline: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("suite <> ''", name="suite_not_blank"),
        CheckConstraint(one_of("status", JOB_STATUSES), name="status"),
    )


class EvaluationTrial(Base):
    """One run of the batch: one scenario, one policy, one seed."""

    __tablename__ = "evaluation_trial"

    job_id: Mapped[str] = mapped_column(
        Text, ForeignKey("evaluation_job.job_id", ondelete="CASCADE"), primary_key=True
    )
    scenario_id: Mapped[str] = mapped_column(
        Text, ForeignKey("scenario.scenario_id"), primary_key=True
    )
    policy_id: Mapped[str] = mapped_column(Text, primary_key=True)
    seed: Mapped[int] = mapped_column(Integer, primary_key=True)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    artifacts_path: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (CheckConstraint("policy_id <> ''", name="policy_not_blank"),)


class RlModel(Base):
    """A trained reinforcement learning policy, by its weights and what they score."""

    __tablename__ = "rl_model"

    model_id: Mapped[str] = mapped_column(Text, primary_key=True)
    algorithm: Mapped[str] = mapped_column(Text)
    # What the training run is called outside the system, when it is.
    train_run_ref: Mapped[str | None] = mapped_column(Text)
    weights_path: Mapped[str] = mapped_column(Text)
    weights_hash: Mapped[str] = mapped_column(Text)
    # The version of the observation schema the policy was trained on.
    obs_schema_version: Mapped[str] = mapped_column(Text)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    __table_args__ = (
        CheckConstraint(
            "algorithm <> '' AND weights_path <> '' AND obs_schema_version <> ''",
            name="identifiers_not_blank",
        ),
        CheckConstraint(f"weights_hash {IS_HASH}", name="weights_hash"),
    )
