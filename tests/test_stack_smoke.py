"""End-to-end checks against a running container stack.

The module is skipped unless ``PORTEV_STACK_URL`` points at the nginx entry point.
``bash infra/scripts/up.sh && bash infra/scripts/smoke.sh`` sets it.

Every request goes through nginx, so a passing run also proves the reverse proxy:
static files, the ``/api`` prefix and the WebSocket upgrade.
"""

import json
import os
import re

import pytest
from httpx2 import Client
from websockets.sync.client import connect

STACK_URL = os.environ.get("PORTEV_STACK_URL", "")

pytestmark = pytest.mark.skipif(
    not STACK_URL, reason="PORTEV_STACK_URL is not set; start the stack with infra/scripts/up.sh"
)

PAGE_TITLE = "<title>港区电动集卡任务派发与协同充电调度</title>"


def get(path: str):
    with Client(base_url=STACK_URL, timeout=10.0) as client:
        return client.get(path)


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


def test_interactive_docs_are_reachable_through_nginx() -> None:
    response = get("/api/docs")

    assert response.status_code == 200
    assert "swagger-ui" in response.text.lower()


def test_websocket_upgrade_passes_through_nginx() -> None:
    ws_url = STACK_URL.replace("http://", "ws://", 1).replace("https://", "wss://", 1)

    with connect(f"{ws_url}/ws", open_timeout=10.0) as socket:
        assert json.loads(socket.recv()) == {"type": "hello", "protocol": "events-v1"}

        socket.send('{"op": "ping"}')
        assert json.loads(socket.recv()) == {"type": "pong"}
