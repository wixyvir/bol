"""How much players may talk, all together. Transcription is paid by the minute, and anybody who
finds the server can open a room, so limits per message or per player are not enough."""

from collections.abc import Callable

MAX_PARALLEL = 20
"""Transcriptions at the same time, for all rooms together."""
OPEN_COST_S = 1.0
"""What starting to talk costs on top of the audio, so that empty starts run out as well."""
ROOM_SHARE = 0.5
"""How much of the budget one room can use."""
BURST_H = 0.25
"""How much of an hour's budget can be used at once, after a quiet time."""


class _Allowance:
    """Seconds of audio that come back over time."""

    def __init__(self, per_hour_s: float, now: float) -> None:
        self.most = per_hour_s * BURST_H
        self._per_s = per_hour_s / 3600
        self._left = self.most
        self._at = now

    def left(self, now: float) -> float:
        self._left = min(self.most, self._left + (now - self._at) * self._per_s)
        self._at = now
        return self._left

    def spend(self, seconds: float, now: float) -> None:
        self._left = self.left(now) - seconds


class TalkBudget:
    """Created once per server."""

    def __init__(self, minutes_per_hour: float, clock: Callable[[], float]) -> None:
        self._per_hour_s = minutes_per_hour * 60
        self._clock = clock
        self._all = _Allowance(self._per_hour_s, clock())
        self._rooms: dict[str, _Allowance] = {}
        """Of those who talked lately."""
        self._running = 0

    def open(self, room_id: str) -> bool:
        """May somebody start to talk? If so, ``close`` must follow."""
        now = self._clock()
        if self._running >= MAX_PARALLEL:
            return False
        if min(self._all.left(now), self._room(room_id).left(now)) < OPEN_COST_S:
            return False
        self._running += 1
        self.spend(room_id, OPEN_COST_S)
        return True

    def close(self) -> None:
        self._running -= 1

    def spend(self, room_id: str, seconds: float) -> None:
        """Who has started may finish, even if this uses up a little more than there is."""
        now = self._clock()
        self._all.spend(seconds, now)
        self._room(room_id).spend(seconds, now)

    def _room(self, room_id: str) -> _Allowance:
        if room_id not in self._rooms:
            now = self._clock()
            # Whoever has all of theirs again is no different from a new room.
            self._rooms = {i: a for i, a in self._rooms.items() if a.left(now) < a.most}
            self._rooms[room_id] = _Allowance(self._per_hour_s * ROOM_SHARE, now)
        return self._rooms[room_id]
