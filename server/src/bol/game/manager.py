"""In-memory registry of rooms, with periodic cleanup of abandoned ones."""

import asyncio
import contextlib
import logging
import time

from bol.bots.crew import BotService
from bol.config import Settings
from bol.game.ids import new_id
from bol.game.room import Clock, GameRules, MovementRules, Room
from bol.game.settings import GameSettings, RoomTheme
from bol.world.scene import Names, SceneManifest

log = logging.getLogger(__name__)


# The room link is the only thing needed to join, so its id must not be guessable: 10 symbols
# from a 31-letter alphabet is ~50 bits. With max_rooms live rooms, finding one by brute force
# at 1,000 requests/s takes about a century, while links stay short enough to read aloud.
ROOM_ID_LENGTH = 10


class TooManyRoomsError(Exception):
    pass


class RoomManager:
    def __init__(
        self,
        settings: Settings,
        scene: SceneManifest,
        clock: Clock = time.monotonic,
        bots: BotService | None = None,
        names: Names | None = None,
        can_talk: bool = False,
    ) -> None:
        self._can_talk = can_talk
        self._bots = bots
        self._settings = settings
        self._scene = scene
        self._names = names or {}
        self._clock = clock
        self._rooms: dict[str, Room] = {}
        self._janitor: asyncio.Task[None] | None = None

    def create(self, theme: RoomTheme | None = None) -> Room:
        if len(self._rooms) >= self._settings.max_rooms:
            raise TooManyRoomsError
        room_id = new_id(ROOM_ID_LENGTH)
        while room_id in self._rooms:
            room_id = new_id(ROOM_ID_LENGTH)
        theme = theme or RoomTheme()
        room = Room(
            id=room_id,
            scene=self._scene.named(self._names, theme.language),
            rules=MovementRules(
                max_speed=self._settings.max_speed,
                tolerance=self._settings.speed_tolerance,
                burst_s=self._settings.move_burst_s,
            ),
            game=GameRules(
                round_duration_s=self._settings.round_duration_s,
                podium_size=self._settings.podium_size,
                rejoin_grace_s=self._settings.rejoin_grace_s,
                interact_range=self._settings.interact_range,
                chat_radius=self._settings.chat_radius,
            ),
            max_humans=self._settings.max_humans,
            tick_hz=self._settings.tick_hz,
            clock=self._clock,
            theme=theme,
            settings=GameSettings(bot_count=self._settings.bot_count if self._bots else 0),
        )
        room.can_talk = self._can_talk
        if self._bots is not None:
            self._bots.attach(room)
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
            await self.close(room.id)
            log.info("room %s closed after being empty for %.0fs", room.id, ttl)

    async def close(self, room_id: str) -> None:
        room = self._rooms.pop(room_id, None)
        if room is not None:
            await room.stop()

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
