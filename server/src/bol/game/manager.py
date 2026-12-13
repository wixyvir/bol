"""In-memory registry of rooms, with periodic cleanup of abandoned ones."""

import asyncio
import contextlib
import logging
import time

from bol.config import Settings
from bol.game.ids import new_id
from bol.game.room import Clock, MovementRules, Room
from bol.world.scene import SceneManifest

log = logging.getLogger(__name__)


class TooManyRoomsError(Exception):
    pass


class RoomManager:
    def __init__(self, settings: Settings, scene: SceneManifest, clock: Clock = time.monotonic):
        self._settings = settings
        self._scene = scene
        self._clock = clock
        self._rooms: dict[str, Room] = {}
        self._janitor: asyncio.Task[None] | None = None

    def create(self) -> Room:
        if len(self._rooms) >= self._settings.max_rooms:
            raise TooManyRoomsError
        room_id = new_id(6)
        while room_id in self._rooms:
            room_id = new_id(6)
        room = Room(
            id=room_id,
            scene=self._scene,
            rules=MovementRules(
                max_speed=self._settings.max_speed,
                tolerance=self._settings.speed_tolerance,
                min_dt=1.0 / self._settings.tick_hz,
            ),
            max_humans=self._settings.max_humans,
            tick_hz=self._settings.tick_hz,
            clock=self._clock,
        )
        self._rooms[room_id] = room
        room.start()
        log.info("room %s created (%d rooms)", room_id, len(self._rooms))
        return room

    def get(self, room_id: str) -> Room | None:
        return self._rooms.get(room_id)

    def __len__(self) -> int:
        return len(self._rooms)

    async def reap(self) -> None:
        """Close rooms that have been empty for longer than the TTL."""
        now = self._clock()
        ttl = self._settings.empty_room_ttl_s
        stale = [
            r
            for r in self._rooms.values()
            if r.empty_since is not None and now - r.empty_since > ttl
        ]
        for room in stale:
            del self._rooms[room.id]
            await room.stop()
            log.info("room %s closed after being empty for %.0fs", room.id, ttl)

    async def _janitor_loop(self, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            await self.reap()

    def start(self, interval: float = 10.0) -> None:
        self._janitor = asyncio.create_task(self._janitor_loop(interval), name="room-janitor")

    async def shutdown(self) -> None:
        if self._janitor is not None:
            self._janitor.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._janitor
        for room in list(self._rooms.values()):
            await room.stop()
        self._rooms.clear()
