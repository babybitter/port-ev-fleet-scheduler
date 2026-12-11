"""Liveness and readiness endpoints, used by containers, orchestrators and load balancers."""

from collections.abc import Callable, Mapping
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

health_router = APIRouter(tags=["health"])

ReadinessCheck = Callable[[], None]
CheckState = Literal["ok", "failed"]


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, CheckState]


@health_router.get(
    "/api/health", response_model=HealthResponse, summary="Liveness: the process is up"
)
def health() -> HealthResponse:
    """Answer as long as the process can serve requests. It never touches the database."""
    return HealthResponse()


@health_router.get(
    "/api/ready",
    response_model=ReadinessResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
    summary="Readiness: every dependency answers",
)
def ready(request: Request) -> ReadinessResponse | Response:
    """Run every registered check and report 503 as soon as one of them fails."""
    checks: Mapping[str, ReadinessCheck] = request.app.state.readiness_checks
    states: dict[str, CheckState] = {}
    for name, check in checks.items():
        try:
            check()
        except Exception:
            states[name] = "failed"
        else:
            states[name] = "ok"
    is_ready = all(state == "ok" for state in states.values())
    body = ReadinessResponse(status="ready" if is_ready else "not_ready", checks=states)
    if not is_ready:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=body.model_dump(),
        )
    return body
