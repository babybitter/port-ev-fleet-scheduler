"""The jobs of the simulation workers: queued, claimed, driven and ended.

A request that needs the simulation is not computed where it is received. It
is kept here as a job and answered with 202 and the job's number, as the first
rule of the roadmap asks ("三个最容易卡壳的环节"). The scheduler of the API
claims the queued jobs one at a time, hands each to a worker process, and ends
it in the transaction that keeps its last batch, so that a job never stands
between "what it asked for is kept" and "it is over".

A job has one end: it completed, it failed, or the run was cancelled while it
was at it. A job that failed for a reason of the worker can be taken up again
as it is; one that was refused cannot, and asking again would change nothing.
What the API finds still running when it starts was being driven by an API
that is gone: it is failed as abandoned, and can be taken up again.
"""

import hashlib
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, func, insert, select, update

from portev.persistence.runtime import (
    CONTROL_OPS,
    JOB_STATUSES,
    RETRYABLE_FAILURES,
    SimJob,
    SimRun,
)

type Row = Mapping[str, Any]

DRIVING_OPS = ("run.start", "run.advance")
"""The jobs that drive a run: while one is at it the run is said to be running."""
ABANDONED = (
    "The API that was driving this job is gone. The run stands where its last batch"
    " was kept, and the job can be taken up again from there."
)


class JobConflict(ValueError):
    """The job id was used before, for another job."""


class NotRetryable(ValueError):
    """The job cannot be taken up again.

    It did not fail, or it failed for a reason of the request and not of the worker.
    """


@dataclass(frozen=True, slots=True)
class Queued:
    """A job kept for a run: its number, and whether it is new."""

    job_id: str
    run_id: str
    created: bool


@dataclass(frozen=True, slots=True)
class Claimed:
    """A job taken by a scheduler: what it asks, to be handed to a worker."""

    job_id: str
    run_id: str
    op: str
    args: Mapping[str, Any]
    command_id: str | None
    attempts: int


def new_id() -> str:
    """A number for a job that no other job has."""
    return "J-" + uuid.uuid4().hex[:12].upper()


def id_for(command_id: str) -> str:
    """The number of the job a command asks for.

    A command is delivered at least once (docs/adr/0014), so the job it asks
    for is named after it: delivered again, the command finds its job and
    queues no second one.
    """
    return "J-" + hashlib.sha256(command_id.encode()).hexdigest()[:16].upper()


def enqueue(
    connection: Connection,
    *,
    run_id: str,
    op: str,
    args: Mapping[str, Any],
    command_id: str | None = None,
    job_id: str | None = None,
) -> Queued:
    """Keep a job for a run.

    A job number seen before is for the same job and only for it: sent again
    with the same content, the job is returned as it stands and nothing is
    written; sent with other content, it is refused.

    The caller owns the transaction.
    """
    job_id = job_id or new_id()
    existing = job(connection, job_id)
    if existing is not None:
        same = (existing["run_id"], existing["op"], existing["args"]) == (run_id, op, dict(args))
        if not same:
            raise JobConflict(job_id)
        return Queued(job_id, run_id, created=False)
    connection.execute(
        insert(SimJob).values(
            job_id=job_id,
            run_id=run_id,
            op=op,
            args=dict(args),
            status="queued",
            command_id=command_id,
            attempts=0,
            batches=0,
            sim_time_min=_sim_time_of(connection, run_id),
            failure=None,
            error=None,
        )
    )
    return Queued(job_id, run_id, created=True)


def job(connection: Connection, job_id: str) -> Row | None:
    """The job with this number as it stands; None when there is none."""
    found = connection.execute(select(SimJob).where(SimJob.job_id == job_id)).mappings().first()
    return dict(found) if found is not None else None


def latest(connection: Connection, run_id: str) -> Row | None:
    """The job of the run that was queued last, as it stands; None when the run has none."""
    found = (
        connection.execute(
            select(SimJob)
            .where(SimJob.run_id == run_id)
            .order_by(SimJob.created_at.desc(), SimJob.job_id.desc())
            .limit(1)
        )
        .mappings()
        .first()
    )
    return dict(found) if found is not None else None


def claim(connection: Connection, *, busy: Collection[str] = ()) -> Claimed | None:
    """Take the next job that is waiting, if there is one a free worker can take.

    The waiting job queued first whose run no scheduler is at is taken, so
    that the jobs of one run go one after another. A job that drives a run
    says so on the run.

    The caller owns the transaction, and it should be short: the row is locked
    for it, and other schedulers skip a row that is locked.
    """
    waiting = (
        select(SimJob)
        .where(SimJob.status == "queued")
        .order_by(SimJob.created_at, SimJob.job_id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if busy:
        waiting = waiting.where(SimJob.run_id.not_in(list(busy)))
    found = connection.execute(waiting).mappings().first()
    if found is None:
        return None
    connection.execute(
        update(SimJob)
        .where(SimJob.job_id == found["job_id"])
        .values(status="running", attempts=SimJob.attempts + 1, started_at=func.now())
    )
    if found["op"] in DRIVING_OPS:
        _running(connection, found["run_id"], True)
    return Claimed(
        found["job_id"],
        found["run_id"],
        found["op"],
        found["args"],
        found["command_id"],
        found["attempts"] + 1,
    )


def claim_control(connection: Connection, run_id: str) -> Claimed | None:
    """Take the job waiting to change what the run is doing, if there is one.

    A disturbance or a cancellation waits for no job of its run to end: it is
    handed to the worker that is driving the run, to be read at its next
    decision point.
    """
    found = (
        connection.execute(
            select(SimJob)
            .where(SimJob.run_id == run_id, SimJob.status == "queued", SimJob.op.in_(CONTROL_OPS))
            .order_by(SimJob.created_at, SimJob.job_id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        .mappings()
        .first()
    )
    if found is None:
        return None
    connection.execute(
        update(SimJob)
        .where(SimJob.job_id == found["job_id"])
        .values(status="running", attempts=SimJob.attempts + 1, started_at=func.now())
    )
    return Claimed(
        found["job_id"],
        run_id,
        found["op"],
        found["args"],
        found["command_id"],
        found["attempts"] + 1,
    )


def progressed(connection: Connection, job_id: str, *, batches: int, sim_time_min: float) -> None:
    """Say that a batch of the job was kept: where the run stands and how many were."""
    connection.execute(
        update(SimJob)
        .where(SimJob.job_id == job_id)
        .values(batches=SimJob.batches + batches, sim_time_min=sim_time_min)
    )


def end(
    connection: Connection,
    job_id: str,
    status: str,
    *,
    failure: str | None = None,
    error: str | None = None,
) -> Row:
    """Bring a job to one of its ends.

    A job that fails says why, by one of the failures the table knows; the
    others say nothing. A job that drove the run leaves it not running.

    The caller owns the transaction.
    """
    if status not in JOB_STATUSES[2:]:
        raise ValueError(f"A job is ended as completed, failed or cancelled, not as {status!r}")
    if (status == "failed") != (failure is not None) or (failure is None) != (error is None):
        raise ValueError("a job that failed says why, and only a job that failed does")
    found = job(connection, job_id)
    if found is None:  # a job is ended by whoever claimed it; this cannot happen
        raise LookupError(f"there is no job {job_id}")
    connection.execute(
        update(SimJob)
        .where(SimJob.job_id == job_id)
        .values(status=status, failure=failure, error=error, finished_at=func.now())
    )
    if found["op"] in DRIVING_OPS:
        _running(connection, found["run_id"], False)
    return job(connection, job_id) or found


def retry(connection: Connection, job_id: str) -> Row:
    """Put a failed job back in the queue, as it is.

    The run stands where the job's last batch was kept, so the job taken up
    again goes on from there: what was kept is not kept twice, because the
    worker numbers what it says and the database refuses a number it has.

    The caller owns the transaction.
    """
    found = job(connection, job_id)
    if found is None:
        raise LookupError(f"there is no job {job_id}")
    if found["status"] != "failed":
        raise NotRetryable(
            f"job {job_id} is {found['status']}, and only one that failed is retried"
        )
    if found["failure"] not in RETRYABLE_FAILURES:
        raise NotRetryable(
            f"job {job_id} failed as {found['failure']}; asking again changes nothing"
        )
    connection.execute(
        update(SimJob)
        .where(SimJob.job_id == job_id)
        .values(
            status="queued",
            failure=None,
            error=None,
            started_at=None,
            finished_at=None,
            sim_time_min=_sim_time_of(connection, found["run_id"]),
        )
    )
    return job(connection, job_id) or found


def abandon(connection: Connection) -> int:
    """Fail every job found still running; say how many there were.

    Called when the API starts. The API that drove them is gone, with its
    worker processes; what they had kept is kept, and each of them can be
    taken up again.

    The caller owns the transaction.
    """
    running = select(SimJob.job_id, SimJob.run_id).where(SimJob.status == "running")
    found = connection.execute(running).all()
    for job_id, _run_id in found:
        end(connection, job_id, "failed", failure="abandoned", error=ABANDONED)
    return len(found)


def can_retry(found: Row) -> bool:
    """Whether the job can be taken up again, as it stands."""
    return found["status"] == "failed" and found["failure"] in RETRYABLE_FAILURES


def _running(connection: Connection, run_id: str, running: bool) -> None:
    connection.execute(update(SimRun).where(SimRun.run_id == run_id).values(running=running))


def _sim_time_of(connection: Connection, run_id: str) -> float:
    """Where the run stands, to say so of a job before it has kept anything."""
    return connection.execute(
        select(SimRun.sim_time_min).where(SimRun.run_id == run_id)
    ).scalar_one()
