"""Fire, water and light: the rules, the goals that go with them, and what bots make of it."""

import random
from typing import Any

import pytest

from bol.bots.counter_goals import assign_counter_goals
from bol.config import REPO_ROOT
from bol.game.goals import Goal, assign_goals, possible_goals
from bol.net.protocol import GoalMsg, InteractionMsg, RoundMsg, WorldMsg
from bol.world.fixtures import BURN_S, Condition
from bol.world.scene import SceneManifest, load_manifest

from .conftest import cabin_scene, camp_scene, tiny_scene
from .test_bots import call
from .test_bots_at_home import Home
from .test_fixtures import Cabin

LIGHT = Goal("action", "fix_fire", "Light the campfire")
FILL = Goal("action", "fix_spring", "Fill the bucket")
LOOK = Goal("action", "fix_strongbox", "See what is in the strongbox")


class Camp(Cabin):
    """Ana stands by the fire, Ben next to her."""

    def __init__(self) -> None:
        super().__init__(camp_scene())
        self.put(self.ana, 1.5, 3.5)
        self.put(self.ben, 2.5, 3.5)

    def carry(self, object_id: str, condition: Condition | None = None) -> None:
        self.room.drop(self.ana.id)
        self.hold(self.ana, object_id)
        self.room.objects[object_id].condition = condition

    @property
    def fire(self) -> str:
        return self.room.fixtures["fix_fire"].status

    def condition(self, object_id: str) -> str | None:
        return self.room.objects[object_id].condition


# ---------------------------------------------------------------------- rules


@pytest.mark.parametrize(
    ("carried", "condition", "burning", "outcome", "burns_after", "condition_after"),
    [
        ("obj_tinder", None, False, "lit", True, None),
        ("obj_tinder", None, True, "already_burning", True, None),
        ("obj_lantern", "lit", False, "lit", True, "lit"),
        ("obj_lantern", "lit", True, "already_burning", True, "lit"),
        ("obj_lantern", None, False, "not_burning", False, None),
        ("obj_lantern", None, True, "lit_carried", True, "lit"),
        ("obj_bucket", "full", True, "put_out", False, None),
        ("obj_bucket", "full", False, "not_burning", False, "full"),
        ("obj_bucket", None, True, "empty", True, None),
        ("obj_mug", None, True, "cannot_use", True, None),
        ("obj_mug", None, False, "cannot_use", False, None),
    ],
)
def test_what_one_does_with_a_fire(
    carried: str,
    condition: Condition | None,
    burning: bool,
    outcome: str,
    burns_after: bool,
    condition_after: str | None,
) -> None:
    c = Camp()
    if burning:
        c.carry("obj_tinder")
        assert c.do("use", "fix_fire") == "lit"
    c.carry(carried, condition)
    assert c.do("use", "fix_fire") == outcome
    assert (c.fire == "burning", c.condition(carried)) == (burns_after, condition_after)
    assert c.statuses()["fix_fire"] == c.fire


def test_bare_hands_and_other_actions_do_nothing() -> None:
    c = Camp()
    assert c.do("use", "fix_fire") == "cannot_use"
    for action in ("open", "close", "put_in"):
        assert c.do(action, "fix_fire") == "unknown_target"
    assert c.fire == "out"


def test_a_fire_goes_out_by_itself() -> None:
    c = Camp()
    c.carry("obj_tinder")
    c.do("use", "fix_fire")
    c.clock.advance(BURN_S - 1)
    assert c.statuses()["fix_fire"] == "burning"
    c.clock.advance(1)
    assert c.statuses()["fix_fire"] == "out"
    assert c.do("use", "fix_fire") == "lit", "and can be lit again"


def test_filling_a_bucket_from_where_the_water_is_in_reach() -> None:
    c = Camp()
    c.carry("obj_bucket")
    assert c.do("use", "fix_spring") == "out_of_range"
    c.put(c.ana, 5.5, 4.5)
    assert c.do("use", "fix_spring") == "filled"
    assert c.out.of_type(InteractionMsg)[-1].object_id == "obj_bucket"
    assert c.do("use", "fix_spring") == "filled", "a full one can be filled again"
    c.carry("obj_mug")
    assert c.do("use", "fix_spring") == "cannot_use"
    assert c.condition("obj_bucket") == "full", "it does not leak"


def test_lighting_the_lantern_where_it_lies() -> None:
    c = Camp()
    c.put(c.ana, 1.5, 1.5)
    assert c.do("use", "obj_lantern") == "cannot_use"
    c.carry("obj_mug")
    assert c.do("use", "obj_lantern") == "cannot_use"
    c.carry("obj_tinder")
    assert c.do("use", "obj_mug") == "cannot_use"
    assert c.do("use", "obj_lantern") == "lit"
    assert c.do("use", "obj_lantern") == "already_burning"
    c.room.objects["obj_lantern"].condition = None
    c.put(c.ana, 8.5, 1.5)
    assert c.do("use", "obj_lantern") == "out_of_range"
    c.hold(c.ben, "obj_lantern")
    c.put(c.ana, 2.5, 2.5)
    assert c.do("use", "obj_lantern") == "out_of_range", "not in somebody's hands"


def test_players_are_told_what_burns_and_what_is_full() -> None:
    c = Camp()
    c.world()

    def told() -> dict[str, str | None]:
        c.world()
        return {o.id: o.condition for o in c.bens.of_type(WorldMsg)[-1].objects}

    assert set(told().values()) == {None}
    c.room.objects["obj_lantern"].condition = "lit"
    assert told()["obj_lantern"] == "lit"
    c.room.start_round(c.ana.id)
    assert set(told().values()) == {None}, "every round starts anew"
    assert c.fire == "out"


def test_the_lantern_stays_lit_until_the_round_ends() -> None:
    c = Camp()
    c.room.start_round(c.ana.id)
    c.carry("obj_lantern", "lit")
    c.carry("obj_bucket", "full")
    c.clock.advance(599)
    c.world()
    assert c.condition("obj_lantern") == "lit"
    c.clock.advance(1)
    c.world()
    told = {o.id: o.condition for o in c.out.of_type(WorldMsg)[-1].objects}
    assert (told["obj_lantern"], told["obj_bucket"]) == (None, "full")


# ---------------------------------------------------------------------- goals


def playing(goal: Goal, camp: Cabin | None = None) -> Cabin:
    c = camp or Camp()
    c.room.start_round(c.ana.id)
    c.room.round.goals = {c.ana.id: goal, c.ben.id: Goal("object", "obj_none", "nothing")}
    c.put(c.ana, 1.5, 3.5)
    return c


@pytest.mark.parametrize(("tool", "lit"), [("obj_tinder", None), ("obj_lantern", "lit")])
def test_lighting_the_fire_is_a_goal(tool: str, lit: Condition | None) -> None:
    c = playing(LIGHT)
    assert c.do("find", "fix_fire") == "nothing", "standing there is not enough"
    c.hold(c.ana, tool)
    c.room.objects[tool].condition = lit
    assert c.do("use", "fix_fire") == "goal_completed"
    assert c.out.of_type(GoalMsg)[-1].reason == "completed"
    assert c.room.fixtures["fix_fire"].status == "burning"


def test_a_fire_somebody_else_lit_does_not_count_nor_last() -> None:
    c = playing(LIGHT)
    c.put(c.ben, 1.5, 5.5)
    c.hold(c.ben, "obj_tinder")
    assert c.do("use", "fix_fire", c.ben) == "lit"
    assert not c.room.round.has_finished(c.ana.id)
    c.hold(c.ana, "obj_tinder")
    assert c.do("use", "fix_fire") == "already_burning"
    c.clock.advance(BURN_S)
    c.world()
    assert c.do("use", "fix_fire") == "goal_completed"


def test_filling_the_bucket_is_a_goal_even_when_it_is_full() -> None:
    c = playing(FILL)
    c.hold(c.ana, "obj_bucket")
    c.room.objects["obj_bucket"].condition = "full"
    c.put(c.ana, 5.5, 4.5)
    assert c.do("use", "fix_spring") == "goal_completed"


@pytest.mark.parametrize("how", ["key", "axe", "found shut", "found open"])
def test_seeing_what_is_in_the_strongbox_is_a_goal(how: str) -> None:
    c = playing(LOOK, Cabin())
    c.put(c.ana, 8.5, 7.5)
    box = c.room.fixtures["fix_strongbox"]
    assert c.do("find", "fix_strongbox") == "nothing", "it is locked"
    if how == "key":
        c.hold(c.ana, "obj_key")
        assert c.do("use", "fix_strongbox") == "goal_completed"
    elif how == "axe":
        c.hold(c.ana, "obj_axe")
        assert c.do("use", "fix_strongbox") == "forcing"
        c.clock.advance(5)
        c.world()
        assert c.out.of_type(InteractionMsg)[-1].outcome == "goal_completed"
    else:
        box.status = "closed" if how == "found shut" else "open"
        action = "open" if how == "found shut" else "find"
        assert c.do(action, "fix_strongbox") == "goal_completed"
    assert box.is_open
    assert c.room.round.has_finished(c.ana.id)


def test_the_podium_knows_what_kind_of_goal_it_was() -> None:
    c = playing(LIGHT)
    c.room.round.names |= {c.ben.id: "Ben"}
    c.hold(c.ana, "obj_tinder")
    c.do("use", "fix_fire")
    assert {s.goal_kind for s in c.out.of_type(RoundMsg)[-1].standings} == {None}
    c.clock.advance(600)
    c.room.step()
    kinds = {s.name: (s.goal, s.goal_kind) for s in c.out.of_type(RoundMsg)[-1].standings}
    assert kinds == {"Ana": ("Light the campfire", "action"), "Ben": ("nothing", "object")}


def test_the_real_scene_has_three_things_to_do_drawn_as_often_as_the_rest() -> None:
    scene = load_manifest(REPO_ROOT / "assets" / "scene.json")
    names = {f"p{n}": f"P{n}" for n in range(5)}
    assert {g.target_id for g in possible_goals("p0", names, scene)["action"]} == {
        "fix_campfire",
        "fix_strongbox",
        "fix_waterfall",
    }
    rng = random.Random(1)
    drawn = [assign_goals(["p0"], names, scene, rng)["p0"].kind for _ in range(2000)]
    assert 0.2 < drawn.count("action") / len(drawn) < 0.3


@pytest.mark.parametrize("container", ["fix_barrel", "fix_cupboard", "fix_strongbox"])
def test_putting_the_tools_away_does_not_spoil_a_goal(container: str) -> None:
    """Bots do that. Every container opens again, and a strongbox once open has no lock."""
    c = Cabin(load_manifest(REPO_ROOT / "assets" / "scene.json"))
    c.room.start_round(c.ana.id)
    c.room.round.goals[c.ana.id] = Goal("action", "fix_campfire", "Light the campfire")
    box = c.room.fixtures[container]
    box.status = "open"
    x, _, z = box.entity.position
    c.put(c.ben, x, z)
    c.hold(c.ben, "obj_tinderbox")
    assert c.do("put_in", container, c.ben) == "put_in"
    assert c.do("close", container, c.ben) == "closed"
    c.put(c.ana, x, z)
    assert c.do("open", container) == "opened"
    assert c.do("take", "obj_tinderbox") == "picked_up"
    c.put(c.ana, 1, 5)
    assert c.do("use", "fix_campfire") == "goal_completed"


def test_a_scene_needs_what_its_fire_and_water_take() -> None:
    scene = camp_scene().model_dump()

    def check(**update: Any) -> None:
        SceneManifest.model_validate(scene | update)

    check()
    with pytest.raises(ValueError, match="tinder"):
        check(objects=[scene["objects"][1]])
    with pytest.raises(ValueError, match="vessel"):
        check(objects=[scene["objects"][0], scene["objects"][1] | {"tool": False}])
    door = {"id": "fix_x", "kind": "door", "position": (4, 0, 4), "cells": [(4, 4)], "task": "Go"}
    with pytest.raises(ValueError, match="nothing to do"):
        SceneManifest.model_validate(tiny_scene().model_dump() | {"fixtures": [door]})


# ---------------------------------------------------------------------- bots


async def camp() -> Home:
    s = Home(1, scene=camp_scene())
    await s.start()
    s.put(s.ana, 9.5, 9.5)
    s.put(s.bot, 1.5, 1.5)
    await s.run(0.3)
    s.llm.requests.clear()
    return s


async def test_a_bot_lights_the_fire_in_one_go() -> None:
    s = await camp()
    assert "the campfire (fix_fire): 3 m away, at the campfire, out. It takes a tinderbox, or" in (
        s.senses.describe()
    )
    said = await s.order(call("pick_up", object_id="obj_tinder"), call("use", target_id="fix_fire"))
    assert "you lit the campfire, and still carry a tinderbox" in said
    assert s.room.fixtures["fix_fire"].status == "burning"
    assert "Your plan failed: the campfire was burning already" in await s.order(
        call("use", target_id="fix_fire")
    )


async def test_a_bot_fetches_water_and_puts_the_fire_out() -> None:
    s = await camp()
    s.room.fixtures["fix_fire"].kindle("tinder", None, s.ana.id, s.clock.now)
    said = await s.order(
        call("pick_up", object_id="obj_bucket"),
        call("use", target_id="fix_spring"),
        call("use", target_id="fix_fire"),
    )
    assert "you filled a bucket at the spring, and carry it full of water" in said
    assert "you put out the campfire, and a bucket you carry is empty now" in said


async def test_bots_do_not_fill_and_light_over_and_over() -> None:
    s = await camp()
    await s.order(call("pick_up", object_id="obj_bucket"))
    offer = "Your bucket can be filled there: call use"
    assert offer in s.senses.describe()
    assert "You filled a bucket" in await s.order(call("use", target_id="fix_spring"))
    assert "You carry a bucket (obj_bucket), full of water." in s.senses.describe()
    assert offer not in s.senses.describe()
    assert "a bucket was full already" in await s.order(call("use", target_id="fix_spring"))

    fire = s.room.fixtures["fix_fire"]
    fire.kindle("tinder", None, s.bot.id, s.clock.now)
    s.put(s.bot, 1.5, 3.5)
    s.room.objects["obj_bucket"].held_by = s.bot.id  # its arms may have got tired
    s.senses.look()
    assert "You carry a bucket (obj_bucket), full" in s.senses.describe()
    assert "puts it out" not in s.senses.describe(), "it has only just lit it"
    fire.kindle("vessel", "full", s.ana.id, s.clock.now)
    fire.kindle("tinder", None, s.ana.id, s.clock.now)
    s.senses.look()
    assert "burning. Your bucket puts it out: call use" in s.senses.describe()
    fire.kindle("vessel", "full", s.bot.id, s.clock.now)
    s.room.drop(s.bot.id)
    s.room.objects["obj_tinder"].held_by = s.bot.id
    s.senses.look()
    assert "at the campfire, out\n" in s.senses.describe(), "it has only just put it out"


async def test_a_bot_lights_the_lantern() -> None:
    s = await camp()
    await s.order(call("pick_up", object_id="obj_tinder"))
    line = "near the campfire, not lit. Your tinderbox lights it: call use"
    assert line in s.senses.describe()
    said = await s.order(call("use", target_id="obj_lantern"))
    assert "You lit a lantern, and still carry a tinderbox" in said
    assert "Your plan failed" in await s.order(call("use", target_id="obj_mug"))
    s.room.objects["obj_lantern"].condition = None
    s.room.fixtures["fix_fire"].kindle("tinder", None, s.ana.id, s.clock.now)
    said = await s.order(
        call("pick_up", object_id="obj_lantern"), call("use", target_id="place_fire")
    )
    assert "you lit a lantern at the campfire" in said, "the place stands for the fire there"


async def test_what_cannot_be_opened_is_refused_at_once() -> None:
    s = await camp()
    s.llm.will(call("open", target_id="fix_fire"))
    s.room.say(s.ana.id, f"open the fire {s.bot.name}", None)
    await s.run(3)
    memory = s.bots[0]._memory.text()  # pyright: ignore[reportPrivateUsage]
    assert "You could not do that: 'fix_fire' is not something you can do that with" in memory


async def test_bots_notice_fire_and_water() -> None:
    s = await camp()
    s.put(s.bot, 4.5, 4.5)
    s.put(s.ana, 1.5, 3.5)
    s.senses.look()

    def use(object_id: str, target: str) -> list[tuple[str, str | None]]:
        s.room.drop(s.ana.id)
        s.room.objects[object_id].held_by = s.ana.id
        s.senses.look()
        s.room.interact(s.ana.id, target, "use")
        return [(n.text, n.fixture_id) for n in s.senses.look()]

    assert use("obj_tinder", "fix_fire") == [("Ana lights the campfire.", "fix_fire")]
    assert use("obj_lantern", "fix_fire") == [("Ana lights a lantern.", None)]
    s.put(s.ana, 5.5, 4.5)
    filled = [("Ana fills a bucket with water.", "fix_spring")]
    assert use("obj_bucket", "fix_spring") == filled
    assert use("obj_bucket", "fix_spring") == filled, "again, though it was full"
    assert s.senses.look() == []
    s.put(s.ana, 1.5, 3.5)
    s.senses.look()
    s.room.interact(s.ana.id, "fix_fire", "use")
    assert [n.text for n in s.senses.look()] == ["Ana puts out the campfire."]
    s.room.fixtures["fix_fire"].kindle("tinder", None, "", s.clock.now)
    assert [n.text for n in s.senses.look()] == ["The campfire starts to burn."]
    s.clock.advance(BURN_S)
    s.room.fixtures["fix_fire"].burn_down(s.clock.now)
    assert [n.text for n in s.senses.look()] == ["The campfire has burnt down and goes out."]


async def test_finding_a_full_bucket_is_not_seeing_it_filled() -> None:
    s = Home(1, scene=cabin_scene())
    await s.start()
    box = s.room.fixtures["fix_chest"]
    box.status = "open"
    for obj in s.room.objects.values():
        if obj.inside == box.id:
            obj.inside = None
    bucket = next(iter(s.room.objects.values()))
    bucket.position, bucket.held_by, bucket.inside = box.entity.position, None, box.id
    bucket.condition, bucket.fills = "full", 2
    x, _, z = box.entity.position
    s.put(s.bot, x, z)
    s.senses.look()
    for remember in (lambda: s.senses.look_inside(box.id), lambda: s.senses.hid(bucket.id)):
        remember()
        assert s.senses.objects[bucket.id].condition == "full"
        assert not [n for n in s.senses.look() if "fills" in n.text]


def test_bots_guard_what_somebody_has_to_do() -> None:
    scene = load_manifest(REPO_ROOT / "assets" / "scene.json")
    names = {f"b{n}": f"B{n}" for n in range(3)}
    for target, tools in {
        "fix_campfire": ["obj_tinderbox", "obj_bucket"],
        "fix_strongbox": ["obj_key", "obj_axe"],
        "fix_waterfall": ["obj_bucket"],
    }.items():
        texts: set[str] = set()
        for goals in ([Goal("action", target, "Do it")], []):
            for seed in range(80):  # guarded for real, then as a decoy
                found = assign_counter_goals(list(names), goals, names, scene, random.Random(seed))
                texts |= {g.text for g in found.values() if g.target_id == target}
                if goals:
                    assert [g.kind for g in found.values()].count("guard_action") >= 1
        assert len(texts) == 1, "and it reads the same"
        assert all(t in next(iter(texts)) for t in [target, *tools])
