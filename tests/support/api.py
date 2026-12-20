"""What the tests of the API share. Nothing here is a test.

None of it needs a database: an application is made here with an address that
is never served and a readiness check that cannot fail. The settings come from
the test and not from the machine (the fixture of ``conftest`` puts the
variables of the environment away), and what the application keeps for itself
goes to a directory that disappears with the test.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from jsonschema import Draft202012Validator

from portev.api.app import create_app
from portev.api.security import SessionStore
from portev.api.settings import Settings
from portev.contracts import ErrorResponse
from portev.persistence.commands import Handler

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = ROOT / "contracts"

# Port 1 is never served: these tests must not depend on a running database.
UNREACHABLE_DATABASE = "postgresql+psycopg://nobody:nobody@127.0.0.1:1/none"
SETTINGS_OF_THE_ENVIRONMENT = (
    "PORTEV_ALLOWED_HOSTS",
    "PORTEV_PROXY_KEY",
    "PORTEV_ALLOWED_ORIGINS",
    "PORTEV_MAX_BODY_BYTES",
    "PORTEV_SESSION_TTL_S",
    "PORTEV_SESSION_COOKIE",
    "PORTEV_MAX_SESSIONS",
    "PORTEV_SECURE_COOKIES",
    "PORTEV_ADMIN_CODE",
    "PORTEV_STATE_DIR",
    "PORTEV_DATABASE_URL",
    "PORTEV_MAX_WORKERS",
    "PORTEV_WORKER_IDLE_TTL_S",
    "PORTEV_WORKER_FIRST_REPLY_TIMEOUT_S",
    "PORTEV_WORKER_HEARTBEAT_TIMEOUT_S",
    "PORTEV_DEFAULT_JOB_TIME_LIMIT_S",
    "PORTEV_JOB_POLL_INTERVAL_S",
    "PORTEV_WS_CLIENT_QUEUE_SIZE",
    "PORTEV_WS_POLL_INTERVAL_S",
    "PORTEV_WS_BATCH_LIMIT",
    "PORTEV_CHARGING_ALGORITHM",
    "PORTEV_CHARGING_SYNC_LIMIT_MS",
    "PORTEV_CHARGING_ASYNC_WORKERS",
)
ERROR_SCHEMA = Draft202012Validator(
    json.loads((CONTRACTS / "schemas" / "error.v1.json").read_text(encoding="utf-8"))
)


def settings(**values: Any) -> Settings:
    """The settings from the environment and `values` alone: no file of settings is read.

    The file is turned off by an argument the type checker does not see in the
    signature pydantic gives a model, hence the exemption on the line.
    """
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def settings_from_file(path: Path, **values: Any) -> Settings:
    """The settings as read with the file at `path`, under the environment and `values`."""
    return Settings(_env_file=path, **values)  # pyright: ignore[reportCallIssue]


def make_app(sessions: SessionStore | None = None, **values: Any) -> FastAPI:
    """An application of the factory that reaches neither a database nor a file of settings."""
    return create_app(
        settings(database_url=UNREACHABLE_DATABASE, **values),
        readiness_checks={"database": lambda: None},
        sessions=sessions,
        deliver_commands=False,
    )


def app_on(
    database_url: str, *, handlers: Mapping[str, Handler] | None = None, **values: Any
) -> FastAPI:
    """An application of the factory on a database of the test's own.

    `handlers` is what it can do with a command, by action. No loop delivers
    the commands unless the test asks for one with `deliver_commands=True`: a
    test that does not delivers them itself when it chooses.
    """
    return create_app(
        settings(database_url=database_url, **values),
        readiness_checks={"database": lambda: None},
        handlers=handlers,
    )


def request(app: FastAPI, method: str, path: str, **options: Any) -> Response:
    """One request of its own to `app`: nothing is kept of an earlier one.

    `cookies` are set on the client, where a browser keeps them, and not on the
    request.
    """
    cookies = options.pop("cookies", None)
    with TestClient(app) as client:
        if cookies:
            client.cookies.update(cookies)
        return client.request(method, path, **options)


def error_of(response: Response) -> dict[str, Any]:
    """The error a response carries, after checking that it is one of the contract.

    The body is checked against the JSON Schema and against the model generated
    from it, and the identifier it names is the one of the response header.
    """
    document = response.json()
    ERROR_SCHEMA.validate(document)
    modelled = ErrorResponse.model_validate(document).model_dump(exclude_none=True)
    assert modelled == document
    assert set(document) == {"error"}
    assert response.headers["x-request-id"] == document["error"]["request_id"]
    return document["error"]
