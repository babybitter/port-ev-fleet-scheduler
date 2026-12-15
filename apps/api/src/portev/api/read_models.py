"""Read-only REST routes for scenarios, run KPIs, dispatch decisions, and run state."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from portev.api.errors import ApiError, error_responses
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
