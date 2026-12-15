"""Application factory."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from portev.api.charging import ChargingJobStore
from portev.api.errors import install_error_handlers
from portev.api.evaluations import EvaluationJobStore
from portev.api.events import EventHub
from portev.api.health import ReadinessCheck, health_router
from portev.api.routes import api_router
from portev.api.scheduler import JobLoop, default_command_handlers
from portev.api.security import ADMIN_CODE_FILE, AdminCode, Protect, SessionStore
from portev.api.settings import Settings
from portev.api.workers import CapabilitiesCache, WorkerPool
from portev.api.ws import ws_router
from portev.charging import OPTIMIZERS
from portev.persistence.commands import CommandChannel, CommandLoop, Handler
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
- A run is changed by sending it a command: `POST /api/v1/runs/{run_id}/commands`
  with an id you made and the revision of the run you saw. Read the receipt with
  `GET /api/v1/commands/{command_id}` until it is no longer `queued`. An id sent
  twice is one command.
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
    handlers: Mapping[str, Handler] | None = None,
    deliver_commands: bool = True,
    run_jobs: bool | None = None,
    stream_events: bool | None = None,
) -> FastAPI:
    """Assemble the application.

    ``readiness_checks`` and ``sessions`` can be replaced in tests; by default
    the only check is a round trip to the database, and the store follows the
    settings of the session. ``handlers`` is what the API can do with a
    command, by action; a command whose action is not among them is refused.
    ``deliver_commands`` starts the loop that delivers the commands, as the API
    runs in production; the tests of the routes turn it off and deliver by hand.
    ``run_jobs`` and ``stream_events`` default to ``deliver_commands``.
    """
    settings = settings or Settings()
    engine = create_db_engine(settings.database_url)
    sessions = sessions or SessionStore(
        ttl_s=settings.session_ttl_s, max_sessions=settings.max_sessions
    )
    worker_pool = WorkerPool(settings)
    capabilities = CapabilitiesCache(worker_pool)
    job_loop = JobLoop(engine, settings, worker_pool)
    event_hub = EventHub(engine, settings)
    charging_jobs = ChargingJobStore(max_workers=settings.charging_async_workers)
    evaluation_jobs = EvaluationJobStore(max_workers=settings.eval_async_workers)
    active_handlers = default_command_handlers() if handlers is None else handlers
    channel = CommandChannel(active_handlers)
    command_loop = CommandLoop(engine, channel, on_delivered=job_loop.wake)
    start_jobs = deliver_commands if run_jobs is None else run_jobs
    start_events = deliver_commands if stream_events is None else stream_events

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if start_events:
            event_hub.start()
        if start_jobs:
            job_loop.start()
        if deliver_commands:
            command_loop.start()
        try:
            yield
        finally:
            charging_jobs.shutdown()
            evaluation_jobs.shutdown()
            command_loop.stop()
            job_loop.stop()
            event_hub.stop()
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
    # What becomes of a command, and the loop that delivers the commands.
    app.state.channel = channel
    app.state.command_loop = command_loop
    app.state.worker_pool = worker_pool
    app.state.capabilities = capabilities
    app.state.job_loop = job_loop
    app.state.event_hub = event_hub
    app.state.charging_registry = OPTIMIZERS
    app.state.charging_algorithm = settings.charging_algorithm
    app.state.charging_config = {}
    app.state.charging_jobs = charging_jobs
    app.state.evaluation_jobs = evaluation_jobs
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
