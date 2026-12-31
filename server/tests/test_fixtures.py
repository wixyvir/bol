"""Doors and containers: the rules, and what players are told about them."""

import random
from typing import Any

import pytest

from bol.config import REPO_ROOT
from bol.game.goals import Goal
from bol.game.room import GameRules, MovementRules, Player, Room
from bol.net.protocol import CorrectionMsg, InteractionMsg, WorldMsg
from bol.world.fixtures import FORCE_S
from bol.world.navigation import Navigator
from bol.world.scene import ObjectEntity, SceneEntity, SceneManifest, WalkGrid, load_manifest

from .conftest import FakeClock, FakeOutbox, cabin_scene


class Cabin:
    """Ana and Ben in the southern room, everything at hand."""

    def __init__(self, scene: SceneManifest | None = None, seed: int = 1) -> None:
        self.clock = FakeClock()
        self.room = Room(
            id="cabin",
            scene=scene or cabin_scene(),
            rules=MovementRules(max_speed=5.0, tolerance=1.0, burst_s=1.0),
            max_humans=5,
            tick_hz=20,
            clock=self.clock,
            game=GameRules(interact_range=2),
            rng=random.Random(seed),
        )
        self.out, self.bens = FakeOutbox(), FakeOutbox()
        self.ana = self.room.join("Ana", self.out)
        self.ben = self.room.join("Ben", self.bens)

    def put(self, player: Player, x: float, z: float) -> None:
        player.position = (x, 0.0, z)

    def hold(self, player: Player, object_id: str) -> None:
        obj = self.room.objects[object_id]
        obj.held_by, obj.inside = player.id, None

    def do(self, action: str, target: str, player: Player | None = None) -> str:
        return self.room.interact((player or self.ana).id, target, action)  # type: ignore[arg-type]

    def fill(self, container: str, object_id: str) -> None:
        for obj in self.room.objects.values():
            if obj.inside == container:
                obj.inside, obj.position = None, (0.5, 0, 0.5)
        obj = self.room.objects[object_id]
        x, _, z = self.room.fixtures[container].entity.position
        obj.inside, obj.position = container, (x, 0.5, z)

    def world(self, out: FakeOutbox | None = None) -> dict[str, tuple[str | None, str | None]]:
        """What a player was last told of objects: who has them, and what they are in."""
        self.clock.advance(0.05)
        for _ in range(4):
            self.room.step()
        last = (out or self.out).of_type(WorldMsg)[-1]
        return {o.id: (o.held_by, o.inside) for o in last.objects}

    def statuses(self) -> dict[str, str]:
        self.world()
        return {f.id: f.status for f in self.out.of_type(WorldMsg)[-1].fixtures}


# ---------------------------------------------------------------------- rules


def test_a_door_opens_and_closes() -> None:
    c = Cabin()
    c.put(c.ana, 4.5, 7.5)
    assert c.statuses()["fix_door"] == "closed"
    assert c.do("close", "fix_door") == "already_closed"
    assert c.do("open", "fix_door") == "opened"
    assert c.statuses()["fix_door"] == "open"
    assert c.do("open", "fix_door") == "already_open", "never closed by mistake"
    assert c.do("close", "fix_door") == "closed"


def test_nobody_walks_or_sees_through_a_closed_door() -> None:
    c = Cabin()
    c.put(c.ana, 4.5, 4.7)
    assert not c.room.apply_move(c.ana.id, (4.5, 0, 6.3), 0, 1)
    assert c.out.of_type(CorrectionMsg)[-1].reason == "not_walkable"
    assert not c.room.apply_move(c.ana.id, (4.5, 0, 5.2), 0, 2), "nor into the doorway"
    assert not c.room.sees(4.5, 4.5, 4.5, 7.5)
    c.do("open", "fix_door")
    assert c.room.sees(4.5, 4.5, 4.5, 7.5)
    assert c.room.apply_move(c.ana.id, (4.5, 0, 6.3), 0, 3)


def test_a_door_does_not_close_on_somebody() -> None:
    c = Cabin()
    c.put(c.ana, 4.5, 7.5)
    c.do("open", "fix_door")
    c.put(c.ben, 4.5, 5.5)
    assert c.do("close", "fix_door") == "doorway_blocked"
    c.put(c.ben, 4.5, 4.5)
    assert c.do("close", "fix_door") == "closed"


@pytest.mark.parametrize("action", ["open", "close", "put_in", "use"])
def test_out_of_reach(action: str) -> None:
    c = Cabin()
    c.put(c.ana, 4.5, 8.5)
    c.hold(c.ana, "obj_key")
    assert c.do(action, "fix_strongbox") == "out_of_range"
    c.put(c.ana, 8.5, 4.5)
    c.room.fixtures["fix_door"].status = "open"
    assert c.do("open", "fix_door") == "out_of_range"


def test_nothing_is_done_through_a_wall() -> None:
    c = Cabin()
    c.put(c.ana, 8.5, 4.5)
    lamp = c.room.objects["obj_lamp"]
    lamp.position, lamp.inside = (8.5, 0, 6.5), None
    assert c.do("take", "obj_lamp") == "out_of_range"
    c.put(c.ben, 8.5, 6.5)
    assert c.do("find", c.ben.id) == "out_of_range"
    c.hold(c.ana, "obj_mug")
    assert c.do("give", c.ben.id) == "out_of_range"
    c.put(c.ben, 8.5, 3.5)
    assert c.do("give", c.ben.id) == "gave"


def test_the_strongbox_takes_a_key() -> None:
    c = Cabin()
    c.put(c.ana, 8.5, 7.5)
    assert c.statuses()["fix_strongbox"] == "locked"
    assert c.do("open", "fix_strongbox") == "locked"
    assert c.do("close", "fix_strongbox") == "already_closed"
    assert c.do("use", "fix_strongbox") == "cannot_use", "with bare hands"
    c.hold(c.ana, "obj_mug")
    assert c.do("use", "fix_strongbox") == "cannot_use"
    c.room.drop(c.ana.id)
    c.hold(c.ana, "obj_key")
    assert c.do("use", "fix_strongbox") == "unlocked"
    assert c.statuses()["fix_strongbox"] == "open"
    assert c.do("use", "fix_strongbox") == "already_open"
    assert c.do("close", "fix_strongbox") == "closed"
    c.room.drop(c.ana.id)
    assert c.do("open", "fix_strongbox") == "opened", "it cannot be locked again"


def test_an_axe_takes_a_while() -> None:
    c = Cabin()
    c.put(c.ana, 8.5, 7.5)
    c.hold(c.ana, "obj_axe")
    assert c.do("use", "fix_strongbox") == "forcing"
    c.clock.advance(FORCE_S - 1)
    assert c.do("use", "fix_strongbox") == "forcing", "asking again does not start over"
    assert c.statuses()["fix_strongbox"] == "locked"
    c.clock.advance(1)
    assert c.statuses()["fix_strongbox"] == "open"
    assert c.out.of_type(InteractionMsg)[-1].outcome == "forced"


@pytest.mark.parametrize("how", ["walks off", "drops it", "somebody is faster", "leaves"])
def test_forcing_is_interrupted(how: str) -> None:
    c = Cabin()
    c.put(c.ana, 8.5, 7.5)
    c.put(c.ben, 7.5, 7.5)
    c.hold(c.ana, "obj_axe")
    c.do("use", "fix_strongbox")
    c.world()
    if how == "walks off":
        c.put(c.ana, 4.5, 7.5)
    elif how == "drops it":
        c.room.drop(c.ana.id)
    elif how == "leaves":
        c.room.leave(c.ana.id)
    else:
        c.hold(c.ben, "obj_key")
        assert c.do("use", "fix_strongbox", c.ben) == "unlocked"
    c.world()
    assert not c.room.is_forcing(c.ana.id)
    told = c.out.of_type(InteractionMsg)[-1].outcome == "interrupted"
    assert told == (how in ("walks off", "drops it"))
    c.clock.advance(FORCE_S)
    c.world()
    assert (c.room.fixtures["fix_strongbox"].is_open) == (how == "somebody is faster")


def test_putting_away_and_taking_out() -> None:
    c = Cabin()
    c.put(c.ana, 1.5, 7.5)
    c.fill("fix_cupboard", "obj_book")
    c.hold(c.ana, "obj_mug")
    assert c.do("put_in", "fix_cupboard") == "not_open"
    c.do("open", "fix_cupboard")
    assert c.do("put_in", "fix_cupboard") == "put_in"
    assert c.room.content_of("fix_cupboard") is c.room.objects["obj_mug"]
    assert c.room.objects["obj_book"].held_by == c.ana.id, "one goes in, the other comes out"
    c.room.drop(c.ana.id)
    assert c.do("put_in", "fix_cupboard") == "nothing"
    assert c.do("take", "obj_mug") == "picked_up"
    assert c.room.content_of("fix_cupboard") is None
    c.put(c.ana, 4.5, 7.5)
    c.room.fixtures["fix_door"].status = "open"
    assert c.do("put_in", "fix_door") == "cannot_use"


@pytest.mark.parametrize("action", ["take", "put_in"])
def test_a_goal_in_a_container_completes_when_it_is_taken_out(action: str) -> None:
    c = Cabin()
    c.room.start_round(c.ana.id)
    c.room.round.goals = {
        c.ana.id: Goal("object", "obj_book", "a book"),
        c.ben.id: Goal("object", "obj_owl", "an owl"),
    }
    c.fill("fix_cupboard", "obj_book")
    c.put(c.ana, 1.5, 7.5)
    c.do("open", "fix_cupboard")
    if action == "put_in":
        c.hold(c.ana, "obj_mug")
    target = "obj_book" if action == "take" else "fix_cupboard"
    assert c.do(action, target) == "goal_completed"
    assert c.out.of_type(InteractionMsg)[-1].object_id == "obj_book"


@pytest.mark.parametrize(
    ("action", "target"),
    [("open", "obj_mug"), ("take", "fix_door"), ("give", "fix_door"), ("open", "fix_none")],
)
def test_actions_that_make_no_sense(action: str, target: str) -> None:
    c = Cabin()
    c.put(c.ana, 4.5, 7.5)
    assert c.do(action, target) == "unknown_target"


# ---------------------------------------------------------------------- what players are told


def test_nobody_is_told_what_is_in_a_closed_container() -> None:
    c = Cabin()
    c.fill("fix_cupboard", "obj_book")
    c.put(c.ana, 1.5, 7.5)
    assert "obj_book" not in c.world()
    assert c.do("take", "obj_book") == "out_of_range", "nor given away by trying"
    c.do("open", "fix_cupboard")
    assert c.world()["obj_book"] == (None, "fix_cupboard")
    c.do("close", "fix_cupboard")
    assert "obj_book" not in c.world(), "a client could not tell when it is taken out"


def test_players_only_know_of_what_they_see_or_have_seen() -> None:
    c = Cabin()
    c.put(c.ana, 1.5, 7.5)
    c.put(c.ben, 1.5, 3.5)
    mug = c.room.objects["obj_mug"]
    mug.position, mug.inside = (2.5, 0, 7.5), None
    assert "obj_mug" in c.world()
    assert "obj_mug" not in c.world(c.bens), "behind the wall"
    c.put(c.ana, 1.5, 3.5)
    assert "obj_mug" in c.world(), "where it was last seen"
    c.hold(c.ben, "obj_mug")
    assert c.world()["obj_mug"] == (c.ben.id, None)
    c.put(c.ben, 1.5, 7.5)
    c.room.drop(c.ben.id)
    assert "obj_mug" not in c.world(), "whoever is out of sight may have put it down"
    c.put(c.ben, 1.5, 3.5)
    assert "obj_mug" not in c.world(), "Ben does not have it anymore"


def test_trying_to_take_something_does_not_tell_that_it_is_carried() -> None:
    c = Cabin()
    c.put(c.ana, 1.5, 3.5)
    c.put(c.ben, 1.5, 7.5)
    c.hold(c.ben, "obj_mug")
    assert c.do("take", "obj_mug") == "out_of_range", "the same as for what lies out of sight"
    c.put(c.ben, 1.5, 2.5)
    assert c.do("take", "obj_mug") == "already_held"


@pytest.mark.parametrize(("away", "told"), [(29, True), (30, True), (31, False)])
def test_players_are_told_of_objects_up_to_30_m_away(away: float, told: bool) -> None:
    field = WalkGrid(origin=(0, 0), cell_size=1, width=40, height=1, rows=["#" * 40])
    c = Cabin(
        SceneManifest(
            name="field",
            grid=field,
            sight=field,
            spawns=[SceneEntity(id="spawn", position=(1.5, 0, 0.5))],
            objects=[ObjectEntity(id="obj_mug", position=(1.5 + away, 0, 0.5))],
        )
    )
    c.put(c.ana, 1.5, 0.5)
    assert ("obj_mug" in c.world()) == told
    c.put(c.ben, 1.5 + away, 0.5)
    c.hold(c.ben, "obj_mug")
    assert ("obj_mug" in c.world()) == told, "nor of what is carried there"


def test_what_is_gone_from_where_it_was_seen_disappears() -> None:
    c = Cabin()
    c.put(c.ana, 1.5, 7.5)
    mug = c.room.objects["obj_mug"]
    mug.position, mug.inside = (2.5, 0, 7.5), None
    c.world()
    c.put(c.ana, 1.5, 3.5)
    mug.position = (7.5, 0, 7.5)
    c.put(c.ana, 0.5, 6.5)
    c.room.scene = c.room.scene.model_copy(  # a wall between the two halves of the room
        update={
            "sight": c.room.scene.grid.with_rows(["#####.####"] * 11),
        }
    )
    assert "obj_mug" not in c.world()


def test_a_refresh_does_not_make_a_player_forget() -> None:
    c = Cabin()
    c.room.start_round(c.ana.id)
    mug = c.room.objects["obj_mug"]
    mug.position, mug.inside = (2.5, 0, 7.5), None
    c.put(c.ben, 1.5, 7.5)
    assert "obj_mug" in c.world(c.bens)
    c.room.leave(c.ben.id)
    again = FakeOutbox()
    c.ben = c.room.join("Ben", again, c.ben.resume_token)
    c.put(c.ben, 1.5, 3.5)
    assert "obj_mug" in c.world(again)


def test_the_world_is_only_sent_when_it_changes() -> None:
    c = Cabin()
    c.world()
    before = len(c.out.of_type(WorldMsg))
    c.world()
    assert len(c.out.of_type(WorldMsg)) == before


# ---------------------------------------------------------------------- a round


def test_every_round_starts_fair() -> None:
    """The strongbox holds something, never a tool; one container is empty; and there is a way
    to everything that somebody may have to find."""
    scene = load_manifest(REPO_ROOT / "assets" / "scene.json")
    room = Cabin(scene).room
    tools = {o.id for o in scene.objects if o.tool}
    assert tools == {"obj_key", "obj_axe", "obj_tinderbox", "obj_bucket"}
    in_strongbox: set[str] = set()
    for _ in range(1000):
        room._reset_world()  # pyright: ignore[reportPrivateUsage]
        inside = {o.inside: o.id for o in room.objects.values() if o.inside}
        assert len(inside) == 3 and "fix_strongbox" in inside
        assert inside["fix_strongbox"] not in tools
        in_strongbox.add(inside["fix_strongbox"])
        lying = [o.position for o in room.objects.values() if not o.inside]
        assert len(set(lying)) == 9
        assert {f.status for f in room.fixtures.values()} == {"closed", "locked", "out", "flowing"}
    assert len(in_strongbox) == 8, "everything else is there sometimes"


def test_every_goal_of_every_round_can_be_completed() -> None:
    """Somebody walks to everything there is, by a way that exists, and finds it."""
    scene = load_manifest(REPO_ROOT / "assets" / "scene.json")
    c = Cabin(scene)
    c.room.start_round(c.ana.id)
    navigator, start = Navigator(scene), scene.spawns[0].position
    standing: dict[tuple[float, float, float], tuple[float, float]] = {}

    def walk_to(goal: tuple[float, float, float], within: float = 1.4) -> None:
        if goal not in standing:
            path = navigator.find_path((start[0], start[2]), (goal[0], goal[2]), within)
            assert path, f"no way to {goal}"
            standing[goal] = path[-1]
        c.put(c.ana, *standing[goal])

    def find(kind: Any, target: str, action: str) -> None:
        c.room.round.finishers.clear()
        c.room.round.set_goal(c.ana.id, "Ana", Goal(kind, target, target))
        assert c.do(action, target) == "goal_completed", target

    for _ in range(1000):
        c.room._reset_world()  # pyright: ignore[reportPrivateUsage]
        # The tools first: one of them opens the strongbox.
        for obj in sorted(c.room.objects.values(), key=lambda o: o.id != "obj_key"):
            if obj.inside:
                box = c.room.fixtures[obj.inside]
                walk_to(box.entity.position)
                if box.status == "locked":
                    c.hold(c.ana, "obj_key")  # found before, in this very loop
                    assert c.do("use", box.id) == "unlocked"
                assert c.do("open", box.id) in ("opened", "already_open")
            walk_to(obj.position)
            find("object", obj.id, "take")
            obj.held_by = None
        for tool, target in {
            "obj_key": "fix_strongbox",
            "obj_tinderbox": "fix_campfire",
            "obj_bucket": "fix_waterfall",
        }.items():
            fixture = c.room.fixtures[target]
            if target == "fix_strongbox":
                fixture.status = "locked"
            walk_to(fixture.entity.position, max((fixture.entity.radius or 0) - 0.5, 1.4))
            c.hold(c.ana, tool)
            find("action", target, "use")
            c.room.objects[tool].held_by = None
    for place in scene.places:
        walk_to(place.position, max(place.radius - 0.5, 1.4))
        find("place", place.id, "find")


def test_a_round_puts_everything_back() -> None:
    c = Cabin()
    c.put(c.ana, 8.5, 7.5)
    c.hold(c.ana, "obj_axe")
    c.do("use", "fix_strongbox")
    c.room.fixtures["fix_door"].status = "open"
    c.room.start_round(c.ana.id)
    assert not c.room.is_forcing(c.ana.id)
    assert set(c.statuses().values()) == {"closed", "locked"}


# ---------------------------------------------------------------------- the scene


def test_a_scene_with_broken_fixtures_is_refused() -> None:
    scene = cabin_scene()

    def check(**update: Any) -> None:
        SceneManifest.model_validate(scene.model_dump() | update)

    check()
    fixtures: list[dict[str, Any]] = [f.model_dump() for f in scene.fixtures]
    with pytest.raises(ValueError, match="no lock"):
        check(fixtures=[fixtures[0] | {"key": "obj_key"}, *fixtures[1:]])
    with pytest.raises(ValueError, match="blocks cells"):
        check(fixtures=[fixtures[0] | {"cells": []}, *fixtures[1:]])
    with pytest.raises(ValueError, match="no tool"):
        check(fixtures=[*fixtures[:3], fixtures[3] | {"key": "obj_mug"}])
    with pytest.raises(ValueError, match="exactly one spot"):
        check(spots=[s.model_dump() for s in scene.open_spots])


def test_a_scene_has_room_for_every_deal() -> None:
    """Six objects: one goes in the strongbox, one in the cupboard or the chest, four elsewhere."""
    scene = cabin_scene()
    inside = [s for s in scene.spots if s.inside]

    def deal(**update: Any) -> None:
        checked = SceneManifest.model_validate(scene.model_copy(update=update).model_dump())
        for seed in range(20):
            room = Cabin(checked, seed).room
            assert len(room.objects) == len(checked.objects)
            assert room.content_of("fix_strongbox") is not None

    deal(spots=[*scene.open_spots[:4], *inside])
    with pytest.raises(ValueError, match="fewer spots"):
        deal(spots=[*scene.open_spots[:3], *inside])
    tools = [o for o in scene.objects if o.tool]
    deal(objects=[*tools, scene.objects[2]])
    with pytest.raises(ValueError, match="no tools"):
        deal(objects=tools)
