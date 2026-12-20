"""The laboratory runs in its own process, never mounted by the business API."""

import asyncio
import threading
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

app = FastAPI(
    title="Port EV comparison lab",
    version="1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url="/lab/openapi.json",
)
_capacity = threading.BoundedSemaphore(2)
TIMEOUT_S = 25


@app.get("/lab/health")
def health():
    return {"version": app.version}


@app.get(
    "/lab/compare",
    responses={
        code: {"description": reason}
        for code, reason in {
            404: "Unknown scenario",
            409: "Different prefixes",
            422: "Invalid query",
            429: "Busy",
            499: "Cancelled",
            503: "Dataset unavailable",
            504: "Simulation timed out",
        }.items()
    },
)
async def compare(
    request: Request,
    sid: Annotated[str, Query(pattern=r"^S[0-9]{3}$")] = "S006",
    seed: Annotated[int, Query(ge=0, le=2147483647)] = 42,
    kind: Annotated[int, Query(ge=-1, le=3)] = 1,
    at: Annotated[int, Query(ge=1, le=450)] = 130,
    count: Annotated[int, Query(ge=1, le=12)] = 5,
    mode: Literal["dual", "branch"] = "dual",
    charger: Annotated[int, Query(ge=1, le=3)] = 3,
) -> JSONResponse:
    from portev.batch_eval import comparison

    if mode == "branch" and kind < 0:
        raise HTTPException(422, "disturbance_required")
    stop = threading.Event()

    def run():
        if not _capacity.acquire(blocking=False):
            raise HTTPException(429, "busy")
        try:
            result = comparison.compare(
                sid, seed, kind, at, count, mode, charger, cancelled=stop.is_set
            )
            return JSONResponse(result, headers={"Cache-Control": "no-store"})
        finally:
            _capacity.release()

    work = asyncio.create_task(asyncio.to_thread(run))
    try:
        async with asyncio.timeout(TIMEOUT_S):
            while not work.done():
                if await request.is_disconnected():
                    raise HTTPException(499, "cancelled")
                await asyncio.wait([work], timeout=0.1)
            return await work
    except comparison.PrefixConflict as exc:
        raise HTTPException(409, "prefix_conflict") from exc
    except KeyError as exc:
        raise HTTPException(404, "scenario_not_found") from exc
    except TimeoutError as exc:
        raise HTTPException(504, "timeout") from exc
    except OSError as exc:
        raise HTTPException(503, "dataset_unavailable") from exc
    finally:
        stop.set()
        work.cancel()
