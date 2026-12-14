"""WebSocket endpoint for real-time run subscription and incremental event push."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from portev.api.events import EventHub, Subscriber
from portev.api.settings import Settings
from portev.contracts import (
    HelloFrame,
    PingRequest,
    PongFrame,
    SubscribeRequest,
    UnsubscribeRequest,
    WsErrorFrame,
    parse_ws_request,
)

ws_router = APIRouter()

PROTOCOL = "events-v1"


async def _send_loop(websocket: WebSocket, sub: Subscriber) -> None:
    while not sub.dropped:
        frame = await sub.queue.get()
        with contextlib.suppress(WebSocketDisconnect, RuntimeError):
            await websocket.send_json(frame)


async def _recv_loop(websocket: WebSocket, hub: EventHub, sub: Subscriber) -> None:
    try:
        while not sub.dropped:
            raw: Any = await websocket.receive_json()
            try:
                req = parse_ws_request(raw)
            except ValidationError as exc:
                err = WsErrorFrame(type="error", code="bad_request", message=str(exc))
                if not sub.enqueue(err.model_dump(mode="json")):
                    return
                continue

            if isinstance(req, PingRequest):
                if not sub.enqueue(PongFrame(type="pong").model_dump(mode="json")):
                    return
            elif isinstance(req, SubscribeRequest):
                await hub.subscribe(sub, req.run_id, req.after_seq)
            elif isinstance(req, UnsubscribeRequest):
                hub.unsubscribe(sub, req.run_id)
    except WebSocketDisconnect:
        return
    except ValueError:
        # 1008: policy violation. The client sent something that is not JSON.
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await websocket.close(code=1008, reason="frames must be JSON")


@ws_router.websocket("/ws")
async def event_stream(websocket: WebSocket) -> None:
    subprotocols = websocket.scope.get("subprotocols", ())
    await websocket.accept(subprotocol=PROTOCOL if PROTOCOL in subprotocols else None)
    await websocket.send_json(HelloFrame(type="hello", protocol=PROTOCOL).model_dump(mode="json"))

    settings: Settings = websocket.app.state.settings
    hub: EventHub = websocket.app.state.event_hub
    sub = Subscriber(
        queue_size=settings.ws_client_queue_size,
        loop=asyncio.get_running_loop(),
    )

    sender = asyncio.create_task(_send_loop(websocket, sub))
    receiver = asyncio.create_task(_recv_loop(websocket, hub, sub))
    dropped = asyncio.create_task(sub.drop_event.wait())
    try:
        done, pending = await asyncio.wait(
            {sender, receiver, dropped}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if sub.dropped:
            with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                await websocket.close(code=1008, reason="slow client")
        # Re-raise unexpected internal bugs while ignoring normal client disconnects.
        for task in done:
            if not task.cancelled():
                task.result()
    finally:
        hub.disconnect(sub)
