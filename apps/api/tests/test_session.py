"""The session: how it opens, what its cookie is, when it ends."""

import json
import os
import stat
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from jsonschema import Draft202012Validator

from portev.api.security import (
    ADMIN_CODE_FILE,
    COOKIE_NAME,
    OPERATOR,
    SCENARIO_ADMIN,
    Session,
    SessionStore,
)
from portev.contracts import Session as SessionDocument
from tests.support.api import CONTRACTS, error_of, make_app, request

SESSION = "/api/v1/session"
CHANGE = "/api/v1/_change"
TTL = 24 * 60 * 60
# The store of the application that tells the time: a minute, room for two.
SHORT_TTL = 60
SESSION_SCHEMA = Draft202012Validator(
    json.loads((CONTRACTS / "schemas" / "session.v1.json").read_text(encoding="utf-8"))
)


def app_that_changes(now: list[float] | None = None, **settings: Any) -> FastAPI:
    """An application with a route that changes something.

    With `now`, the sessions live on a store whose time is `now[0]`.
    """
    sessions = (
        None if now is None else SessionStore(ttl_s=SHORT_TTL, max_sessions=2, clock=lambda: now[0])
    )
    app = make_app(sessions=sessions, **settings)

    @app.post(CHANGE)
    def change() -> dict[str, bool]:
        return {"changed": True}

    return app


def open_session(app: FastAPI, **options: Any) -> Response:
    """The answer to opening a session; the cookie and the token are in it."""
    response = request(app, "POST", SESSION, **options)
    assert response.status_code == 200
    return response


def cookie_of(response: Response) -> SimpleCookie:
    jar: SimpleCookie = SimpleCookie()
    jar.load(response.headers.get("set-cookie", ""))
    return jar


def with_token(app: FastAPI, method: str, path: str, opened: Response, **options: Any) -> Response:
    """A request with the cookie and the token of `opened`, as the page of the API sends it."""
    headers = {"x-csrf-token": opened.json()["csrf_token"], **options.pop("headers", {})}
    return request(
        app,
        method,
        path,
        cookies={COOKIE_NAME: opened.cookies[COOKIE_NAME]},
        headers=headers,
        **options,
    )


# --- opening -------------------------------------------------------------------------------


@pytest.mark.parametrize("options", [{}, {"json": {}}, {"json": {"admin_code": None}}])
def test_a_session_opens_for_an_operator_when_no_code_is_given(options: dict[str, Any]) -> None:
    response = request(make_app(), "POST", SESSION, **options)

    assert response.status_code == 200
    SESSION_SCHEMA.validate(response.json())
    body = SessionDocument.model_validate(response.json())
    assert body.role == OPERATOR
    assert body.expires_in_s == TTL
    assert len(body.csrf_token) >= 24


def test_the_time_a_session_says_it_has_is_never_more_than_it_has() -> None:
    session = Session(token="t", role=OPERATOR, csrf_token="c", expires_at=1000.0)

    # Whole seconds, and what is left of a second counts as a second.
    assert [session.expires_in(now) for now in (10.0, 990.0, 999.25, 999.75)] == [990, 10, 1, 1]


def test_the_cookie_is_for_the_browser_alone_and_for_the_whole_site() -> None:
    cookie = cookie_of(open_session(make_app()))[COOKIE_NAME]

    assert len(cookie.value) >= 32
    assert cookie["httponly"] is True
    assert cookie["samesite"].lower() == "strict"
    assert cookie["path"] == "/"
    assert cookie["max-age"] == str(TTL)
    assert cookie["secure"] == ""  # over HTTP too, by default


def test_over_https_the_cookie_is_sent_over_https_only() -> None:
    cookie = cookie_of(open_session(make_app(secure_cookies=True)))[COOKIE_NAME]

    assert cookie["secure"] is True


@pytest.mark.parametrize("code", ["s3cret", " s3cret "])
def test_the_administrator_code_makes_the_session_an_administrators(code: str) -> None:
    response = open_session(make_app(admin_code="s3cret"), json={"admin_code": code})

    SESSION_SCHEMA.validate(response.json())
    assert response.json()["role"] == SCENARIO_ADMIN


@pytest.mark.parametrize("code", ["wrong", "", " S3CRET ", "3scret", "s3cret!"])
def test_a_wrong_administrator_code_opens_nothing(code: str) -> None:
    response = request(make_app(admin_code="s3cret"), "POST", SESSION, json={"admin_code": code})

    assert response.status_code == 401
    assert error_of(response)["code"] == "invalid_credentials"
    assert "set-cookie" not in response.headers


def test_a_body_that_fits_no_request_opens_nothing() -> None:
    response = request(make_app(), "POST", SESSION, json={"code": "s3cret"})

    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "validation_error"
    assert [detail["field"] for detail in error["details"]] == ["code"]
    assert "set-cookie" not in response.headers


def test_without_a_configured_code_the_api_makes_one_and_keeps_it(state_dir: Path) -> None:
    app = make_app()
    assert not state_dir.exists()  # making an application keeps nothing

    refused = request(app, "POST", SESSION, json={"admin_code": "a-guess"})

    assert refused.status_code == 401
    kept = state_dir / ADMIN_CODE_FILE
    code = kept.read_text(encoding="utf-8").strip()
    assert len(code) >= 16

    # The application that made the code knows it, and so does another one.
    for other in (app, make_app()):
        response = open_session(other, json={"admin_code": code})
        assert response.json()["role"] == SCENARIO_ADMIN
    assert request(app, "POST", SESSION, json={"admin_code": "another-guess"}).status_code == 401
    assert kept.read_text(encoding="utf-8").strip() == code


@pytest.mark.skipif(os.name == "nt", reason="a file of Windows has no mode of its own")
def test_the_kept_code_is_readable_by_its_owner_only(state_dir: Path) -> None:
    request(make_app(), "POST", SESSION, json={"admin_code": "a-guess"})

    assert stat.S_IMODE((state_dir / ADMIN_CODE_FILE).stat().st_mode) == 0o600


@pytest.mark.parametrize(
    "in_the_way", ["the state directory is a file", "the kept file is a directory"]
)
def test_a_code_that_cannot_be_kept_says_where_it_failed(tmp_path: Path, in_the_way: str) -> None:
    state = tmp_path / "state"
    if in_the_way == "the state directory is a file":
        state.write_text("a file where a directory should be", encoding="utf-8")
    else:
        (state / ADMIN_CODE_FILE).mkdir(parents=True)
    app = make_app(state_dir=state)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post(SESSION, json={"admin_code": "a-guess"})

    # The reading of the kept file fails first, on every system in its own way.
    assert response.status_code == 500
    error = error_of(response)
    assert error["code"] == "internal_error"
    assert str(state) in error["message"]


# --- the life of a session -----------------------------------------------------------------


def test_a_client_that_keeps_its_cookie_needs_only_the_token_to_change() -> None:
    with TestClient(app_that_changes()) as browser:
        token = browser.post(SESSION, json={}).json()["csrf_token"]

        refused = browser.post(CHANGE)
        assert refused.status_code == 403
        assert error_of(refused)["code"] == "csrf_rejected"

        assert browser.post(CHANGE, headers={"x-csrf-token": token}).status_code == 200


def test_a_session_ends_when_its_time_is_up() -> None:
    now = [1000.0]
    app = app_that_changes(now)
    opened = open_session(app)

    assert opened.json()["expires_in_s"] == SHORT_TTL
    assert with_token(app, "POST", CHANGE, opened).status_code == 200

    now[0] += SHORT_TTL + 1
    refused = with_token(app, "POST", CHANGE, opened)
    assert refused.status_code == 401
    assert error_of(refused)["code"] == "session_required"


def test_the_limit_counts_the_sessions_that_are_still_valid() -> None:
    now = [1000.0]
    app = app_that_changes(now)
    open_session(app)
    open_session(app)

    third = request(app, "POST", SESSION)
    assert third.status_code == 429
    assert error_of(third)["code"] == "rate_limited"
    assert "set-cookie" not in third.headers

    now[0] += SHORT_TTL + 1
    assert open_session(app).status_code == 200


def test_ending_a_session_takes_away_the_right_to_change() -> None:
    app = app_that_changes()
    opened = open_session(app)

    ended = with_token(app, "DELETE", SESSION, opened)

    assert ended.status_code == 204
    cleared = cookie_of(ended)[COOKIE_NAME]
    assert cleared.value == ""
    assert cleared["max-age"] == "0"
    refused = with_token(app, "POST", CHANGE, opened)
    assert refused.status_code == 401
    assert error_of(refused)["code"] == "session_required"


def test_ending_a_session_asks_for_the_token_like_every_change() -> None:
    app = app_that_changes()
    opened = open_session(app)

    bare = request(app, "DELETE", SESSION, cookies={COOKIE_NAME: opened.cookies[COOKIE_NAME]})
    assert bare.status_code == 403
    assert error_of(bare)["code"] == "csrf_rejected"
    assert with_token(app, "POST", CHANGE, opened).status_code == 200  # still open

    without = request(app, "DELETE", SESSION, headers={"x-csrf-token": "a-token"})
    assert without.status_code == 401
    assert error_of(without)["code"] == "session_required"


def test_tokens_are_long_and_never_twice_the_same() -> None:
    app = make_app()
    answers = [open_session(app) for _ in range(6)]

    tokens = [answer.cookies[COOKIE_NAME] for answer in answers]
    against_csrf = [answer.json()["csrf_token"] for answer in answers]
    assert len(set(tokens)) == len(set(against_csrf)) == 6
    assert min(map(len, tokens)) >= 32
    assert min(map(len, against_csrf)) >= 24


def test_opening_a_session_again_gives_another_one_and_leaves_the_first() -> None:
    app = app_that_changes()
    first = open_session(app)

    second = open_session(app)

    assert second.cookies[COOKIE_NAME] != first.cookies[COOKIE_NAME]
    assert second.json()["csrf_token"] != first.json()["csrf_token"]
    assert with_token(app, "POST", CHANGE, first).status_code == 200
    assert with_token(app, "POST", CHANGE, second).status_code == 200


# --- the document --------------------------------------------------------------------------


def test_the_document_names_the_session_routes_and_what_they_answer() -> None:
    session = make_app().openapi()["paths"][SESSION]

    assert set(session) == {"post", "delete"}
    opening = session["post"]
    # A request without a body opens an operator's session, so the body is not required.
    assert opening["requestBody"].get("required", False) is False
    body = opening["requestBody"]["content"]["application/json"]["schema"]
    assert body == {"$ref": "#/components/schemas/SessionRequest"}
    answered = opening["responses"]["200"]["content"]["application/json"]["schema"]
    assert answered == {"$ref": "#/components/schemas/Session"}
    assert "204" in session["delete"]["responses"]
