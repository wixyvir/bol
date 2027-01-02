"""A room: one game, its players and its authoritative simulation.

Room methods are synchronous and run on the single asyncio event loop, so no locking is
needed. Network I/O is kept out of here: each player has an :class:`Outbox` that queues
messages without blocking, and the network layer drains it.
"""

import asyncio
import contextlib
import logging
import math
import random
import secrets
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Literal, Protocol

from bol.game.goals import MIN_PLAYERS_FOR_PLAYER_GOALS, Goal, assign_goals
from bol.game.ids import new_id
from bol.game.round import Round
from bol.game.settings import GameSettings, RoomTheme, Tone
from bol.game.state import RoundState
from bol.net.protocol import (
    BotDebugMsg,
    ChatMsg,
    CorrectionMsg,
    EntityState,
    ErrorCode,
    ErrorMsg,
    FixtureState,
    GoalInfo,
    GoalMsg,
    InteractAction,
    InteractionMsg,
    InteractionOutcome,
    ObjectState,
    PlayerInfo,
    PlayerJoinedMsg,
    PlayerLeftMsg,
    RoundMsg,
    ServerMessage,
    SettingsMsg,
    SnapshotMsg,
    Standing,
    WelcomeMsg,
    WorldMsg,
)
from bol.world.fixtures import FORCE_S, Condition, Fixture, closed_doors, fixtures_at_start
from bol.world.scene import Role, SceneManifest

log = logging.getLogger(__name__)

Clock = Callable[[], float]

SPAWN_CLEARANCE_M = 0.75
REACH_SLACK_M = 0.5
"""Extra reach the server grants: clients see others ~100 ms late, so their "in range" lags."""
DROP_DISTANCE_M = 0.6
PLAYER_SIGHT_M = 30.0
"""How far players are told about objects. Further than bots see, so that nothing pops up on
screen, but not across the map: a modified client must not know where everything is."""
LOOK_EVERY_TICKS = 4
"""How often what players can see is worked out while nothing but them moves."""
TYPING_TTL_S = 6.0
"""Clients repeat ``typing`` every 3 s, so one lost connection never keeps bots waiting."""
CHAT_BURST = 5
CHAT_REFILL_S = 1.0
"""Chat rate limit: up to ``CHAT_BURST`` messages at once, then one per ``CHAT_REFILL_S``."""


class Outbox(Protocol):
    def send(self, msg: ServerMessage) -> None:
        """Queue a message for the player; must never block."""
        ...

    def replaced(self) -> None:
        """The player came back on another connection: close this one."""
        ...


class Bots(Protocol):
    """The room's bots. Implemented in :mod:`bol.bots.crew`; the room only says when."""

    @property
    def max_count(self) -> int: ...

    def leave(self) -> None:
        """Last round's bots go, with :meth:`Room.remove_bot`."""
        ...

    def prepare(
        self, bot_ids: Sequence[str], goals: Collection[Goal], ready: Callable[[], None]
    ) -> None:
        """Invent characters, which takes a while, and join as ``bot_ids`` with
        :meth:`Room.add_bot`; then call ``ready``. Must always get there unless stopped.
        ``goals`` are the humans' goals, without their owners."""
        ...

    def start(self) -> None:
        """The round starts."""
        ...

    def step(self) -> None:
        """Called on every tick of a round while a human is present."""
        ...

    def stop(self) -> None:
        """Stop acting and cancel pending work. Safe to call at any time."""
        ...


class RoomFullError(Exception):
    pass


@dataclass
class Player:
    id: str
    resume_token: str
    name: str
    outbox: Outbox
    position: tuple[float, float, float]
    rotation: float
    budget: float
    """Distance in metres the player may still move right now (see :class:`MovementRules`)."""
    budget_at: float
    last_seq: int = -1
    chat_tokens: float = CHAT_BURST
    chat_at: float = 0.0
    kind: Literal["human", "bot"] = "human"
    thinking: bool = False
    """A bot is working out an answer to a human."""
    typing_until: float = 0.0
    """A human is writing a message, or saying it; expires unless the client repeats it."""
    listening: bool = False
    """A human wants to hear bots, not only read them."""

    def info(self, host_id: str | None) -> PlayerInfo:
        return PlayerInfo(id=self.id, name=self.name, kind=self.kind, is_host=self.id == host_id)

    def state(self) -> EntityState:
        return EntityState(
            id=self.id,
            position=self.position,
            rotation=self.rotation,
            thinking=self.thinking,
        )


@dataclass
class WorldObject:
    """A prop that can be carried. While held, it keeps the position it was taken from."""

    id: str
    position: tuple[float, float, float]
    held_by: str | None = None
    inside: str | None = None
    """The container it lies in."""
    condition: Condition | None = None
    fills: int = 0
    """How often it was filled this round: filling a full one again changes nothing else."""

    def state(self) -> ObjectState:
        return ObjectState(
            id=self.id,
            position=self.position,
            held_by=self.held_by,
            inside=self.inside,
            condition=self.condition,
        )


@dataclass(frozen=True)
class GameRules:
    round_duration_s: float = 600.0
    podium_size: int = 3
    rejoin_grace_s: float = 30.0
    interact_range: float = 2.0
    chat_radius: float = 10.0


@dataclass
class MovementRules:
    """Server-side limits on client-reported movement.

    Each player has a movement budget in metres. It refills at ``max_speed * tolerance`` per
    second of real time and is capped at ``burst_s`` seconds' worth, so packets bunched up by
    network jitter are accepted while bursts or a long silence never buy extra distance.
    """

    max_speed: float
    tolerance: float
    burst_s: float

    @property
    def rate(self) -> float:
        return self.max_speed * self.tolerance

    @property
    def max_budget(self) -> float:
        return self.rate * self.burst_s


@dataclass
class Room:
    id: str
    scene: SceneManifest
    rules: MovementRules
    max_humans: int
    tick_hz: int
    clock: Clock = time.monotonic
    game: GameRules = field(default_factory=GameRules)
    rng: random.Random = field(default_factory=random.Random)
    theme: RoomTheme = field(default_factory=RoomTheme)
    settings: GameSettings = field(default_factory=GameSettings)
    bots: Bots | None = None
    can_listen: bool = False
    can_talk: bool = False
    """What voice the server offers; each player then decides for themselves."""
    players: dict[str, Player] = field(default_factory=dict[str, Player])
    """Everyone in the room, humans and bots."""
    host_id: str | None = None
    tick: int = 0
    empty_since: float | None = None
    round: Round = field(init=False)
    objects: dict[str, WorldObject] = field(init=False)
    fixtures: dict[str, Fixture] = field(init=False)
    _state: tuple[list[ObjectState], list[FixtureState]] = field(
        default_factory=lambda: ([], []), init=False
    )
    """Everything as it was on the last tick."""
    _known: dict[str, dict[str, ObjectState]] = field(
        default_factory=dict[str, dict[str, ObjectState]], init=False
    )
    """By human: the objects they have seen, as they last saw them."""
    _told: dict[str, WorldMsg] = field(default_factory=dict[str, WorldMsg], init=False)
    """By human: what they were last sent."""
    _forcing: dict[str, tuple[str, float]] = field(
        default_factory=dict[str, tuple[str, float]], init=False
    )
    """By player: the lock they are breaking, and when it gives way."""
    _seats: dict[str, str] = field(default_factory=dict[str, str], init=False)
    """Player id by resume token, for everyone present or with a goal to come back to."""
    _joins: int = field(default=0, init=False)
    _task: asyncio.Task[None] | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.empty_since = self.clock()
        self.round = Round(
            self.game.round_duration_s, self.game.podium_size, self.game.rejoin_grace_s
        )
        self._reset_world()

    @property
    def state(self) -> RoundState:
        return self.round.state

    # ------------------------------------------------------------------ membership

    @property
    def humans(self) -> list[Player]:
        """Human players, longest present first (dicts keep insertion order)."""
        return [p for p in self.players.values() if p.kind == "human"]

    @property
    def is_full(self) -> bool:
        return len(self.humans) >= self.max_humans

    def join(self, name: str, outbox: Outbox, resume_token: str | None = None) -> Player:
        """Add a player, or bring one back when ``resume_token`` is theirs.

        Only the token proves who someone is: names are public, so they never do.
        """
        returning_id = self._seats.get(resume_token) if resume_token else None
        if returning_id in self.players:
            # A refresh can reach us before the old connection is known to be gone.
            return self._take_over(self.players[returning_id], outbox)
        if self.is_full:
            raise RoomFullError(self.id)
        if resume_token is None or returning_id is None:  # unknown tokens are never adopted
            resume_token, returning_id = secrets.token_urlsafe(16), new_id(8)
        player = Player(
            id=returning_id,
            resume_token=resume_token,
            name=self._unique_name(name),
            outbox=outbox,
            position=self._free_spawn(),
            rotation=0.0,
            budget=self.rules.max_budget,
            budget_at=self.clock(),
            chat_at=self.clock(),
        )
        self.players[player.id] = player
        self._seats[player.resume_token] = player.id
        self.host_id = self.host_id or player.id
        self.empty_since = None

        self._welcome(player)
        self._broadcast(PlayerJoinedMsg(player=player.info(self.host_id)), exclude=player.id)
        self._send_settings(player)
        if self.round.playing:
            self._join_round(player)
        elif self.state is RoundState.GENERATING:
            self.round.come_back(player.id, player.name)  # goals are handed out at the start
        outbox.send(self._round_msg())
        self._show_world(player, again=True)
        # %r escapes control characters, so user input can never forge log lines.
        log.info("room %s: %r joined as %s (%d players)", self.id, name, player.id, len(self))
        return player

    def _take_over(self, player: Player, outbox: Outbox) -> Player:
        player.outbox.replaced()
        player.outbox = outbox
        player.last_seq = -1  # the new client counts its moves from the start
        player.listening = False  # and says again whether it listens
        player.typing_until = 0.0
        self._welcome(player)
        self._send_settings(player)
        if self.round.playing:
            self._send_goal(player, "assigned")
        outbox.send(self._round_msg())
        self._show_world(player, again=True)
        log.info("room %s: %s reconnected", self.id, player.id)
        return player

    def _welcome(self, player: Player) -> None:
        player.outbox.send(
            WelcomeMsg(
                room_id=self.id,
                player_id=player.id,
                resume_token=player.resume_token,
                tick_hz=self.tick_hz,
                interact_range=self.game.interact_range,
                chat_radius=self.game.chat_radius,
                can_listen=self.can_listen,
                can_talk=self.can_talk,
                round_state=self.state,
                spawn=player.state(),
                players=[p.info(self.host_id) for p in self.players.values()],
            )
        )

    def leave(self, player_id: str, outbox: Outbox | None = None) -> None:
        """Remove a player. With ``outbox``, only if that is still their connection."""
        player = self.players.get(player_id)
        if player is None or (outbox is not None and player.outbox is not outbox):
            return
        self.drop(player_id)  # what they carried stays in the world
        del self.players[player_id]
        self._told.pop(player_id, None)
        self.round.go_away(player_id, self.clock())
        if player_id not in self.round.goals:
            del self._seats[player.resume_token]  # nothing to come back to
            self._known.pop(player_id, None)
        if self.host_id == player_id:
            self.host_id = next((p.id for p in self.humans), None)
            if self.host_id is not None:
                self._send_settings(self.players[self.host_id])  # now with the character ideas
        if not self.humans:
            self.empty_since = self.clock()
        self._broadcast(PlayerLeftMsg(player_id=player_id, new_host_id=self.host_id))
        self._replace_lost_goals()
        self._check_round_end()
        log.info("room %s: %s left (%d players)", self.id, player_id, len(self))

    def add_bot(
        self,
        name: str,
        outbox: Outbox,
        position: tuple[float, float, float],
        bot_id: str | None = None,
    ) -> Player:
        """Add a bot. It counts neither as host nor towards ``max_humans``."""
        bot = Player(
            id=bot_id or new_id(8),
            resume_token="",
            name=self._unique_name(name),
            outbox=outbox,
            position=position,
            rotation=0.0,
            budget=0.0,
            budget_at=self.clock(),
            chat_at=self.clock(),
            kind="bot",
        )
        self.players[bot.id] = bot
        self._broadcast(PlayerJoinedMsg(player=bot.info(self.host_id)), exclude=bot.id)
        return bot

    def remove_bot(self, bot_id: str) -> None:
        """Only between rounds: a goal may target the bot."""
        self.drop(bot_id)
        del self.players[bot_id]
        self._broadcast(PlayerLeftMsg(player_id=bot_id, new_host_id=self.host_id))

    def _free_spawn(self) -> tuple[float, float, float]:
        """First spawn point nobody stands near; cycles through them when all are taken."""
        for spawn in self.scene.spawns:
            sx, _, sz = spawn.position
            if all(
                math.hypot(p.position[0] - sx, p.position[2] - sz) > SPAWN_CLEARANCE_M
                for p in self.players.values()
            ):
                return spawn.position
        spawn = self.scene.spawns[self._joins % len(self.scene.spawns)]
        self._joins += 1
        return spawn.position

    def _unique_name(self, name: str) -> str:
        taken = {p.name.casefold() for p in self.players.values()}
        candidate, n = name, 2
        while candidate.casefold() in taken:
            candidate = f"{name} {n}"
            n += 1
        return candidate

    def __len__(self) -> int:
        return len(self.players)

    # ------------------------------------------------------------------ movement

    def apply_move(
        self, player_id: str, position: tuple[float, float, float], rotation: float, seq: int
    ) -> bool:
        """Validate a client pose update. On rejection the client is told to snap back."""
        player = self.players[player_id]
        if seq <= player.last_seq:
            return False  # stale or replayed packet: drop it silently
        player.last_seq = seq

        now = self.clock()
        elapsed = max(now - player.budget_at, 0.0)
        player.budget = min(self.rules.max_budget, player.budget + self.rules.rate * elapsed)
        player.budget_at = now

        (x0, _, z0), (x1, _, z1) = player.position, position
        distance = math.hypot(x1 - x0, z1 - z0)
        reason: Literal["too_fast", "not_walkable"] | None = None
        if distance > player.budget:
            reason = "too_fast"
        elif not self.can_walk(x0, z0, x1, z1):
            reason = "not_walkable"

        if reason is not None:
            player.outbox.send(
                CorrectionMsg(
                    seq=seq, position=player.position, rotation=player.rotation, reason=reason
                )
            )
            return False

        # The ground is flat for now: the server keeps y authoritative.
        player.position = (x1, player.position[1], z1)
        player.rotation = rotation
        player.budget -= distance
        return True

    def can_walk(self, x0: float, z0: float, x1: float, z1: float) -> bool:
        """Whether nothing is in the way of a straight step, closed doors included."""
        return (
            self.scene.grid.segment_walkable(x0, z0, x1, z1)
            and self.door_between(x0, z0, x1, z1) is None
        )

    def door_between(self, x0: float, z0: float, x1: float, z1: float) -> Fixture | None:
        """A closed door that a straight line goes through."""
        return next(
            (
                door
                for door in closed_doors(self.fixtures.values())
                if self.scene.crosses(door.id, x0, z0, x1, z1)
            ),
            None,
        )

    def sees(self, x0: float, z0: float, x1: float, z1: float) -> bool:
        """Whether neither a wall nor a closed door is in between, however far apart."""
        return self.scene.sees(x0, z0, x1, z1) and self.door_between(x0, z0, x1, z1) is None

    # ------------------------------------------------------------------ settings

    def configure(
        self,
        player_id: str,
        tones: Sequence[Tone],
        bot_count: int,
        characters: Sequence[str],
    ) -> bool:
        """Host only: set up the next round."""
        player = self.players[player_id]
        if player_id != self.host_id:
            return self._refuse(player, "not_host", "only the host can change the settings")
        if self.state in (RoundState.GENERATING, RoundState.PLAYING):
            return self._refuse(player, "round_running", "the round is already running")
        self.settings = GameSettings(
            tuple(dict.fromkeys(tones)), min(bot_count, self._max_bots), tuple(characters)
        )
        for p in self.humans:
            self._send_settings(p)
        return True

    @property
    def _max_bots(self) -> int:
        return self.bots.max_count if self.bots is not None else 0

    def _send_settings(self, player: Player) -> None:
        settings = self.settings
        player.outbox.send(
            SettingsMsg(
                language=self.theme.language,
                context=self.theme.context,
                tones=list(settings.tones),
                bot_count=settings.bot_count,
                max_bots=self._max_bots,
                characters=list(settings.characters) if player.id == self.host_id else [],
            )
        )

    # ------------------------------------------------------------------ round

    def start_round(self, player_id: str) -> bool:
        """Host only. Deals secret goals, and starts once the bots are ready."""
        player = self.players[player_id]
        if player_id != self.host_id:
            return self._refuse(player, "not_host", "only the host can start the round")
        if self.state in (RoundState.GENERATING, RoundState.PLAYING):
            return self._refuse(player, "round_running", "the round is already running")
        if self.bots is not None:
            self.bots.leave()
        # Bots get their ids now and their names later: a bot can be someone's target.
        bot_ids = [new_id(8) for _ in range(min(self.settings.bot_count, self._max_bots))]
        names = self._names() | dict.fromkeys(bot_ids, "someone")
        goals = assign_goals([p.id for p in self.humans], names, self.scene, self.rng)
        if not goals:
            return self._refuse(player, "no_goals", "this scene has nothing to find")

        self.round.prepare(goals, names)
        self._seats = {p.resume_token: p.id for p in self.humans}
        if self.bots is not None and bot_ids:
            self._broadcast(self._round_msg())
            self.bots.prepare(bot_ids, goals.values(), self._begin)
        else:
            self._begin()
        return True

    def _begin(self) -> None:
        """Everyone is ready: put them and everything back in place, and play."""
        names = self._names()
        for player_id, goal in self.round.goals.items():
            if goal.kind == "player" and goal.target_id in names:
                self.round.goals[player_id] = replace(goal, description=names[goal.target_id])
        self._reset_world()
        for p in self.humans:
            if p.id not in self.round.goals:  # joined while the characters were invented
                self._deal_goal(p)
        self.round.play(self.clock())
        self._broadcast(self._round_msg())
        spawns = self.rng.sample(self.scene.spawns, len(self.scene.spawns))
        for n, p in enumerate(self.humans):
            self._respawn(p, spawns[n % len(spawns)].position)
            self._send_goal(p, "assigned")
        if self.bots is not None:
            self.bots.start()
        self._replace_lost_goals()  # a target may have left while the characters were invented
        log.info("room %s: round started with %d players", self.id, len(self))

    def _reset_world(self) -> None:
        self.fixtures = fixtures_at_start(self.scene)
        self.objects = self._objects_at_start()
        self._forcing = {}
        self._known = {}

    def _objects_at_start(self) -> dict[str, WorldObject]:
        """Dealt to random spots, if the scene has any, so that nobody knows them by heart. One
        lies behind every lock, never a tool. Of the other containers, one stays empty."""
        scene = self.scene
        if not scene.spots:
            return {o.id: WorldObject(o.id, o.position) for o in scene.objects}
        objects = {o.id: o for o in self.rng.sample(scene.objects, len(scene.objects))}
        dealt: dict[str, WorldObject] = {}
        locked = {f.id for f in scene.fixtures if f.lockable}
        behind_locks = [s for s in scene.spots if s.inside in locked]
        others = [s for s in scene.spots if s.inside is not None and s.inside not in locked]
        filled = self.rng.sample(others, max(len(others) - 1, 0))
        for spot in [*behind_locks, *filled]:
            fits = [o for o in objects.values() if spot.inside not in locked or not o.tool]
            if fits:  # always behind a lock, as the scene is checked; others may run out
                del objects[fits[0].id]
                dealt[fits[0].id] = WorldObject(fits[0].id, spot.position, inside=spot.inside)
        spots = self.rng.sample(scene.open_spots, len(objects))
        for object_id, spot in zip(objects, spots, strict=True):
            dealt[object_id] = WorldObject(object_id, spot.position)
        return {o.id: dealt[o.id] for o in scene.objects}

    def _respawn(self, player: Player, position: tuple[float, float, float]) -> None:
        player.position, player.rotation = position, 0.0
        # No budget: moves the client sent before it hears of the respawn must not count.
        player.budget, player.budget_at = 0.0, self.clock()
        player.outbox.send(
            CorrectionMsg(seq=player.last_seq, position=position, rotation=0.0, reason="respawn")
        )

    def _join_round(self, player: Player) -> None:
        """Someone joins mid-round: give back the goal they left with, or a new one."""
        self.round.come_back(player.id, player.name)
        if player.id not in self.round.goals:
            self._deal_goal(player)
        self._send_goal(player, "assigned")
        self._replace_lost_goals()  # the goal they came back to may target someone who left

    def _deal_goal(self, player: Player) -> bool:
        """Give the player a new goal; False (and no change) when no target is free."""
        # An object already in their hands would be no search at all.
        held = {o.id for o in self.objects.values() if o.held_by == player.id}
        taken = self.round.taken_targets() | held
        goals = assign_goals([player.id], self._names(), self.scene, self.rng, taken)
        for player_id, goal in goals.items():
            self.round.set_goal(player_id, player.name, goal)
        return bool(goals)

    def _replace_lost_goals(self) -> None:
        """Deal a new goal to anyone looking for a player who left, or for the only other one."""
        if not self.round.playing:
            return
        for player in self.humans:
            goal = self.round.goals.get(player.id)
            if goal is None or goal.kind != "player" or self.round.has_finished(player.id):
                continue
            target_left = goal.target_id not in self.players
            if not target_left and len(self) >= MIN_PLAYERS_FOR_PLAYER_GOALS:
                continue
            if not self._deal_goal(player):
                if not target_left:
                    continue  # an easy goal beats none
                del self.round.goals[player.id]
            self._send_goal(player, "replaced")

    def _names(self) -> dict[str, str]:
        return {p.id: p.name for p in self.players.values()}

    def _check_round_end(self) -> None:
        if self.round.check_end([p.id for p in self.humans], self.clock()):
            if self.bots is not None:
                self.bots.stop()
            for obj in self.objects.values():
                if obj.condition == "lit":
                    obj.condition = None  # a light lasts until the round ends
            self._broadcast(self._round_msg())
            log.info("room %s: round ended (%s)", self.id, self.round.end_reason)

    def _try_finish(self, player: Player, target_id: str) -> bool:
        if not self.round.try_finish(player.id, target_id, self.clock()):
            return False
        self._send_goal(player, "completed")
        self._broadcast(self._round_msg())
        self._check_round_end()
        return True

    def _round_msg(self) -> RoundMsg:
        ended = self.round.state is RoundState.ENDED
        standings = [
            Standing(
                player_id=f.player_id,
                name=self.round.names[f.player_id],
                rank=rank,
                time_s=f.time_s,
                goal=self.round.goals[f.player_id].description if ended else None,
                goal_kind=self.round.goals[f.player_id].kind if ended else None,
            )
            for rank, f in enumerate(self.round.finishers, start=1)
        ]
        if ended:
            standings += [
                Standing(
                    player_id=player_id,
                    name=self.round.names[player_id],
                    rank=None,
                    time_s=None,
                    goal=goal.description,
                    goal_kind=goal.kind,
                )
                for player_id, goal in self.round.goals.items()
                if not self.round.has_finished(player_id)
            ]
        return RoundMsg(
            state=self.round.state,
            remaining_s=self.round.remaining_s(self.clock()),
            podium_size=self.round.podium_size,
            standings=standings,
            end_reason=self.round.end_reason,
        )

    def _send_goal(
        self, player: Player, reason: Literal["assigned", "replaced", "completed"]
    ) -> None:
        goal: Goal | None = self.round.goals.get(player.id)
        info = goal and GoalInfo(
            kind=goal.kind,
            description=goal.description,
            completed=self.round.has_finished(player.id),
        )
        player.outbox.send(GoalMsg(goal=info, reason=reason))

    # ------------------------------------------------------------------ interactions

    def interact(
        self, player_id: str, target_id: str, action: InteractAction
    ) -> InteractionOutcome:
        """Everything a player does with something in reach. The player is told how it went."""
        self._check_round_end()  # a goal must not complete between the deadline and the tick
        player = self.players[player_id]
        object_id: str | None = None
        outcome: InteractionOutcome
        if self._only_watches(player_id):
            outcome = "only_watching"
        elif action == "take" and target_id in self.objects:
            outcome = self._take(player, self.objects[target_id])
            object_id = target_id if outcome in ("picked_up", "goal_completed") else None
        elif action in ("give", "find") and target_id in self.players and target_id != player_id:
            outcome, object_id = self._interact_player(
                player, self.players[target_id], give=action == "give"
            )
        elif action == "find" and target_id in self.fixtures:
            outcome = self._look_into(player, self.fixtures[target_id])
        elif action == "find":
            outcome = self._interact_place(player, target_id)
        elif action == "use" and target_id in self.objects:
            outcome = self._light(player, self.objects[target_id])
        elif action in ("open", "close", "put_in", "use") and target_id in self.fixtures:
            outcome, object_id = self._interact_fixture(player, self.fixtures[target_id], action)
        else:
            outcome = "unknown_target"
        player.outbox.send(
            InteractionMsg(target_id=target_id, outcome=outcome, object_id=object_id)
        )
        return outcome

    def _only_watches(self, player_id: str) -> bool:
        """Without a goal, a human must not sway the round for others."""
        return (
            self.round.playing
            and player_id not in self.round.goals
            and self.players[player_id].kind == "human"
        )

    def held_object(self, player_id: str) -> WorldObject | None:
        return next((o for o in self.objects.values() if o.held_by == player_id), None)

    def drop(self, player_id: str) -> None:
        """Put the carried object down, just in front of the player when there is room."""
        obj = self.held_object(player_id)
        if obj is None:
            return
        player = self.players[player_id]
        x, _, z = player.position
        fx = x + math.sin(player.rotation) * DROP_DISTANCE_M
        fz = z + math.cos(player.rotation) * DROP_DISTANCE_M
        if self.can_walk(x, z, fx, fz):
            x, z = fx, fz
        obj.position = (x, player.position[1], z)
        obj.held_by = None

    def _take(self, player: Player, obj: WorldObject) -> InteractionOutcome:
        if obj.held_by is not None and self._can_see_object(player, obj):
            return "already_held"  # ask the holder: only they can hand it over
        if obj.held_by is not None:
            return "out_of_range"  # by whom is only for those who see it
        if not self._in_reach(player, obj.position) or self._is_shut_away(obj):
            return "out_of_range"  # and nothing about what is in there
        self.drop(player.id)  # one object at a time: swap
        obj.held_by, obj.inside = player.id, None
        return "goal_completed" if self._try_finish(player, obj.id) else "picked_up"

    def _interact_player(
        self, player: Player, other: Player, give: bool
    ) -> tuple[InteractionOutcome, str | None]:
        if not self._in_reach(player, other.position):
            return "out_of_range", None
        if self._try_finish(player, other.id):
            return "goal_completed", None
        obj = self.held_object(player.id) if give else None
        if obj is None:
            return "nothing", None
        if self._only_watches(other.id):
            return "only_watching", None
        if self.held_object(other.id) is not None:
            return "hands_full", None
        obj.held_by = other.id
        # Being handed what you were looking for counts as finding it.
        outcome = "goal_completed" if self._try_finish(other, obj.id) else "received"
        other.outbox.send(InteractionMsg(target_id=player.id, outcome=outcome, object_id=obj.id))
        return "gave", obj.id

    def _interact_place(self, player: Player, place_id: str) -> InteractionOutcome:
        place = next((p for p in self.scene.places if p.id == place_id), None)
        if place is None:
            return "unknown_target"
        if _distance(player.position, place.position) > place.radius + REACH_SLACK_M:
            return "out_of_range"
        return "goal_completed" if self._try_finish(player, place.id) else "nothing"

    def _interact_fixture(
        self,
        player: Player,
        fixture: Fixture,
        action: Literal["open", "close", "put_in", "use"],
    ) -> tuple[InteractionOutcome, str | None]:
        if not self._reaches(player, fixture):
            return "out_of_range", None
        held = self.held_object(player.id)
        if not fixture.entity.opens:
            if action != "use":
                return "unknown_target", None
            return self._use_on_fire_or_water(player, fixture, held)
        match action:
            case "open":
                outcome = fixture.open(player.id)
            case "close":
                return fixture.close(player.id, self._in_the_way(fixture)), None
            case "put_in":
                return self._put_in(player, fixture, held)
            case "use":
                outcome = fixture.use(held and held.id, player.id)
                if outcome == "forcing" and player.id not in self._forcing:
                    self._forcing[player.id] = fixture.id, self.clock() + FORCE_S
        if outcome in ("opened", "unlocked") and self._try_finish(player, fixture.id):
            return "goal_completed", None
        return outcome, None

    def _use_on_fire_or_water(
        self, player: Player, fixture: Fixture, held: WorldObject | None
    ) -> tuple[InteractionOutcome, str | None]:
        if held is None:
            return "cannot_use", None
        role = self._roles.get(held.id)
        outcome, held.condition = fixture.kindle(role, held.condition, player.id, self.clock())
        if outcome == "filled":
            held.fills += 1
        if outcome in ("lit", "filled") and self._try_finish(player, fixture.id):
            return "goal_completed", held.id
        return outcome, held.id

    def _look_into(self, player: Player, fixture: Fixture) -> InteractionOutcome:
        """Whoever has to see what is behind a lock may find it open already."""
        if not self._reaches(player, fixture):
            return "out_of_range"
        if fixture.is_open and self._try_finish(player, fixture.id):
            return "goal_completed"
        return "nothing"

    def _light(self, player: Player, obj: WorldObject) -> InteractionOutcome:
        """Use what the player carries on something that lies there: only a light takes a flame."""
        if (
            obj.held_by is not None
            or not self._in_reach(player, obj.position)
            or self._is_shut_away(obj)
        ):
            return "out_of_range"
        held = self.held_object(player.id)
        if held is None or (self._roles.get(held.id), self._roles.get(obj.id)) != (
            "tinder",
            "light",
        ):
            return "cannot_use"
        if obj.condition == "lit":
            return "already_burning"
        obj.condition = "lit"
        return "lit"

    @cached_property
    def _roles(self) -> dict[str, Role]:
        """What the objects that do something with fire and water are good for."""
        return {o.id: o.role for o in self.scene.objects if o.role is not None}

    def _put_in(
        self, player: Player, container: Fixture, held: WorldObject | None
    ) -> tuple[InteractionOutcome, str | None]:
        """Put away what the player carries, in exchange for what is in there."""
        spot = next((s for s in self.scene.spots if s.inside == container.id), None)
        if spot is None:
            return "cannot_use", None
        if not container.is_open:
            return "not_open", None
        if held is None:
            return "nothing", None
        before = self.content_of(container.id)
        held.position, held.held_by, held.inside = spot.position, None, container.id
        if before is None:
            return "put_in", held.id
        before.held_by, before.inside = player.id, None
        if self._try_finish(player, before.id):
            return "goal_completed", before.id
        return "put_in", held.id

    def content_of(self, container_id: str) -> WorldObject | None:
        return next((o for o in self.objects.values() if o.inside == container_id), None)

    def _is_shut_away(self, obj: WorldObject) -> bool:
        return obj.inside is not None and not self.fixtures[obj.inside].is_open

    def _in_the_way(self, fixture: Fixture) -> bool:
        cell_of, cells = self.scene.grid.cell_of, fixture.entity.cells
        return any(cell_of(p.position[0], p.position[2]) in cells for p in self.players.values())

    def is_forcing(self, player_id: str) -> bool:
        return player_id in self._forcing

    def _force_locks(self) -> None:
        for player_id, (fixture_id, done_at) in list(self._forcing.items()):
            player, fixture = self.players.get(player_id), self.fixtures[fixture_id]
            if player is None or fixture.is_open:  # somebody was faster
                del self._forcing[player_id]
                continue
            held = self.held_object(player_id)
            if (
                held is None
                or held.id != fixture.entity.forced_by
                or not self._reaches(player, fixture)
            ):
                outcome: InteractionOutcome = "interrupted"
            elif self.clock() >= done_at:
                fixture.force(player_id)
                outcome = "goal_completed" if self._try_finish(player, fixture_id) else "forced"
            else:
                continue
            del self._forcing[player_id]
            player.outbox.send(
                InteractionMsg(target_id=fixture_id, outcome=outcome, object_id=None)
            )

    def _reaches(self, player: Player, fixture: Fixture) -> bool:
        entity = fixture.entity
        return self._in_reach(player, entity.position, through=entity.id, within=entity.radius)

    def _in_reach(
        self,
        player: Player,
        position: tuple[float, float, float],
        through: str | None = None,
        within: float | None = None,
    ) -> bool:
        """Close enough and not on the other side of a wall or of a closed door, except the
        door it is about."""
        within = self.game.interact_range if within is None else within
        if _distance(player.position, position) > within + REACH_SLACK_M:
            return False
        line = player.position[0], player.position[2], position[0], position[2]
        door = self.door_between(*line)
        return self.scene.sees(*line) and (door is None or door.id == through)

    # ------------------------------------------------------------------ proximity chat

    def set_typing(self, player_id: str, active: bool) -> None:
        self.players[player_id].typing_until = self.clock() + TYPING_TTL_S if active else 0.0

    def set_listening(self, player_id: str, active: bool) -> None:
        self.players[player_id].listening = active and self.can_listen

    def say(
        self,
        player_id: str,
        text: str,
        to: str | None = None,
        suggestions: Sequence[str] = (),
        aloud: Callable[[], str] | None = None,
    ) -> bool:
        """Deliver a message to everyone within earshot, the speaker included.

        ``suggestions`` are replies for the addressee to pick from; nobody else gets them.
        ``aloud`` starts speaking the line and returns its speech id. It costs money, so it is
        only called when somebody within earshot listens.
        """
        speaker = self.players[player_id]
        speaker.typing_until = 0.0
        now = self.clock()
        refill = (now - speaker.chat_at) / CHAT_REFILL_S
        speaker.chat_tokens = min(CHAT_BURST, speaker.chat_tokens + refill)
        speaker.chat_at = now
        if speaker.chat_tokens < 1:
            return self._refuse(speaker, "rate_limited", "you are sending messages too fast")
        speaker.chat_tokens -= 1

        hearers = [
            p
            for p in self.players.values()
            if _distance(p.position, speaker.position) <= self.game.chat_radius
        ]
        msg = ChatMsg(
            speaker_id=speaker.id,
            speaker_name=speaker.name,
            text=text,
            # Naming someone out of earshot would tell the others nothing: treat as unaddressed.
            to=to if any(p.id == to for p in hearers) else None,
        )
        speech_id = aloud() if aloud and any(p.listening for p in hearers) else None
        for p in hearers:
            extras: dict[str, object] = {}
            if suggestions and p.id == msg.to:
                extras["suggestions"] = list(suggestions)
            if speech_id and p.listening:
                extras["speech_id"] = speech_id
            p.outbox.send(msg.model_copy(update=extras) if extras else msg)
        return True

    def _refuse(self, player: Player, code: ErrorCode, message: str) -> Literal[False]:
        player.outbox.send(ErrorMsg(code=code, message=message))
        return False

    # ------------------------------------------------------------------ simulation loop

    def step(self) -> None:
        """Advance one tick."""
        self.tick += 1
        self._check_round_end()
        if not self.humans:
            return  # nobody is watching: bots pause too, which also saves model calls
        if self.bots is not None and self.round.playing:
            self.bots.step()
        self._force_locks()
        for fixture in self.fixtures.values():
            fixture.burn_down(self.clock())
        state = [o.state() for o in self.objects.values()], self._fixture_states()
        if state != self._state or self.tick % LOOK_EVERY_TICKS == 0:
            self._state = state
            for p in self.humans:
                self._show_world(p)
        self._broadcast(
            SnapshotMsg(
                tick=self.tick,
                server_time=self.clock(),
                entities=[p.state() for p in self.players.values()],
            )
        )

    # ------------------------------------------------------------------ what players know

    def _fixture_states(self) -> list[FixtureState]:
        return [FixtureState(id=f.id, status=f.status) for f in self.fixtures.values()]

    def _show_world(self, player: Player, again: bool = False) -> None:
        """Tell a human what they see, if that is new or ``again`` is asked for."""
        known = self._known.setdefault(player.id, {})
        for obj in self.objects.values():
            old = known.get(obj.id)
            if self._can_see_object(player, obj):
                if old is None or (old.position, old.held_by, old.inside, old.condition) != (
                    obj.position,
                    obj.held_by,
                    obj.inside,
                    obj.condition,
                ):
                    known[obj.id] = obj.state()
            elif old is not None and self._is_outdated(player, old):
                del known[obj.id]
        msg = WorldMsg(
            fixtures=self._fixture_states(),
            objects=[known[object_id] for object_id in self.objects if object_id in known],
        )
        if again or msg != self._told.get(player.id):
            self._told[player.id] = msg
            player.outbox.send(msg)

    def _can_see_object(self, player: Player, obj: WorldObject) -> bool:
        holder = self.players.get(obj.held_by) if obj.held_by else None
        return not self._is_shut_away(obj) and self._can_see(
            player, holder.position if holder else obj.position
        )

    def _is_outdated(self, player: Player, seen: ObjectState) -> bool:
        """Whether the player can no longer say where an object is: it is not where they saw it
        last, or they lost sight of whoever carried it, who may have put it down since."""
        if seen.held_by is not None:
            return True
        if seen.inside is not None and not self.fixtures[seen.inside].is_open:
            return True
        return self._can_see(player, seen.position)

    def _can_see(self, player: Player, position: tuple[float, float, float]) -> bool:
        x, _, z = player.position
        return _distance(player.position, position) <= PLAYER_SIGHT_M and self.sees(
            x, z, position[0], position[2]
        )

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name=f"room-{self.id}")

    async def stop(self) -> None:
        if self.bots is not None:
            self.bots.stop()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run(self) -> None:
        period = 1.0 / self.tick_hz
        loop = asyncio.get_running_loop()
        next_at = loop.time()
        while True:
            try:
                self.step()
            except Exception:  # keep the room alive; one bad tick must not end the game
                log.exception("room %s: tick %d failed", self.id, self.tick)
            next_at = next_deadline(next_at, loop.time(), period)
            await asyncio.sleep(next_at - loop.time())

    def tell_humans(self, msg: BotDebugMsg) -> None:
        for p in self.humans:
            p.outbox.send(msg)

    def _broadcast(self, msg: ServerMessage, exclude: str | None = None) -> None:
        for p in self.players.values():
            if p.id != exclude:
                p.outbox.send(msg)


def _distance(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    """Horizontal distance: heights differ between a tabletop and the ground beside it."""
    return math.hypot(a[0] - b[0], a[2] - b[2])


def next_deadline(previous: float, now: float, period: float) -> float:
    """Next tick deadline on the fixed ``previous + k * period`` grid, strictly after ``now``.

    Ticks keep their phase (no drift). After a stall, missed ticks are skipped rather than run
    back to back, so a pause never causes a burst of snapshots.
    """
    deadline = previous + period
    if deadline <= now:
        deadline += math.floor((now - deadline) / period + 1) * period
    return deadline
