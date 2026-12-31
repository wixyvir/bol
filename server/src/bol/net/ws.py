"""WebSocket endpoint: one connection per human player."""

import asyncio
import contextlib
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from bol.config import Settings
from bol.game.manager import RoomManager
from bol.game.room import Player, Room, RoomFullError
from bol.net.connection import WebSocketOutbox
from bol.net.protocol import (
    AnyClientMessage,
    ConfigureMsg,
    DropMsg,
    ErrorCode,
    ErrorMsg,
    InteractMsg,
    JoinMsg,
    ListenMsg,
    MoveMsg,
    SayMsg,
    StartMsg,
    TalkMsg,
    TypingMsg,
    client_message_adapter,
)
from bol.voice.talk import Talk

log = logging.getLogger(__name__)

router = APIRouter()

# Application close codes (4000-4999 are reserved for applications by RFC 6455).
CLOSE_ROOM_NOT_FOUND = 4404
CLOSE_ROOM_FULL = 4409
CLOSE_PROTOCOL_ERROR = 4400


class _Reject(Exception):
    def __init__(self, code: ErrorCode, message: str, close_code: int) -> None:
        super().__init__(message)
        self.error = ErrorMsg(code=code, message=message)
        self.close_code = close_code


async def _receive_message(ws: WebSocket, max_bytes: int) -> AnyClientMessage | bytes:
    event = await ws.receive()
    if event["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(event.get("code", 1000))
    audio = event.get("bytes")
    if audio is not None and len(audio) <= max_bytes:
        return audio
    text = event.get("text")
    # Uvicorn already refuses frames over ws_max_size before buffering them (see main.run);
    # this re-checks in UTF-8 bytes, not characters, for other servers and the test client.
    if text is None or len(text.encode()) > max_bytes:
        raise _Reject("bad_message", "expected a JSON text frame", CLOSE_PROTOCOL_ERROR)
    try:
        return client_message_adapter.validate_json(text)
    except ValidationError as e:
        raise _Reject("bad_message", f"invalid message: {e.errors()[0]['msg']}", 0) from e


@router.websocket("/ws/rooms/{room_id}")
async def room_socket(ws: WebSocket, room_id: str) -> None:
    settings: Settings = ws.app.state.settings
    rooms: RoomManager = ws.app.state.rooms
    await ws.accept()
    outbox = WebSocketOutbox(ws)
    outbox.start()
    room: Room | None = rooms.get(room_id)
    player: Player | None = None
    talk: Talk | None = None
    try:
        if room is None:
            raise _Reject("room_not_found", "this room does not exist", CLOSE_ROOM_NOT_FOUND)

        try:
            first = await asyncio.wait_for(
                _receive_message(ws, settings.max_message_bytes), settings.join_timeout_s
            )
        except TimeoutError as e:
            raise _Reject("not_joined", "join timed out", CLOSE_PROTOCOL_ERROR) from e
        if not isinstance(first, JoinMsg):
            raise _Reject("not_joined", "the first message must be 'join'", CLOSE_PROTOCOL_ERROR)
        if rooms.get(room_id) is not room:
            # The room was closed while we waited for `join`. No await between this check
            # and room.join(), so it cannot be closed in between.
            raise _Reject("room_not_found", "this room does not exist", CLOSE_ROOM_NOT_FOUND)
        try:
            player = room.join(first.name, outbox, first.resume_token)
        except RoomFullError as e:
            raise _Reject("room_full", "this room is full", CLOSE_ROOM_FULL) from e
        talk = Talk(room, player, ws.app.state.transcriber, ws.app.state.talk_budget)

        while True:
            try:
                msg = await _receive_message(ws, settings.max_message_bytes)
            except _Reject as r:
                if r.close_code:
                    raise
                outbox.send(r.error)  # recoverable: report and keep the connection
                continue
            if player.outbox is not outbox:
                break  # the player came back on a new connection: this one no longer counts
            match msg:
                case bytes():
                    talk.feed(msg)
                case TalkMsg(action="start"):
                    talk.start(msg.talk_id)
                case TalkMsg():
                    talk.stop()
                case ListenMsg():
                    room.set_listening(player.id, msg.active)
                case MoveMsg():
                    room.apply_move(player.id, msg.position, msg.rotation, msg.seq)
                case ConfigureMsg():
                    room.configure(player.id, msg.tones, msg.bot_count, msg.characters)
                case StartMsg():
                    room.start_round(player.id)
                case InteractMsg():
                    room.interact(player.id, msg.target_id, msg.action)
                case DropMsg():
                    room.drop(player.id)
                case SayMsg():
                    room.say(player.id, msg.text, msg.to)
                case TypingMsg():
                    room.set_typing(player.id, msg.active)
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
        if talk is not None:
            talk.close()
        if room is not None and player is not None:
            room.leave(player.id, outbox)
        await outbox.aclose()
