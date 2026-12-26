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
    assert not room.apply_move(p.id, (7.5, 0, 1.5), 0, seq=7)
    (corr,) = out.of_type(CorrectionMsg)
    assert (corr.seq, corr.reason, corr.position) == (7, "too_fast", (1.5, 0.0, 1.5))


def test_jitter_bunched_packets_are_accepted(room: Room, clock: FakeClock) -> None:
    p = room.join("Ana", FakeOutbox())
    clock.advance(0.2)
    # Four 0.5 m steps sent over 0.4 s arrive at once after a network stall.
    for seq, x in enumerate((2.0, 2.5, 3.0, 3.5), start=1):
        assert room.apply_move(p.id, (x, 0, 1.5), 0, seq=seq)


def test_burst_cannot_exceed_budget(room: Room) -> None:
    """50 packets at a frozen clock must not buy 50 ticks of movement (review HC01)."""
    out = FakeOutbox()
    p = room.join("Ana", out)
    p.position = (0.25, 0.0, 0.5)
    accepted = 0
    for seq in range(1, 51):  # 50 steps of 0.15 m = 7.5 m, all sent at the same instant
        target = (p.position[0] + 0.15, 0.0, 0.5)
        accepted += room.apply_move(p.id, target, 0, seq=seq)
    assert accepted == 33  # the 1 s burst budget at 5 m/s is 5 m: 33 steps of 0.15 m
    assert out.of_type(CorrectionMsg)


def test_long_silence_does_not_allow_teleport(room: Room, clock: FakeClock) -> None:
    """Idle time is not banked beyond the burst budget (review HS02)."""
    out = FakeOutbox()
    p = room.join("Ana", out)
    clock.advance(10)
    assert not room.apply_move(p.id, (8.5, 0, 1.5), 0, seq=1)  # 7 m > 5 m budget
    assert out.of_type(CorrectionMsg)[0].reason == "too_fast"


def test_stale_seq_is_ignored(room: Room, clock: FakeClock) -> None:
    out = FakeOutbox()
    p = room.join("Ana", out)
    clock.advance(0.5)
    assert room.apply_move(p.id, (2.0, 0, 1.5), 0, seq=5)
    assert not room.apply_move(p.id, (2.5, 0, 1.5), 0, seq=5)
    assert not room.apply_move(p.id, (2.5, 0, 1.5), 0, seq=4)
    assert p.position[0] == 2.0
    assert not out.of_type(CorrectionMsg), "replays are dropped, not corrected"


def test_move_through_hole_is_corrected(room: Room, clock: FakeClock) -> None:
    """Both ends walkable, but the path crosses the hole (review HC03)."""
    out = FakeOutbox()
    p = room.join("Ana", out)
    p.position = (5.5, 0.0, 6.5)
    clock.advance(1.0)
    assert not room.apply_move(p.id, (8.5, 0, 6.5), 0, seq=1)
    assert out.of_type(CorrectionMsg)[0].reason == "not_walkable"


def test_spawn_freed_by_a_leaver_is_reused(room: Room) -> None:
    """A new player never spawns on top of someone (review MC02)."""
    a = room.join("Ana", FakeOutbox())
    b = room.join("Ben", FakeOutbox())
    room.leave(a.id)
    c = room.join("Cy", FakeOutbox())
    assert c.position == a.position
    assert c.position != b.position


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
