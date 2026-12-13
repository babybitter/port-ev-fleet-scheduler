"""The one shape of every error the API answers with.

Whatever goes wrong, the body is the ``ErrorResponse`` of the contracts: a stable
``code`` for the client to act on, a ``message`` for a person, the fields that
were wrong when it is a validation error, and the ``request_id`` to quote from
the log. A route raises :class:`ApiError` when it wants to say more than a
status code; everything else, including what FastAPI and Starlette raise on
their own, is brought to the same shape here. What every answer carries is
decided here too, because the answers the server itself makes do not pass the
middleware that gives the others theirs.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping
from http import HTTPStatus
from typing import Any, cast

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ExceptionHandler

from portev.contracts import ErrorDetail, ErrorResponse

type Handler[Exc: Exception] = Callable[[Request, Exc], Awaitable[JSONResponse]]
"""An error handler, written for the one class of error it is registered for."""

LOG = logging.getLogger("portev.api")

# What a plain HTTPException says, by status code: the route gave no code.
BY_STATUS = {
    400: "bad_request",
    401: "session_required",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "body_too_large",
    422: "validation_error",
    429: "rate_limited",
}
# Where a validated value comes from, as FastAPI names it: the path is what
# follows it.
SOURCES = frozenset({"body", "query", "path", "header", "cookie"})


class ApiError(Exception):
    """An error a route raises on purpose: the status, the code and the words."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: list[ErrorDetail] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.headers = dict(headers) if headers else None


def request_id_of(request: Request | None) -> str:
    """The identifier of the request, as the middleware gave it; a new one without."""
    given = getattr(getattr(request, "state", None), "request_id", None) if request else None
    return given or uuid.uuid4().hex[:16]


def error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    request_id: str,
    details: list[ErrorDetail] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    """The answer to give: the status, and the error in the shape of the contracts."""
    # Made through a dict, so that the model checks the whole error: a code the
    # contract does not have is refused here, not answered as if it were one.
    body = ErrorResponse.model_validate(
        {"error": {"code": code, "message": message, "details": details, "request_id": request_id}}
    )
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(mode="json", exclude_none=True),
        headers=dict(headers) if headers else None,
    )


def error_responses(*status_codes: int) -> dict[int | str, dict[str, Any]]:
    """What to give a route's ``responses``, so that the document shows the error body.

    Naming 422 among the codes replaces what FastAPI documents for it by default,
    which is the shape of the error it raises and not the one the API answers with.
    """
    documented: dict[int | str, dict[str, Any]] = {}
    for status_code in status_codes:
        try:
            phrase = HTTPStatus(status_code).phrase
        except ValueError:
            phrase = "Error"
        documented[status_code] = {"model": ErrorResponse, "description": phrase}
    return documented


def of_every_answer(path: str, request_id: str) -> dict[str, str]:
    """What every answer carries, whatever made it.

    A browser is not to decide for itself what an answer is, nothing of the API
    is left to a cache, and the answer names its request as the log does.
    """
    # What the API answers is never kept; the page and its bundle may be kept a little.
    return {
        "x-content-type-options": "nosniff",
        "cache-control": "no-store" if path.startswith("/api") else "no-cache",
        "x-request-id": request_id,
    }


async def _api_error(request: Request, error: ApiError) -> JSONResponse:
    return error_response(
        error.status_code,
        error.code,
        error.message,
        request_id=request_id_of(request),
        details=error.details,
        headers=error.headers,
    )


async def _http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
    # A status with no code of its own is either a server that failed or a
    # request that was not understood.
    code = BY_STATUS.get(error.status_code)
    if code is None:
        code = "internal_error" if error.status_code >= 500 else "bad_request"
    detail = error.detail if isinstance(error.detail, str) else "The request failed."
    return error_response(
        error.status_code,
        code,
        detail,
        request_id=request_id_of(request),
        headers=error.headers,
    )


async def _validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
    details: list[ErrorDetail] = []
    for item in error.errors():
        if item["type"] == "json_invalid":
            field = "body"  # FastAPI gives the position of the fault, not a field
        else:
            where = [str(part) for part in item["loc"]]
            # Where the value came from is left out: the path of the field says enough.
            field = ".".join(where[1:] if where[0] in SOURCES else where)
        details.append(ErrorDetail(field=field, message=item["msg"]))
    return error_response(
        422,
        "validation_error",
        "The request does not fit what the route asks for.",
        request_id=request_id_of(request),
        details=details,
    )


async def _unhandled(request: Request, error: Exception) -> JSONResponse:
    request_id = request_id_of(request)
    # The traceback goes to the log with the identifier; nothing of it goes to the client.
    LOG.exception("request %s failed", request_id, exc_info=error)
    # This answer is sent outside the middleware, which gives the others their headers.
    return error_response(
        500,
        "internal_error",
        "The server failed to answer. Quote the request identifier when reporting this.",
        request_id=request_id,
        headers=of_every_answer(request.scope["path"], request_id),
    )


def _register[Exc: Exception](app: FastAPI, kind: type[Exc], handler: Handler[Exc]) -> None:
    """Have `kind` answered by `handler`.

    Starlette types a handler as one that takes any exception, and hands it the
    class it was registered for all the same. The handlers here are written for
    that class; the cast says that the two agree.
    """
    app.add_exception_handler(kind, cast("ExceptionHandler", handler))


def install_error_handlers(app: FastAPI) -> None:
    """Answer every error in the same shape, in place of the defaults of FastAPI."""
    _register(app, ApiError, _api_error)
    _register(app, StarletteHTTPException, _http_error)
    _register(app, RequestValidationError, _validation_error)
    _register(app, Exception, _unhandled)
