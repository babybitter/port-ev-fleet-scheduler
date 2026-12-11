"""WebSocket endpoint.

The event-stream hub (subscriptions, batched event frames, playback control) is
mounted on this path in a later stage. Today the endpoint proves the upgrade path
end to end through nginx: it greets the client and answers ``ping`` with ``pong``.
"""

from typing import Literal, TypedDict

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

ws_router = APIRouter()

PROTOCOL = "events-v1"


class HelloFrame(TypedDict):
    type: Literal["hello"]
    protocol: str


class PongFrame(TypedDict):
    type: Literal["pong"]


@ws_router.websocket("/ws")
async def event_stream(websocket: WebSocket) -> None:
    await websocket.accept()
    await websocket.send_json(HelloFrame(type="hello", protocol=PROTOCOL))
    try:
        while True:
            message = await websocket.receive_json()
            if isinstance(message, dict) and message.get("op") == "ping":
                await websocket.send_json(PongFrame(type="pong"))
    except WebSocketDisconnect:
        return
    except ValueError:
        # 1008: policy violation. The client sent something that is not JSON.
        await websocket.close(code=1008, reason="frames must be JSON")
