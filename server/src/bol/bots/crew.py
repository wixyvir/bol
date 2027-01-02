"""The bots of one room, and what all rooms' bots share."""

import asyncio
import logging
import random
from collections.abc import Callable, Collection, Sequence

from bol.bots.bot import Bot
from bol.bots.casting import Cast, invent_cast
from bol.bots.counter_goals import CounterGoal, assign_counter_goals
from bol.bots.floor import Floor
from bol.bots.personality import draw_honesty, pick_personalities
from bol.game.goals import Goal
from bol.game.room import Room
from bol.game.settings import MAX_BOTS
from bol.llm.scheduler import LLMScheduler
from bol.net.protocol import ErrorMsg
from bol.voice.speech import CastVoices, SpeechService
from bol.world.navigation import Navigator
from bol.world.scene import SceneManifest

log = logging.getLogger(__name__)

DEBUG_EVERY_S = 0.5
MAX_EARLIER = 30
MAX_STORIES = 3
CALM_CROWD = 4
"""With more bots than this, each one takes its own initiatives less often."""
INSIDERS = 2
"""How many bots, drawn at random, know of an object that starts in a closed container."""


class BotService:
    """Created once per server; gives each room its crew."""

    def __init__(
        self,
        scheduler: LLMScheduler,
        scene: SceneManifest,
        scene_description: str,
        carry_limit_s: float = 45.0,
        debug: bool = False,
        pace: float = 1.0,
        casting_timeout_s: float = 120.0,
        speech: SpeechService | None = None,
    ) -> None:
        self.speech = speech
        self.scheduler = scheduler
        self.navigator = Navigator(scene)
        self.scene_description = scene_description
        self.carry_limit_s = carry_limit_s
        self.debug = debug
        self.pace = pace
        self.casting_timeout_s = casting_timeout_s

    def attach(self, room: Room) -> None:
        room.bots = BotCrew(self, room)
        room.can_listen = self.speech is not None

    async def aclose(self) -> None:
        if self.speech is not None:
            await self.speech.aclose()
        await self.scheduler.aclose()


class BotCrew:
    """Implements :class:`bol.game.room.Bots`."""

    def __init__(self, service: BotService, room: Room) -> None:
        self._service = service
        self._room = room
        self._rng: random.Random = room.rng
        self._bots: list[Bot] = []
        self._secrets: dict[str, CounterGoal] = {}
        self._casting: asyncio.Task[None] | None = None
        self._earlier: list[str] = []
        """Characters of earlier rounds, as "name, role"."""
        self._stories: list[str] = []
        """Of earlier rounds, then of this one if it has one."""
        self._story = ""
        self._rounds = 0
        self._last_step: float | None = None
        self._next_debug = 0.0

    @property
    def max_count(self) -> int:
        return MAX_BOTS

    def leave(self) -> None:
        self.stop()
        for bot in self._bots:
            self._room.remove_bot(bot.player.id)
        self._bots = []

    def prepare(
        self, bot_ids: Sequence[str], goals: Collection[Goal], ready: Callable[[], None]
    ) -> None:
        self._rounds += 1
        names = {p.id: p.name for p in self._room.humans}
        dealt = assign_counter_goals(bot_ids, goals, names, self._room.scene, self._rng)
        self._secrets = {bot_id: dealt[bot_id] for bot_id in bot_ids}
        self._casting = asyncio.create_task(self._cast(ready), name=f"casting-{self._room.id}")

    async def _cast(self, ready: Callable[[], None]) -> None:
        """Nothing carries over between rounds but what to avoid: every cast is new."""
        service, room = self._service, self._room
        players = [p.name for p in room.humans]
        try:
            cast = await invent_cast(
                service.scheduler,
                list(self._secrets.values()),
                room.settings,
                room.theme,
                service.scene_description,
                self._rng,
                self._earlier,
                self._stories,
                service.casting_timeout_s,
                {"round": self._round_id},
                players,
                [o.description or o.id for o in room.scene.objects],
            )
        except Exception:  # the round must start all the same
            log.exception("room %s: casting failed", room.id)
            honesty = draw_honesty(len(self._secrets), self._rng)
            cast = Cast(pick_personalities(honesty, self._rng, players), invented=0)
        self._casting = None
        self._earlier += [f"{p.name}, {p.role}" for p in cast.personalities]
        del self._earlier[:-MAX_EARLIER]
        self._story = cast.story
        if cast.story:
            self._stories = [*self._stories, cast.story][-MAX_STORIES:]
        if not cast.invented and room.host_id is not None:
            room.players[room.host_id].outbox.send(
                ErrorMsg(code="no_new_characters", message="the model invented no characters")
            )
        floor = Floor(room, service.pace)
        voices = (
            CastVoices(service.speech, room.theme.language, self._rng) if service.speech else None
        )
        crowd = max(1.0, len(self._secrets) / CALM_CROWD)
        self._bots = [
            Bot(
                room,
                personality,
                service.scheduler,
                service.navigator,
                self._rng,
                service.carry_limit_s,
                floor,
                service.pace,
                bot_id,
                crowd,
                voices,
            )
            for bot_id, personality in zip(self._secrets, cast.personalities, strict=True)
        ]
        ready()

    @property
    def _round_id(self) -> str:
        return f"{self._room.id}-{self._rounds}"

    def start(self) -> None:
        self._last_step = None
        knowers = self._who_knows()
        for bot in self._bots:
            bot.start(
                self._secrets[bot.player.id],
                self._service.scene_description,
                self._round_id,
                self._story,
                {object_id for object_id, bots in knowers.items() if bot.player.id in bots},
            )

    def _who_knows(self) -> dict[str, set[str]]:
        """Bots by object that starts in a closed container: a few of them, and always the one
        that wants it for itself. Asking around is how players find it."""
        ids = [bot.player.id for bot in self._bots]
        return {
            o.id: {
                *self._rng.sample(ids, min(INSIDERS, len(ids))),
                *(i for i in ids if self._secrets[i].target_id == o.id),
            }
            for o in self._room.objects.values()
            if o.inside is not None
        }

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
        if self._casting is not None:
            self._casting.cancel()
            self._casting = None
        for bot in self._bots:
            bot.stop()
