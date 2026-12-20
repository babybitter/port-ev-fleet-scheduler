"""Sessions, the CSRF token, and the middleware that keeps out what must not reach a route.

Ported from port-logic. Three things are done differently here. The middleware is
written against ASGI itself, so that it bounds the body before a route reads it
without holding a private attribute of the request. It looks the session up for
every request, not only for the ones that change something, because a route
asks what a session may do also when it changes nothing. And the session cookie
is set for the whole site: the WebSocket at ``/ws`` needs it later.

What is refused, and none of it reaches a route:

- a host name the API is not served under, and a request that does not prove
  itself when the API is reached only through an authenticated proxy;
- a request that changes something, meaning one whose method is not GET, HEAD
  or OPTIONS, from another site than the API's own, and likewise a WebSocket
  connection from another site;
- a request that changes something without the CSRF token of a session. Opening
  a session is the one exception, or nobody could ever open one;
- a body over the limit.

The one exception is the liveness path: it is answered under any name and
without a proxy's proof, because a health check cannot always name an allowed
host, and it says only that the process is up.

Every refusal is the ``ErrorResponse`` of the contracts.
"""

import logging
import math
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from fastapi import Request
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from portev.api.errors import ApiError, error_response, of_every_answer
from portev.api.health import LIVENESS_PATH
from portev.api.settings import LOCAL_HOSTS, Settings, hostname_of

LOG = logging.getLogger("portev.api")

COOKIE_NAME = "portev_session"
CSRF_HEADER = "x-csrf-token"
PROXY_HEADER = "x-portev-proxy"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
OPERATOR: Literal["operator"] = "operator"
SCENARIO_ADMIN: Literal["scenario_admin"] = "scenario_admin"
Role = Literal["operator", "scenario_admin"]
ADMIN_CODE_FILE = "admin-code"
# The one route that changes something without a session: it opens the session.
SESSION_PATH = "/api/v1/session"


@dataclass(frozen=True, slots=True)
class Session:
    """A session that was opened and has not ended."""

    token: str
    role: Role
    csrf_token: str
    expires_at: float
    """When it ends, in seconds of the clock of the store."""

    def expires_in(self, now: float) -> int:
        """How many seconds the session still has: rounded up, and never said to be less than one.

        A session is never said to end sooner than it does; what is left of a
        second counts as a second.
        """
        return max(1, math.ceil(self.expires_at - now))


class SessionStore:
    """The sessions that are open, kept in the memory of the process.

    The API runs as one process, so one dictionary is the whole truth. They end
    when their time is up, and there is room for at most `max_sessions` of them.
    """

    def __init__(self, *, ttl_s: int, max_sessions: int, clock: Callable[[], float] = time.time):
        self.ttl_s = ttl_s
        self.max_sessions = max_sessions
        self.clock = clock
        self._open: dict[str, Session] = {}

    def open(self, role: Role) -> Session:
        """Open a session for `role`; ApiError when there is no room for one."""
        self.purge()
        if len(self._open) >= self.max_sessions:
            raise ApiError(429, "rate_limited", "The limit of open sessions is reached.")
        session = Session(
            token=secrets.token_urlsafe(32),
            role=role,
            csrf_token=secrets.token_urlsafe(24),
            expires_at=self.clock() + self.ttl_s,
        )
        self._open[session.token] = session
        return session

    def get(self, token: str | None) -> Session | None:
        """The session of `token` while it is still valid; None otherwise."""
        if token is None:
            return None
        session = self._open.get(token)
        if session is None:
            return None
        if session.expires_at < self.clock():
            del self._open[token]
            return None
        return session

    def drop(self, token: str) -> None:
        self._open.pop(token, None)

    def purge(self) -> None:
        """Forget the sessions whose time is up."""
        now = self.clock()
        for token in [token for token, session in self._open.items() if session.expires_at < now]:
            del self._open[token]


class AdminCode:
    """The code that makes a session a scenario administrator's.

    It is the setting ``admin_code`` when that is given. Otherwise the API makes
    one the first time it is asked for, and keeps it in a file of the state
    directory: outside the repository, where the account the API runs under
    reads it.
    """

    def __init__(self, configured: str | None, path: Path) -> None:
        self._configured = configured.strip() if configured else None
        self._path = path
        self._kept: str | None = None

    def matches(self, given: str | None) -> bool:
        """True when `given` is the code. The comparison does not leak by its timing."""
        if given is None:
            return False
        return secrets.compare_digest(given.strip().encode(), self._expected().encode())

    def _expected(self) -> str:
        if self._configured is not None:
            return self._configured
        if self._kept is None:
            try:
                self._kept = self._path.read_text(encoding="utf-8").strip()
            # A kept file that cannot be read holds no code to compare with: it is
            # missing, its directory is not one, or it is not a file. Each system
            # says that in its own way, so nothing is told apart here. Keeping the
            # code that is made instead is what fails again, and says where.
            except (OSError, UnicodeDecodeError):
                self._kept = ""
            if not self._kept:
                self._kept = self._keep(secrets.token_urlsafe(12))
        return self._kept

    def _keep(self, code: str) -> str:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.touch(mode=0o600, exist_ok=True)
            self._path.write_text(code, encoding="utf-8")
        except OSError as error:
            raise ApiError(
                500,
                "internal_error",
                f"The scenario administrator code cannot be kept in {self._path}: {error}",
            ) from error
        LOG.info("the scenario administrator code was made and kept in %s", self._path)
        return code


def same_text(given: str | None, expected: str) -> bool:
    """True when `given` is `expected`, compared in a way that does not leak by its timing."""
    if given is None:
        return False
    return secrets.compare_digest(given.encode(), expected.encode())


def _is_liveness(scope: Scope) -> bool:
    """True for a liveness probe: a request that only reads the liveness path.

    It is answered under any host name and without the proof of a proxy. It
    says only that the process is up, and a probe cannot always be made to name
    an allowed host: the health check of the container reaches the API as
    127.0.0.1, also when only other machines are allowed to reach it.
    """
    return scope["path"] == LIVENESS_PATH and scope["method"] in SAFE_METHODS


class Protect:
    """The middleware that refuses what must not reach a route."""

    def __init__(self, app: ASGIApp, settings: Settings, sessions: SessionStore) -> None:
        self.app = app
        self.settings = settings
        self.sessions = sessions

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        request_id = state["request_id"] = secrets.token_hex(8)
        headers = Headers(scope=scope)

        if scope["type"] == "websocket":
            # The page of a WebSocket is named by the browser alone; no token can be asked for.
            refused = self._refused_entry(scope, headers) or self._refused_origin(headers)
            if refused is not None:
                # 1008: policy violation.
                await send(
                    {"type": "websocket.close", "code": 1008, "reason": refused.message[:120]}
                )
                return
            await self.app(scope, receive, send)
            return

        session = self.sessions.get(
            cookie_parser(headers.get("cookie", "")).get(self.settings.session_cookie)
        )
        state["session"] = session
        refused = None if _is_liveness(scope) else self._refused_entry(scope, headers)
        refused = refused or self._refused_change(scope, headers, session)
        body = b""
        if refused is None:
            try:
                body = await _body_of(receive, self.settings.max_body_bytes)
            except ApiError as too_large:
                refused = too_large
        if refused is not None:
            await self._refuse(scope, send, refused, request_id)
            return
        await self.app(scope, _replaying(receive, body), _with_headers(send, scope, request_id))

    def _refused_entry(self, scope: Scope, headers: Headers) -> ApiError | None:
        """Why neither a request nor a connection may go on; None when it may."""
        host = headers.get("host", "")
        name = hostname_of(host)
        proxy_key = self.settings.proxy_key
        if name not in self.settings.allowed_hosts:
            return ApiError(403, "host_not_allowed", f"The API is not served under {host!r}.")
        if name not in LOCAL_HOSTS and proxy_key is None:
            return ApiError(
                403,
                "host_not_allowed",
                "Another machine reaches the API only through an authenticated proxy.",
            )
        if proxy_key is not None and not same_text(headers.get(PROXY_HEADER), proxy_key):
            return ApiError(
                403, "proxy_required", "The API is reached only through its authenticated proxy."
            )
        return None

    def _refused_origin(self, headers: Headers) -> ApiError | None:
        """Why a change, or a WebSocket connection, from another site may not go on."""
        origin = headers.get("origin")
        if origin is None or self._from_this_origin(origin, headers.get("host", "")):
            return None
        return ApiError(
            403,
            "cross_origin_rejected",
            "A request from another site is not answered. Open the page of this API.",
        )

    def _from_this_origin(self, origin: str, host: str) -> bool:
        """True when `origin` is where the API itself is served from."""
        origin = origin.strip().lower()
        own = {f"http://{host.strip().lower()}", f"https://{host.strip().lower()}"}
        return origin in own or origin in self.settings.allowed_origins

    def _refused_change(
        self, scope: Scope, headers: Headers, session: Session | None
    ) -> ApiError | None:
        """Why a request that changes something may not go on; None when it may.

        Reading is answered from wherever it comes: nothing is changed by it,
        and a page of another site is not allowed to read the answer. A change
        is another matter.
        """
        method: str = scope["method"]
        if method in SAFE_METHODS:
            return None
        refused = self._refused_origin(headers)
        if refused is not None:
            return refused
        if scope["path"] == SESSION_PATH and method == "POST":
            return None  # it opens the session, before there is a token to ask for
        if session is None:
            return ApiError(
                401,
                "session_required",
                "A request that changes something needs a session. "
                "Open one with POST /api/v1/session.",
            )
        if not same_text(headers.get(CSRF_HEADER), session.csrf_token):
            return ApiError(
                403,
                "csrf_rejected",
                "The CSRF token is missing or wrong. Send the one of the session "
                "in the X-CSRF-Token header.",
            )
        return None

    async def _refuse(self, scope: Scope, send: Send, error: ApiError, request_id: str) -> None:
        answer = error_response(
            error.status_code,
            error.code,
            error.message,
            request_id=request_id,
            details=error.details,
            headers=of_every_answer(scope["path"], request_id) | (error.headers or {}),
        )
        start: Message = {
            "type": "http.response.start",
            "status": answer.status_code,
            "headers": list(answer.raw_headers),
        }
        await send(start)
        await send({"type": "http.response.body", "body": answer.body})


async def _body_of(receive: Receive, limit: int) -> bytes:
    """The whole body of the request; ApiError as soon as it is over `limit`."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return b"".join(chunks)
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            raise ApiError(413, "body_too_large", f"The body is over the limit of {limit} bytes.")
        chunks.append(chunk)
        if not message.get("more_body", False):
            return b"".join(chunks)


def _replaying(receive: Receive, body: bytes) -> Receive:
    """The receive of the request, giving the body that was read already."""
    given = False

    async def replay() -> Message:
        nonlocal given
        if not given:
            given = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


def _with_headers(send: Send, scope: Scope, request_id: str) -> Send:
    """The send of the request, with what every answer carries."""
    carried = of_every_answer(scope["path"], request_id)

    async def send_with_headers(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            for name, value in carried.items():
                headers[name] = value
        await send(message)

    return send_with_headers


def current_session(request: Request) -> Session | None:
    """The session the request came with; None when it came with none that is still valid."""
    return getattr(request.state, "session", None)


def require_session(request: Request) -> Session:
    """The session of the request; ApiError when the request has none."""
    session = current_session(request)
    if session is None:
        raise ApiError(
            401,
            "session_required",
            "A request that changes something needs a session. Open one with POST /api/v1/session.",
        )
    return session


def require_admin(request: Request) -> Session:
    """The session of a scenario administrator; ApiError when the request has none."""
    session = current_session(request)
    if session is None:
        raise ApiError(
            401,
            "session_required",
            "A scenario administrator session is required. Open one with POST /api/v1/session.",
        )
    if session.role != SCENARIO_ADMIN:
        raise ApiError(403, "forbidden", "A scenario administrator session is required.")
    return session
