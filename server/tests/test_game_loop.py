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
    InteractAction,
    InteractionMsg,
    RoundMsg,
    WorldMsg,
)
from bol.world.scene import SpotEntity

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

    def join(self, name: str, token: str | None = None) -> Player:
        self.out[name] = FakeOutbox()
        self.players[name] = self.room.join(name, self.out[name], token)
        return self.players[name]

    def leave(self, name: str) -> str:
        """Leave, and return the token that lets them come back."""
        player = self.players[name]
        self.room.leave(player.id)
        return player.resume_token

    def start(self, **goals: Goal) -> None:
        """Start a round, then fix the goals so tests do not depend on the draw."""
        assert self.room.start_round(self.room.host_id or "")
        self.room.round.goals = {self.players[n].id: g for n, g in goals.items()}

    def put(self, name: str, x: float, z: float) -> None:
        self.players[name].position = (x, 0.0, z)

    def interact(self, name: str, target: str, action: InteractAction | None = None) -> str:
        """Without an action: the obvious one."""
        target_id = self.players[target].id if target in self.players else target
        if action is None:
            action = "give" if target in self.players else "take"
            action = "find" if target.startswith("place_") else action
        return self.room.interact(self.players[name].id, target_id, action)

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


def test_no_finish_past_the_deadline_even_if_the_round_has_not_ended_yet(clock: FakeClock) -> None:
    """The clock can cross the deadline between two reads (review MC05)."""
    t = Table(clock, "Ana")
    t.start(Ana=WELL)
    ana = t.players["Ana"].id
    assert not t.room.round.try_finish(ana, "place_well", clock.now + 600)
    assert t.room.round.try_finish(ana, "place_well", clock.now + 599.9)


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
    assert msg.reason == "replaced"
    # The well is Ben's and the key was Cy's, who may come back: only the lamp is free.
    assert t.room.round.goals[t.players["Ana"].id] == LAMP


def test_player_goals_are_replaced_below_three_players(clock: FakeClock) -> None:
    """Ana's target Ben stays, but with two left it is no search (review MC03)."""
    t = Table(clock, "Ana", "Ben", "Cy")
    t.start(Ana=Goal("player", t.players["Ben"].id, "Ben"), Ben=WELL, Cy=KEY)
    t.leave("Cy")
    assert t.out["Ana"].of_type(GoalMsg)[-1].reason == "replaced"
    assert t.room.round.goals[t.players["Ana"].id] == LAMP


def test_easy_goal_is_kept_when_nothing_else_is_free(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben", "Cy")
    easy = Goal("player", t.players["Ben"].id, "Ben")
    t.start(Ana=easy, Ben=WELL, Cy=KEY)
    t.room.round.goals["gone"] = LAMP
    t.leave("Cy")
    assert t.room.round.goals[t.players["Ana"].id] == easy


def test_lost_target_with_nothing_left_means_watching(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben", "Cy")
    t.start(Ana=Goal("player", t.players["Cy"].id, "Cy"), Ben=WELL, Cy=KEY)
    t.room.round.goals["gone"] = LAMP
    t.leave("Cy")
    msg = t.out["Ana"].of_type(GoalMsg)[-1]
    assert (msg.reason, msg.goal) == ("replaced", None)


def test_refresh_keeps_identity_and_goal(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=LAMP, Ben=KEY)
    old_id = t.players["Ben"].id
    ben = t.join("Ben", t.leave("Ben"))
    assert ben.id == old_id
    assert t.room.round.goals[ben.id] == KEY
    assert t.last_round("Ben").state is RoundState.PLAYING


def test_a_name_does_not_prove_who_you_are(clock: FakeClock) -> None:
    """Joining as "Ben" must not reveal Ben's goal or take his rank (review HS01)."""
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=LAMP, Ben=KEY)
    t.put("Ben", 1.5, 7.5)
    t.interact("Ben", "obj_key")
    ben_id, token = t.players["Ben"].id, t.leave("Ben")

    impostor = t.join("Ben", "made-up-token")
    assert impostor.id != ben_id
    assert impostor.resume_token not in (token, "made-up-token")
    goal = t.out["Ben"].of_type(GoalMsg)[-1].goal
    assert goal and (goal.description, goal.completed) == ("the well", False)
    assert [s.player_id for s in t.last_round("Ben").standings] == [ben_id]

    assert t.join("Ben", token).id == ben_id
    goal = t.out["Ben"].of_type(GoalMsg)[-1].goal
    assert goal and goal.completed


def test_refresh_before_the_old_connection_is_gone(clock: FakeClock) -> None:
    """The new connection takes over, even in a full room (review HK01)."""
    t = Table(clock, "Ana", "Ben", "Cy", "Dee", "Eve")
    assert t.room.is_full
    t.start(Ana=LAMP, Ben=KEY)
    ben, old = t.players["Ben"], t.out["Ben"]
    t.put("Ben", 1.5, 7.5)
    t.interact("Ben", "obj_key")

    assert t.join("Ben", ben.resume_token) is ben
    assert old.was_replaced
    assert (ben.name, len(t.room)) == ("Ben", 5)
    goal = t.out["Ben"].of_type(GoalMsg)[-1].goal
    assert goal and goal.completed
    held = t.room.held_object(ben.id)
    assert held is not None and held.id == "obj_key"
    assert t.room.apply_move(ben.id, ben.position, 1.0, seq=0), "the move counter restarts"

    t.room.leave(ben.id, old)  # the old socket finally closes
    assert ben.id in t.room.players


def test_tokens_are_forgotten_when_there_is_nothing_to_resume(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    old_id = t.players["Ben"].id
    assert t.join("Ben", t.leave("Ben")).id != old_id


def test_a_finisher_who_refreshes_cannot_finish_twice(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=LAMP, Ben=KEY)
    t.put("Ben", 1.5, 7.5)
    assert t.interact("Ben", "obj_key") == "goal_completed"
    t.join("Ben", t.leave("Ben"))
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


def test_watchers_cannot_sway_the_round(clock: FakeClock) -> None:
    """Without a goal you may look, not touch (review MC04)."""
    t = Table(clock, "Ana", "Ben", "Cy")
    t.start(Ana=LAMP, Ben=KEY)
    t.put("Cy", 8.5, 1.5)
    assert t.interact("Cy", "obj_lamp") == "only_watching"
    assert t.room.objects["obj_lamp"].held_by is None
    t.put("Ana", 8.5, 1.5)
    t.interact("Ana", "obj_lamp")
    assert t.interact("Ana", "Cy") == "only_watching"


def test_refresh_of_the_last_searcher_does_not_end_the_round(clock: FakeClock) -> None:
    """Review HP01."""
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=WELL, Ben=KEY)
    t.put("Ana", 4.5, 8.5)
    t.interact("Ana", "place_well")
    token = t.leave("Ben")
    clock.advance(29)
    t.room.step()
    assert t.room.state is RoundState.PLAYING
    t.join("Ben", token)
    clock.advance(60)
    t.room.step()
    assert t.room.state is RoundState.PLAYING
    assert t.room.round.goals[t.players["Ben"].id] == KEY


def test_round_ends_once_the_last_searcher_is_gone_for_good(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.start(Ana=WELL, Ben=KEY)
    t.put("Ana", 4.5, 8.5)
    t.interact("Ana", "place_well")
    t.leave("Ben")
    clock.advance(30)
    t.room.step()
    msg = t.last_round("Ana")
    assert msg.end_reason == "all_finished"
    # Ben lost, and his goal is revealed like everyone's (review MP01).
    assert [(s.name, s.rank, s.goal) for s in msg.standings] == [
        ("Ana", 1, "the well"),
        ("Ben", None, "a key"),
    ]


def test_round_with_only_watchers_ends(clock: FakeClock) -> None:
    """Otherwise the new host would be stuck until the timer runs out (review MC06)."""
    t = Table(clock, "Ana", "Ben", "Cy")
    t.start(Ana=WELL, Ben=KEY, Cy=LAMP)
    for name in ("Ana", "Ben", "Cy"):
        t.leave(name)
    clock.advance(60)
    t.room.step()
    assert t.room.state is RoundState.PLAYING, "an empty room waits for someone to come back"
    dee = t.join("Dee")
    t.room.step()
    assert t.last_round("Dee").end_reason == "nobody_searching"
    assert t.room.start_round(dee.id)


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
    lamp = next(o for o in t.out["Ben"].of_type(WorldMsg)[-1].objects if o.id == "obj_lamp")
    assert lamp.held_by == ana.id

    t.room.drop(ana.id)
    assert t.room.objects["obj_lamp"].held_by is None
    assert t.room.objects["obj_lamp"].position == pytest.approx((3.5, 0.0, 4.1))
    t.room.drop(ana.id)  # empty hands: nothing happens


def test_everyone_is_told_where_objects_are_and_only_when_it_changes(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    t.room.step()
    told = len(t.out["Ben"].of_type(WorldMsg))
    for _ in range(5):
        t.room.step()
    assert len(t.out["Ben"].of_type(WorldMsg)) == told
    t.put("Ana", 8.5, 1.5)
    t.interact("Ana", "obj_lamp")
    t.room.step()
    assert len(t.out["Ben"].of_type(WorldMsg)) == told + 1
    late = t.join("Cy")
    world = t.out["Cy"].of_type(WorldMsg)[0]
    assert {o.id: o.held_by for o in world.objects}["obj_lamp"] == t.players["Ana"].id
    assert late.id != t.players["Ana"].id


def test_objects_are_dealt_to_other_spots_every_round(clock: FakeClock) -> None:
    t = Table(clock, "Ana", "Ben")
    spots = [SpotEntity(id=f"spot_{n}", position=(n + 0.5, 0, 0.5)) for n in range(8)]
    t.room.scene = t.room.scene.model_copy(update={"spots": spots})
    seen: set[tuple[tuple[float, float, float], ...]] = set()
    for _ in range(10):
        assert t.room.start_round(t.players["Ana"].id)
        where = tuple(o.position for o in t.room.objects.values())
        assert len(set(where)) == len(where), "one object per spot"
        assert set(where) <= {s.position for s in spots}
        seen.add(where)
        clock.advance(t.room.round.duration_s)
        t.room.step()
    assert len(seen) > 3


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
