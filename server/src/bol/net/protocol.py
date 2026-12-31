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
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    field_validator,
)

from bol.game.goals import GoalKind
from bol.game.round import EndReason
from bol.game.settings import (
    MAX_BOTS,
    MAX_CHARACTER_CHARS,
    MAX_CONTEXT_CHARS,
    MAX_TONES,
    Language,
    Tone,
)
from bol.game.state import RoundState
from bol.world.fixtures import Condition, FixtureStatus

PROTOCOL_VERSION = 9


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


def _printable(v: str) -> str:
    # Control characters (newlines, ESC...) and line separators would let names and chat forge
    # log lines or break the UI. Format characters stay allowed: emoji sequences need them.
    if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in v):
        raise ValueError("text must not contain control characters")
    return v


DisplayName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=20, pattern=r"^[^<>]+$"),
    AfterValidator(_printable),
]

ChatText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_printable),
]


CharacterIdea = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_CHARACTER_CHARS),
    AfterValidator(_printable),
]


def _one_line(v: object) -> object:
    return " ".join(v.split()) if isinstance(v, str) else v


RoomContext = Annotated[
    str,
    BeforeValidator(_one_line),
    StringConstraints(max_length=MAX_CONTEXT_CHARS),
    AfterValidator(_printable),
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
    resume_token: str | None = Field(
        default=None,
        max_length=64,
        description="From an earlier ``welcome`` in this room: come back as the same player",
    )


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


class ConfigureMsg(_Message):
    """The host sets up the next round, any time none is running."""

    type: Literal["configure"] = "configure"
    tones: list[Tone] = Field(max_length=MAX_TONES)
    bot_count: int = Field(ge=0, le=MAX_BOTS)
    characters: list[CharacterIdea] = Field(
        max_length=MAX_BOTS, description="Ideas for characters; the others are invented"
    )


class StartMsg(_Message):
    """The host starts a round, from the lobby or again after the podium."""

    type: Literal["start"] = "start"


InteractAction = Literal["take", "give", "find", "open", "close", "put_in", "use"]


class InteractMsg(_Message):
    """Do something with an object, player, place or fixture in range. ``find`` is for goals that
    only need you to be there. ``use`` is about what you carry. The client says what it offered to
    the player, so that a door somebody just opened is not closed by mistake."""

    type: Literal["interact"] = "interact"
    action: InteractAction
    target_id: str = Field(max_length=100)


class DropMsg(_Message):
    """Put down the carried object."""

    type: Literal["drop"] = "drop"


class SayMsg(_Message):
    """Proximity chat: only players within ``chat_radius`` receive it."""

    type: Literal["say"] = "say"
    text: ChatText
    to: str | None = Field(
        default=None, max_length=100, description="Player this is addressed to; others still hear"
    )


class TypingMsg(_Message):
    """The player is writing a chat message. Repeated every few seconds while they are, since it
    expires on its own; bots nearby wait for them."""

    type: Literal["typing"] = "typing"
    active: bool


class ListenMsg(_Message):
    """Whether the player wants to hear bots. Off until they say so."""

    type: Literal["listen"] = "listen"
    active: bool


class TalkMsg(_Message):
    """Push-to-talk. Between ``start`` and ``stop``, the client sends binary frames of 16 kHz
    16-bit little-endian mono audio, each within ``max_message_bytes``. The words then arrive like a
    typed ``say``."""

    type: Literal["talk"] = "talk"
    action: Literal["start", "stop"]
    talk_id: int = Field(ge=0, description="Chosen by the client, echoed back in captions")


AnyClientMessage = (
    JoinMsg
    | MoveMsg
    | ConfigureMsg
    | StartMsg
    | InteractMsg
    | DropMsg
    | SayMsg
    | TypingMsg
    | ListenMsg
    | TalkMsg
)
ClientMessage = Annotated[AnyClientMessage, Field(discriminator="type")]
client_message_adapter: TypeAdapter[AnyClientMessage] = TypeAdapter(ClientMessage)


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
    thinking: bool = Field(description="A bot working out an answer to a human")


class ObjectState(_Message):
    id: str
    position: Vec3 = Field(description="Where it lies, or was picked up when somebody carries it")
    held_by: str | None = Field(description="Id of the player carrying it")
    inside: str | None = Field(description="Id of the open container it lies in")
    condition: Condition | None = Field(description="A lantern that is lit, a bucket that is full")


class FixtureState(_Message):
    id: str
    status: FixtureStatus


class WelcomeMsg(_Message):
    """Sent once after a successful ``join``."""

    type: Literal["welcome"] = "welcome"
    protocol_version: Literal[9] = PROTOCOL_VERSION
    room_id: str
    player_id: str
    resume_token: str = Field(
        description="Secret. Send it in ``join`` to come back as this player after a refresh"
    )
    tick_hz: int
    interact_range: float = Field(description="Reach for objects and players, in metres")
    chat_radius: float = Field(description="How far a chat message carries, in metres")
    can_listen: bool = Field(description="Bots can speak out loud on this server")
    can_talk: bool = Field(description="Players can talk instead of typing on this server")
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
    """Authoritative poses of every player, broadcast every tick."""

    type: Literal["snapshot"] = "snapshot"
    tick: int
    server_time: float = Field(description="Server clock in seconds, for client interpolation")
    entities: list[EntityState]


class WorldMsg(_Message):
    """Doors, containers, fires and objects, sent on joining and on every change. Each player gets
    their own: only objects they can see or have seen, as they last saw them. Never what is in a
    closed container. A client must not show any other object."""

    type: Literal["world"] = "world"
    fixtures: list[FixtureState]
    objects: list[ObjectState]


class CorrectionMsg(_Message):
    """The client must snap to this pose: its ``move`` was rejected, or a round starts."""

    type: Literal["correction"] = "correction"
    seq: int
    position: Vec3
    rotation: float
    reason: Literal["too_fast", "not_walkable", "respawn"]


class SettingsMsg(_Message):
    """What the room and its next round are about, sent on joining and on every change."""

    type: Literal["settings"] = "settings"
    language: Language = Field(description="What the bots speak")
    context: str = Field(description="The story of the room; empty for none")
    tones: list[Tone]
    bot_count: int
    max_bots: int = Field(description="0 when this server has no bots")
    characters: list[str] = Field(description="The host's ideas. Empty for everyone else")


class Standing(_Message):
    player_id: str
    name: str
    rank: int | None = Field(description="1 is the winner; null for players who lost")
    time_s: float | None = Field(description="Seconds from round start to completion")
    goal: str | None = Field(description="What they had to find; null until the round ends")
    goal_kind: GoalKind | None = Field(description="Null until the round ends")


class RoundMsg(_Message):
    """Round state, sent on joining and on every change."""

    type: Literal["round"] = "round"
    state: RoundState
    remaining_s: float | None = Field(description="Time left when sent; null unless playing")
    podium_size: int
    standings: list[Standing] = Field(
        description="Finishers in order; once ended, followed by everyone who lost"
    )
    end_reason: EndReason | None


class GoalInfo(_Message):
    kind: GoalKind
    description: str = Field(description="What to find; for an ``action``, what to do")
    completed: bool


class GoalMsg(_Message):
    """Your own secret goal. Never sent to anyone else."""

    type: Literal["goal"] = "goal"
    goal: GoalInfo | None = Field(description="Null when no target was left: you only watch")
    reason: Literal["assigned", "replaced", "completed"]


InteractionOutcome = Literal[
    "goal_completed",
    "picked_up",
    "gave",
    "received",
    "nothing",
    "out_of_range",
    "already_held",
    "hands_full",
    "only_watching",
    "unknown_target",
    "opened",
    "closed",
    "unlocked",
    "forcing",
    "forced",
    "interrupted",
    "put_in",
    "already_open",
    "already_closed",
    "not_open",
    "locked",
    "doorway_blocked",
    "cannot_use",
    "lit",
    "lit_carried",
    "put_out",
    "filled",
    "already_burning",
    "not_burning",
    "empty",
]


class InteractionMsg(_Message):
    """What an ``interact`` did, told to the player who did it (or who received an object)."""

    type: Literal["interaction"] = "interaction"
    target_id: str = Field(description="The interact target; for ``received``, the giver")
    outcome: InteractionOutcome
    object_id: str | None = Field(
        description="The object that changed hands, or that you carry and that changed, if any"
    )


class ChatMsg(_Message):
    type: Literal["chat"] = "chat"
    speaker_id: str
    speaker_name: str
    text: str
    to: str | None
    suggestions: list[str] = Field(
        default=[], description="Replies to offer. Only sent to the player a bot talks to"
    )
    speech_id: str | None = Field(
        default=None,
        description="The line out loud, at ``/api/speech/{speech_id}``. Only sent to who listens",
    )


class CaptionMsg(_Message):
    """How writing down what you say is going. Only sent to you; everyone in earshot gets the
    words as ``chat`` once they are ``said``."""

    type: Literal["caption"] = "caption"
    talk_id: int
    state: Literal["live", "said", "nothing", "failed"]
    text: str = Field(description="The words so far, while ``live``")


class BotDebugMsg(_Message):
    """A bot's mind laid bare, twice a second. Only sent when the server runs with
    ``BOL_BOT_DEBUG``, because it gives secrets away."""

    type: Literal["bot_debug"] = "bot_debug"
    bot_id: str
    name: str
    secret: str
    plan: str
    thinking: bool
    trigger: str = Field(description="What the last thought was about")
    thought: str
    actions: str = Field(description="Tool calls of the last thought, one per line")
    latency_s: float = Field(description="How long the last thought took")


ErrorCode = Literal[
    "room_not_found",
    "room_full",
    "bad_message",
    "not_joined",
    "already_joined",
    "not_host",
    "round_running",
    "no_goals",
    "rate_limited",
    "no_new_characters",
]


class ErrorMsg(_Message):
    type: Literal["error"] = "error"
    code: ErrorCode
    message: str


ServerMessage = Annotated[
    WelcomeMsg
    | PlayerJoinedMsg
    | PlayerLeftMsg
    | SnapshotMsg
    | WorldMsg
    | CorrectionMsg
    | SettingsMsg
    | RoundMsg
    | GoalMsg
    | InteractionMsg
    | ChatMsg
    | CaptionMsg
    | BotDebugMsg
    | ErrorMsg,
    Field(discriminator="type"),
]
