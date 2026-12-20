"""Runtime configuration, read from environment variables prefixed with ``PORTEV_``.

A list in the environment is written as names separated by commas, for example
``PORTEV_ALLOWED_HOSTS=127.0.0.1,localhost,192.168.1.20``. A variable that is set
to nothing is as if it were not set, so that the file of the container stack can
name every setting and leave the defaults in charge.
"""

import os
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from portev.persistence.config import DEFAULT_DATABASE_URL

# The names under which the machine itself reaches the API. A request under
# another host name is answered only when an authenticated proxy sits in front
# of the API: `proxy_key` then has to be set.
LOCAL_HOSTS = ("127.0.0.1", "localhost", "testserver")


def default_state_dir() -> Path:
    """Where the API keeps what it makes for itself: outside the repository."""
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "portev"


class Settings(BaseSettings):
    """Process-wide settings. The application creates exactly one instance."""

    model_config = SettingsConfigDict(
        env_prefix="PORTEV_", env_file=".env", extra="ignore", env_ignore_empty=True
    )

    # SQLAlchemy URL. One default is shared with the migrations, so that the API
    # and `python -m portev.persistence` always look at the same database.
    database_url: str = DEFAULT_DATABASE_URL

    # --- who may reach the API -----------------------------------------------------------------
    allowed_hosts: Annotated[tuple[str, ...], NoDecode] = LOCAL_HOSTS
    """Host names the API answers under. A host that is not of the machine itself
    is answered only when `proxy_key` is set."""
    proxy_key: str | None = None
    """When set, every request has to carry it in the ``X-PORTEV-Proxy`` header."""
    allowed_origins: Annotated[tuple[str, ...], NoDecode] = ()
    """Origins outside the API's own that may change something, for example the
    origin of a development server that rewrites the Host header."""
    max_body_bytes: int = Field(default=64 * 1024, gt=0)
    """A body over this is refused before a route reads it."""

    # --- sessions -------------------------------------------------------------------------------
    session_ttl_s: int = Field(default=24 * 60 * 60, gt=0)
    max_sessions: int = Field(default=1000, gt=0)
    """Sessions held at once, counted with the ones still valid."""
    session_cookie: str = Field(default="portev_session", pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    secure_cookies: bool = False
    """Send the session cookie over HTTPS only. Set it when the page is served over HTTPS."""
    admin_code: str | None = None
    """The scenario administrator code. When it is not given, the API makes one
    and keeps it in a file under `state_dir`."""
    state_dir: Path = Field(default_factory=default_state_dir)

    # --- simulation workers & jobs --------------------------------------------------------------
    max_workers: int = Field(default=4, ge=1)
    """Maximum number of simulation worker processes kept at once."""
    worker_idle_ttl_s: float = Field(default=300.0, gt=0.0)
    """Seconds an idle worker holding a paused run stays alive before it is reaped."""
    worker_first_reply_timeout_s: float = Field(default=60.0, gt=0.0)
    """Seconds allowed for a freshly spawned child process before its first message."""
    worker_heartbeat_timeout_s: float = Field(default=15.0, gt=0.0)
    """Seconds without any heartbeat or message before a live worker is killed as stalled."""
    default_job_time_limit_s: float = Field(default=300.0, gt=0.0)
    """Default wall-clock seconds allowed for a `run.advance` job when the caller omits it."""
    job_poll_interval_s: float = Field(default=0.25, gt=0.0)
    """Maximum wait between scheduler cycles when no wake signal arrived."""

    # --- event pipeline & websocket -------------------------------------------------------------
    ws_client_queue_size: int = Field(default=2000, ge=1)
    """Per-client bounded WebSocket queue size; slow clients exceeding this are dropped."""
    ws_poll_interval_s: float = Field(default=1.0, gt=0.0)
    """Fallback DB polling cadence for WebSocket subscribers between PostgreSQL NOTIFYs."""
    ws_batch_limit: int = Field(default=200, ge=1)
    """Maximum events placed into a single ``events`` WebSocket frame."""

    # --- charging optimization routes -----------------------------------------------------------
    charging_algorithm: str = "auto"
    """Default charging optimizer plugin name resolved from application state."""
    charging_sync_limit_ms: int = Field(default=5000, ge=50, le=30000)
    """Time limit threshold (ms) above which `POST /charging/optimize` returns 202 async job."""
    charging_async_workers: int = Field(default=2, ge=1)
    """Thread pool worker count for asynchronous `POST /charging/optimize` jobs."""
    eval_async_workers: int = Field(default=2, ge=1)
    """Thread pool worker count for asynchronous `POST /evaluations` batch jobs."""

    @field_validator("allowed_hosts", "allowed_origins", mode="before")
    @classmethod
    def split_list(cls, value: Any) -> Any:
        if isinstance(value, str):
            return tuple(item.strip().lower() for item in value.split(",") if item.strip())
        return value


def hostname_of(host: str) -> str:
    """The name in a Host header, without the port: ``localhost:5173`` -> ``localhost``.

    An IPv6 address stands in brackets, and its colons are not ports.
    """
    value = host.strip().lower()
    if value.startswith("["):
        return value[1 : value.find("]")] if "]" in value else value[1:]
    return value.split(":", 1)[0]
