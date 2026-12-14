"""A room: one game, its players and its authoritative simulation.

Room methods are synchronous and run on the single asyncio event loop, so no locking is
needed. Network I/O is kept out of here: each player has an :class:`Outbox` that queues
messages without blocking, and the network layer drains it.
"""

import asyncio
import contextlib
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol

from bol.game.ids import new_id
from bol.game.state import RoundState
from bol.net.protocol import (
    CorrectionMsg,
    EntityState,
    PlayerInfo,
    PlayerJoinedMsg,
    PlayerLeftMsg,
    ServerMessage,
    SnapshotMsg,
    WelcomeMsg,
)
from bol.world.scene import SceneManifest

log = logging.getLogger(__name__)

Clock = Callable[[], float]


class Outbox(Protocol):
    def send(self, msg: ServerMessage) -> None:
        """Queue a message for the player; must never block."""
        ...


class RoomFullError(Exception):
    pass


@dataclass
class Player:
    id: str
    name: str
    outbox: Outbox
    position: tuple[float, float, float]
    rotation: float
    last_move_at: float

    def info(self, host_id: str | None) -> PlayerInfo:
        return PlayerInfo(id=self.id, name=self.name, kind="human", is_host=self.id == host_id)

    def state(self) -> EntityState:
        return EntityState(id=self.id, position=self.position, rotation=self.rotation)


@dataclass
class MovementRules:
    max_speed: float
    tolerance: float
    min_dt: float
    """Smallest time step credited to a move, so bursts of packets after jitter are accepted."""


@dataclass
class Room:
    id: str
    scene: SceneManifest
    rules: MovementRules
    max_humans: int
    tick_hz: int
    clock: Clock = time.monotonic
    state: RoundState = RoundState.LOBBY
    players: dict[str, Player] = field(default_factory=dict[str, Player])
    host_id: str | None = None
    tick: int = 0
    empty_since: float | None = None
    _joins: int = field(default=0, init=False)
    _task: asyncio.Task[None] | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.empty_since = self.clock()

    # ------------------------------------------------------------------ membership

    @property
    def is_full(self) -> bool:
        return len(self.players) >= self.max_humans

    def join(self, name: str, outbox: Outbox) -> Player:
        if self.is_full:
            raise RoomFullError(self.id)
        spawn = self.scene.spawns[self._joins % len(self.scene.spawns)]
        self._joins += 1
        player = Player(
            id=new_id(8),
            name=self._unique_name(name),
            outbox=outbox,
            position=spawn.position,
            rotation=0.0,
            last_move_at=self.clock(),
        )
        self.players[player.id] = player
        self.host_id = self.host_id or player.id
        self.empty_since = None

        outbox.send(
            WelcomeMsg(
                room_id=self.id,
                player_id=player.id,
                tick_hz=self.tick_hz,
                round_state=self.state,
                spawn=player.state(),
                players=[p.info(self.host_id) for p in self.players.values()],
            )
        )
        self._broadcast(PlayerJoinedMsg(player=player.info(self.host_id)), exclude=player.id)
        log.info("room %s: %s joined as %s (%d players)", self.id, name, player.id, len(self))
        return player

    def leave(self, player_id: str) -> None:
        player = self.players.pop(player_id, None)
        if player is None:
            return
        if self.host_id == player_id:
            # Hand the host role to the longest-present player (dicts keep insertion order).
            self.host_id = next(iter(self.players), None)
        if not self.players:
            self.empty_since = self.clock()
        self._broadcast(PlayerLeftMsg(player_id=player_id, new_host_id=self.host_id))
        log.info("room %s: %s left (%d players)", self.id, player_id, len(self))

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
        now = self.clock()
        dt = max(now - player.last_move_at, self.rules.min_dt)
        dx, dz = position[0] - player.position[0], position[2] - player.position[2]
        allowed = self.rules.max_speed * self.rules.tolerance * dt

        reason: Literal["too_fast", "not_walkable"] | None = None
        if math.hypot(dx, dz) > allowed:
            reason = "too_fast"
        elif not self.scene.grid.is_walkable(position[0], position[2]):
            reason = "not_walkable"

        if reason is not None:
            player.outbox.send(
                CorrectionMsg(
                    seq=seq,
                    position=player.position,
                    rotation=player.rotation,
                    reason=reason,
                )
            )
            return False

        # The walking skeleton has flat ground: the server keeps y authoritative.
        player.position = (position[0], player.position[1], position[2])
        player.rotation = rotation
        player.last_move_at = now
        return True

    # ------------------------------------------------------------------ simulation loop

    def step(self) -> None:
        """Advance one tick. Bots and round logic will hook in here in later milestones."""
        self.tick += 1
        if self.players:
            self._broadcast(
                SnapshotMsg(
                    tick=self.tick,
                    server_time=self.clock(),
                    entities=[p.state() for p in self.players.values()],
                )
            )

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name=f"room-{self.id}")

    async def stop(self) -> None:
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
            next_at += period
            delay = next_at - loop.time()
            if delay < 0:  # fell behind (e.g. GC pause): skip ahead instead of bursting
                next_at = loop.time()
                delay = 0
            await asyncio.sleep(delay)

    def _broadcast(self, msg: ServerMessage, exclude: str | None = None) -> None:
        for p in self.players.values():
            if p.id != exclude:
                p.outbox.send(msg)
