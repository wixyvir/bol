import asyncio

import pytest

from bol.game.room import MovementRules, Room, next_deadline

from .conftest import FakeOutbox, tiny_scene


@pytest.mark.parametrize(
    ("previous", "now", "expected"),
    [
        (0.0, 0.01, 0.05),  # on time: next slot on the grid
        (0.0, 0.05, 0.10),  # exactly on the next slot: move past it
        (0.0, 0.13, 0.15),  # 80 ms stall: skip the missed slot, keep the phase
        (1.0, 1.42, 1.45),  # long stall: one tick, not a burst of eight
    ],
)
def test_next_deadline_keeps_phase_and_skips_missed_ticks(
    previous: float, now: float, expected: float
) -> None:
    assert next_deadline(previous, now, 0.05) == pytest.approx(expected)


def _room(tick_hz: int) -> Room:
    return Room(
        id="loop",
        scene=tiny_scene(),
        rules=MovementRules(max_speed=5, tolerance=1, burst_s=1),
        max_humans=2,
        tick_hz=tick_hz,
    )


async def test_loop_ticks_at_its_rate_and_stops_cleanly() -> None:
    room = _room(tick_hz=50)
    room.join("Ana", FakeOutbox())
    room.start()
    await asyncio.sleep(0.3)
    await room.stop()
    assert 10 <= room.tick <= 17  # ~15 expected; loose bounds for busy CI machines
    ticks = room.tick
    await asyncio.sleep(0.05)
    assert room.tick == ticks, "no ticks after stop()"


async def test_loop_survives_a_failing_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    room = _room(tick_hz=50)
    calls = 0
    original = room.step

    def flaky_step() -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("boom")
        original()

    monkeypatch.setattr(room, "step", flaky_step)
    room.start()
    await asyncio.sleep(0.15)
    await room.stop()
    assert calls >= 4, "the loop kept running after the exception"
