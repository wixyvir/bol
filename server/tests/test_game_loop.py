"""The game loop through :class:`Room`: rounds, goals, objects and chat."""

import random

import pytest

from bol.game.goals import Goal
from bol.game.room import GameRules, MovementRules, Player, Room
from bol.game.state import RoundState
from bol.net.protocol import (
    ChatMsg,
    CorrectionMsg,
    ErrorMsg,
    GoalMsg,
    InteractionMsg,
    RoundMsg,
    SnapshotMsg,
)

from .conftest import FakeClock, FakeOutbox, game_scene

LAMP = Goal("object", "obj_lamp", "a lamp")
KEY = Goal("object", "obj_key", "a key")
WELL = Goal("place", "place_well", "the well")


class Table:
    """A room with named players, and helpers to skip the walking."""

    def __init__(self, clock: FakeClock, *names: str) -> None:
        self.clock = clock
        self.room = Room(
            id="testroom",
            scene=game_scene(),
            rules=MovementRules(max_speed=5.0, tolerance=1.0, burst_s=1.0),
            max_humans=5,
            tick_hz=20,
            clock=clock,
            game=GameRules(round_duration_s=600, podium_size=3, interact_range=2, chat_radius=4),
            rng=random.Random(7),
        )
        self.players: dict[str, Player] = {}
        self.out: dict[str, FakeOutbox] = {}
        for name in names:
            self.join(name)

    def join(self, name: str) -> Player:
        self.out[name] = FakeOutbox()
        self.players[name] = self.room.join(name, self.out[name])
        return self.players[name]

    def start(self, **goals: Goal) -> None:
        """Start a round, then fix the goals so tests do not depend on the draw."""
        assert self.room.start_round(self.room.host_id or "")
        self.room.round.goals = {self.players[n].id: g for n, g in goals.items()}

    def put(self, name: str, x: float, z: float) -> None:
        self.players[name].position = (x, 0.0, z)

    def interact(self, name: str, target: str) -> str:
        target_id = self.players[target].id if target in self.players else target
        return self.room.interact(self.players[name].id, target_id)

    def last_round(self, name: str) -> RoundMsg:
        return self.out[name].of_type(RoundMsg)[-1]


# ---------------------------------------------------------------------- starting


def test_only_the_host_starts_and_only_once(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    assert not t.room.start_round(t.players["Ben"].id)
    assert t.out["Ben"].of_type(ErrorMsg)[-1].code == "not_host"
    assert t.room.start_round(t.players["Ana"].id)
    assert not t.room.start_round(t.players["Ana"].id)
    assert t.out["Ana"].of_type(ErrorMsg)[-1].code == "round_running"


def test_start_resets_the_world_and_deals_private_goals(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.put("Ana", 8.5, 1.5)
    assert t.interact("Ana", "obj_lamp") == "picked_up"  # trying things out in the lobby
    t.room.start_round(t.players["Ana"].id)

    assert t.room.objects["obj_lamp"].held_by is None
    assert t.room.objects["obj_lamp"].position == (8.5, 0.0, 2.5)
    spawns = {s.position for s in t.room.scene.spawns}
    assert {p.position for p in t.players.values()} == spawns
    for name in ("Ana", "Ben"):
        assert t.out[name].of_type(CorrectionMsg)[-1].reason == "respawn"
        (goal,) = t.out[name].of_type(GoalMsg)
        assert goal.goal is not None
        assert goal.goal.description == t.room.round.goals[t.players[name].id].description
    msg = t.last_round("Ben")
    assert (msg.state, msg.remaining_s, msg.standings) == (RoundState.PLAYING, 600, [])


def test_moves_in_flight_at_the_start_do_not_count(clock: FakeClock) -> None:
    t = Table(clock, "Ana")
    ana = t.players["Ana"]
    t.start(Ana=LAMP)
    spawn = ana.position
    clock.advance(0.05)
    assert not t.room.apply_move(ana.id, (spawn[0] + 1, 0, spawn[2]), 0, seq=1)
    assert ana.position == spawn


# ---------------------------------------------------------------------- goals


def test_finding_an_object_completes_the_goal(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=LAMP, Ben=KEY)
    clock.advance(42)
    assert t.interact("Ana", "obj_lamp") == "out_of_range"
    t.put("Ana", 8.5, 1.5)
    assert t.interact("Ana", "obj_lamp") == "goal_completed"
    assert t.room.objects["obj_lamp"].held_by == t.players["Ana"].id

    goal = t.out["Ana"].of_type(GoalMsg)[-1]
    assert goal.reason == "completed" and goal.goal and goal.goal.completed
    (standing,) = t.last_round("Ben").standings
    assert (standing.name, standing.rank, standing.time_s) == ("Ana", 1, 42)
    assert standing.goal is None, "goals stay secret until the podium"
    assert t.room.state is RoundState.PLAYING


def test_places_and_players_complete_goals(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben", "Cy")
    t.start(Ana=WELL, Ben=Goal("player", t.players["Cy"].id, "Cy"), Cy=KEY)
    t.put("Ana", 4.5, 8.5)
    t.put("Ben", 1.5, 1.5)
    t.put("Cy", 2.5, 1.5)
    assert t.interact("Ben", "place_well") == "out_of_range"
    assert t.interact("Cy", "Ben") == "nothing", "somebody else's goal is not yours"
    assert t.interact("Ana", "place_well") == "goal_completed"
    assert t.interact("Ana", "place_well") == "nothing", "a goal completes once"
    assert t.interact("Ben", "Cy") == "goal_completed"


def test_a_goal_does_not_complete_outside_a_round(clock: FakeClock) -> None:
    t = Table(clock, "Ana")
    t.put("Ana", 4.5, 8.5)
    assert t.interact("Ana", "place_well") == "nothing"
    assert not t.last_round("Ana").standings


def test_unknown_target(clock: FakeClock) -> None:
    t = Table(clock, "Ana")
    assert t.interact("Ana", "obj_ghost") == "unknown_target"
    assert t.interact("Ana", "Ana") == "unknown_target"


# ---------------------------------------------------------------------- end of round


def test_round_ends_when_every_human_has_finished(clock: FakeClock) -> None:
    t = Table(clock, "Ana")
    t.start(Ana=WELL)
    t.put("Ana", 4.5, 8.5)
    t.interact("Ana", "place_well")
    msg = t.last_round("Ana")
    assert (msg.state, msg.end_reason, msg.remaining_s) == (RoundState.ENDED, "all_finished", None)
    assert msg.standings[0].goal == "the well"


def test_round_ends_with_three_finishers_and_lists_losers(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben", "Cy", "Dee")
    ids = {n: p.id for n, p in t.players.items()}
    t.start(
        Ana=Goal("player", ids["Ben"], "Ben"),
        Ben=Goal("player", ids["Cy"], "Cy"),
        Cy=Goal("player", ids["Ana"], "Ana"),
        Dee=WELL,
    )
    for name in t.players:
        t.put(name, 4.5, 8.5)
    assert t.interact("Cy", "Ana") == "goal_completed"
    assert t.interact("Ana", "Ben") == "goal_completed"
    assert t.interact("Ben", "Cy") == "goal_completed"
    assert t.interact("Dee", "place_well") == "nothing", "too late, the podium is full"
    msg = t.last_round("Dee")
    assert msg.end_reason == "podium_full"
    assert [(s.name, s.rank) for s in msg.standings] == [
        ("Cy", 1),
        ("Ana", 2),
        ("Ben", 3),
        ("Dee", None),
    ]
    assert msg.standings[3].goal == "the well"


def test_round_ends_when_time_is_up(clock: FakeClock) -> None:
    t = Table(clock, "Ana")
    t.start(Ana=WELL)
    t.put("Ana", 4.5, 8.5)
    clock.advance(599)
    t.room.step()
    assert t.room.state is RoundState.PLAYING
    clock.advance(1)
    # Before the next tick: the deadline still wins.
    assert t.interact("Ana", "place_well") == "nothing"
    assert t.last_round("Ana").end_reason == "time_up"


def test_host_can_play_again(clock: FakeClock) -> None:
    t = Table(clock, "Ana")
    t.start(Ana=WELL)
    clock.advance(600)
    t.room.step()
    t.start(Ana=WELL)
    msg = t.last_round("Ana")
    assert (msg.state, msg.standings, msg.end_reason) == (RoundState.PLAYING, [], None)


# ---------------------------------------------------------------------- joining and leaving


def test_losing_your_target_player_deals_a_new_goal(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben", "Cy")
    t.start(Ana=Goal("player", t.players["Cy"].id, "Cy"), Ben=WELL, Cy=KEY)
    t.room.leave(t.players["Cy"].id)
    msg = t.out["Ana"].of_type(GoalMsg)[-1]
    assert msg.reason == "target_left"
    # The well is Ben's and the key was Cy's, who may come back: only the lamp is free.
    assert t.room.round.goals[t.players["Ana"].id] == LAMP


def test_refresh_keeps_the_goal(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=LAMP, Ben=KEY)
    t.room.leave(t.players["Ben"].id)
    ben = t.join("Ben")
    assert t.room.round.goals[ben.id] == KEY
    assert t.last_round("Ben").state is RoundState.PLAYING


def test_a_finisher_who_refreshes_cannot_finish_twice(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=LAMP, Ben=KEY)
    t.put("Ben", 1.5, 7.5)
    assert t.interact("Ben", "obj_key") == "goal_completed"
    t.room.leave(t.players["Ben"].id)
    t.join("Ben")
    goal = t.out["Ben"].of_type(GoalMsg)[-1].goal
    assert goal and goal.completed
    t.put("Ben", 1.5, 7.5)
    assert t.interact("Ben", "obj_key") == "picked_up"
    assert [s.player_id for s in t.last_round("Ben").standings] == [t.players["Ben"].id]


def test_late_joiner_gets_a_goal_or_watches(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=LAMP, Ben=KEY)
    t.join("Cy")
    assert t.room.round.goals[t.players["Cy"].id].target_id not in ("obj_lamp", "obj_key")

    t.room.round.goals = {"x": LAMP, "y": KEY, "z": WELL} | {
        f"g{i}": Goal("player", p.id, p.name) for i, p in enumerate(t.players.values())
    }
    t.join("Dee")
    assert t.out["Dee"].of_type(GoalMsg)[-1].goal is None


def test_round_ends_when_the_last_searcher_leaves(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=WELL, Ben=KEY)
    t.put("Ana", 4.5, 8.5)
    t.interact("Ana", "place_well")
    t.room.leave(t.players["Ben"].id)
    assert t.last_round("Ana").end_reason == "all_finished"


# ---------------------------------------------------------------------- objects


def test_carry_and_drop(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    ana = t.players["Ana"]
    t.put("Ana", 8.5, 1.5)
    t.put("Ben", 8.5, 1.5)
    t.interact("Ana", "obj_lamp")
    assert t.interact("Ben", "obj_lamp") == "already_held"

    t.put("Ana", 3.5, 3.5)
    t.room.step()
    lamp = next(o for o in t.out["Ben"].of_type(SnapshotMsg)[-1].objects if o.id == "obj_lamp")
    assert (lamp.held_by, lamp.position) == (ana.id, ana.position)

    t.room.drop(ana.id)
    assert t.room.objects["obj_lamp"].held_by is None
    assert t.room.objects["obj_lamp"].position == pytest.approx((3.5, 0.0, 4.1))
    t.room.drop(ana.id)  # empty hands: nothing happens


def test_drop_never_lands_off_the_floor(clock: FakeClock) -> None:
    t = Table(clock, "Ana")
    t.put("Ana", 8.5, 1.5)
    t.interact("Ana", "obj_lamp")
    t.put("Ana", 6.5, 5.9)  # facing +Z, the hole starts at z=6
    t.room.drop(t.players["Ana"].id)
    assert t.room.objects["obj_lamp"].position == (6.5, 0.0, 5.9)


def test_picking_up_a_second_object_swaps(clock: FakeClock) -> None:
    t = Table(clock, "Ana")
    t.put("Ana", 8.5, 1.5)
    t.interact("Ana", "obj_lamp")
    t.put("Ana", 1.5, 7.5)
    assert t.interact("Ana", "obj_key") == "picked_up"
    held = t.room.held_object(t.players["Ana"].id)
    assert held is not None and held.id == "obj_key"
    assert t.room.objects["obj_lamp"].held_by is None


def test_hand_over(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=WELL, Ben=LAMP)
    t.put("Ana", 8.5, 1.5)
    t.interact("Ana", "obj_lamp")
    t.put("Ben", 8.5, 2.5)
    assert t.interact("Ana", "Ben") == "gave"
    assert t.room.objects["obj_lamp"].held_by == t.players["Ben"].id
    received = t.out["Ben"].of_type(InteractionMsg)[-1]
    assert (received.outcome, received.object_id) == ("goal_completed", "obj_lamp")


def test_hand_over_needs_free_hands(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.put("Ana", 8.5, 1.5)
    t.interact("Ana", "obj_lamp")
    t.put("Ben", 1.5, 7.5)
    t.interact("Ben", "obj_key")
    t.put("Ben", 8.5, 1.5)
    assert t.interact("Ana", "Ben") == "hands_full"


def test_leaving_drops_what_you_carry(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.put("Ana", 8.5, 1.5)
    t.interact("Ana", "obj_lamp")
    t.put("Ana", 3.5, 3.5)
    t.room.leave(t.players["Ana"].id)
    lamp = t.room.objects["obj_lamp"]
    assert lamp.held_by is None
    assert lamp.position == pytest.approx((3.5, 0.0, 4.1))


# ---------------------------------------------------------------------- chat


def test_chat_only_reaches_players_in_range(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben", "Cy")
    t.put("Ana", 1.5, 1.5)
    t.put("Ben", 5.5, 1.5)  # exactly 4 m away
    t.put("Cy", 5.6, 1.5)
    t.room.say(t.players["Ana"].id, "psst", to=t.players["Ben"].id)
    (heard,) = t.out["Ben"].of_type(ChatMsg)
    assert (heard.speaker_name, heard.text, heard.to) == ("Ana", "psst", t.players["Ben"].id)
    assert t.out["Ana"].of_type(ChatMsg) == [heard], "you see your own message"
    assert not t.out["Cy"].of_type(ChatMsg)

    t.room.say(t.players["Ana"].id, "Cy?", to=t.players["Cy"].id)
    assert t.out["Ben"].of_type(ChatMsg)[-1].to is None, "Cy is out of earshot"


def test_chat_is_rate_limited(clock: FakeClock) -> None:
    t = Table(clock, "Ana")
    ana = t.players["Ana"].id
    clock.advance(60)
    assert [t.room.say(ana, "spam") for _ in range(6)] == [True] * 5 + [False]
    assert t.out["Ana"].of_type(ErrorMsg)[-1].code == "rate_limited"
    clock.advance(1)
    assert t.room.say(ana, "ok")
