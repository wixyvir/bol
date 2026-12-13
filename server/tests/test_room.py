import pytest

from bol.game.room import Room, RoomFullError
from bol.net.protocol import (
    CorrectionMsg,
    PlayerJoinedMsg,
    PlayerLeftMsg,
    SnapshotMsg,
    WelcomeMsg,
)

from .conftest import FakeClock, FakeOutbox


def test_join_welcomes_and_announces(room: Room) -> None:
    a, b = FakeOutbox(), FakeOutbox()
    pa = room.join("Ana", a)
    pb = room.join("Ben", b)

    (welcome_b,) = b.of_type(WelcomeMsg)
    assert welcome_b.player_id == pb.id
    assert [p.name for p in welcome_b.players] == ["Ana", "Ben"]
    assert welcome_b.players[0].is_host
    assert welcome_b.spawn.position != a.of_type(WelcomeMsg)[0].spawn.position
    assert a.of_type(PlayerJoinedMsg)[0].player.id == pb.id
    assert not b.of_type(PlayerJoinedMsg), "a player is not announced to themselves"
    assert room.host_id == pa.id


def test_room_capacity(room: Room) -> None:
    for i in range(room.max_humans):
        room.join(f"p{i}", FakeOutbox())
    with pytest.raises(RoomFullError):
        room.join("late", FakeOutbox())


def test_duplicate_names_get_a_suffix(room: Room) -> None:
    room.join("Mara", FakeOutbox())
    assert room.join("mara", FakeOutbox()).name == "mara 2"


def test_leave_hands_over_host(room: Room, clock: FakeClock) -> None:
    a, b = FakeOutbox(), FakeOutbox()
    pa = room.join("Ana", a)
    pb = room.join("Ben", b)
    room.leave(pa.id)
    assert room.host_id == pb.id
    assert b.of_type(PlayerLeftMsg)[0].new_host_id == pb.id
    assert room.empty_since is None
    room.leave(pb.id)
    assert room.empty_since == clock.now


def test_valid_move_is_accepted(room: Room, clock: FakeClock) -> None:
    out = FakeOutbox()
    p = room.join("Ana", out)
    clock.advance(0.5)  # 5 m/s * 0.5 s = 2.5 m allowed
    assert room.apply_move(p.id, (3.5, 9.0, 1.5), 1.0, seq=1)
    assert p.position == (3.5, 0.0, 1.5), "y stays server-authoritative"
    assert p.rotation == 1.0
    assert not out.of_type(CorrectionMsg)


def test_too_fast_move_is_corrected(room: Room, clock: FakeClock) -> None:
    out = FakeOutbox()
    p = room.join("Ana", out)
    clock.advance(0.1)
    assert not room.apply_move(p.id, (5.5, 0, 1.5), 0, seq=7)
    (corr,) = out.of_type(CorrectionMsg)
    assert (corr.seq, corr.reason, corr.position) == (7, "too_fast", (1.5, 0.0, 1.5))


def test_min_dt_tolerates_packet_bursts(room: Room) -> None:
    p = room.join("Ana", FakeOutbox())
    # Two packets arriving at the same instant still get credit for one tick each.
    assert room.apply_move(p.id, (1.7, 0, 1.5), 0, seq=1)
    assert room.apply_move(p.id, (1.9, 0, 1.5), 0, seq=2)


def test_move_into_hole_is_corrected(room: Room, clock: FakeClock) -> None:
    out = FakeOutbox()
    p = room.join("Ana", out)
    p.position = (5.5, 0.0, 6.5)
    clock.advance(1.0)
    assert not room.apply_move(p.id, (6.5, 0, 6.5), 0, seq=1)
    assert out.of_type(CorrectionMsg)[0].reason == "not_walkable"


def test_step_broadcasts_snapshot(room: Room) -> None:
    a, b = FakeOutbox(), FakeOutbox()
    pa, pb = room.join("Ana", a), room.join("Ben", b)
    room.step()
    snap = b.of_type(SnapshotMsg)[0]
    assert snap.tick == 1
    assert {e.id for e in snap.entities} == {pa.id, pb.id}
