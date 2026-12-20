"""Charging optimization plugin inspection, synchronous/async solve, and validation routes."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import anyio
from anyio import to_thread
from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from portev.api.errors import ApiError, error_responses
from portev.api.security import Session, require_session
from portev.charging import (
    DEFAULT_FALLBACK_CHAIN,
    ChargingOptimizer,
    ChargingRegistry,
    InvalidPluginOptionsError,
    UnknownAlgorithmError,
    compute_config_hash,
    compute_plan_metrics,
    solve_with_fallback,
    validate_plan,
)
from portev.contracts import ChargingPlan, ChargingProblem, ErrorDetail
from portev.contracts.generated import charging_plan_v1
from portev.contracts.generated.charging_plan_v1 import (
    Algorithm,
    Load,
    Metrics,
    Rejection,
    Solver,
)

charging_router = APIRouter(prefix="/charging", tags=["charging"])


class ChargingAlgorithmInfo(BaseModel):
    """Public metadata for a registered charging optimizer plugin."""

    model_config = ConfigDict(extra="forbid")

    name: str
    version: str
    capabilities: list[str]
    options_schema: dict[str, Any]


class ChargingAlgorithmsResponse(BaseModel):
    """Registered charging plugins, default algorithm, and fallback chain."""

    model_config = ConfigDict(extra="forbid")

    default_algorithm: str
    fallback_chain: list[str]
    algorithms: list[ChargingAlgorithmInfo]


class ChargingPlanSession(charging_plan_v1.Session):
    """OpenAPI-distinct alias for ``charging_plan_v1.Session`` avoiding ``session_v1.Session``."""


class ChargingPlanOutput(BaseModel):
    """OpenAPI representation of ``ChargingPlan`` with distinct session schema name."""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    status: Literal["optimal", "feasible", "fallback", "timeout", "infeasible", "error"]
    algorithm: Algorithm
    solver: Solver | None
    sessions: list[ChargingPlanSession]
    rejected: list[Rejection]
    station_load: list[Load]
    metrics: Metrics
    warnings: list[str] | None = None


class ChargingAccepted(BaseModel):
    """Accepted response returned when charging optimization runs asynchronously."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    request_id: str
    status: Literal["queued"] = "queued"


class ChargingJob(BaseModel):
    """Status and optional plan payload of an asynchronous charging optimization job."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    request_id: str
    status: Literal["queued", "running", "completed", "failed"]
    plan: ChargingPlanOutput | None = None
    error: ErrorDetail | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ChargingValidateRequest(BaseModel):
    """Problem + proposed ChargingPlan submitted for independent hard-constraint verification."""

    model_config = ConfigDict(extra="forbid")

    problem: ChargingProblem
    plan: ChargingPlanOutput


def _as_plan_output(plan: ChargingPlan) -> ChargingPlanOutput:
    return ChargingPlanOutput.model_validate(plan.model_dump())


def _as_contract_plan(plan: ChargingPlanOutput) -> ChargingPlan:
    return ChargingPlan.model_validate(plan.model_dump())


class ChargingValidateResponse(BaseModel):
    """Result from independently verifying a ``ChargingPlan`` against all hard constraints."""

    model_config = ConfigDict(extra="forbid")

    valid: bool
    violations: list[str]
    reserve_violations: int
    metrics: Metrics


def _timeout_plan(problem: ChargingProblem, algo_name: str, config: dict[str, Any]) -> ChargingPlan:
    return ChargingPlan(
        request_id=problem.request_id,
        status="timeout",
        algorithm=Algorithm(
            name=algo_name,
            version="0.0.0",
            config_hash=compute_config_hash(config),
            fallback_from=None,
        ),
        solver=None,
        sessions=[],
        rejected=[Rejection(vehicle_id=v.vehicle_id, reason="timeout") for v in problem.vehicles],
        station_load=[],
        metrics=compute_plan_metrics(problem, []),
        warnings=["charging request exceeded wall-clock time_limit_ms budget"],
    )


def _execute_charging_solve(
    problem: ChargingProblem,
    *,
    requested_algorithm: str,
    optimizer: ChargingOptimizer | None,
    config: dict[str, Any],
    registry: ChargingRegistry,
    deadline_ts: float,
) -> ChargingPlan:
    if requested_algorithm == "auto" or optimizer is None:
        plan = solve_with_fallback(
            problem,
            algorithm=requested_algorithm,
            config=config,
            deadline_ts=deadline_ts,
            registry=registry,
        )
    else:
        try:
            plan = optimizer.solve(problem, problem.options, deadline_ts=deadline_ts)
        except Exception as exc:
            raise ApiError(
                422,
                "validation_error",
                f"{requested_algorithm} solver failed ({type(exc).__name__}).",
            ) from exc
    if time.perf_counter() > deadline_ts and plan.status != "timeout":
        return _timeout_plan(problem, requested_algorithm, config)

    if plan.status in {"optimal", "feasible", "fallback"}:
        check = validate_plan(problem, plan)
        if not check.valid:
            raise ApiError(
                422,
                "validation_error",
                "Charging plan failed independent hard-constraint validation.",
                details=[ErrorDetail(field="plan", message=msg) for msg in check.violations],
            )
    return plan


class ChargingJobStore:
    """In-memory bounded thread-pool runner tracking asynchronous charging optimization jobs."""

    def __init__(self, *, max_workers: int = 2) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, ChargingJob] = {}
        self._owners: dict[str, str] = {}
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, max_workers),
            thread_name_prefix="portev-charging",
        )

    def submit(
        self,
        problem: ChargingProblem,
        *,
        requested_algorithm: str,
        optimizer: ChargingOptimizer | None,
        config: dict[str, Any],
        registry: ChargingRegistry,
        owner: str,
    ) -> ChargingAccepted:
        job_id = f"CHG-{uuid.uuid4().hex[:12]}"
        job = ChargingJob(
            job_id=job_id,
            request_id=problem.request_id,
            status="queued",
            created_at=datetime.now(UTC),
        )
        with self._lock:
            self._jobs[job_id] = job
            self._owners[job_id] = owner
        self._executor.submit(
            self._run_job,
            job_id,
            problem,
            requested_algorithm,
            optimizer,
            config,
            registry,
        )
        return ChargingAccepted(job_id=job_id, request_id=problem.request_id)

    def _run_job(
        self,
        job_id: str,
        problem: ChargingProblem,
        requested_algorithm: str,
        optimizer: ChargingOptimizer | None,
        config: dict[str, Any],
        registry: ChargingRegistry,
    ) -> None:
        with self._lock:
            current = self._jobs[job_id]
            self._jobs[job_id] = current.model_copy(
                update={"status": "running", "started_at": datetime.now(UTC)}
            )
        deadline_ts = time.perf_counter() + float(problem.options.time_limit_ms) / 1000.0
        try:
            plan = _execute_charging_solve(
                problem,
                requested_algorithm=requested_algorithm,
                optimizer=optimizer,
                config=config,
                registry=registry,
                deadline_ts=deadline_ts,
            )
        except Exception as exc:
            with self._lock:
                current = self._jobs[job_id]
                self._jobs[job_id] = current.model_copy(
                    update={
                        "status": "failed",
                        "error": ErrorDetail(field="optimize", message=str(exc)),
                        "finished_at": datetime.now(UTC),
                    }
                )
            return

        with self._lock:
            current = self._jobs[job_id]
            self._jobs[job_id] = current.model_copy(
                update={
                    "status": "completed",
                    "plan": _as_plan_output(plan),
                    "finished_at": datetime.now(UTC),
                }
            )

    def get(self, job_id: str, owner: str) -> ChargingJob | None:
        with self._lock:
            return self._jobs.get(job_id) if self._owners.get(job_id) == owner else None

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


def get_optimizer(body: ChargingProblem, request: Request) -> ChargingOptimizer:
    """FastAPI dependency resolving the configured or request-selected charging plugin."""
    registry: ChargingRegistry = request.app.state.charging_registry
    configured = str(request.app.state.charging_algorithm or "auto")
    algo_name = configured if body.options.algorithm == "auto" else body.options.algorithm
    merged_config = dict(request.app.state.charging_config or {})
    if body.options.plugin_options:
        merged_config.update(body.options.plugin_options)

    try:
        return registry.create(algo_name, merged_config)
    except UnknownAlgorithmError as exc:
        raise ApiError(
            422,
            "validation_error",
            str(exc),
            details=[ErrorDetail(field="options.algorithm", message=str(exc))],
        ) from exc
    except InvalidPluginOptionsError as exc:
        raise ApiError(
            422,
            "validation_error",
            str(exc),
            details=[ErrorDetail(field="options.plugin_options", message=str(exc))],
        ) from exc


@charging_router.get(
    "/algorithms",
    response_model=ChargingAlgorithmsResponse,
    summary="List registered charging optimization plugins",
    description=(
        "Returns all registered charging optimizer plugins with versions, declared "
        "capabilities, JSON Schemas for plugin options, and the active fallback chain."
    ),
)
def list_charging_algorithms(request: Request) -> ChargingAlgorithmsResponse:
    registry: ChargingRegistry = request.app.state.charging_registry
    configured = str(request.app.state.charging_algorithm or "auto")
    return ChargingAlgorithmsResponse(
        default_algorithm=configured,
        fallback_chain=list(DEFAULT_FALLBACK_CHAIN),
        algorithms=[
            ChargingAlgorithmInfo(
                name=desc.name,
                version=desc.version,
                capabilities=list(desc.capabilities),
                options_schema=desc.options_schema,
            )
            for desc in registry.describe()
        ],
    )


@charging_router.post(
    "/optimize",
    response_model=ChargingPlanOutput | ChargingAccepted,
    responses={
        200: {
            "model": ChargingPlanOutput,
            "description": "Synchronous charging plan (or timeout).",
        },
        202: {"model": ChargingAccepted, "description": "Asynchronous job queued."},
        **error_responses(401, 403, 422),
    },
    summary="Optimize EV charging schedules",
    description=(
        "Runs the selected charging optimization plugin bounded by `options.time_limit_ms`, "
        "independently validates hard constraints, or switches to 202 async job mode when "
        "`async_mode=true` or `time_limit_ms` exceeds the API synchronous threshold."
    ),
)
async def optimize_charging(
    body: ChargingProblem,
    request: Request,
    _session: Annotated[Session, Depends(require_session)],
    optimizer: Annotated[ChargingOptimizer, Depends(get_optimizer)],
    fallback: Annotated[
        Literal["0", "1"],
        Header(alias="X-Charging-Fallback", description="1 enables validated solver fallback."),
    ] = "0",
    async_mode: Annotated[
        bool,
        Query(description="Force asynchronous 202 execution and return a charging job handle."),
    ] = False,
) -> ChargingPlanOutput | Response:
    registry: ChargingRegistry = request.app.state.charging_registry
    configured = str(request.app.state.charging_algorithm or "auto")
    requested_algo = configured if body.options.algorithm == "auto" else body.options.algorithm
    merged_config = dict(request.app.state.charging_config or {})
    if body.options.plugin_options:
        merged_config.update(body.options.plugin_options)

    selected = None if fallback == "1" else optimizer
    sync_limit_ms = int(request.app.state.settings.charging_sync_limit_ms)
    if async_mode or int(body.options.time_limit_ms) > sync_limit_ms:
        store: ChargingJobStore = request.app.state.charging_jobs
        accepted = store.submit(
            body,
            owner=_session.token,
            requested_algorithm=requested_algo,
            optimizer=selected,
            config=merged_config,
            registry=registry,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=accepted.model_dump(mode="json"),
        )

    budget_s = float(body.options.time_limit_ms) / 1000.0
    deadline_ts = time.perf_counter() + budget_s
    plan: ChargingPlan | None = None

    with anyio.move_on_after(budget_s + 0.05) as scope:
        plan = await to_thread.run_sync(
            lambda: _execute_charging_solve(
                body,
                requested_algorithm=requested_algo,
                optimizer=selected,
                config=merged_config,
                registry=registry,
                deadline_ts=deadline_ts,
            ),
            abandon_on_cancel=True,
        )

    if scope.cancelled_caught or plan is None:
        return _as_plan_output(_timeout_plan(body, optimizer.name, merged_config))
    return _as_plan_output(plan)


@charging_router.get(
    "/jobs/{job_id}",
    response_model=ChargingJob,
    responses=error_responses(401, 404, 422),
    summary="Get asynchronous charging optimization job status and result",
    description="Poll an asynchronous charging job queued by `POST /api/v1/charging/optimize`.",
)
def read_charging_job(job_id: str, request: Request) -> ChargingJob:
    store: ChargingJobStore = request.app.state.charging_jobs
    job = store.get(job_id, require_session(request).token)
    if job is None:
        raise ApiError(404, "not_found", f"There is no charging job {job_id!r}.")
    return job


@charging_router.post(
    "/validate",
    response_model=ChargingValidateResponse,
    responses=error_responses(401, 403, 422),
    summary="Independently validate a charging plan",
    description=(
        "Checks a proposed `ChargingPlan` against all vehicle, charger, outage, "
        "booking, target/reserve SOC, and station power limits."
    ),
)
def validate_charging_plan(
    body: ChargingValidateRequest,
    _session: Annotated[Session, Depends(require_session)],
) -> ChargingValidateResponse:
    result = validate_plan(body.problem, _as_contract_plan(body.plan))
    return ChargingValidateResponse(
        valid=result.valid,
        violations=list(result.violations),
        reserve_violations=result.reserve_violations,
        metrics=result.metrics,
    )
