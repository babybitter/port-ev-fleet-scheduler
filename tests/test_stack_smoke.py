"""End-to-end checks against a running container stack.

The module is skipped unless ``PORTEV_STACK_URL`` points at the nginx entry point.
``bash infra/scripts/up.sh && bash infra/scripts/smoke.sh`` sets it.

Every request goes through nginx, so a passing run also proves the reverse proxy:
static files, the ``/api`` prefix, the WebSocket upgrade, and that what the API
refuses is refused behind the proxy too.
"""

import json
import os
import re
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from httpx2 import Client, Response
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect
from websockets.typing import Origin

from portev.contracts import ErrorResponse, Session

STACK_URL = os.environ.get("PORTEV_STACK_URL", "")

pytestmark = pytest.mark.skipif(
    not STACK_URL, reason="PORTEV_STACK_URL is not set; start the stack with infra/scripts/up.sh"
)

PAGE_TITLE = "<title>港区电动集卡任务派发与协同充电调度</title>"
SESSION = "/api/v1/session"


def to_the_stack() -> Client:
    """A client that speaks to the stack itself.

    A proxy set for the machine is left out of it. Some requests below carry
    another host name on purpose, to see what the API refuses behind nginx, and
    a proxy answers for a name it does not know in its own way: the request
    never reaches the stack.
    """
    return Client(base_url=STACK_URL, timeout=10.0, trust_env=False)


def get(path: str, **options: Any) -> Response:
    with to_the_stack() as client:
        return client.get(path, **options)


def error_of(response: Response) -> dict[str, Any]:
    """The error a response carries, after checking that it is one of the contract."""
    error = ErrorResponse.model_validate(response.json()).model_dump(exclude_none=True)
    assert response.headers["x-request-id"] == error["error"]["request_id"]
    return error["error"]


def test_page_is_served() -> None:
    response = get("/")

    assert response.status_code == 200
    assert PAGE_TITLE in response.text
    assert 'id="root"' in response.text


def test_page_falls_back_to_the_entry_document_on_unknown_paths() -> None:
    response = get("/some/client/side/route")

    assert response.status_code == 200
    assert PAGE_TITLE in response.text


def test_bundle_referenced_by_the_page_is_served_and_cacheable() -> None:
    page = get("/").text
    bundle = re.search(r'src="(/assets/[^"]+\.js)"', page)
    assert bundle is not None, "the page does not reference a hashed bundle"

    response = get(bundle.group(1))

    assert response.status_code == 200
    assert "immutable" in response.headers["cache-control"]


def test_the_icon_named_by_the_page_is_served() -> None:
    icon = re.search(r'rel="icon"[^>]*href="([^"]+)"', get("/").text)
    assert icon is not None, "the page names no icon"

    response = get(icon.group(1))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")


def test_health_is_answered_through_nginx() -> None:
    response = get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_reports_the_database_through_nginx() -> None:
    response = get("/api/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok"}}


def test_api_prefix_reaches_the_api_and_not_the_page() -> None:
    response = get("/api/no-such-route")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    assert error_of(response)["code"] == "not_found"


def test_interactive_docs_are_reachable_through_nginx() -> None:
    response = get("/api/docs")

    assert response.status_code == 200
    assert "swagger-ui" in response.text.lower()


def test_the_openapi_document_is_served_under_the_prefix() -> None:
    document = get("/api/openapi.json").json()

    assert document["paths"]["/api/v1/session"].keys() == {"post", "delete"}
    assert {"ErrorResponse", "Session", "SessionRequest"} <= set(document["components"]["schemas"])


# --- the session, and what is refused behind the proxy -------------------------------------


def test_a_session_opens_from_the_origin_of_the_page_and_changes_need_its_token() -> None:
    # The port is the one of nginx: the API sees it only because the proxy keeps it.
    with to_the_stack() as page:
        opened = page.post(SESSION, json={}, headers={"origin": STACK_URL})
        assert opened.status_code == 200
        session = Session.model_validate(opened.json())
        assert session.role == "operator"
        assert page.cookies.get(os.environ.get("PORTEV_STACK_COOKIE", "portev_session")) is not None

        # A change from another site is refused, token or no token.
        other = page.delete(
            SESSION, headers={"origin": "https://evil.example", "x-csrf-token": session.csrf_token}
        )
        assert other.status_code == 403
        assert error_of(other)["code"] == "cross_origin_rejected"

        bare = page.delete(SESSION)
        assert bare.status_code == 403
        assert error_of(bare)["code"] == "csrf_rejected"

        ended = page.delete(SESSION, headers={"x-csrf-token": session.csrf_token})
        assert ended.status_code == 204

        again = page.delete(SESSION, headers={"x-csrf-token": session.csrf_token})
        assert again.status_code == 401
        assert error_of(again)["code"] == "session_required"


def test_a_command_reaches_the_api_through_its_session_and_token() -> None:
    # The whole way of a change with a body: the cookie of a session, its token,
    # the JSON body, and the database behind the route.
    command = {"command_id": "CMD-SMOKE", "expected_revision": 0, "action": "run.pause"}
    with to_the_stack() as page:
        opened = page.post(SESSION, json={}, headers={"origin": STACK_URL})
        sent = page.post(
            "/api/v1/runs/RUN-NONE/commands",
            json=command,
            headers={"origin": STACK_URL, "x-csrf-token": opened.json()["csrf_token"]},
        )

    assert sent.status_code == 404
    assert error_of(sent)["code"] == "not_found"


def test_the_api_is_not_answered_under_another_name_even_behind_the_proxy() -> None:
    # The name in the Host header is the client's, and the proxy hands it on.
    # Readiness is asked for: liveness is the one path answered under any name.
    response = get("/api/ready", headers={"host": "evil.example"})

    assert response.status_code == 403
    assert error_of(response)["code"] == "host_not_allowed"


def test_the_liveness_path_is_answered_under_any_name_behind_the_proxy() -> None:
    # So that the health check of a container works, whatever names are allowed.
    response = get("/api/health", headers={"host": "evil.example"})

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


class _ProxyOfTheMachine(BaseHTTPRequestHandler):
    """Answers every request the way a proxy answers for a name it cannot reach."""

    def do_GET(self) -> None:
        self.send_response(502)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture
def a_proxy_of_the_machine(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Set a proxy for the machine, as the environment names one."""
    proxy = ThreadingHTTPServer(("127.0.0.1", 0), _ProxyOfTheMachine)
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{proxy.server_address[1]}")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    try:
        yield
    finally:
        proxy.shutdown()
        proxy.server_close()


@pytest.mark.usefixtures("a_proxy_of_the_machine")
def test_a_proxy_set_for_the_machine_stands_nowhere_between_the_tests_and_the_stack() -> None:
    response = get("/api/health", headers={"host": "evil.example"})

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_the_websocket_upgrade_passes_through_nginx() -> None:
    ws_url = STACK_URL.replace("http://", "ws://", 1).replace("https://", "wss://", 1)

    with connect(f"{ws_url}/ws", open_timeout=10.0) as socket:
        assert json.loads(socket.recv()) == {"type": "hello", "protocol": "events-v1"}

        socket.send('{"op": "ping"}')
        assert json.loads(socket.recv()) == {"type": "pong"}


def test_the_websocket_from_another_site_is_refused_behind_the_proxy() -> None:
    ws_url = STACK_URL.replace("http://", "ws://", 1).replace("https://", "wss://", 1)

    # Refused before it is accepted: the handshake itself fails.
    with (
        pytest.raises(InvalidStatus, match="403"),
        connect(f"{ws_url}/ws", origin=Origin("https://evil.example"), open_timeout=10.0),
    ):
        pass
