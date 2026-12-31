"""Play a 10 minute round in fast forward, bots driven by the stand-in model, and report load.

One player walks up to a bot and says something every 20 seconds. The numbers show how often bots
ask the model and how long ticks take, not how well they play::

    uv run --project server python tools/simulate_round.py 3 10    # with 3, then with 10 bots
"""

from __future__ import annotations

import asyncio
import json
import random
import sys
import time
from collections import Counter

from fake_llm import decide, invent

from bol.bots.crew import BotService
from bol.config import REPO_ROOT
from bol.game.room import GameRules, MovementRules, Room
from bol.game.settings import GameSettings
from bol.llm.client import LLMReply, LLMRequest, ToolCall
from bol.llm.scheduler import LLMScheduler
from bol.net.protocol import ChatMsg, ServerMessage, WelcomeMsg
from bol.world.scene import load_manifest

TICK_HZ = 20
ROUND_S = 600
LATENCY_S = 2.0


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


class InstantLLM:
    """Answers after ``LATENCY_S`` of simulated time."""

    def __init__(self, clock: Clock, rng: random.Random) -> None:
        self._clock, self._rng = clock, rng
        self.triggers: Counter[str] = Counter()

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.triggers[request.tags["trigger"]] += 1
        ready = self._clock() + LATENCY_S
        while self._clock() < ready:  # noqa: ASYNC110 (simulated time has no events)
            await asyncio.sleep(0)
        if not request.tools:
            return LLMReply(text="You remember very little of it.")
        answer = invent if request.tags["trigger"] == "casting" else decide
        calls = answer(request.user, self._rng)
        return LLMReply(tool_calls=tuple(ToolCall(n, json.dumps(a)) for n, a in calls))

    async def aclose(self) -> None: ...


class Player:
    """Counts what a player hears, and how long bots take to answer."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self.heard = 0
        self.asked_at: float | None = None
        self.waits: list[float] = []

    def send(self, msg: ServerMessage) -> None:
        if isinstance(msg, WelcomeMsg):
            self.id = msg.player_id
        if not isinstance(msg, ChatMsg) or msg.speaker_id == self.id:
            return
        self.heard += 1
        if msg.to == self.id and self.asked_at is not None:
            self.waits.append(self._clock() - self.asked_at)
            self.asked_at = None

    def replaced(self) -> None: ...


async def simulate(bots: int) -> None:
    clock, rng = Clock(), random.Random(bots)
    llm = InstantLLM(clock, rng)
    scene = load_manifest(REPO_ROOT / "assets" / "scene.json")
    room = Room(
        id="simulated",
        scene=scene,
        rules=MovementRules(max_speed=6.0, tolerance=1.5, burst_s=0.25),
        max_humans=5,
        tick_hz=TICK_HZ,
        clock=clock,
        game=GameRules(round_duration_s=ROUND_S),
        rng=rng,
        settings=GameSettings(bot_count=bots),
    )
    BotService(LLMScheduler(llm, 5, 30), scene, scene.name).attach(room)
    ana = Player(clock)
    player = room.join("Ana", ana)
    room.start_round(player.id)
    while not room.round.playing:
        clock.now += 1 / TICK_HZ
        await asyncio.sleep(0)
    ticks: list[float] = []
    while room.round.playing:
        if len(ticks) % (20 * TICK_HZ) == 0:
            # Next to one of them: from the middle of the map, few would hear a thing.
            player.position = rng.choice(
                [p for p in room.players.values() if p.kind == "bot"]
            ).position
            ana.asked_at = clock()
            room.say(player.id, "Hello, what do you know?")
        clock.now += 1 / TICK_HZ
        started = time.perf_counter()
        room.step()
        ticks.append(time.perf_counter() - started)
        for _ in range(8):  # let thoughts run
            await asyncio.sleep(0)
    ticks.sort()
    calls = sum(llm.triggers.values())
    print(
        f"{bots} bots: {calls * 60 / ROUND_S:.0f} calls a minute {dict(llm.triggers)}, "
        f"{ana.heard * 60 / ROUND_S:.1f} lines heard a minute, answers after "
        f"{sum(ana.waits) / max(len(ana.waits), 1):.1f} s ({len(ana.waits)} of {ROUND_S // 20}), "
        f"tick {sum(ticks) / len(ticks) * 1000:.2f} ms on average, "
        f"{ticks[int(len(ticks) * 0.99)] * 1000:.1f} ms at the 99th percentile, "
        f"{ticks[-1] * 1000:.0f} ms at worst"
    )


if __name__ == "__main__":
    for count in sys.argv[1:] or ["3", "10"]:
        asyncio.run(simulate(int(count)))
