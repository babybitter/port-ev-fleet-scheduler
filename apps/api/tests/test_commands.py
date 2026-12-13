"""The command routes as the application declares them.

What is checked here needs no database: what the document says of the routes,
and what is refused before a route is reached.
"""

from typing import Any

import pytest
from fastapi import FastAPI
from httpx2 import Response

from portev.api.security import COOKIE_NAME
from tests.support.api import error_of, make_app, request

SEND = "/api/v1/runs/R-1/commands"


def test_the_document_names_the_command_routes_and_what_they_answer() -> None:
    paths = make_app().openapi()["paths"]

    sending = paths["/api/v1/runs/{run_id}/commands"]["post"]
    assert sending["requestBody"]["required"] is True
    assert sending["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/CommandRequest"
    }
    # 201 for a command that is new, 200 for one that was sent before.
    for status in ("201", "200"):
        answered = sending["responses"][status]["content"]["application/json"]["schema"]
        assert answered == {"$ref": "#/components/schemas/Command"}
    for status in ("404", "409"):
        refused = sending["responses"][status]["content"]["application/json"]["schema"]
        assert refused == {"$ref": "#/components/schemas/ErrorResponse"}

    reading = paths["/api/v1/commands/{command_id}"]["get"]
    answered = reading["responses"]["200"]["content"]["application/json"]["schema"]
    assert answered == {"$ref": "#/components/schemas/Command"}


def with_a_session(app: FastAPI, **body: Any) -> Response:
    """A command sent as the page sends it: with the cookie of a session and its token."""
    opened = request(app, "POST", "/api/v1/session", json={})
    return request(
        app,
        "POST",
        SEND,
        json=body,
        cookies={COOKIE_NAME: opened.cookies[COOKIE_NAME]},
        headers={"x-csrf-token": opened.json()["csrf_token"]},
    )


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"expected_revision": 3, "action": "run.pause"}, ["command_id"]),
        ({"command_id": "C1", "expected_revision": 3, "action": "pause"}, ["action"]),
        (
            {"command_id": "C1", "expected_revision": -1, "action": "run.pause"},
            ["expected_revision"],
        ),
        ({"command_id": "C1", "expected_revision": 3, "action": "run.pause", "why": "?"}, ["why"]),
    ],
    ids=["no id", "not an action", "negative revision", "unknown field"],
)
def test_a_command_that_fits_no_request_is_refused_before_any_database_is_reached(
    body: dict[str, Any], fields: list[str]
) -> None:
    # The application of these tests has no database: nothing may try to reach one.
    response = with_a_session(make_app(), **body)

    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "validation_error"
    assert sorted(detail["field"] for detail in error["details"]) == fields
