"""Application factory."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import FastAPI

from portev.api.health import ReadinessCheck, health_router
from portev.api.settings import Settings
from portev.api.ws import ws_router
from portev.persistence.engine import check_database, create_db_engine

API_TITLE = "port-ev-fleet-scheduler API"
API_VERSION = "0.1.0"


def create_app(
    settings: Settings | None = None,
    *,
    readiness_checks: Mapping[str, ReadinessCheck] | None = None,
) -> FastAPI:
    """Assemble the application.

    ``readiness_checks`` can be replaced in tests; by default the only check is a
    round trip to the database.
    """
    settings = settings or Settings()
    engine = create_db_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(
        title=API_TITLE,
        version=API_VERSION,
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.engine = engine
    if readiness_checks is None:
        readiness_checks = {"database": lambda: check_database(engine)}
    app.state.readiness_checks = dict(readiness_checks)
    app.include_router(health_router)
    app.include_router(ws_router)
    return app
