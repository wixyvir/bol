"""WebSocket endpoint: one connection per human player."""

import asyncio
import contextlib
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from bol.config import get_settings
from bol.game.room import Player, Room, RoomFullError
from bol.net.connection import WebSocketOutbox
from bol.net.protocol import ErrorCode, ErrorMsg, JoinMsg, MoveMsg, client_message_adapter

log = logging.getLogger(__name__)

router = APIRouter()

JOIN_TIMEOUT_S = 15.0

# Application close codes (4000-4999 are reserved for applications by RFC 6455).
CLOSE_ROOM_NOT_FOUND = 4404
CLOSE_ROOM_FULL = 4409
CLOSE_PROTOCOL_ERROR = 4400


class _Reject(Exception):
    def __init__(self, code: ErrorCode, message: str, close_code: int) -> None:
        super().__init__(message)
        self.error = ErrorMsg(code=code, message=message)
        self.close_code = close_code


async def _receive_message(ws: WebSocket, max_bytes: int) -> JoinMsg | MoveMsg:
    event = await ws.receive()
    if event["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(event.get("code", 1000))
    text = event.get("text")
    if text is None or len(text) > max_bytes:
        raise _Reject("bad_message", "expected a JSON text frame", CLOSE_PROTOCOL_ERROR)
    try:
        return client_message_adapter.validate_json(text)
    except ValidationError as e:
        raise _Reject("bad_message", f"invalid message: {e.errors()[0]['msg']}", 0) from e


@router.websocket("/ws/rooms/{room_id}")
async def room_socket(ws: WebSocket, room_id: str) -> None:
    settings = get_settings()
    await ws.accept()
    outbox = WebSocketOutbox(ws)
    outbox.start()
    room: Room | None = ws.app.state.rooms.get(room_id)
    player: Player | None = None
    try:
        if room is None:
            raise _Reject("room_not_found", "this room does not exist", CLOSE_ROOM_NOT_FOUND)

        try:
            first = await asyncio.wait_for(
                _receive_message(ws, settings.max_message_bytes), JOIN_TIMEOUT_S
            )
        except TimeoutError as e:
            raise _Reject("not_joined", "join timed out", CLOSE_PROTOCOL_ERROR) from e
        if not isinstance(first, JoinMsg):
            raise _Reject("not_joined", "the first message must be 'join'", CLOSE_PROTOCOL_ERROR)
        try:
            player = room.join(first.name, outbox)
        except RoomFullError as e:
            raise _Reject("room_full", "this room is full", CLOSE_ROOM_FULL) from e

        while True:
            try:
                msg = await _receive_message(ws, settings.max_message_bytes)
            except _Reject as r:
                if r.close_code:
                    raise
                outbox.send(r.error)  # recoverable: report and keep the connection
                continue
            match msg:
                case MoveMsg():
                    room.apply_move(player.id, msg.position, msg.rotation, msg.seq)
                case JoinMsg():
                    outbox.send(ErrorMsg(code="already_joined", message="already joined"))

    except _Reject as r:
        outbox.send(r.error)
        await outbox.aclose()
        with contextlib.suppress(RuntimeError):  # already closed by the peer
            await ws.close(r.close_code or CLOSE_PROTOCOL_ERROR)
    except WebSocketDisconnect:
        pass
    finally:
        if room is not None and player is not None:
            room.leave(player.id)
        await outbox.aclose()
