"""Round state machine states (only ``LOBBY`` is reachable in the walking skeleton)."""

from enum import StrEnum


class RoundState(StrEnum):
    LOBBY = "lobby"
    GENERATING = "generating"
    PLAYING = "playing"
    ENDED = "ended"
