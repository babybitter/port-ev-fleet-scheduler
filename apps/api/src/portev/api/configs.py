"""REST routes for immutable charging configuration profiles and CSV import/export."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from portev.api.errors import ApiError, error_responses
from portev.api.security import Session, require_session
from portev.persistence import charging_config

configs_router = APIRouter(prefix="/configs", tags=["configs"])


class StationConfigItem(BaseModel):
    station_id: str
    node_id: str
    max_power_kw: float = Field(gt=0)


class ChargerConfigItem(BaseModel):
    charger_id: str
    station_id: str
    node_id: str
    power_kw: float = Field(gt=0)
    available_from_min: float = Field(ge=0)
    available_to_min: float = Field(gt=0)


class TariffPeriodItem(BaseModel):
    seq: int = Field(ge=0)
    start_min: float = Field(ge=0)
    end_min: float = Field(gt=0)
    price_per_kwh: float = Field(ge=0)
    period_type: Literal["valley", "flat", "peak", "sharp"]


class ObjectiveWeightsItem(BaseModel):
    tardiness: float = Field(ge=0, default=10.0)
    queue_wait: float = Field(ge=0, default=2.0)
    energy: float = Field(ge=0, default=1.5)
    unfinished: float = Field(ge=0, default=50.0)
    reserve_penalty: float = Field(ge=0, default=100.0)
    energy_cost: float = Field(ge=0, default=1.0)
    peak_power: float = Field(ge=0, default=0.5)
    plan_deviation: float = Field(ge=0, default=0.5)


class ConfigVersionCreateRequest(BaseModel):
    shift_length_min: float = Field(gt=0, default=480.0)
    stations: list[StationConfigItem] = Field(default_factory=list)
    chargers: list[ChargerConfigItem]
    tariff: list[TariffPeriodItem] = Field(default_factory=list)
    weights: ObjectiveWeightsItem = Field(default_factory=ObjectiveWeightsItem)
    notes: str | None = None


class ConfigVersionResponse(BaseModel):
    config_version_id: str
    kind: str
    version: int
    created_by: str | None
    created_at: datetime
    shift_length_min: float
    stations: list[StationConfigItem]
    chargers: list[ChargerConfigItem]
    tariff: list[TariffPeriodItem]
    weights: dict[str, float]
    notes: str | None


class ConfigDiffEntry(BaseModel):
    field: str
    before: Any | None
    after: Any | None


class ConfigVersionCreateResponse(BaseModel):
    version: ConfigVersionResponse
    diff_from: str | None
    diffs: list[ConfigDiffEntry]


class ChargerCsvImportRequest(BaseModel):
    csv_text: str


class ChargerCsvImportResponse(BaseModel):
    chargers: list[ChargerConfigItem]
    count: int


def compute_config_diffs(
    previous: dict[str, Any] | None, current: dict[str, Any]
) -> list[dict[str, Any]]:
    """Compute human-readable top-level diffs between two configuration versions."""
    if previous is None:
        return []
    diffs: list[dict[str, Any]] = []
    for key in ("stations", "chargers", "tariff", "weights", "notes"):
        before = previous.get(key)
        after = current.get(key)
        if before != after:
            diffs.append({"field": key, "before": before, "after": after})
    return diffs


@configs_router.get(
    "",
    response_model=list[ConfigVersionResponse],
    responses=error_responses(422),
    summary="List immutable charging configuration versions",
    description="Returns saved charging configuration versions ordered newest first.",
)
def list_configs(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ConfigVersionResponse]:
    with request.app.state.engine.connect() as conn:
        rows = charging_config.list_versions(conn, limit=limit)
    return [ConfigVersionResponse.model_validate(r) for r in rows]


@configs_router.get(
    "/{config_version_id}",
    response_model=ConfigVersionResponse,
    responses=error_responses(404, 422),
    summary="Read a charging configuration version",
    description="Returns stations, chargers, tariff periods, and objective weights of one version.",
)
def read_config(config_version_id: str, request: Request) -> ConfigVersionResponse:
    with request.app.state.engine.connect() as conn:
        row = charging_config.read_version(conn, config_version_id)
    if row is None:
        raise ApiError(
            404, "not_found", f"There is no configuration version {config_version_id!r}."
        )
    return ConfigVersionResponse.model_validate(row)


@configs_router.post(
    "",
    status_code=201,
    response_model=ConfigVersionCreateResponse,
    responses=error_responses(401, 403, 422),
    summary="Create a new immutable charging configuration version",
    description=(
        "Validates stations, chargers, station power caps, availability windows, tariff periods, "
        "and objective weights, writes a new immutable `config_profile` version, and returns "
        "field-level diffs against the prior latest version."
    ),
)
def create_config(
    body: ConfigVersionCreateRequest,
    request: Request,
    session: Annotated[Session, Depends(require_session)],
) -> ConfigVersionCreateResponse:
    try:
        with request.app.state.engine.begin() as conn:
            existing = charging_config.list_versions(conn, limit=1)
            previous = existing[0] if existing else None
            created = charging_config.create_version(
                conn, body.model_dump(), created_by=session.role
            )
    except charging_config.ConfigRefused as exc:
        raise ApiError(422, "validation_error", str(exc)) from exc
    diffs = compute_config_diffs(previous, created)
    return ConfigVersionCreateResponse.model_validate(
        {
            "version": created,
            "diff_from": str(previous["config_version_id"]) if previous is not None else None,
            "diffs": diffs,
        }
    )


@configs_router.post(
    "/import-csv",
    response_model=ChargerCsvImportResponse,
    responses=error_responses(401, 403, 422),
    summary="Parse and validate chargers from CSV text",
    description="Validates CSV header, numeric types, positive power, and availability windows.",
)
def import_chargers_csv(
    body: ChargerCsvImportRequest,
    _session: Annotated[Session, Depends(require_session)],
) -> ChargerCsvImportResponse:
    try:
        rows = charging_config.parse_charger_csv(body.csv_text)
        chargers, _ = charging_config.validate_chargers(
            rows,
            {},
            shift_length_min=1440.0,
            strict_station_match=False,
        )
    except charging_config.ConfigRefused as exc:
        raise ApiError(422, "validation_error", str(exc)) from exc
    return ChargerCsvImportResponse.model_validate({"chargers": chargers, "count": len(chargers)})
