"""WebSocket message protocol.

Every message is a JSON object with a ``type`` discriminator. These Pydantic models are the
single source of truth: ``tools/export_schema.py`` turns them into JSON Schema, which generates
the TypeScript types used by the client, so the two sides cannot drift apart.
"""

import math
import unicodedata
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    field_validator,
)

from bol.game.state import RoundState

PROTOCOL_VERSION = 1


class _Message(BaseModel):
    # Defaults count as required in the exported schema: the server always sends every field.
    # strict: no type coercion, so "1.5" is not a number (JSON integers still fit float fields).
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        json_schema_serialization_defaults_required=True,
    )


Vec3 = Annotated[
    tuple[float, float, float], Field(description="World position [x, y, z] in metres")
]


def _printable_name(v: str) -> str:
    # Control characters (newlines, ESC...) and line separators would let a name forge log
    # lines or break the UI. Format characters stay allowed: emoji sequences need them.
    if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in v):
        raise ValueError("name must not contain control characters")
    return v


DisplayName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=20, pattern=r"^[^<>]+$"),
    AfterValidator(_printable_name),
]


def _check_finite(v: tuple[float, ...]) -> tuple[float, ...]:
    if not all(math.isfinite(c) for c in v):
        raise ValueError("coordinates must be finite numbers")
    return v


# --------------------------------------------------------------------------- client -> server


class JoinMsg(_Message):
    """First message on a new connection."""

    type: Literal["join"] = "join"
    name: DisplayName


class MoveMsg(_Message):
    """The client's own avatar pose, sent at up to ``tick_hz``."""

    type: Literal["move"] = "move"
    position: Vec3
    rotation: float = Field(description="Yaw in radians")
    seq: int = Field(ge=0, description="Monotonic counter, echoed back in corrections")

    _finite_position = field_validator("position")(_check_finite)

    @field_validator("rotation")
    @classmethod
    def _finite_rotation(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("rotation must be a finite number")
        return v


ClientMessage = Annotated[JoinMsg | MoveMsg, Field(discriminator="type")]
client_message_adapter: TypeAdapter[JoinMsg | MoveMsg] = TypeAdapter(ClientMessage)


# --------------------------------------------------------------------------- server -> client


class PlayerInfo(_Message):
    id: str
    name: str
    kind: Literal["human", "bot"]
    is_host: bool


class EntityState(_Message):
    id: str
    position: Vec3
    rotation: float


class WelcomeMsg(_Message):
    """Sent once after a successful ``join``."""

    type: Literal["welcome"] = "welcome"
    protocol_version: int = PROTOCOL_VERSION
    room_id: str
    player_id: str
    tick_hz: int
    round_state: RoundState
    spawn: EntityState
    players: list[PlayerInfo]


class PlayerJoinedMsg(_Message):
    type: Literal["player_joined"] = "player_joined"
    player: PlayerInfo


class PlayerLeftMsg(_Message):
    type: Literal["player_left"] = "player_left"
    player_id: str
    new_host_id: str | None = None


class SnapshotMsg(_Message):
    """Authoritative poses of every entity, broadcast every tick."""

    type: Literal["snapshot"] = "snapshot"
    tick: int
    server_time: float = Field(description="Server clock in seconds, for client interpolation")
    entities: list[EntityState]


class CorrectionMsg(_Message):
    """The server rejected a ``move``; the client must snap back to this pose."""

    type: Literal["correction"] = "correction"
    seq: int
    position: Vec3
    rotation: float
    reason: Literal["too_fast", "not_walkable"]


ErrorCode = Literal["room_not_found", "room_full", "bad_message", "not_joined", "already_joined"]


class ErrorMsg(_Message):
    type: Literal["error"] = "error"
    code: ErrorCode
    message: str


ServerMessage = Annotated[
    WelcomeMsg | PlayerJoinedMsg | PlayerLeftMsg | SnapshotMsg | CorrectionMsg | ErrorMsg,
    Field(discriminator="type"),
]
