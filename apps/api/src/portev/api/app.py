"""Application factory."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from portev.api.errors import install_error_handlers
from portev.api.health import ReadinessCheck, health_router
from portev.api.routes import api_router
from portev.api.security import ADMIN_CODE_FILE, AdminCode, Protect, SessionStore
from portev.api.settings import Settings
from portev.api.ws import ws_router
from portev.persistence.engine import check_database, create_db_engine

API_TITLE = "port-ev-fleet-scheduler API"
API_VERSION = "0.1.0"
# Under the prefix of the API: the page is served from the root by the proxy.
DOCS_URL = "/api/docs"
OPENAPI_URL = "/api/openapi.json"
DESCRIPTION = """The REST API of the scheduler.

- Everything under `/api/v1` belongs to the versioned API. A request that changes
  something (POST, PUT, PATCH, DELETE) needs a session: open one with
  `POST /api/v1/session`, keep the cookie it sets, and send the `csrf_token` it
  returns in the `X-CSRF-Token` header.
- `/api/health` and `/api/ready` say whether the process and its dependencies are up.
- The API answers under its allowed host names only. `/api/health` is the one
  path answered under any name, so that a health check always works.
- `/ws` is the WebSocket of the event stream, protocol `events-v1`. OpenAPI cannot
  describe a WebSocket, so it is named here instead of being listed below.
- Every error is answered with the same body, `ErrorResponse`, whatever the status.
"""


def create_app(
    settings: Settings | None = None,
    *,
    readiness_checks: Mapping[str, ReadinessCheck] | None = None,
    sessions: SessionStore | None = None,
) -> FastAPI:
    """Assemble the application.

    ``readiness_checks`` can be replaced in tests; by default the only check is a
    round trip to the database. ``sessions`` can be replaced in tests too; by
    default the store follows the settings of the session.
    """
    settings = settings or Settings()
    engine = create_db_engine(settings.database_url)
    sessions = sessions or SessionStore(
        ttl_s=settings.session_ttl_s, max_sessions=settings.max_sessions
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(
        title=API_TITLE,
        version=API_VERSION,
        description=DESCRIPTION,
        lifespan=lifespan,
        docs_url=DOCS_URL,
        redoc_url=None,
        openapi_url=OPENAPI_URL,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessions = sessions
    # Read when a session is first opened, not here: making an application has no
    # side effect on the machine.
    app.state.admin_code = AdminCode(settings.admin_code, settings.state_dir / ADMIN_CODE_FILE)
    if readiness_checks is None:
        readiness_checks = {"database": lambda: check_database(engine)}
    app.state.readiness_checks = dict(readiness_checks)

    install_error_handlers(app)
    app.add_middleware(Protect, settings=settings, sessions=sessions)
    app.include_router(health_router)
    app.include_router(api_router)
    app.include_router(ws_router)
    # The interactive docs sit under the prefix of the API. These two lead there
    # from where they are by default, for whoever reaches the API process itself.
    app.add_route("/docs", lambda request: RedirectResponse(DOCS_URL), include_in_schema=False)
    app.add_route(
        "/openapi.json", lambda request: RedirectResponse(OPENAPI_URL), include_in_schema=False
    )
    return app
