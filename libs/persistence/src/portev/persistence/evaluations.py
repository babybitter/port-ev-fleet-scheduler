"""Leased batch evaluation jobs and per-trial result storage."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, delete, insert, null, select, text, update
from sqlalchemy.dialects.postgresql import insert as upsert

from portev.persistence.evaluation import JOB_STATUSES, EvaluationJob, EvaluationTrial

ENDING_STATUSES = ("completed", "failed", "cancelled")


@dataclass(frozen=True, slots=True)
class TrialKey:
    """One scenario x policy x seed work item in an evaluation job."""

    scenario_id: str
    policy_id: str
    seed: int


@dataclass(frozen=True, slots=True)
class ClaimedEvaluationJob:
    """An evaluation job whose lease has been claimed by a runner process."""

    job_id: str
    suite: str
    seeds: tuple[int, ...]
    status: str
    lease_until: datetime
    baseline: str | None


def new_job_id() -> str:
    """Generate a unique evaluation job identifier."""
    return "EV-" + uuid.uuid4().hex[:12].upper()


def enqueue_job(
    connection: Connection,
    *,
    suite: str,
    seeds: Sequence[int],
    scenario_ids: Sequence[str],
    policies: Sequence[str],
    baseline: str | None = None,
    trials: Sequence[TrialKey] | None = None,
    job_id: str | None = None,
) -> str:
    """Create a queued ``evaluation_job`` and pre-populate pending ``evaluation_trial`` rows."""
    if not suite.strip():
        raise ValueError("suite must not be blank")
    if trials is None and (not seeds or not scenario_ids or not policies):
        raise ValueError("seeds, scenario_ids, and policies must all be non-empty")

    assigned_id = job_id or new_job_id()
    seed_list = [int(seed) for seed in seeds]
    connection.execute(
        insert(EvaluationJob).values(
            job_id=assigned_id,
            suite=suite.strip(),
            baseline=baseline,
            seeds=seed_list,
            status="queued",
            lease_until=None,
        )
    )
    if trials is not None:
        rows = [
            {
                "job_id": assigned_id,
                "scenario_id": item.scenario_id,
                "policy_id": item.policy_id,
                "seed": int(item.seed),
                "metrics": null(),
                "artifacts_path": None,
            }
            for item in dict.fromkeys(trials)
        ]
    else:
        rows = [
            {
                "job_id": assigned_id,
                "scenario_id": scenario_id,
                "policy_id": policy_id,
                "seed": seed,
                "metrics": null(),
                "artifacts_path": None,
            }
            for scenario_id in dict.fromkeys(scenario_ids)
            for policy_id in dict.fromkeys(policies)
            for seed in dict.fromkeys(seed_list)
        ]
    if rows:
        connection.execute(insert(EvaluationTrial), rows)
    return assigned_id


def claim_job(
    connection: Connection,
    *,
    job_id: str | None = None,
    lease_seconds: float = 300.0,
) -> ClaimedEvaluationJob | None:
    """Claim a queued evaluation job, or take over one whose lease has expired."""
    if lease_seconds <= 0:
        raise ValueError("lease_seconds must be positive")
    stmt = (
        select(EvaluationJob)
        .where(
            (EvaluationJob.status == "queued")
            | (
                (EvaluationJob.status == "running")
                & (
                    EvaluationJob.lease_until.is_(None)
                    | (EvaluationJob.lease_until <= text("now()"))
                )
            )
        )
        .order_by(EvaluationJob.job_id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if job_id is not None:
        stmt = stmt.where(EvaluationJob.job_id == job_id)
    found = connection.execute(stmt).mappings().first()
    if found is None:
        return None

    updated = (
        connection.execute(
            update(EvaluationJob)
            .where(EvaluationJob.job_id == found["job_id"])
            .values(
                status="running",
                lease_until=text(f"now() + interval '{float(lease_seconds):.3f} seconds'"),
            )
            .returning(
                EvaluationJob.job_id,
                EvaluationJob.suite,
                EvaluationJob.baseline,
                EvaluationJob.seeds,
                EvaluationJob.status,
                EvaluationJob.lease_until,
            )
        )
        .mappings()
        .one()
    )
    return ClaimedEvaluationJob(
        job_id=updated["job_id"],
        suite=updated["suite"],
        baseline=updated["baseline"],
        seeds=tuple(int(s) for s in updated["seeds"]),
        status=updated["status"],
        lease_until=updated["lease_until"],
    )


def renew_lease(connection: Connection, job_id: str, *, lease_seconds: float = 300.0) -> bool:
    """Extend the lease on a currently running evaluation job."""
    if lease_seconds <= 0:
        raise ValueError("lease_seconds must be positive")
    result = connection.execute(
        update(EvaluationJob)
        .where(EvaluationJob.job_id == job_id, EvaluationJob.status == "running")
        .values(lease_until=text(f"now() + interval '{float(lease_seconds):.3f} seconds'"))
    )
    return result.rowcount == 1


def pending_trials(connection: Connection, job_id: str) -> list[TrialKey]:
    """Return trials in ``job_id`` that do not yet have recorded metrics."""
    rows = connection.execute(
        select(EvaluationTrial.scenario_id, EvaluationTrial.policy_id, EvaluationTrial.seed)
        .where(
            EvaluationTrial.job_id == job_id,
            EvaluationTrial.metrics.is_(None) | (EvaluationTrial.metrics == text("'null'::jsonb")),
        )
        .order_by(EvaluationTrial.scenario_id, EvaluationTrial.policy_id, EvaluationTrial.seed)
    ).all()
    return [TrialKey(row[0], row[1], int(row[2])) for row in rows]


def record_trial(
    connection: Connection,
    *,
    job_id: str,
    scenario_id: str,
    policy_id: str,
    seed: int,
    metrics: Mapping[str, Any],
    artifacts_path: str | None = None,
) -> None:
    """Insert or update the computed KPI metrics and artifact location for one trial."""
    statement = upsert(EvaluationTrial).values(
        job_id=job_id,
        scenario_id=scenario_id,
        policy_id=policy_id,
        seed=int(seed),
        metrics=dict(metrics),
        artifacts_path=artifacts_path,
    )
    connection.execute(
        statement.on_conflict_do_update(
            index_elements=["job_id", "scenario_id", "policy_id", "seed"],
            set_={
                "metrics": statement.excluded.metrics,
                "artifacts_path": statement.excluded.artifacts_path,
            },
        )
    )


def finish_job(connection: Connection, job_id: str, *, status: str = "completed") -> None:
    """Mark an evaluation job finished (``completed``, ``failed``, or ``cancelled``)."""
    if status not in ENDING_STATUSES or status not in JOB_STATUSES:
        raise ValueError(f"unsupported ending status {status!r}")
    connection.execute(
        update(EvaluationJob)
        .where(EvaluationJob.job_id == job_id)
        .values(status=status, lease_until=None)
    )


def list_jobs(connection: Connection, *, limit: int = 50) -> list[dict[str, Any]]:
    """List recent evaluation jobs newest-first."""
    rows = (
        connection.execute(select(EvaluationJob).order_by(EvaluationJob.job_id.desc()).limit(limit))
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]


def replace_pending_trials(
    connection: Connection,
    job_id: str,
    *,
    seeds: Sequence[int],
    trials: Sequence[TrialKey],
) -> None:
    """Replace queued placeholder trials with resolved scenario-seed trials before execution."""
    connection.execute(
        update(EvaluationJob)
        .where(EvaluationJob.job_id == job_id, EvaluationJob.status == "queued")
        .values(seeds=[int(s) for s in seeds])
    )
    connection.execute(delete(EvaluationTrial).where(EvaluationTrial.job_id == job_id))
    rows = [
        {
            "job_id": job_id,
            "scenario_id": item.scenario_id,
            "policy_id": item.policy_id,
            "seed": int(item.seed),
            "metrics": null(),
            "artifacts_path": None,
        }
        for item in dict.fromkeys(trials)
    ]
    if rows:
        connection.execute(insert(EvaluationTrial), rows)


def get_job(connection: Connection, job_id: str) -> dict[str, Any] | None:
    """Return one evaluation job row, or None when absent."""
    row = (
        connection.execute(select(EvaluationJob).where(EvaluationJob.job_id == job_id))
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def list_trials(connection: Connection, job_id: str) -> list[dict[str, Any]]:
    """Return all trial rows belonging to ``job_id`` in deterministic order."""
    rows = (
        connection.execute(
            select(EvaluationTrial)
            .where(EvaluationTrial.job_id == job_id)
            .order_by(
                EvaluationTrial.scenario_id,
                EvaluationTrial.policy_id,
                EvaluationTrial.seed,
            )
        )
        .mappings()
        .all()
    )
    return [dict(row) for row in rows]
