"""What never reaches a route, and what reaches it only with a session and its token.

The application of these tests has routes of its own that change something.
The page of the API sends a change with the cookie of a session and the token
of that session in a header; everything else is refused before the route.
"""

from typing import Annotated, Any

import pytest
from fastapi import Depends, FastAPI, Request, WebSocketDisconnect
from fastapi.testclient import TestClient
from httpx2 import Response

from portev.api.security import COOKIE_NAME, SCENARIO_ADMIN, Session, require_admin
from tests.support.api import error_of, make_app, request

CHANGE = "/api/v1/_change"
READY = "/api/ready"
LIMIT = 64 * 1024


def app_that_changes(**settings: Any) -> FastAPI:
    """An application with one route that changes something, under every method that does."""
    app = make_app(**settings)

    async def change(request: Request) -> dict[str, int]:
        return {"length": len(await request.body())}

    app.add_api_route(CHANGE, change, methods=["POST", "PUT", "PATCH", "DELETE"])

    @app.get("/api/v1/_admin")
    def admin(session: Annotated[Session, Depends(require_admin)]) -> dict[str, str]:
        return {"role": session.role}

    return app


def session_of(app: FastAPI, **options: Any) -> Response:
    """Open a session on a client of its own. The answer carries the cookie and the token."""
    response = request(app, "POST", "/api/v1/session", **options)
    assert response.status_code == 200
    return response


def with_session(app: FastAPI, method: str, path: str, **options: Any) -> Response:
    """A request as the page sends it: with the cookie of a session and its token."""
    opened = session_of(app)
    headers = {"x-csrf-token": opened.json()["csrf_token"], **options.pop("headers", {})}
    cookies = {COOKIE_NAME: opened.cookies[COOKIE_NAME], **options.pop("cookies", {})}
    return request(app, method, path, headers=headers, cookies=cookies, **options)


# --- a change needs a session and its token ------------------------------------------------


def test_a_change_without_a_session_is_refused_before_any_route_sees_it() -> None:
    response = request(app_that_changes(), "POST", CHANGE, content=b"x")

    assert response.status_code == 401
    assert error_of(response)["code"] == "session_required"


def test_a_cookie_that_is_no_session_is_the_same_as_none() -> None:
    response = request(
        app_that_changes(), "POST", CHANGE, content=b"x", cookies={COOKIE_NAME: "not-a-session"}
    )

    assert response.status_code == 401
    assert error_of(response)["code"] == "session_required"


def test_a_change_needs_the_token_of_its_session() -> None:
    app = app_that_changes()
    opened = session_of(app)
    cookie = {COOKIE_NAME: opened.cookies[COOKIE_NAME]}
    token_of_another = session_of(app).json()["csrf_token"]

    for headers in ({}, {"x-csrf-token": "not-the-token"}, {"x-csrf-token": token_of_another}):
        response = request(app, "POST", CHANGE, content=b"x", cookies=cookie, headers=headers)
        assert response.status_code == 403
        assert error_of(response)["code"] == "csrf_rejected"


def test_a_token_that_is_not_text_is_refused_and_not_a_failure() -> None:
    app = app_that_changes()
    opened = session_of(app)

    # The bytes of a header are under the sender's control, and need not be text.
    response = request(
        app,
        "POST",
        CHANGE,
        headers=[(b"x-csrf-token", b"\xff\xfe\x80")],
        cookies={COOKIE_NAME: opened.cookies[COOKIE_NAME]},
    )

    assert response.status_code == 403
    assert error_of(response)["code"] == "csrf_rejected"


def test_a_change_with_its_session_and_its_token_goes_through_and_the_body_is_whole() -> None:
    response = with_session(app_that_changes(), "POST", CHANGE, content=b"x" * 1000)

    assert response.status_code == 200
    assert response.json() == {"length": 1000}


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_every_method_that_changes_needs_the_token(method: str) -> None:
    app = app_that_changes()
    opened = session_of(app)

    bare = request(app, method, CHANGE, cookies={COOKIE_NAME: opened.cookies[COOKIE_NAME]})
    assert bare.status_code == 403
    assert error_of(bare)["code"] == "csrf_rejected"

    sent = with_session(app, method, CHANGE)
    assert sent.status_code == 200


def test_reading_needs_neither_a_session_nor_a_token() -> None:
    app = app_that_changes()

    assert request(app, "GET", READY).status_code == 200
    unknown = request(app, "GET", READY, cookies={COOKIE_NAME: "not-a-session"})
    assert unknown.status_code == 200


# --- a change comes from the origin of the API ---------------------------------------------


@pytest.mark.parametrize(
    ("origin", "allowed"),
    [
        ("http://testserver", True),
        ("https://testserver", True),
        ("HTTP://TESTSERVER", True),
        ("http://testserver:8080", False),
        ("https://evil.example", False),
        ("http://testserver.evil.example", False),
        ("null", False),
    ],
)
def test_a_change_comes_from_the_origin_of_the_api_or_is_refused(
    origin: str, allowed: bool
) -> None:
    response = with_session(app_that_changes(), "POST", CHANGE, headers={"origin": origin})

    assert response.status_code == (200 if allowed else 403)
    if not allowed:
        assert error_of(response)["code"] == "cross_origin_rejected"


def test_another_origin_may_be_allowed_by_setting() -> None:
    app = app_that_changes(allowed_origins=("http://localhost:5173",))

    refused = with_session(app, "POST", CHANGE, headers={"origin": "http://localhost:5174"})
    allowed = with_session(app, "POST", CHANGE, headers={"origin": "http://localhost:5173"})

    assert refused.status_code == 403
    assert allowed.status_code == 200


def test_reading_from_another_site_is_answered() -> None:
    response = request(app_that_changes(), "GET", READY, headers={"origin": "https://evil"})

    assert response.status_code == 200


def test_opening_a_session_needs_no_token_but_the_origin_of_the_api() -> None:
    response = request(
        app_that_changes(), "POST", "/api/v1/session", headers={"origin": "https://evil"}
    )

    assert response.status_code == 403
    assert error_of(response)["code"] == "cross_origin_rejected"


# --- the host, and the proxy ---------------------------------------------------------------
#
# The requests of these tests ask for the readiness path: the liveness path is
# the exception, asked for below.


@pytest.mark.parametrize("host", ["testserver", "127.0.0.1:8000", "localhost:5173", "LOCALHOST"])
def test_the_api_is_answered_under_the_names_of_the_machine(host: str) -> None:
    response = request(app_that_changes(), "GET", READY, headers={"host": host})

    assert response.status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.evil.example", ""])
def test_under_another_name_the_api_is_not_answered(host: str) -> None:
    response = request(app_that_changes(), "GET", READY, headers={"host": host})

    assert response.status_code == 403
    assert error_of(response)["code"] == "host_not_allowed"


def test_a_name_of_another_machine_needs_an_authenticated_proxy() -> None:
    app = app_that_changes(allowed_hosts=("192.168.1.5",))

    response = request(app, "GET", READY, headers={"host": "192.168.1.5"})

    assert response.status_code == 403
    assert "proxy" in error_of(response)["message"]


def test_through_the_proxy_every_request_proves_itself() -> None:
    # Once a key is set, it is asked for from the machine itself too: a caller
    # may name any host, and only the proxy knows the key. The name the client
    # of the tests comes under is that of the machine itself.
    app = app_that_changes(allowed_hosts=("192.168.1.5", "testserver"), proxy_key="open-sesame")
    elsewhere = {"host": "192.168.1.5"}

    proved = request(app, "GET", READY, headers=elsewhere | {"x-portev-proxy": "open-sesame"})
    assert proved.status_code == 200

    for headers in (elsewhere, elsewhere | {"x-portev-proxy": "wrong"}):
        unproved = request(app, "GET", READY, headers=headers)
        assert unproved.status_code == 403
        assert error_of(unproved)["code"] == "proxy_required"

    bare = request(app, "GET", READY)
    assert bare.status_code == 403
    assert error_of(bare)["code"] == "proxy_required"
    local = request(app, "GET", READY, headers={"x-portev-proxy": "open-sesame"})
    assert local.status_code == 200


def test_the_liveness_probe_is_answered_under_any_name_and_without_a_proxy() -> None:
    # The health check of the container reaches the API as 127.0.0.1, also when
    # only other machines are allowed to reach it.
    app = app_that_changes(allowed_hosts=("192.168.1.5",), proxy_key="open-sesame")
    under = {"host": "evil.example", "origin": "https://evil.example"}

    alive = request(app, "GET", "/api/health", headers=under)

    assert alive.status_code == 200
    assert alive.json() == {"status": "ok"}
    assert len(alive.headers["x-request-id"]) == 16
    assert error_of(request(app, "GET", READY, headers=under))["code"] == "host_not_allowed"


def test_the_liveness_path_is_no_way_in_for_a_change() -> None:
    app = app_that_changes(allowed_hosts=("192.168.1.5",), proxy_key="open-sesame")

    response = request(app, "POST", "/api/health", content=b"x", headers={"host": "evil.example"})

    assert response.status_code == 403
    assert error_of(response)["code"] == "host_not_allowed"


# --- the body ------------------------------------------------------------------------------


def test_a_body_over_the_limit_is_refused_before_a_route_reads_it() -> None:
    app = app_that_changes()

    over = with_session(app, "POST", CHANGE, content=b"x" * (LIMIT + 1))
    at = with_session(app, "POST", CHANGE, content=b"x" * LIMIT)

    assert over.status_code == 413
    assert error_of(over)["code"] == "body_too_large"
    assert at.status_code == 200
    assert at.json() == {"length": LIMIT}


def test_the_limit_is_a_setting() -> None:
    app = app_that_changes(max_body_bytes=10)

    response = with_session(app, "POST", CHANGE, content=b"x" * 11)

    assert response.status_code == 413
    assert "10 bytes" in error_of(response)["message"]


# --- what every answer carries -------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "cache"),
    [("/api/health", "no-store"), ("/api/docs", "no-store"), ("/docs", "no-cache")],
)
def test_every_answer_carries_the_headers_that_keep_a_page_from_trusting_another(
    path: str, cache: str
) -> None:
    # The short address of the docs is not followed: what is looked at is its own answer.
    response = request(app_that_changes(), "GET", path, follow_redirects=False)

    assert response.status_code in (200, 307)
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == cache
    assert len(response.headers["x-request-id"]) == 16


def test_what_a_refusal_carries_too() -> None:
    response = request(app_that_changes(), "POST", CHANGE, content=b"x")

    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-request-id"] == error_of(response)["request_id"]


def test_every_answer_names_its_own_request() -> None:
    app = app_that_changes()

    first = request(app, "GET", "/api/health").headers["x-request-id"]
    second = request(app, "GET", "/api/health").headers["x-request-id"]

    assert first != second
    assert all(character in "0123456789abcdef" for character in first + second)


# --- the WebSocket -------------------------------------------------------------------------


@pytest.mark.parametrize("headers", [{"origin": "https://evil.example"}, {"host": "evil.example"}])
def test_the_websocket_is_refused_from_another_site_and_under_another_name(
    headers: dict[str, str],
) -> None:
    with (
        TestClient(app_that_changes()) as client,
        pytest.raises(WebSocketDisconnect) as raised,
        client.websocket_connect("/ws", headers=headers),
    ):
        pass

    assert raised.value.code == 1008


def test_the_websocket_from_the_page_of_the_api_is_accepted() -> None:
    with (
        TestClient(app_that_changes()) as client,
        client.websocket_connect("/ws", headers={"origin": "http://testserver"}) as socket,
    ):
        assert socket.receive_json()["type"] == "hello"


# --- what a session may do -----------------------------------------------------------------


def test_a_route_may_ask_for_a_scenario_administrator() -> None:
    without = request(app_that_changes(admin_code="s3cret"), "GET", "/api/v1/_admin")
    operator = with_session(app_that_changes(admin_code="s3cret"), "GET", "/api/v1/_admin")

    assert without.status_code == 401
    assert error_of(without)["code"] == "session_required"
    assert operator.status_code == 403
    assert error_of(operator)["code"] == "forbidden"


def test_a_scenario_administrator_passes() -> None:
    app = app_that_changes(admin_code="s3cret")
    opened = session_of(app, json={"admin_code": "s3cret"})

    response = request(
        app,
        "GET",
        "/api/v1/_admin",
        cookies={COOKIE_NAME: opened.cookies[COOKIE_NAME]},
    )

    assert response.status_code == 200
    assert response.json() == {"role": SCENARIO_ADMIN}


# --- wherever a route is -------------------------------------------------------------------


def test_a_change_anywhere_is_protected_not_only_under_the_prefix() -> None:
    app = make_app()
    app.add_api_route("/other", lambda: {"changed": True}, methods=["POST"])

    refused = request(app, "POST", "/other")
    sent = with_session(app, "POST", "/other")

    assert refused.status_code == 401
    assert error_of(refused)["code"] == "session_required"
    assert sent.status_code == 200
    assert sent.json() == {"changed": True}
