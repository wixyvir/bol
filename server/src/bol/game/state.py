"""Round state machine: ``LOBBY`` → ``GENERATING`` → ``PLAYING`` → ``ENDED``, then again from
``GENERATING``, where goals are dealt and characters are invented. It is skipped without bots."""

from enum import StrEnum


class RoundState(StrEnum):
    LOBBY = "lobby"
    GENERATING = "generating"
    PLAYING = "playing"
    ENDED = "ended"
