"""Read-only REST routes for scenarios, run KPIs, dispatch decisions, and run state."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, model_validator

from portev.api.errors import ApiError, error_responses
from portev.api.security import Session, require_session
from portev.contracts import KpiSummary, KpiTaskResult, Scenario
from portev.persistence import read_models
from portev.persistence import scenarios as persistence_scenarios

read_models_router = APIRouter(tags=["read-models"])


class ScenarioSummary(BaseModel):
    scenario_id: str
    seed: int
    load_regime: Literal["normal", "peak", "stress"]
    shift_length_min: float
    release_profile: str | None
    generation_version: str
    task_count: int
    vehicle_count: int
    charger_count: int
    station_count: int
    disturbance_count: int
    quality_case_count: int


class KpiEventRef(BaseModel):
    seq: int
    t: float
    type: str
    entity: str
    detail: str


class RunKpiResponse(BaseModel):
    run_id: str
    scenario_id: str
    status: str
    sim_time_min: float
    source: Literal["database", "live_events"]
    summary: KpiSummary
    task_results: list[KpiTaskResult]
    baseline: KpiSummary | None
    event_refs: dict[str, list[KpiEventRef]]


class DispatchDecisionItem(BaseModel):
    run_id: str
    decision_seq: int
    plan_id: str | None
    sim_time_min: float
    trigger: str
    action_type: str
    task_id: str | None
    vehicle_id: str | None
    charger_id: str | None
    rationale: str
    candidates: list[dict[str, Any]]
    objective_value: float | None
    compute_ms: float
    inputs_hash: str


class DispatchDecisionPage(BaseModel):
    run_id: str
    total: int
    offset: int
    limit: int
    items: list[DispatchDecisionItem]


class VehicleStateItem(BaseModel):
    vehicle_id: str
    node_id: str | None
    activity: str
    current_task_id: str | None
    target_node: str | None
    path: list[Any] | None
    move_t0: float | None
    move_t1: float | None
    soc_pct: float
    free_from_min: float
    quality_status: str
    updated_seq: int


class TaskStateItem(BaseModel):
    task_id: str
    vehicle_id: str | None
    status: str
    plan_version: int | None
    planned_start_min: float | None
    planned_finish_min: float | None
    actual_start_min: float | None
    actual_finish_min: float | None
    tardiness_min: float | None
    on_time: bool | None


class ChargeReservationItem(BaseModel):
    reservation_id: str
    vehicle_id: str
    charger_id: str
    start_min: float
    end_min: float
    status: str
    energy_kwh: float
    plan_version: int


class ChargeSessionItem(BaseModel):
    session_id: str
    vehicle_id: str
    charger_id: str
    arrive_min: float
    start_min: float
    end_min: float
    wait_min: float
    energy_kwh: float
    soc_before_pct: float
    soc_after_pct: float


class VehicleSocLogItem(BaseModel):
    vehicle_id: str
    seq: int
    sim_time_min: float
    soc_pct: float
    energy_delta_kwh: float


class RunStateResponse(BaseModel):
    run_id: str
    scenario_id: str
    status: str
    sim_time_min: float
    last_event_seq: int
    revision: int
    vehicles: list[VehicleStateItem]
    tasks: list[TaskStateItem]
    reservations: list[ChargeReservationItem]
    charge_sessions: list[ChargeSessionItem]
    soc_log: list[VehicleSocLogItem]


@read_models_router.get(
    "/scenarios",
    response_model=list[ScenarioSummary],
    responses=error_responses(422),
    summary="List scenarios",
    description="Returns catalog metadata and entity counts for all imported scenarios.",
)
def list_scenarios(
    request: Request,
    load_regime: Literal["normal", "peak", "stress"] | None = None,
) -> list[ScenarioSummary]:
    with request.app.state.engine.connect() as conn:
        rows = read_models.list_scenarios(conn, load_regime=load_regime)
    return [ScenarioSummary.model_validate(item) for item in rows]


@read_models_router.get(
    "/scenarios/{scenario_id}",
    response_model=Scenario,
    responses=error_responses(404, 422),
    summary="Read scenario details",
    description=(
        "Returns the full scenario graph, travel matrix, fleet, tasks, chargers, "
        "disturbances, and quality cases."
    ),
)
def read_scenario(
    scenario_id: str,
    request: Request,
    config_version_id: str | None = None,
) -> Scenario:
    with request.app.state.engine.connect() as conn:
        data = persistence_scenarios.scenario_of(
            conn, scenario_id, config_version_id=config_version_id
        )
    if data is None:
        raise ApiError(404, "not_found", f"There is no scenario {scenario_id!r}.")
    return Scenario.model_validate(data)


@read_models_router.get(
    "/runs/{run_id}/kpi",
    response_model=RunKpiResponse,
    responses=error_responses(404, 422),
    summary="Read run KPIs and event traceability references",
    description=(
        "Returns KPI summary, task breakdown, baseline comparison when available, "
        "and event references linking KPI metrics back to simulation events."
    ),
)
def read_run_kpi(run_id: str, request: Request) -> RunKpiResponse:
    with request.app.state.engine.connect() as conn:
        data = read_models.run_kpi(conn, run_id)
    if data is None:
        raise ApiError(404, "not_found", f"There is no run {run_id!r}.")
    return RunKpiResponse.model_validate(data)


@read_models_router.get(
    "/runs/{run_id}/decisions",
    response_model=DispatchDecisionPage,
    responses=error_responses(404, 422),
    summary="List dispatch decisions for a run",
    description="Returns paginated dispatch decisions with rationale, candidates, and inputs hash.",
)
def read_run_decisions(
    run_id: str,
    request: Request,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    trigger: str | None = None,
    vehicle_id: str | None = None,
    task_id: str | None = None,
    order: Literal["asc", "desc"] = "asc",
) -> DispatchDecisionPage:
    with request.app.state.engine.connect() as conn:
        data = read_models.run_decisions(
            conn,
            run_id,
            offset=offset,
            limit=limit,
            trigger=trigger,
            vehicle_id=vehicle_id,
            task_id=task_id,
            order=order,
        )
    if data is None:
        raise ApiError(404, "not_found", f"There is no run {run_id!r}.")
    return DispatchDecisionPage.model_validate(data)


@read_models_router.get(
    "/runs/{run_id}/state",
    response_model=RunStateResponse,
    responses=error_responses(404, 422),
    summary="Read committed runtime state of a run",
    description=(
        "Returns current vehicle states, task states, charge reservations, "
        "charge sessions, and SOC log."
    ),
)
def read_run_state(run_id: str, request: Request) -> RunStateResponse:
    with request.app.state.engine.connect() as conn:
        data = read_models.run_state(conn, run_id)
    if data is None:
        raise ApiError(404, "not_found", f"There is no run {run_id!r}.")
    return RunStateResponse.model_validate(data)


class PlanDecisionSummary(BaseModel):
    decision_seq: int
    sim_time_min: float
    trigger: str
    action_type: str
    task_id: str | None
    vehicle_id: str | None
    charger_id: str | None
    rationale: str
    candidates: list[dict[str, Any]]
    compute_ms: float


class PlanItem(BaseModel):
    plan_id: str
    run_id: str
    plan_version: int
    base_revision: int
    policy_id: str
    status: str
    objective_value: float | None
    kpi_predicted: dict[str, Any] | None
    decisions: list[PlanDecisionSummary]


class RunPlansResponse(BaseModel):
    run_id: str
    run_revision: int
    run_status: str
    items: list[PlanItem]


class ProposePlanRequest(BaseModel):
    policy_id: str | None = None


class PlanDecisionRequest(BaseModel):
    action: Literal["approve", "modify", "reject"]
    expected_revision: int
    reason: str | None = None
    modifications: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _validate_reason_and_diff(self) -> PlanDecisionRequest:
        if self.action == "reject" and (self.reason is None or not self.reason.strip()):
            raise ValueError("reason is required when rejecting a plan")
        if self.action == "modify" and self.modifications is None:
            raise ValueError("modifications must be provided when modifying a plan")
        return self


class PlanDecisionResponse(BaseModel):
    action_id: str
    plan_id: str
    run_id: str
    action: Literal["approve", "modify", "reject"]
    plan_status: str
    revision: int
    actor: str
    reason: str | None
    diff: dict[str, Any] | None
    created_at: datetime


class AuditCommandItem(BaseModel):
    command_id: str
    actor: str
    expected_revision: int
    action: str
    args: dict[str, Any]
    status: str
    outbox_status: str
    revision: int | None
    error: str | None
    created_at: datetime
    updated_at: datetime


class UserActionItem(BaseModel):
    action_id: str
    actor: str
    action: str
    target: str
    reason: str | None
    diff: dict[str, Any] | None
    created_at: datetime


class ObservationReceiptItem(BaseModel):
    receipt_id: int
    source: str
    event_id: str
    entity_id: str
    field: str
    outcome: str
    before_value: Any | None
    after_value: Any | None


class AuditJobItem(BaseModel):
    job_id: str
    op: str
    status: str
    sim_time_min: float
    failure: str | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class RunAuditResponse(BaseModel):
    run_id: str
    commands: list[AuditCommandItem]
    user_actions: list[UserActionItem]
    observation_receipts: list[ObservationReceiptItem]
    jobs: list[AuditJobItem]


@read_models_router.get(
    "/runs/{run_id}/plans",
    response_model=RunPlansResponse,
    responses=error_responses(404, 422),
    summary="List dispatch plans for a run",
    description="Returns proposed and historical dispatch plans with linked decisions.",
)
def read_run_plans(run_id: str, request: Request) -> RunPlansResponse:
    with request.app.state.engine.connect() as conn:
        data = read_models.run_plans(conn, run_id)
    if data is None:
        raise ApiError(404, "not_found", f"There is no run {run_id!r}.")
    return RunPlansResponse.model_validate(data)


@read_models_router.post(
    "/runs/{run_id}/plans",
    status_code=201,
    response_model=PlanItem,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Create a reviewable proposed plan snapshot",
    description=(
        "Snapshots the run's current revision as a `proposed` plan awaiting "
        "operator approval, modification, or rejection."
    ),
)
def propose_run_plan(
    run_id: str,
    request: Request,
    session: Annotated[Session, Depends(require_session)],
    body: ProposePlanRequest | None = None,
) -> PlanItem:
    _ = session
    try:
        with request.app.state.engine.begin() as conn:
            item = read_models.propose_plan(
                conn,
                run_id=run_id,
                policy_id=body.policy_id if body is not None else None,
            )
    except (KeyError, LookupError) as exc:
        raise ApiError(404, "not_found", str(exc).strip("'")) from exc
    except RuntimeError as exc:
        raise ApiError(409, "conflict", str(exc)) from exc
    return PlanItem.model_validate(item)


@read_models_router.post(
    "/runs/{run_id}/plans/{plan_id}/decision",
    response_model=PlanDecisionResponse,
    responses=error_responses(401, 403, 404, 409, 422),
    summary="Approve, modify, or reject a proposed dispatch plan",
    description=(
        "Verifies optimistic `expected_revision` against both the run and plan `base_revision`, "
        "updates plan status, advances run revision, and records an immutable `user_action` row."
    ),
)
def decide_run_plan(
    run_id: str,
    plan_id: str,
    body: PlanDecisionRequest,
    request: Request,
    session: Annotated[Session, Depends(require_session)],
) -> PlanDecisionResponse:
    try:
        with request.app.state.engine.begin() as conn:
            result = read_models.decide_plan(
                conn,
                run_id=run_id,
                plan_id=plan_id,
                actor=session.role,
                action=body.action,
                expected_revision=body.expected_revision,
                reason=body.reason,
                modifications=body.modifications,
            )
    except (ValueError, RuntimeError) as exc:
        raise ApiError(409, "conflict", str(exc)) from exc
    except (KeyError, LookupError) as exc:
        raise ApiError(404, "not_found", str(exc).strip("'")) from exc
    return PlanDecisionResponse.model_validate(result)


@read_models_router.get(
    "/runs/{run_id}/audit",
    response_model=RunAuditResponse,
    responses=error_responses(404, 422),
    summary="Read audit trail for a run",
    description=(
        "Returns commands, user plan approval actions, observation receipts, "
        "and recent simulation jobs for audit inspection."
    ),
)
def read_run_audit(
    run_id: str,
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> RunAuditResponse:
    with request.app.state.engine.connect() as conn:
        data = read_models.run_audit(conn, run_id, limit=limit)
    if data is None:
        raise ApiError(404, "not_found", f"There is no run {run_id!r}.")
    return RunAuditResponse.model_validate(data)
