"""Bots in a room: perception, plans, interrupts and secrets, with a scripted model."""

import asyncio
import json
import random
from collections.abc import Callable
from typing import Any

import pytest

from bol.bots import bot as bot_module
from bol.bots.actions import InvalidActionError, parse_action
from bol.bots.bot import Bot
from bol.bots.counter_goals import CounterGoal, assign_counter_goals
from bol.bots.crew import BotCrew, BotService
from bol.bots.memory import KEEP_RECENT, SUMMARIZE_ABOVE, Memory
from bol.bots.personality import pick_personalities, written_personalities
from bol.game.goals import Goal
from bol.game.room import GameRules, MovementRules, Player, Room
from bol.game.state import RoundState
from bol.llm.client import LLMError, LLMReply, LLMRequest, ToolCall
from bol.llm.scheduler import LLMScheduler
from bol.net.protocol import BotDebugMsg, ChatMsg, PlayerJoinedMsg, PlayerLeftMsg, SnapshotMsg

from .conftest import FakeClock, FakeOutbox, game_scene

LAMP = Goal("object", "obj_lamp", "a lamp")
WELL = Goal("place", "place_well", "the well")


def call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(name, json.dumps(arguments))


class ScriptedLLM:
    """Hands out queued replies; without one, the bot waits. ``hold`` blocks every answer."""

    def __init__(self) -> None:
        self.requests: list[LLMRequest] = []
        self.replies: list[LLMReply | LLMError] = []
        self.hold: asyncio.Event | None = None

    def will(self, *calls: ToolCall) -> None:
        self.replies.append(LLMReply(tool_calls=calls))

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.requests.append(request)
        if self.hold is not None:
            await self.hold.wait()
        reply = self.replies.pop(0) if self.replies else LLMReply(tool_calls=(call("wait"),))
        if isinstance(reply, LLMError):
            raise reply
        return reply

    async def aclose(self) -> None: ...


class Stage:
    """A round with one human and one bot (by default) that only think when told to."""

    def __init__(self, bots: int = 1, debug: bool = False) -> None:
        self.clock = FakeClock()
        self.llm = ScriptedLLM()
        scene = game_scene()
        self.room = Room(
            id="testroom",
            scene=scene,
            rules=MovementRules(max_speed=5.0, tolerance=1.0, burst_s=1.0),
            max_humans=2,
            tick_hz=20,
            clock=self.clock,
            game=GameRules(chat_radius=12),
            rng=random.Random(3),
        )
        service = BotService(
            LLMScheduler(self.llm, 5, 30), scene, "A test floor.", bots, 20, debug=debug
        )
        service.attach(self.room)
        self.out = FakeOutbox()
        self.ana = self.room.join("Ana", self.out)

    def start(self) -> None:
        assert self.room.start_round(self.ana.id)
        for bot in self.bots:
            bot._idle_at = float("inf")  # pyright: ignore[reportPrivateUsage]
        self.put(self.ana, 1.5, 1.5)

    @property
    def bots(self) -> list[Bot]:
        assert isinstance(self.room.bots, BotCrew)
        return self.room.bots._bots  # pyright: ignore[reportPrivateUsage]

    @property
    def bot(self) -> Player:
        return self.bots[0].player

    def put(self, player: Player, x: float, z: float) -> None:
        player.position = (x, 0.0, z)

    async def run(self, seconds: float, until: Callable[[], bool] = lambda: False) -> None:
        for _ in range(round(seconds * 20)):
            if until():
                return
            self.clock.advance(0.05)
            self.room.step()
            for _ in range(6):  # let thoughts run
                await asyncio.sleep(0)

    def said(self) -> list[str]:
        return [m.text for m in self.out.of_type(ChatMsg) if m.speaker_id == self.bot.id]


# ---------------------------------------------------------------------- joining


async def test_bots_join_when_the_round_starts_and_a_new_cast_plays_the_next_one() -> None:
    s = Stage(bots=3)
    assert s.room.humans == [s.ana] and len(s.room) == 1
    s.start()
    joined = [m.player for m in s.out.of_type(PlayerJoinedMsg)]
    assert [p.kind for p in joined] == ["bot"] * 3
    assert not any(p.is_host for p in joined)
    assert set(s.room.round.goals) == {s.ana.id}, "only humans get goals"
    await s.run(0.1)
    assert len(s.out.of_type(SnapshotMsg)[-1].entities) == 4

    s.clock.advance(s.room.round.duration_s)
    s.room.step()
    assert s.room.state is RoundState.ENDED
    s.start()
    left = {m.player_id for m in s.out.of_type(PlayerLeftMsg)}
    assert left == {p.id for p in joined}
    assert len(s.room) == 4


async def test_bots_take_no_human_seat_and_do_not_keep_a_room_alive() -> None:
    s = Stage(bots=3)
    s.start()
    ben = s.room.join("Ben", FakeOutbox())
    s.room.leave(s.ana.id)
    assert s.room.host_id == ben.id
    s.room.leave(ben.id)
    assert s.room.host_id is None
    assert s.room.empty_since is not None
    s.llm.requests.clear()
    for b in s.bots:
        b._idle_at = 0  # pyright: ignore[reportPrivateUsage]
    await s.run(2)
    assert s.llm.requests == [], "nobody to play for: no model calls"


async def test_a_bot_can_be_found() -> None:
    s = Stage()
    s.start()
    s.room.round.goals[s.ana.id] = Goal("player", s.bot.id, s.bot.name)
    s.put(s.ana, *_near(s.bot))
    assert s.room.interact(s.ana.id, s.bot.id) == "goal_completed"
    await s.run(0.2)
    assert s.room.state is RoundState.ENDED


# ---------------------------------------------------------------------- acting


async def test_a_plan_is_carried_out_in_order_and_reported() -> None:
    s = Stage()
    s.start()
    s.put(s.bot, 5.5, 2.5)
    s.llm.will(call("pick_up", object_id="obj_lamp"), call("move_to", target_id="place_well"),
               call("drop"))  # fmt: skip
    s.room.say(s.ana.id, f"{s.bot.name}, tidy up please", None)
    lamp = s.room.objects["obj_lamp"]
    await s.run(10, until=lambda: lamp.held_by == s.bot.id)
    assert lamp.held_by == s.bot.id
    s.llm.requests.clear()
    await s.run(15, until=lambda: bool(s.llm.requests))
    assert lamp.held_by is None
    x, _, z = lamp.position
    assert abs(x - 4.5) < 2.5 and abs(z - 8.5) < 2.5, "dropped at the well"
    assert "you put down a lamp" in s.llm.requests[0].user


async def test_walking_stays_on_walkable_ground_at_walking_speed() -> None:
    s = Stage()
    s.start()
    s.put(s.bot, 5.5, 6.5)
    s.llm.will(call("move_to", target_id="obj_lamp"))
    s.room.say(s.ana.id, s.bot.name, None)
    for _ in range(100):
        before = s.bot.position
        await s.run(0.05)
        x, _, z = s.bot.position
        assert s.room.scene.grid.is_walkable(x, z)
        assert abs(x - before[0]) + abs(z - before[2]) <= 2.5 * 0.05 * 1.5


async def test_what_the_model_invents_is_ignored() -> None:
    s = Stage()
    s.start()
    s.llm.will(
        call("fly"),
        call("pick_up", object_id="obj_dragon"),
        call("follow", player_id="obj_lamp"),
        ToolCall("say", "not json"),
        call("say", text="Still here.\nReally.", to="nobody"),
    )
    s.room.say(s.ana.id, f"hello {s.bot.name}", None)
    await s.run(0.2)
    assert s.said() == ["Still here. Really."]


async def test_a_bot_puts_down_what_it_carried_for_too_long() -> None:
    s = Stage()
    s.start()
    lamp = s.room.objects["obj_lamp"]
    lamp.held_by = s.bot.id
    await s.run(19)
    assert lamp.held_by == s.bot.id
    await s.run(2)
    assert lamp.held_by is None
    s.llm.will(call("pick_up", object_id="obj_lamp"))
    s.room.say(s.ana.id, s.bot.name, None)
    await s.run(10)
    assert lamp.held_by is None, "too tired to grab it again at once"


async def test_a_hidden_object_is_hidden_from_bots_too() -> None:
    s = Stage()
    s.start()
    s.put(s.bot, 8.5, 1.5)
    await s.run(0.3)
    senses = s.bots[0]._senses  # pyright: ignore[reportPrivateUsage]
    assert "a lamp (obj_lamp): 1 m away" in senses.describe()
    s.put(s.bot, 200, 200)
    senses.look()
    s.room.objects["obj_lamp"].position = (1.5, 0, 1.5)
    senses.look()
    assert senses.where("obj_lamp") == (8.5, 2.5)
    assert "a lamp (obj_lamp): out of sight, last known" in senses.describe()


# ---------------------------------------------------------------------- talking


async def test_a_human_stops_the_bot_and_gets_an_answer() -> None:
    s = Stage()
    s.start()
    s.put(s.bot, 1.5, 4.5)
    s.llm.will(call("move_to", target_id="obj_lamp"))
    s.room.say(s.ana.id, "hi", None)  # right in front of the bot: no name needed
    await s.run(1)
    assert s.bot.position != (1.5, 0, 4.5)

    s.llm.hold = asyncio.Event()
    s.room.say(s.ana.id, "wait, where is the well?", None)
    await s.run(0.1)
    here = s.bot.position
    await s.run(1)
    assert s.bot.position == here, "it stands still while it thinks"
    assert s.bot.thinking
    assert s.out.of_type(SnapshotMsg)[-1].entities[1].thinking

    s.llm.will(call("say", text="Over there.", to="Ana"))
    s.llm.hold.set()
    await s.run(0.1)
    assert s.said() == ["Over there."]
    assert s.out.of_type(ChatMsg)[-1].to == s.ana.id, "names work as ids"
    assert not s.bot.thinking
    await s.run(1)
    assert s.bot.position == here, "it lingers"
    await s.run(6)
    assert s.bot.position != here, "then goes on with its plan"


async def test_a_human_preempts_a_thought_and_nothing_heard_is_lost() -> None:
    s = Stage()
    s.start()
    s.put(s.bot, 1.5, 3.5)
    s.llm.hold = asyncio.Event()
    s.room.say(s.ana.id, "first question", None)
    await s.run(0.2)
    s.room.say(s.ana.id, "second question", None)
    await s.run(0.2)
    assert len(s.llm.requests) == 2
    s.llm.will(call("say", text="Both answered."))
    s.llm.hold.set()
    await s.run(0.5)
    happened = s.llm.requests[1].user.split("# What just happened")[1]
    assert "first question" in happened and "second question" in happened
    assert s.said() == ["Both answered."], "the first thought was dropped"


async def test_who_is_addressed() -> None:
    s = Stage(bots=2)
    s.start()
    near, far = s.bots
    s.put(near.player, 1.5, 3.5)
    s.put(far.player, 1.5, 8.5)

    def addressed(text: str, to: str | None = None) -> list[bool]:
        msg = ChatMsg(speaker_id=s.ana.id, speaker_name="Ana", text=text, to=to)
        return [b._is_for_me(msg) for b in s.bots]  # pyright: ignore[reportPrivateUsage]

    assert addressed("hello") == [True, False], "the closest one"
    assert addressed(f"hey {far.player.name.upper()}!") == [False, True], "called by name"
    assert addressed("hello", far.player.id) == [False, True], "explicitly"
    ben = s.room.join("Ben", FakeOutbox())
    s.put(ben, 1.5, 2.0)
    assert addressed("hello") == [False, False], "talking to the human beside them"


async def test_bots_do_not_talk_to_each_other_forever() -> None:
    s = Stage(bots=2)
    s.start()
    a, b = s.bots
    s.put(a.player, 1.5, 3.5)
    s.put(b.player, 3.5, 3.5)

    async def chatter(request: LLMRequest) -> LLMReply:
        s.llm.requests.append(request)
        other = b if request.tags["bot"] == a.player.name else a
        return LLMReply(tool_calls=(call("say", text="And you?", to=other.player.id),))

    s.llm.complete = chatter
    s.room.say(a.player.id, "How are you?", b.player.id)
    await s.run(28)  # just under BOT_TALK_RESET_S
    answers = [r for r in s.llm.requests if r.tags["trigger"] == "heard"]
    assert 2 <= len(answers) <= 2 * bot_module.MAX_BOT_TALK


async def test_a_failing_model_is_covered_up_and_not_hammered() -> None:
    s = Stage()
    s.start()
    s.llm.replies = [LLMError("down")] * 100
    s.room.say(s.ana.id, f"hello {s.bot.name}", None)
    await s.run(0.2)
    assert s.said() == [bot_module.LOST_THREAD]
    s.llm.requests.clear()
    await s.run(120)
    assert 1 <= len(s.llm.requests) <= 6


async def test_the_round_end_cancels_thoughts() -> None:
    s = Stage()
    s.start()
    s.llm.hold = asyncio.Event()
    s.room.say(s.ana.id, f"hello {s.bot.name}", None)
    await s.run(0.2)
    assert s.bot.thinking
    s.clock.advance(s.room.round.duration_s)
    await s.run(0.1)
    s.llm.hold.set()
    await s.run(0.5)
    assert s.said() == []
    assert not s.bot.thinking


async def test_long_memories_are_summarized() -> None:
    s = Stage()
    s.start()
    memory = s.bots[0]._memory  # pyright: ignore[reportPrivateUsage]
    for n in range(SUMMARIZE_ABOVE + 1):
        memory.add(f"line {n}")
    s.llm.replies.append(LLMReply(text="You counted lines."))
    await s.run(0.2)
    assert s.llm.requests[0].tools == ()
    assert memory.text().startswith("You counted lines.\nline ")
    assert len(memory.text().splitlines()) == KEEP_RECENT + 1


def test_a_summary_keeps_lines_added_meanwhile() -> None:
    memory = Memory()
    for _ in range(SUMMARIZE_ABOVE + 1):
        memory.add("same")
    up_to, _ = memory.to_summarize()
    memory.add("same")
    memory.summarized(up_to, "S")
    assert memory.text().splitlines() == ["S", *["same"] * (KEEP_RECENT + 1)]


# ---------------------------------------------------------------------- secrets


async def test_bots_know_neither_goals_nor_owners() -> None:
    s = Stage(bots=3)
    s.start()
    s.room.round.goals[s.ana.id] = LAMP
    s.room.say(s.ana.id, "hi all", None)
    await s.run(5)
    assert s.llm.requests
    for request in s.llm.requests:
        assert "looking for a lamp" not in request.system + request.user


def test_counter_goals_match_the_goals_and_decoys_fill_up() -> None:
    names = {"h1": "Ana", "b1": "Mara", "b2": "Pip", "b3": "Ines"}
    bots = ["b1", "b2", "b3"]
    for seed in range(20):
        goals = [LAMP, Goal("player", "b2", "Pip")]
        found = assign_counter_goals(bots, goals, names, game_scene(), random.Random(seed))
        assert found.keys() == set(bots)
        assert found["b2"].kind == "avoid_strangers"
        others = [found["b1"], found["b3"]]
        assert ("hide_object", "obj_lamp") in [(g.kind, g.target_id) for g in others]
        assert len({g.target_id for g in found.values()}) == 3


def test_more_bots_than_things_to_guard() -> None:
    names = {f"b{n}": f"B{n}" for n in range(10)}
    found = assign_counter_goals(list(names), [WELL], names, game_scene(), random.Random(1))
    assert len(found) == 10
    kinds = [g.kind for g in found.values()]
    assert kinds.count("avoid_strangers") == 7


async def test_debug_messages_only_when_enabled() -> None:
    for debug in (False, True):
        s = Stage(debug=debug)
        s.start()
        s.llm.will(call("say", text="Hm.", thought="Ana is suspicious"))
        s.room.say(s.ana.id, f"hello {s.bot.name}", None)
        await s.run(1)
        messages = s.out.of_type(BotDebugMsg)
        assert bool(messages) == debug
        if debug:
            last = messages[-1]
            assert (last.thought, last.trigger) == ("Ana is suspicious", "addressed")
            assert last.actions == "say(text='Hm.')"


# ---------------------------------------------------------------------- building blocks


def test_the_written_cast() -> None:
    cast = written_personalities()
    assert len({p.name for p in cast}) == len(cast) >= 3
    assert {p.honesty for p in cast} == {"honest", "evasive", "deceitful"}
    picked = pick_personalities(len(cast) + 2, random.Random(1))
    assert len(picked) == len(cast) + 2
    assert len({p.name for p in picked}) == len(cast)


def test_action_validation() -> None:
    assert parse_action(call("wait", seconds="7")) == parse_action(call("wait", seconds=7))
    assert parse_action(ToolCall("drop", "")) == parse_action(call("drop", extra=1))
    for bad in (call("say", text=""), call("wait", seconds=900), call("move_to")):
        with pytest.raises(InvalidActionError):
            parse_action(bad)


@pytest.mark.parametrize("length", [10, 199, 200, 201, 1000])
def test_long_speech_is_cut_to_a_chat_line(length: int) -> None:
    text = bot_module._speakable("word " * (length // 5) + "\x1b[0m")  # pyright: ignore[reportPrivateUsage]
    assert 0 < len(text) <= 200
    assert "\x1b" not in text


def test_counter_goal_text_names_the_id() -> None:
    goal = assign_counter_goals(["b"], [WELL], {"b": "B"}, game_scene(), random.Random(0))["b"]
    assert goal == CounterGoal("mislead_place", "place_well", goal.text)
    assert "place_well" in goal.text


def _near(player: Player) -> tuple[float, float]:
    return player.position[0], player.position[2]


async def test_only_a_human_interrupts_a_summary() -> None:
    s = Stage()
    s.start()
    memory = s.bots[0]._memory  # pyright: ignore[reportPrivateUsage]
    for n in range(SUMMARIZE_ABOVE + 1):
        memory.add(f"line {n}")
    s.llm.hold = asyncio.Event()
    await s.run(0.2)
    s.bots[0]._notice(bot_module.Urgency.HEARD, "Pip hums.")  # pyright: ignore[reportPrivateUsage]
    await s.run(0.2)
    assert len(s.llm.requests) == 1
    s.room.say(s.ana.id, f"hello {s.bot.name}", None)
    await s.run(0.2)
    assert [r.tags["trigger"] for r in s.llm.requests] == ["summary", "addressed"]
