"""Bots and the things of the place: doors, containers, locks, and hiding something."""

import random
from unittest.mock import Mock

import pytest

from bol.bots.body import Hide
from bol.bots.bot import Urgency
from bol.bots.senses import Senses
from bol.game.room import WorldObject
from bol.llm.client import LLMRequest, ToolCall
from bol.world.fixtures import FORCE_S

from .conftest import cabin_scene
from .test_bots import Stage, call


class Home(Stage):
    """Ana far away in the southern room; the bot in the northern one."""

    async def settle(self) -> None:
        await self.start()
        self.put(self.ana, 5.5, 9.5)
        self.put(self.bot, 4.5, 2.5)
        await self.run(0.3)
        self.llm.requests.clear()

    @property
    def senses(self) -> Senses:
        return self.bots[0]._senses  # pyright: ignore[reportPrivateUsage]

    def fill(self, container: str, object_id: str) -> None:
        """Put one object in there, and everything else on the floor in the north."""
        for n, obj in enumerate(self.room.objects.values()):
            obj.inside, obj.held_by, obj.position = None, None, (n + 0.5, 0, 0.5)
        obj = self.room.objects[object_id]
        spot = next(s for s in self.room.scene.spots if s.inside == container)
        obj.inside, obj.position = container, spot.position
        self.senses.look_around()

    async def order(self, *calls: ToolCall) -> str:
        """Have the bot do something, and return what it learns about how that went."""

        def ended() -> list[LLMRequest]:
            return [r for r in self.llm.requests if r.tags["trigger"] == "plan_ended"]

        self.llm.requests.clear()
        self.llm.will(*calls)
        bot = self.bots[0]
        bot._notice(Urgency.ADDRESSED, "Do it.")  # pyright: ignore[reportPrivateUsage]
        await self.run(40, until=lambda: bool(ended()))
        return ended()[0].user.split("# What just happened")[1]

    @property
    def carried(self) -> WorldObject | None:
        return self.room.held_object(self.bot.id)


def home(bots: int = 1) -> Home:
    return Home(bots, scene=cabin_scene())


async def test_a_closed_door_on_the_way_is_opened_in_passing() -> None:
    s = home()
    await s.settle()
    crossed: list[bool] = []
    said = await s.order(call("move_to", target_id="fix_cupboard"))
    crossed.append(s.room.fixtures["fix_door"].is_open)
    assert crossed == [True]
    assert s.bot.position[2] > 6 and "you reached the cupboard" in said.lower()


async def test_a_bot_stops_at_a_door_that_does_not_open(monkeypatch: pytest.MonkeyPatch) -> None:
    s = home()
    await s.settle()
    monkeypatch.setattr(s.room, "interact", Mock(return_value="out_of_range"))
    answer = await s.order(call("move_to", target_id="fix_cupboard"))
    assert "Your plan failed" in answer
    assert s.bot.position[2] < 5, "still in its own room"


async def test_nobody_ever_walks_through_a_closed_door() -> None:
    s = home(bots=3)
    await s.settle()
    rng = random.Random(5)
    door = s.room.fixtures["fix_door"]
    for _ in range(3000):
        before = {b.player.id: b.player.position for b in s.bots}
        if rng.random() < 0.02 and not s.room._in_the_way(door):  # pyright: ignore[reportPrivateUsage]
            door.status = "closed"
        for b in s.bots:
            body = b._body  # pyright: ignore[reportPrivateUsage]
            if not body.busy:
                body.do([Hide()] if rng.random() < 0.5 else [])
        await s.run(0.05)
        for b in s.bots:
            (x0, _, z0), (x1, _, z1) = before[b.player.id], b.player.position
            assert door.is_open or s.room.can_walk(x0, z0, x1, z1)


async def test_bots_know_what_they_put_away_and_find_it_again() -> None:
    s = home()
    await s.settle()
    s.fill("fix_chest", "obj_book")
    said = await s.order(
        call("pick_up", object_id="obj_owl"), call("put_in", container_id="fix_cupboard")
    )
    assert "you put an owl in the cupboard" in said
    assert s.room.objects["obj_owl"].inside == "fix_cupboard"
    assert "an owl (obj_owl): in the cupboard, where you hid it" in s.senses.describe()
    said = await s.order(call("close", target_id="fix_cupboard"))
    assert "you closed the cupboard" in said.lower()
    assert "closed, an owl inside" in s.senses.describe()
    said = await s.order(call("pick_up", object_id="an owl"))
    assert "you picked up an owl" in said.lower(), "it opens the cupboard for that"
    assert s.carried is s.room.objects["obj_owl"]


async def test_a_full_container_takes_nothing_more_from_a_bot() -> None:
    s = home()
    await s.settle()
    s.fill("fix_cupboard", "obj_book")
    said = await s.order(
        call("pick_up", object_id="obj_owl"), call("put_in", container_id="fix_cupboard")
    )
    assert "the cupboard is full, with a book inside: you still carry an owl" in said
    assert s.carried is s.room.objects["obj_owl"]
    assert s.room.objects["obj_book"].inside == "fix_cupboard"


async def test_opening_tells_what_is_inside() -> None:
    s = home()
    await s.settle()
    s.fill("fix_chest", "obj_book")
    assert "a book" not in s.senses.describe(), "not even that it exists"
    assert "the chest (fix_chest): 4 m away, in the open, closed, you do not" in s.senses.describe()
    assert "You opened the chest, with a book inside." in await s.order(
        call("open", target_id="fix_chest")
    )
    assert "open, a book inside" in s.senses.describe()
    assert "You opened the cupboard, but empty." in await s.order(
        call("open", target_id="fix_cupboard")
    )


async def test_locks_are_explained() -> None:
    s = home()
    await s.settle()
    s.fill("fix_strongbox", "obj_book")
    said = await s.order(call("open", target_id="fix_strongbox"))
    assert "Your plan failed: the strongbox is locked: it takes a key, or an axe." in said
    assert "locked, you do not know what is inside. It takes a key, or an axe" in (
        s.senses.describe()
    )
    said = await s.order(call("use", target_id="fix_strongbox"))
    assert "you had nothing in your hands to use on the strongbox" in said
    said = await s.order(
        call("pick_up", object_id="obj_mug"), call("use", target_id="fix_strongbox")
    )
    assert "a mug is of no use on the strongbox" in said


async def test_a_bot_unlocks_with_the_key() -> None:
    s = home()
    await s.settle()
    s.fill("fix_strongbox", "obj_book")
    said = await s.order(call("pick_up", object_id="obj_key"))
    assert "locked, you do not know what is inside. Your key opens it: call use" in (
        s.senses.describe()
    )
    said = await s.order(call("open", target_id="fix_strongbox"))
    assert "You unlocked the strongbox, with a book inside." in said


async def test_a_bot_breaks_the_lock_with_the_axe() -> None:
    s = home()
    await s.settle()
    s.fill("fix_strongbox", "obj_book")
    await s.order(call("pick_up", object_id="obj_axe"))
    began = s.clock.now
    said = await s.order(call("use", target_id="fix_strongbox"))
    assert "You broke the strongbox open, with a book inside." in said
    assert s.clock.now - began >= FORCE_S


async def test_hiding_something_takes_one_order() -> None:
    s = home()
    await s.settle()
    s.fill("fix_chest", "obj_book")
    said = await s.order(
        call("pick_up", object_id="obj_owl"), call("move_to", target_id="hiding_spot")
    )
    assert "you hid an owl in your quiet spot" in said
    assert s.carried is None
    assert "where you hid it" in s.senses.describe()


async def test_arms_do_not_get_tired_on_the_way() -> None:
    s = home()
    await s.settle()
    s.room.objects["obj_owl"].held_by = s.bot.id
    body = s.bots[0]._body  # pyright: ignore[reportPrivateUsage]
    limit = body._carry_limit_s  # pyright: ignore[reportPrivateUsage]
    body.do([Hide()])
    body.attend(s.ana.id, s.clock.now + 1000)  # held up on the way
    s.senses.look()
    await s.run(limit * 2)
    assert s.carried is not None
    await s.run(limit * 1.2)
    assert s.carried is None, "but nobody keeps a thing forever"


async def test_bots_notice_what_others_do_with_things() -> None:
    s = home()
    await s.settle()
    s.fill("fix_cupboard", "obj_book")
    s.put(s.bot, 6.5, 8.5)
    s.put(s.ana, 1.5, 7.5)
    s.room.objects["obj_mug"].held_by = s.ana.id
    s.senses.look()

    s.room.interact(s.ana.id, "fix_cupboard", "open")
    assert [n.text for n in s.senses.look()] == ["Ana opens the cupboard."]
    assert "open, too far to see what is inside" in s.senses.describe()
    s.room.interact(s.ana.id, "fix_cupboard", "put_in")
    seen = s.senses.look()
    assert ["Ana puts a mug in the cupboard.", "obj_mug"] in [[n.text, n.object_id] for n in seen]
    s.room.interact(s.ana.id, "fix_cupboard", "close")
    assert [n.object_id for n in s.senses.look()] == ["obj_mug"], "it knows what this is about"
    assert "closed, a mug inside" in s.senses.describe()

    s.put(s.ana, 4.5, 4.5)
    s.put(s.bot, 4.5, 8.5)
    s.senses.look()
    s.room.interact(s.ana.id, "fix_door", "open")
    assert "Ana opens the door." in [n.text for n in s.senses.look()]
    s.room.interact(s.ana.id, "fix_door", "close")
    assert [n.text for n in s.senses.look()] == ["The door closes."], "by whom, it cannot see"


async def test_bots_wonder_where_things_have_gone() -> None:
    s = home()
    await s.settle()
    s.fill("fix_chest", "obj_book")
    s.senses.look()
    s.put(s.bot, 6.5, 8.5)
    s.senses.look()
    s.room.objects["obj_owl"].position = (0.5, 0, 9.5)
    s.put(s.bot, 6.5, 2.5)
    assert [n.text for n in s.senses.look()] == ["An owl is not where you last saw it."]
    assert "obj_owl" not in s.senses.describe()
    said = await s.order(call("pick_up", object_id="obj_owl"))
    assert "you do not know where an owl is" in said


async def test_a_few_bots_know_what_is_shut_away() -> None:
    s = home(bots=6)
    for _ in range(10):
        await s.start()
        shut = [o for o in s.room.objects.values() if o.inside]
        assert len(shut) == 2
        for obj in shut:
            knowers = [b for b in s.bots if b._senses.where(obj.id)]  # pyright: ignore[reportPrivateUsage]
            guards = [b for b in s.bots if b._goal and b._goal.target_id == obj.id]  # pyright: ignore[reportPrivateUsage]
            assert 2 <= len(knowers) <= 2 + len(guards)
            assert all(g in knowers for g in guards)
        s.clock.advance(s.room.round.duration_s)
        s.room.step()


async def test_a_bot_steps_out_of_the_doorway_to_close_the_door() -> None:
    s = home()
    await s.settle()
    s.room.fixtures["fix_door"].status = "open"
    s.put(s.bot, 4.5, 5.5)
    assert "You closed the door." in await s.order(call("close", target_id="fix_door"))
    s.room.fixtures["fix_door"].status = "open"
    s.put(s.ana, 4.5, 5.5)
    assert "the door did not close: somebody stood in the way" in await s.order(
        call("close", target_id="fix_door")
    )
