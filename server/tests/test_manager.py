import pytest

from bol.config import Settings
from bol.game.manager import RoomManager
from bol.game.room import GameRules
from bol.net.protocol import RoundMsg, WelcomeMsg

from .conftest import FakeClock, FakeOutbox, game_scene, tiny_scene


async def test_reaps_only_rooms_empty_past_ttl(clock: FakeClock) -> None:
    rooms = RoomManager(Settings(empty_room_ttl_s=60), tiny_scene(), clock=clock)
    idle, busy = rooms.create(), rooms.create()
    player = busy.join("Ana", FakeOutbox())

    clock.advance(61)
    await rooms.reap()
    assert rooms.get(idle.id) is None
    assert rooms.get(busy.id) is busy

    busy.leave(player.id)
    clock.advance(30)
    await rooms.reap()
    assert rooms.get(busy.id) is busy, "a refresh shortly after leaving keeps the room"
    await rooms.shutdown()


async def test_game_settings_reach_the_room(
    monkeypatch: pytest.MonkeyPatch, clock: FakeClock
) -> None:
    """From ``BOL_*`` variables to what players are told (review MT01)."""
    for name, value in {
        "ROUND_DURATION_S": "120",
        "PODIUM_SIZE": "2",
        "REJOIN_GRACE_S": "5",
        "INTERACT_RANGE": "3.5",
        "CHAT_RADIUS": "4",
    }.items():
        monkeypatch.setenv(f"BOL_{name}", value)
    rooms = RoomManager(Settings(), game_scene(), clock=clock)
    room = rooms.create()
    assert room.game == GameRules(
        round_duration_s=120, podium_size=2, rejoin_grace_s=5, interact_range=3.5, chat_radius=4
    )
    out = FakeOutbox()
    room.start_round(room.join("Ana", out).id)
    (welcome,) = out.of_type(WelcomeMsg)
    assert (welcome.interact_range, welcome.chat_radius) == (3.5, 4)
    started = out.of_type(RoundMsg)[-1]
    assert (started.remaining_s, started.podium_size) == (120, 2)
    assert room.round.rejoin_grace_s == 5
    await rooms.shutdown()
