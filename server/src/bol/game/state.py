"""Round state machine states: ``LOBBY`` → ``PLAYING`` → ``ENDED`` → ``PLAYING`` (play again).

``GENERATING`` sits between ``LOBBY`` and ``PLAYING`` once bots need personalities (milestone 4).
"""

from enum import StrEnum


class RoundState(StrEnum):
    LOBBY = "lobby"
    GENERATING = "generating"
    PLAYING = "playing"
    ENDED = "ended"
