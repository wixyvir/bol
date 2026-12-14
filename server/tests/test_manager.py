from bol.config import Settings
from bol.game.manager import RoomManager

from .conftest import FakeClock, FakeOutbox, tiny_scene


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
