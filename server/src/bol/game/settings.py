"""What a room is about, chosen when it is created, and what its host picks for each round."""

from dataclasses import dataclass
from typing import Literal

Tone = Literal[
    "fun", "scary", "mysterious", "absurd", "dramatic", "romantic", "melancholic", "violent"
]
"""The mood of a round. What each one asks of the bots is in ``bots/prompts/tones.json``."""

Language = Literal["en", "fr", "es", "de", "it", "pt", "nl"]
"""What the bots speak."""

MAX_CONTEXT_CHARS = 500
MAX_TONES = 3
MAX_BOTS = 10
MAX_CHARACTER_CHARS = 80
"""With ``MAX_BOTS`` ideas in any script, the message still fits in ``max_message_bytes``."""


@dataclass(frozen=True)
class RoomTheme:
    language: Language = "en"
    context: str = ""
    """The story of the room, in its creator's words. Players read it, bots live in it."""


@dataclass(frozen=True)
class GameSettings:
    tones: tuple[Tone, ...] = ()
    bot_count: int = 0
    characters: tuple[str, ...] = ()
    """The host's own ideas for characters, one bot each. Only the host sees them."""
