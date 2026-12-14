"""Simulation run, job and worker capabilities routes.

Write endpoints never execute simulation work synchronously: they validate input,
persist the requested work as a ``sim_job`` row, wake :class:`JobLoop`, and
immediately return ``202 Accepted`` with the queued ``run_id`` and ``job_id``.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query, Request, status
from sqlalchemy import select

from portev.api.errors import ApiError, error_responses
from portev.api.security import Session, require_session
from portev.contracts import (
    Accepted,
    AdvanceRequest,
    Capabilities,
    ErrorDetail,
    EventPage,
    Job,
    Run,
    RunRequest,
    Snapshot,
)
from portev.persistence import events as persistence_events
from portev.persistence import jobs, runs
from portev.persistence.commands import ENDED_RUN_STATUSES
from portev.persistence.jobs import NotRetryable
from portev.persistence.master_data import Scenario
from portev.persistence.runs import NoSuchConfigVersion, NoSuchScenario
from portev.persistence.runtime import SimRun

runs_router = APIRouter(tags=["runs"])

OUTCOME_OF_STATUS = {
    "finished": "completed",
    "cancelled": "cancelled",
    "failed": "failed",
}


def _job_response(row: jobs.Row) -> Job:
    error = (
        {"code": row["failure"], "message": row["error"]} if row["failure"] is not None else None
    )
    return Job.model_validate(
        {
            "job_id": row["job_id"],
            "run_id": row["run_id"],
            "op": row["op"],
            "args": row["args"],
            "status": row["status"],
            "attempts": row["attempts"],
            "batches": row["batches"],
            "sim_time_min": row["sim_time_min"],
            "error": error,
            "can_retry": jobs.can_retry(row),
            "command_id": row["command_id"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }
    )


@runs_router.get(
    "/capabilities",
    response_model=Capabilities,
    responses=error_responses(500),
    summary="Read simulation worker capabilities",
    description=(
        "Returns the scheduling policies, state format, backpressure limit, "
        "tested scale limits, and worker code fingerprint reported by a worker."
    ),
)
def read_capabilities(request: Request) -> Capabilities:
    return request.app.state.capabilities.get()


@runs_router.post(
    "/runs",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Accepted,
    responses=error_responses(401, 403, 404, 422),
    summary="Create a simulation run",
    description=(
        "Validates the policy against worker capabilities, assembles the "
        "scenario, creates the run row, and queues its `run.start` job."
    ),
)
def create_run(
    body: RunRequest,
    request: Request,
    _session: Annotated[Session, Depends(require_session)],
) -> Accepted:
    caps: Capabilities = request.app.state.capabilities.get()
    policy_version = next(
        (policy.version for policy in caps.policies if policy.name == body.policy), None
    )
    if policy_version is None:
        raise ApiError(
            422,
            "validation_error",
            f"Unknown policy {body.policy!r}.",
            details=[
                ErrorDetail(
                    field="policy",
                    message=f"Policy {body.policy!r} is not supported by the simulation workers.",
                )
            ],
        )

    try:
        with request.app.state.engine.begin() as conn:
            asked = runs.ask(
                conn,
                body,
                policy_version=policy_version,
                code_fingerprint=caps.code_fingerprint,
            )
    except NoSuchScenario as exc:
        raise ApiError(404, "not_found", f"There is no scenario {body.scenario_id!r}.") from exc
    except NoSuchConfigVersion as exc:
        raise ApiError(
            404,
            "not_found",
            f"There is no configuration version {body.config_version_id!r}.",
        ) from exc

    request.app.state.job_loop.wake()
    return Accepted(run_id=asked.run_id, job_id=asked.job_id)


@runs_router.post(
    "/runs/{run_id}/advance",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Accepted,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Advance a simulation run",
    description=(
        "Queues a `run.advance` job to advance the run either to its next "
        "decision point or up to `to_min`, enforcing an optional `time_limit_s`."
    ),
)
def advance_run(
    run_id: str,
    request: Request,
    _session: Annotated[Session, Depends(require_session)],
    body: Annotated[AdvanceRequest, Body(default_factory=AdvanceRequest)],
) -> Accepted:
    with request.app.state.engine.begin() as conn:
        run = (
            conn.execute(select(SimRun).where(SimRun.run_id == run_id).with_for_update())
            .mappings()
            .first()
        )
        if run is None:
            raise ApiError(404, "not_found", f"There is no run {run_id!r}.")
        if run["status"] in ENDED_RUN_STATUSES:
            raise ApiError(
                409,
                "conflict",
                f"Run {run_id!r} has already ended as {run['status']!r}.",
            )
        queued = jobs.enqueue(
            conn,
            run_id=run_id,
            op="run.advance",
            args=body.model_dump(),
        )

    request.app.state.job_loop.wake()
    return Accepted(run_id=run_id, job_id=queued.job_id)


@runs_router.post(
    "/runs/{run_id}/snapshot",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Accepted,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Snapshot a simulation run",
    description="Queues a `run.snapshot` job to save the run's current engine state.",
)
def snapshot_run(
    run_id: str,
    request: Request,
    _session: Annotated[Session, Depends(require_session)],
) -> Accepted:
    with request.app.state.engine.begin() as conn:
        run = (
            conn.execute(select(SimRun).where(SimRun.run_id == run_id).with_for_update())
            .mappings()
            .first()
        )
        if run is None:
            raise ApiError(404, "not_found", f"There is no run {run_id!r}.")
        if run["status"] in ENDED_RUN_STATUSES:
            raise ApiError(
                409,
                "conflict",
                f"Run {run_id!r} has already ended as {run['status']!r}.",
            )
        queued = jobs.enqueue(conn, run_id=run_id, op="run.snapshot", args={})

    request.app.state.job_loop.wake()
    return Accepted(run_id=run_id, job_id=queued.job_id)


def _run_response(
    row: Any,
    job_summary: dict[str, Any] | None,
    worker: Any,
) -> Run:
    return Run.model_validate(
        {
            "run_id": row["run_id"],
            "scenario_id": row["scenario_id"],
            "load_regime": row["load_regime"],
            "policy": row["policy_id"],
            "policy_version": row["algorithm_version"],
            "config_version_id": row["config_version_id"],
            "seed": row["seed"],
            "status": row["status"],
            "outcome": OUTCOME_OF_STATUS.get(row["status"]),
            "sim_time_min": row["sim_time_min"],
            "shift_length_min": row["shift_length_min"],
            "last_event_seq": row["last_event_seq"],
            "running": row["running"],
            "revision": row["revision"],
            "job": job_summary,
            "worker": worker,
        }
    )


def _job_summary(row: jobs.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"job_id": row["job_id"], "op": row["op"], "status": row["status"]}


@runs_router.get(
    "/runs",
    response_model=list[Run],
    responses=error_responses(422),
    summary="List simulation runs",
    description="Returns recent simulation runs ordered newest first with optional filters.",
)
def list_runs(
    request: Request,
    scenario_id: str | None = None,
    policy: str | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[Run]:
    stmt = (
        select(
            SimRun,
            Scenario.load_regime,
            Scenario.shift_length_min,
        )
        .join(Scenario, Scenario.scenario_id == SimRun.scenario_id)
        .order_by(SimRun.created_at.desc(), SimRun.run_id.desc())
        .limit(limit)
    )
    if scenario_id is not None:
        stmt = stmt.where(SimRun.scenario_id == scenario_id)
    if policy is not None:
        stmt = stmt.where(SimRun.policy_id == policy)
    if status_filter is not None:
        stmt = stmt.where(SimRun.status == status_filter)

    with request.app.state.engine.connect() as conn:
        rows = conn.execute(stmt).mappings().all()
        items: list[Run] = []
        for row in rows:
            latest = jobs.latest(conn, row["run_id"])
            items.append(
                _run_response(
                    row,
                    _job_summary(latest),
                    request.app.state.worker_pool.worker_info(row["run_id"]),
                )
            )
    return items


@runs_router.get(
    "/runs/{run_id}",
    response_model=Run,
    responses=error_responses(404, 422),
    summary="Read a simulation run",
    description="Returns run metadata, progress, latest job summary, and live worker status.",
)
def read_run(run_id: str, request: Request) -> Run:
    with request.app.state.engine.connect() as conn:
        row: Any = (
            conn.execute(
                select(
                    SimRun,
                    Scenario.load_regime,
                    Scenario.shift_length_min,
                )
                .join(Scenario, Scenario.scenario_id == SimRun.scenario_id)
                .where(SimRun.run_id == run_id)
            )
            .mappings()
            .first()
        )
        if row is None:
            raise ApiError(404, "not_found", f"There is no run {run_id!r}.")
        latest = jobs.latest(conn, run_id)

    return _run_response(
        row,
        _job_summary(latest),
        request.app.state.worker_pool.worker_info(run_id),
    )


@runs_router.get(
    "/runs/{run_id}/events",
    response_model=EventPage,
    responses=error_responses(404, 422),
    summary="Read simulation events for a run",
    description=(
        "Returns ordered events with `seq > after_seq`, up to `limit`, "
        "used for reconnect gap-fill and deterministic replay."
    ),
)
def read_run_events(
    run_id: str,
    request: Request,
    after_seq: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
) -> EventPage:
    with request.app.state.engine.connect() as conn:
        run = runs.row_of(conn, run_id)
        if run is None:
            raise ApiError(404, "not_found", f"There is no run {run_id!r}.")
        items = persistence_events.events_after(conn, run_id, after_seq, limit=limit)
    return EventPage.model_validate(
        {
            "run_id": run_id,
            "after_seq": after_seq,
            "last_seq": run["last_event_seq"],
            "events": items,
        }
    )


@runs_router.get(
    "/runs/{run_id}/snapshots",
    response_model=Snapshot,
    responses=error_responses(404, 422),
    summary="Read a simulation snapshot for replay",
    description=(
        "Returns a saved snapshot of `run_id`: by exact `snapshot_seq`, the "
        "latest snapshot not after `at_min`, or the run's latest snapshot when "
        "neither query parameter is specified."
    ),
)
def read_run_snapshot(
    run_id: str,
    request: Request,
    at_min: Annotated[float | None, Query(ge=0.0)] = None,
    snapshot_seq: Annotated[int | None, Query(ge=1)] = None,
) -> Snapshot:
    if at_min is not None and snapshot_seq is not None:
        raise ApiError(
            422,
            "validation_error",
            "Specify at most one of at_min and snapshot_seq.",
            details=[
                ErrorDetail(
                    field="snapshot_seq",
                    message="at_min and snapshot_seq cannot be combined.",
                )
            ],
        )
    with request.app.state.engine.connect() as conn:
        run = runs.row_of(conn, run_id)
        if run is None:
            raise ApiError(404, "not_found", f"There is no run {run_id!r}.")
        snap = persistence_events.snapshot_at(
            conn, run_id, at_min=at_min, snapshot_seq=snapshot_seq
        )
    if snap is None:
        raise ApiError(404, "not_found", f"There is no matching snapshot for run {run_id!r}.")
    return Snapshot.model_validate(snap)


@runs_router.get(
    "/jobs/{job_id}",
    response_model=Job,
    responses=error_responses(404, 422),
    summary="Read a simulation job",
    description="Returns the status, progress, error, and retry eligibility of one job.",
)
def read_job(job_id: str, request: Request) -> Job:
    with request.app.state.engine.connect() as conn:
        found = jobs.job(conn, job_id)
    if found is None:
        raise ApiError(404, "not_found", f"There is no job {job_id!r}.")
    return _job_response(found)


@runs_router.post(
    "/jobs/{job_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Accepted,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Retry a failed simulation job",
    description=(
        "Re-queues a retryable failed job (`worker_died`, `timeout`, or "
        "`abandoned`) so a worker resumes from the run's latest saved snapshot."
    ),
)
def retry_job(
    job_id: str,
    request: Request,
    _session: Annotated[Session, Depends(require_session)],
) -> Accepted:
    try:
        with request.app.state.engine.begin() as conn:
            found = jobs.job(conn, job_id)
            if found is None:
                raise ApiError(404, "not_found", f"There is no job {job_id!r}.")
            run = runs.row_of(conn, found["run_id"])
            if run is not None and run["status"] in ENDED_RUN_STATUSES:
                raise ApiError(
                    409,
                    "conflict",
                    f"Run {found['run_id']!r} has already ended as {run['status']!r}.",
                )
            retried = jobs.retry(conn, job_id)
    except NotRetryable as exc:
        raise ApiError(409, "conflict", str(exc)) from exc

    request.app.state.job_loop.wake()
    return Accepted(run_id=retried["run_id"], job_id=retried["job_id"])
