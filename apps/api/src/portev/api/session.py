"""The session route: opening a session, and ending it."""

from typing import Annotated

from fastapi import APIRouter, Body, Request, Response

from portev.api.errors import ApiError, error_responses
from portev.api.security import (
    OPERATOR,
    SCENARIO_ADMIN,
    Role,
    Session,
    SessionStore,
    current_session,
)
from portev.api.settings import Settings
from portev.contracts import Session as SessionResponse
from portev.contracts import SessionRequest

session_router = APIRouter(prefix="/session", tags=["session"])


@session_router.post(
    "",
    response_model=SessionResponse,
    responses=error_responses(401, 422, 429),
    summary="Open a session",
    description=(
        "Opens a session and sets its cookie. The returned CSRF token is to be sent "
        "in the `X-CSRF-Token` header with every request that changes something. "
        "With the scenario administrator code the session may change what a scenario "
        "holds; without it, or with an empty body, the session is an operator's."
    ),
)
def open_session(
    request: Request,
    response: Response,
    body: Annotated[SessionRequest, Body(default_factory=SessionRequest)],
) -> SessionResponse:
    """Open a session. A request without a body opens an operator's session."""
    settings: Settings = request.app.state.settings
    role: Role = OPERATOR
    if body.admin_code is not None:
        if not request.app.state.admin_code.matches(body.admin_code):
            raise ApiError(
                401, "invalid_credentials", "The scenario administrator code is incorrect."
            )
        role = SCENARIO_ADMIN
    sessions: SessionStore = request.app.state.sessions
    session = sessions.open(role)
    response.set_cookie(
        settings.session_cookie,
        session.token,
        # For the whole site, so that the WebSocket sees the session too.
        max_age=settings.session_ttl_s,
        path="/",
        secure=settings.secure_cookies,
        httponly=True,
        samesite="strict",
    )
    return SessionResponse(
        role=role,
        csrf_token=session.csrf_token,
        expires_in_s=session.expires_in(sessions.clock()),
    )


@session_router.delete(
    "",
    status_code=204,
    response_class=Response,
    responses=error_responses(401, 403, 422),
    summary="End the session",
    description=(
        "Ends the session of the request. The CSRF token is asked for, like for every change."
    ),
)
def end_session(request: Request) -> Response:
    session: Session | None = current_session(request)
    if session is not None:  # a request that changes something got this far only with one
        request.app.state.sessions.drop(session.token)
    answer = Response(status_code=204)
    answer.delete_cookie(request.app.state.settings.session_cookie, path="/")
    return answer
