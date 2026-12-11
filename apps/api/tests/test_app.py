"""Application wiring tests that need no database.

Covers health, readiness, the WebSocket handshake and the generated OpenAPI document.
"""

from collections.abc import Iterator

import pytest
from fastapi import WebSocketDisconnect
from fastapi.testclient import TestClient

from portev.api.app import create_app
from portev.api.settings import Settings

# Port 1 is never served: these tests must not depend on a running database.
UNREACHABLE_DATABASE = "postgresql+psycopg://nobody:nobody@127.0.0.1:1/none"


def raise_connection_error() -> None:
    raise OSError("connection refused")


@pytest.fixture
def client() -> Iterator[TestClient]:
    app = create_app(
        Settings(database_url=UNREACHABLE_DATABASE),
        readiness_checks={"database": lambda: None},
    )
    with TestClient(app) as test_client:
        yield test_client


def test_health_does_not_need_the_database() -> None:
    app = create_app(
        Settings(database_url=UNREACHABLE_DATABASE),
        readiness_checks={"database": raise_connection_error},
    )
    with TestClient(app) as test_client:
        assert test_client.get("/api/health").json() == {"status": "ok"}


def test_ready_reports_every_check(client: TestClient) -> None:
    response = client.get("/api/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok"}}


def test_ready_is_503_when_a_check_fails() -> None:
    app = create_app(
        Settings(database_url=UNREACHABLE_DATABASE),
        readiness_checks={"database": raise_connection_error},
    )
    with TestClient(app) as test_client:
        response = test_client.get("/api/ready")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "checks": {"database": "failed"}}


def test_websocket_greets_the_client_and_answers_ping(client: TestClient) -> None:
    with client.websocket_connect("/ws") as socket:
        assert socket.receive_json() == {"type": "hello", "protocol": "events-v1"}

        socket.send_json({"op": "ping"})
        assert socket.receive_json() == {"type": "pong"}


def test_websocket_closes_with_1008_on_a_non_json_frame(client: TestClient) -> None:
    with client.websocket_connect("/ws") as socket, pytest.raises(WebSocketDisconnect) as raised:
        socket.receive_json()
        socket.send_text("not json")
        socket.receive_json()

    assert raised.value.code == 1008


def test_only_health_routes_are_in_openapi(client: TestClient) -> None:
    paths = client.get("/api/openapi.json").json()["paths"]

    assert set(paths) == {"/api/health", "/api/ready"}


def test_interactive_docs_are_served_under_the_api_prefix(client: TestClient) -> None:
    response = client.get("/api/docs")

    assert response.status_code == 200
    assert "swagger-ui" in response.text.lower()
