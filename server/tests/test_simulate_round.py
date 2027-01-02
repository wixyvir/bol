"""The stand-in round that measures load."""

import itertools
import math
import sys

import pytest

from bol.config import REPO_ROOT
from bol.game.room import Room

sys.path.insert(0, str(REPO_ROOT / "tools"))

from simulate_round import TICK_HZ, WALK_SPEED, simulate


async def test_the_player_walks_up_to_bots_and_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    way: list[tuple[float, float, float]] = []
    step = Room.step

    def watched(room: Room) -> None:
        way.append(room.humans[0].position)
        step(room)

    monkeypatch.setattr(Room, "step", watched)
    player = await simulate(3, round_s=60)
    assert player.asked in (3, 4), "at 0, 20 and 40 s, and perhaps on the very last tick"
    assert len(player.waits) >= 2
    assert max(math.dist(a, b) for a, b in itertools.pairwise(way)) <= WALK_SPEED / TICK_HZ + 1e-6
    assert len(set(way)) > 20


async def test_a_round_without_bots() -> None:
    player = await simulate(0, round_s=5)
    assert player.asked == player.heard == 0
