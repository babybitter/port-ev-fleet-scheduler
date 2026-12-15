"""How the application is assembled: health, readiness, the WebSocket and the OpenAPI document.

None of it needs a database: the application is given an address that is never
served and a readiness check of its own.
"""

import pytest
from fastapi import FastAPI, WebSocketDisconnect
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient

from tests.support.api import make_app

ROUTES = {
    "/api/health",
    "/api/ready",
    "/api/v1/session",
    "/api/v1/capabilities",
    "/api/v1/runs",
    "/api/v1/runs/{run_id}",
    "/api/v1/runs/{run_id}/advance",
    "/api/v1/runs/{run_id}/events",
    "/api/v1/runs/{run_id}/snapshot",
    "/api/v1/runs/{run_id}/snapshots",
    "/api/v1/jobs/{job_id}",
    "/api/v1/jobs/{job_id}/retry",
    "/api/v1/runs/{run_id}/commands",
    "/api/v1/commands/{command_id}",
    "/api/v1/charging/optimize",
    "/api/v1/charging/jobs/{job_id}",
    "/api/v1/charging/algorithms",
    "/api/v1/charging/validate",
    "/api/v1/scenarios",
    "/api/v1/scenarios/{scenario_id}",
    "/api/v1/runs/{run_id}/kpi",
    "/api/v1/runs/{run_id}/decisions",
    "/api/v1/runs/{run_id}/state",
    "/api/v1/runs/{run_id}/plans",
    "/api/v1/runs/{run_id}/plans/{plan_id}/decision",
    "/api/v1/runs/{run_id}/audit",
    "/api/v1/configs",
    "/api/v1/configs/{config_version_id}",
    "/api/v1/configs/import-csv",
    "/api/v1/evaluations",
    "/api/v1/evaluations/{eval_id}",
    "/api/v1/evaluations/{eval_id}/export",
}


def failing() -> None:
    raise OSError("connection refused")


def test_health_does_not_need_the_database() -> None:
    app = make_app()
    app.state.readiness_checks = {"database": failing}
    with TestClient(app) as test_client:
        assert test_client.get("/api/health").json() == {"status": "ok"}


def test_ready_reports_every_check(client: TestClient) -> None:
    response = client.get("/api/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok"}}


def test_ready_is_503_when_a_check_fails() -> None:
    app = make_app()
    app.state.readiness_checks = {"database": failing}
    with TestClient(app) as test_client:
        response = test_client.get("/api/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "checks": {"database": "failed"}}


def test_websocket_greets_the_client_and_answers_ping(client: TestClient) -> None:
    with client.websocket_connect("/ws") as socket:
        assert socket.receive_json() == {"type": "hello", "protocol": "events-v1"}

        socket.send_json({"op": "ping"})
        assert socket.receive_json() == {"type": "pong"}


def test_websocket_negotiates_events_v1_subprotocol(client: TestClient) -> None:
    with client.websocket_connect("/ws", subprotocols=["events-v1"]) as socket:
        assert socket.accepted_subprotocol == "events-v1"
        assert socket.receive_json() == {"type": "hello", "protocol": "events-v1"}


def test_websocket_closes_with_1008_on_a_non_json_frame(client: TestClient) -> None:
    with client.websocket_connect("/ws") as socket, pytest.raises(WebSocketDisconnect) as raised:
        socket.receive_json()
        socket.send_text("not json")
        socket.receive_json()

    assert raised.value.code == 1008


# --- the document -------------------------------------------------------------------------


def operations_of(app: FastAPI) -> set[tuple[str, str]]:
    """Every operation of `app`: its path and method, seen as the document is made.

    Routes are read the way the generator of the document reads them, from
    wherever this version of FastAPI keeps the routers the application includes.
    """
    found: set[tuple[str, str]] = set()
    for context in iter_route_contexts(app.routes):
        if isinstance(context.original_route, APIRoute) and context.path_format is not None:
            found.update((context.path_format, method.lower()) for method in context.methods or [])
    return found


def test_every_route_is_in_the_document_and_nothing_else_is(app: FastAPI) -> None:
    paths = app.openapi()["paths"]
    operations = operations_of(app)
    documented = {(path, method) for path, item in paths.items() for method in item}

    assert operations == documented
    assert {path for path, _ in operations} == ROUTES


def test_the_document_names_the_websocket_it_cannot_describe(app: FastAPI) -> None:
    # OpenAPI has no way to list a WebSocket; the document says where it is.
    assert "/ws" not in app.openapi()["paths"]
    assert "`/ws`" in app.openapi()["info"]["description"]


def test_the_document_served_is_the_document_of_the_application(
    app: FastAPI, client: TestClient
) -> None:
    response = client.get("/api/openapi.json")

    assert response.status_code == 200
    assert response.json() == app.openapi()


def test_interactive_docs_are_served_under_the_api_prefix(client: TestClient) -> None:
    response = client.get("/api/docs")

    assert response.status_code == 200
    assert "swagger-ui" in response.text.lower()


@pytest.mark.parametrize(
    ("short", "prefixed"), [("/docs", "/api/docs"), ("/openapi.json", "/api/openapi.json")]
)
def test_the_short_addresses_of_the_docs_lead_to_the_prefixed_ones(
    client: TestClient, short: str, prefixed: str
) -> None:
    # Whoever reaches the API process itself finds the document where it is by default.
    redirected = client.get(short, follow_redirects=False)
    assert redirected.status_code == 307
    assert redirected.headers["location"] == prefixed
    assert client.get(short).status_code == 200
