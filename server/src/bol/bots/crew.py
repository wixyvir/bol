"""The bots of one room, and what all rooms' bots share."""

import logging
import random
from collections.abc import Collection

from bol.bots.bot import Bot
from bol.bots.counter_goals import assign_counter_goals
from bol.bots.floor import Floor
from bol.bots.personality import pick_personalities
from bol.game.goals import Goal
from bol.game.room import Room
from bol.llm.scheduler import LLMScheduler
from bol.world.navigation import Navigator
from bol.world.scene import SceneManifest

log = logging.getLogger(__name__)

DEBUG_EVERY_S = 0.5


class BotService:
    """Created once per server; gives each room its crew."""

    def __init__(
        self,
        scheduler: LLMScheduler,
        scene: SceneManifest,
        scene_description: str,
        count: int,
        carry_limit_s: float = 45.0,
        debug: bool = False,
        pace: float = 1.0,
    ) -> None:
        self.scheduler = scheduler
        self.navigator = Navigator(scene)
        self.scene_description = scene_description
        self.count = count
        self.carry_limit_s = carry_limit_s
        self.debug = debug
        self.pace = pace

    def attach(self, room: Room) -> None:
        room.bots = BotCrew(self, room)

    async def aclose(self) -> None:
        await self.scheduler.aclose()


class BotCrew:
    """Implements :class:`bol.game.room.Bots`."""

    def __init__(self, service: BotService, room: Room) -> None:
        self._service = service
        self._room = room
        self._rng: random.Random = room.rng
        self._bots: list[Bot] = []
        self._rounds = 0
        self._last_step: float | None = None
        self._next_debug = 0.0

    def enter(self) -> None:
        """Replace the last round's bots by a new cast: nothing carries over between rounds."""
        self.stop()
        for bot in self._bots:
            self._room.remove_bot(bot.player.id)
        service = self._service
        floor = Floor(self._room, service.pace)
        self._bots = [
            Bot(
                self._room,
                personality,
                service.scheduler,
                service.navigator,
                self._rng,
                service.carry_limit_s,
                floor,
                service.pace,
            )
            for personality in pick_personalities(service.count, self._rng)
        ]

    def start(self, goals: Collection[Goal]) -> None:
        self._rounds += 1
        self._last_step = None
        names = {p.id: p.name for p in self._room.players.values()}
        secrets = assign_counter_goals(
            [b.player.id for b in self._bots], goals, names, self._room.scene, self._rng
        )
        for bot in self._bots:
            bot.start(
                secrets[bot.player.id],
                self._service.scene_description,
                f"{self._room.id}-{self._rounds}",
            )

    def step(self) -> None:
        now = self._room.clock()
        dt = min(now - self._last_step, 0.25) if self._last_step is not None else 0.0
        self._last_step = now
        for bot in self._bots:
            try:
                bot.step(dt)
            except Exception:  # one broken bot must not stop the others or the round
                log.exception("bot %s: step failed", bot.player.name)
        if self._service.debug and now >= self._next_debug:
            self._next_debug = now + DEBUG_EVERY_S
            for bot in self._bots:
                self._room.tell_humans(bot.debug())

    def stop(self) -> None:
        for bot in self._bots:
            bot.stop()
