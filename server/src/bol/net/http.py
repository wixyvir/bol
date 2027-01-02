"""HTTP API: room creation and lookup, health check."""

import secrets

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, SecretStr

from bol.config import Settings
from bol.game.ids import is_valid_room_id
from bol.game.manager import RoomManager, TooManyRoomsError
from bol.game.settings import Language, RoomTheme
from bol.game.state import RoundState
from bol.net.protocol import RoomContext
from bol.voice.speech import SpeechService

router = APIRouter()


class NewRoom(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Language = "en"
    context: RoomContext = ""
    password: SecretStr = SecretStr("")
    """Ignored when the server has no ``BOL_ROOM_PASSWORD``."""


class ServerConfig(BaseModel):
    needs_password: bool
    """Creating a room takes the server's password."""


class RoomCreated(BaseModel):
    room_id: str
    path: str


class RoomStatus(BaseModel):
    room_id: str
    humans: int
    max_humans: int
    round_state: RoundState
    language: Language
    context: str


def _rooms(request: Request) -> RoomManager:
    return request.app.state.rooms


def _room_password(request: Request) -> str:
    settings: Settings = request.app.state.settings
    return settings.room_password.get_secret_value()


@router.get("/healthz")
async def healthz(request: Request) -> dict[str, int | str]:
    return {"status": "ok", "rooms": len(_rooms(request))}


@router.get("/api/config")
async def get_config(request: Request) -> ServerConfig:
    """What the landing page has to know before it asks for a room."""
    return ServerConfig(needs_password=bool(_room_password(request)))


@router.post("/api/rooms", status_code=status.HTTP_201_CREATED)
async def create_room(request: Request, new: NewRoom | None = None) -> RoomCreated:
    new = new or NewRoom()
    password = _room_password(request)
    # As bytes: compare_digest refuses text that is not ASCII.
    if password and not secrets.compare_digest(
        new.password.get_secret_value().encode(), password.encode()
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "wrong password")
    try:
        room = _rooms(request).create(RoomTheme(new.language, new.context))
    except TooManyRoomsError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "server is at capacity") from e
    return RoomCreated(room_id=room.id, path=f"/r/{room.id}")


@router.get("/api/rooms/{room_id}")
async def get_room(request: Request, room_id: str) -> RoomStatus:
    room = _rooms(request).get(room_id) if is_valid_room_id(room_id) else None
    if room is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "room not found")
    return RoomStatus(
        room_id=room.id,
        humans=len(room.humans),
        max_humans=room.max_humans,
        round_state=room.state,
        language=room.theme.language,
        context=room.theme.context,
    )


@router.get("/api/speech/{speech_id}")
async def get_speech(request: Request, speech_id: str) -> StreamingResponse:
    """A bot's line as raw audio, while it is being spoken: ``SPEECH_HZ``, 16-bit little-endian,
    mono. Only players who heard the line know its id."""
    service: SpeechService | None = request.app.state.speech
    speech = service.get(speech_id) if service is not None else None
    if speech is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "speech not found")
    return StreamingResponse(
        speech.stream(),
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store"},
    )
