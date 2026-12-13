"""Every error in the same shape: the ``ErrorResponse`` of the contracts.

An application is made with routes that fail in every way a route can, on
purpose. Whatever reaches the client is checked against the JSON Schema and the
model generated from it, and the identifier it names is the one of its header.
"""

import logging
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from portev.api.errors import ApiError, error_responses
from portev.contracts import ErrorDetail, ErrorResponse
from tests.support.api import error_of, make_app, request


def app_with_faults() -> FastAPI:
    """An application with routes that fail in every way a route can."""
    app = make_app()

    @app.get("/api/v1/_http/{status}")
    def said(status: int) -> None:
        raise HTTPException(status, "said by the route")

    @app.get("/api/v1/_http/{status}/bare")
    def bare(status: int) -> None:
        raise HTTPException(status)

    @app.get("/api/v1/_api")
    def api_error() -> None:
        raise ApiError(
            409,
            "conflict",
            "The run moved on since the plan was made.",
            details=[ErrorDetail(field="expected_revision", message="is 2 behind the run")],
            headers={"x-retry-after": "1"},
        )

    @app.get("/api/v1/_boom")
    def boom() -> None:
        raise RuntimeError("a detail the client must not see")

    @app.get("/api/v1/_query")
    def query(run_id: str, limit: int) -> dict[str, Any]:
        return {"run_id": run_id, "limit": limit}

    @app.get("/api/v1/_runs/{number}")
    def path(number: int) -> dict[str, int]:
        return {"number": number}

    @app.get("/api/v1/_code-outside-the-contract")
    def outside() -> None:
        raise ApiError(400, "no_such_code", "A code the contract does not have.")

    return app


# A route that raises HTTPException with a status alone says what the status
# means; a status with no meaning of its own is a request not understood, or a
# server that failed.
BY_STATUS = [
    (400, "bad_request"),
    (401, "session_required"),
    (403, "forbidden"),
    (404, "not_found"),
    (405, "method_not_allowed"),
    (409, "conflict"),
    (413, "body_too_large"),
    (418, "bad_request"),
    (422, "validation_error"),
    (429, "rate_limited"),
    (503, "internal_error"),
]


@pytest.mark.parametrize(("status", "code"), BY_STATUS)
def test_what_a_route_raises_with_a_status_is_answered_in_the_shape_of_the_contract(
    status: int, code: str
) -> None:
    response = request(app_with_faults(), "GET", f"/api/v1/_http/{status}")

    assert response.status_code == status
    assert response.headers["content-type"] == "application/json"
    error = error_of(response)
    assert error["code"] == code
    assert error["message"] == "said by the route"
    assert set(error) == {"code", "message", "request_id"}


@pytest.mark.parametrize(
    ("status", "code", "phrase"),
    [(404, "not_found", "Not Found"), (405, "method_not_allowed", "Method Not Allowed")],
)
def test_a_status_raised_with_no_words_is_answered_with_its_phrase(
    status: int, code: str, phrase: str
) -> None:
    response = request(app_with_faults(), "GET", f"/api/v1/_http/{status}/bare")

    assert response.status_code == status
    assert error_of(response) == {
        "code": code,
        "message": phrase,
        "request_id": response.headers["x-request-id"],
    }


def test_a_route_with_no_such_path_is_answered_in_the_same_shape() -> None:
    response = request(app_with_faults(), "GET", "/api/no-such-route")

    assert response.status_code == 404
    assert error_of(response)["code"] == "not_found"


def test_a_route_asked_for_another_method_is_answered_in_the_same_shape() -> None:
    response = request(app_with_faults(), "GET", "/api/v1/session")

    assert response.status_code == 405
    assert error_of(response)["code"] == "method_not_allowed"


def test_a_route_that_says_what_went_wrong_adds_the_fields_and_the_headers() -> None:
    response = request(app_with_faults(), "GET", "/api/v1/_api")

    assert response.status_code == 409
    assert response.headers["x-retry-after"] == "1"
    assert error_of(response) == {
        "code": "conflict",
        "message": "The run moved on since the plan was made.",
        "details": [{"field": "expected_revision", "message": "is 2 behind the run"}],
        "request_id": response.headers["x-request-id"],
    }


@pytest.mark.parametrize(
    ("method", "path", "options", "fields"),
    [
        ("GET", "/api/v1/_query", {}, ["limit", "run_id"]),
        ("GET", "/api/v1/_query?run_id=R1&limit=many", {}, ["limit"]),
        ("GET", "/api/v1/_runs/x", {}, ["number"]),
        ("POST", "/api/v1/session", {"json": {"admin_code": 5}}, ["admin_code"]),
        ("POST", "/api/v1/session", {"json": {"admin_code": "x", "other": 1}}, ["other"]),
        (
            "POST",
            "/api/v1/session",
            {"content": b"{not json", "headers": {"content-type": "application/json"}},
            ["body"],
        ),
    ],
)
def test_a_request_that_does_not_fit_the_route_names_what_is_wrong_with_which_field(
    method: str, path: str, options: dict[str, Any], fields: list[str]
) -> None:
    response = request(app_with_faults(), method, path, **options)

    assert response.status_code == 422
    error = error_of(response)
    assert error["code"] == "validation_error"
    assert sorted(detail["field"] for detail in error["details"]) == fields
    assert all(detail["message"] for detail in error["details"])
    assert set(error) == {"code", "message", "details", "request_id"}


def test_a_failure_nobody_saw_coming_tells_the_client_nothing_and_the_log_everything(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = app_with_faults()
    caplog.set_level(logging.ERROR, logger="portev.api")
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/_boom")

    assert response.status_code == 500
    error = error_of(response)
    assert error["code"] == "internal_error"
    assert "must not see" not in response.text
    # This answer is not made by the middleware, and carries the same headers all the same.
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert error["request_id"] in caplog.text
    recorded = next(
        record for record in caplog.records if error["request_id"] in record.getMessage()
    )
    assert recorded.exc_info is not None
    assert str(recorded.exc_info[1]) == "a detail the client must not see"


def test_a_code_outside_the_contract_is_never_answered_as_if_it_were_one() -> None:
    app = app_with_faults()
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/_code-outside-the-contract")

    # The body is made with the model of the contract, which refuses the code.
    assert response.status_code == 500
    assert error_of(response)["code"] == "internal_error"


# --- what the document says ----------------------------------------------------------------


def test_the_document_shows_the_error_body_and_no_other_shape_of_error() -> None:
    document = make_app().openapi()

    assert {"ErrorResponse", "ErrorBody", "ErrorDetail"} <= set(document["components"]["schemas"])
    assert "HTTPValidationError" not in document["components"]["schemas"]
    documented_422 = [
        operation["responses"]["422"]
        for item in document["paths"].values()
        for operation in item.values()
        if "422" in operation["responses"]
    ]
    assert documented_422  # the routes that read a body document what a wrong body gets
    for response in documented_422:
        schema = response["content"]["application/json"]["schema"]
        assert schema == {"$ref": "#/components/schemas/ErrorResponse"}


@pytest.mark.parametrize(
    ("status", "phrase"),
    [(404, "Not Found"), (429, "Too Many Requests"), (599, "Error")],
)
def test_what_a_route_documents_as_an_error_is_the_body_of_the_contract(
    status: int, phrase: str
) -> None:
    documented = error_responses(status)[status]

    assert documented["description"] == phrase
    assert documented["model"] is ErrorResponse
