"""Bots in a room: perception, plans, interrupts and secrets, with a scripted model."""

import asyncio
import itertools
import json
import random
from collections.abc import Callable
from typing import Any

import pytest

from bol.bots import bot as bot_module
from bol.bots.actions import InvalidActionError, Say, parse_action
from bol.bots.body import Drop, Hide, Speak, Walk
from bol.bots.bot import Bot
from bol.bots.counter_goals import CounterGoal, assign_counter_goals
from bol.bots.crew import BotCrew, BotService
from bol.bots.memory import KEEP_RECENT, SUMMARIZE_ABOVE, Memory
from bol.bots.personality import draw_honesty, pick_personalities, written_personalities
from bol.bots.prompts import lost_thread
from bol.config import REPO_ROOT
from bol.game.goals import Goal
from bol.game.room import GameRules, MovementRules, Player, Room
from bol.game.settings import GameSettings
from bol.game.state import RoundState
from bol.game.text import speakable
from bol.llm.client import LLMError, LLMReply, LLMRequest, ToolCall
from bol.llm.scheduler import LLMScheduler
from bol.net.protocol import BotDebugMsg, ChatMsg, PlayerJoinedMsg, PlayerLeftMsg, SnapshotMsg
from bol.world.scene import SceneManifest, SpotEntity, load_manifest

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
        self.castings: list[LLMRequest] = []
        self.cast: ToolCall | None = None
        """Without one, written characters play."""
        self.hold_casting: asyncio.Event | None = None

    def will(self, *calls: ToolCall) -> None:
        self.replies.append(LLMReply(tool_calls=calls))

    async def complete(self, request: LLMRequest) -> LLMReply:
        if request.tags.get("trigger") == "casting":
            self.castings.append(request)
            if self.hold_casting is not None:
                await self.hold_casting.wait()
            if self.cast is None:
                raise LLMError("no cast today")
            return LLMReply(tool_calls=(self.cast,))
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

    def __init__(
        self,
        bots: int = 1,
        debug: bool = False,
        pace: float = 1.0,
        scene: SceneManifest | None = None,
    ) -> None:
        self.clock = FakeClock()
        self.llm = ScriptedLLM()
        scene = scene or game_scene()
        self.room = Room(
            id="testroom",
            scene=scene,
            rules=MovementRules(max_speed=5.0, tolerance=1.0, burst_s=1.0),
            max_humans=2,
            tick_hz=20,
            clock=self.clock,
            game=GameRules(chat_radius=12),
            rng=random.Random(3),
            settings=GameSettings(bot_count=bots),
        )
        service = BotService(
            LLMScheduler(self.llm, 5, 30), scene, "A test floor.", 20, debug=debug, pace=pace
        )
        service.attach(self.room)
        self.out = FakeOutbox()
        self.ana = self.room.join("Ana", self.out)

    async def start(self) -> None:
        assert self.room.start_round(self.ana.id)
        while self.room.state is RoundState.GENERATING:  # noqa: ASYNC110
            await asyncio.sleep(0)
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
    await s.start()
    joined = [m.player for m in s.out.of_type(PlayerJoinedMsg)]
    assert [p.kind for p in joined] == ["bot"] * 3
    assert not any(p.is_host for p in joined)
    assert set(s.room.round.goals) == {s.ana.id}, "only humans get goals"
    await s.run(0.1)
    assert len(s.out.of_type(SnapshotMsg)[-1].entities) == 4

    s.clock.advance(s.room.round.duration_s)
    s.room.step()
    assert s.room.state is RoundState.ENDED
    await s.start()
    left = {m.player_id for m in s.out.of_type(PlayerLeftMsg)}
    assert left == {p.id for p in joined}
    assert len(s.room) == 4


async def test_bots_take_no_human_seat_and_do_not_keep_a_room_alive() -> None:
    s = Stage(bots=3)
    await s.start()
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


async def test_a_bot_can_be_drawn_as_a_target_and_found() -> None:
    s = Stage(bots=2)  # with Ana, the three players that "find a player" goals need
    for seed in range(50):
        s.room.rng.seed(seed)
        await s.start()
        if s.room.round.goals[s.ana.id].kind == "player":
            break
        s.clock.advance(s.room.round.duration_s)
        s.room.step()
    goal = s.room.round.goals[s.ana.id]
    assert goal == Goal("player", goal.target_id, s.room.players[goal.target_id].name)
    target = s.room.players[goal.target_id]
    assert target.kind == "bot"
    s.put(s.ana, *_near(target))
    assert s.room.interact(s.ana.id, target.id, "find") == "goal_completed"
    await s.run(0.2)
    assert s.room.state is RoundState.ENDED


# ---------------------------------------------------------------------- acting


async def test_a_plan_is_carried_out_in_order_and_reported() -> None:
    s = Stage()
    await s.start()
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
    await s.start()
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
    await s.start()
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
    assert s.out.of_type(ChatMsg)[-1].to == s.ana.id, "it answers whoever asked"


async def test_a_bot_puts_down_what_it_carried_for_too_long() -> None:
    s = Stage()
    await s.start()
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
    await s.start()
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


async def test_walls_hide_things_from_bots() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 8.5, 1.5)
    s.put(s.ana, 1.5, 1.5)
    senses = s.bots[0]._senses  # pyright: ignore[reportPrivateUsage]
    senses.look()
    assert senses.players[s.ana.id].visible and senses.objects["obj_lamp"].visible
    grid = s.room.scene.grid
    wall = grid.model_copy(update={"rows": ["#####.####"] * 10})
    s.room.scene = s.room.scene.model_copy(update={"sight": wall})
    senses.look()
    assert not senses.players[s.ana.id].visible, "behind the wall"
    assert senses.objects["obj_lamp"].visible, "on this side of it"


async def test_bots_do_not_notice_who_comes_close_behind_a_wall() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 6.5, 1.5)
    s.put(s.ana, 0.5, 9.5)
    senses = s.bots[0]._senses  # pyright: ignore[reportPrivateUsage]
    grid = s.room.scene.grid
    wall = grid.model_copy(update={"rows": ["#####.####"] * 10})
    s.room.scene = s.room.scene.model_copy(update={"sight": wall})
    senses.look()
    s.put(s.ana, 4.5, 1.5)
    assert senses.look() == [], "2 m away, on the other side"
    s.room.scene = s.room.scene.model_copy(update={"sight": None})
    assert [n.human_id for n in senses.look()] == [s.ana.id], "as soon as they can see each other"


async def test_bots_know_where_objects_start_in_every_round() -> None:
    s = Stage()
    spots = [SpotEntity(id=f"spot_{n}", position=(n + 0.5, 0, 0.5)) for n in range(8)]
    s.room.scene = s.room.scene.model_copy(update={"spots": spots})
    for _ in range(3):
        await s.start()
        senses = s.bots[0]._senses  # pyright: ignore[reportPrivateUsage]
        for obj in s.room.objects.values():
            assert senses.where(obj.id) == (obj.position[0], obj.position[2])
        s.clock.advance(s.room.round.duration_s)
        s.room.step()


async def test_places_far_away_are_named_without_a_distance() -> None:
    s = Stage()
    await s.start()
    senses = s.bots[0]._senses  # pyright: ignore[reportPrivateUsage]
    s.put(s.bot, 4.5, 4.5)
    assert "- the well (place_well): 4 m away" in senses.describe()
    s.put(s.bot, 4.5, -40)
    text = senses.describe()
    assert "- the well (place_well)\n" in text + "\n"
    assert "You are in the open, the well is the closest place." in text


def test_bots_do_not_guard_landmarks_for_nothing() -> None:
    scene = game_scene()
    well = scene.places[0].model_copy(update={"goal": False})
    scene = scene.model_copy(update={"places": [well]})
    names = {f"b{n}": f"Bot {n}" for n in range(8)}
    for seed in range(20):
        found = assign_counter_goals(list(names), [], names, scene, random.Random(seed))
        assert "mislead_place" not in {g.kind for g in found.values()}


# ---------------------------------------------------------------------- talking


async def test_a_human_stops_the_bot_and_gets_an_answer() -> None:
    s = Stage()
    await s.start()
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
    await s.run(10)
    assert s.bot.position == here, "it leaves time to read and reply"
    await s.run(6)
    assert s.bot.position != here, "then goes on with its plan"


async def test_a_human_preempts_a_thought_and_nothing_heard_is_lost() -> None:
    s = Stage()
    await s.start()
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
    await s.start()
    near, far = s.bots
    s.put(near.player, 1.5, 3.5)
    s.put(far.player, 1.5, 8.5)

    def addressed(text: str, to: str | None = None) -> list[bool]:
        msg = ChatMsg(speaker_id=s.ana.id, speaker_name="Ana", text=text, to=to)
        return [b.player.id in b._addressees(msg) for b in s.bots]  # pyright: ignore[reportPrivateUsage]

    assert addressed("hello") == [True, False], "the closest one"
    assert addressed(f"hey {far.player.name.upper()}!") == [False, True], "called by name"
    assert addressed("hello", far.player.id) == [False, True], "explicitly"
    ben = s.room.join("Ben", FakeOutbox())
    s.put(ben, 1.5, 2.0)
    assert addressed("hello") == [False, False], "talking to the human beside them"


async def test_bots_do_not_talk_to_each_other_forever() -> None:
    s = Stage(bots=2)
    await s.start()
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
    answers = [r for r in s.llm.requests if r.tags["trigger"] == "bot_heard"]
    assert 2 <= len(answers) <= 2 * bot_module.MAX_BOT_TALK


async def test_a_failing_model_is_covered_up_and_not_hammered() -> None:
    s = Stage()
    await s.start()
    s.llm.replies = [LLMError("down")] * 100
    s.room.say(s.ana.id, f"hello {s.bot.name}", None)
    await s.run(0.2)
    assert s.said() == [lost_thread("en")]
    s.llm.requests.clear()
    await s.run(120)
    assert 1 <= len(s.llm.requests) <= 6


async def test_the_round_end_cancels_thoughts() -> None:
    s = Stage()
    await s.start()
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
    await s.start()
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


async def test_prompts_do_not_depend_on_who_looks_for_what(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def prompts(ana: Goal, ben: Goal) -> list[str]:
        s = Stage(bots=3)
        ben_id = s.room.join("Ben", FakeOutbox()).id
        goals = {s.ana.id: ana, ben_id: ben}

        def deal(*_: object) -> dict[str, Goal]:
            return dict(sorted(goals.items(), key=lambda g: g[1].target_id))

        monkeypatch.setattr("bol.game.room.assign_goals", deal)  # before secrets are dealt
        await s.start()
        s.put(s.room.players[ben_id], 3.5, 1.5)
        s.room.say(s.ana.id, f"hi {', '.join(b.player.name for b in s.bots)}", None)
        await s.run(1)
        assert len(s.llm.requests) == 3
        texts = [r.system + r.user for r in s.llm.requests]
        for n, player in enumerate(s.room.players.values()):
            texts = [t.replace(player.id, f"id{n}") for t in texts]
        assert any(LAMP.target_id in r.system for r in s.llm.requests)
        assert any(WELL.target_id in r.system for r in s.llm.requests)
        return texts

    assert await prompts(LAMP, WELL) == await prompts(WELL, LAMP)


def test_a_secret_reads_the_same_when_it_is_a_decoy() -> None:
    def secret(goals: list[Goal]) -> str:
        names = {"b1": "Mara", "b2": "Pip", "b3": "Ines"}
        dealt = [
            goal
            for seed in range(20)
            for goal in assign_counter_goals(
                list(names), goals, names, game_scene(), random.Random(seed)
            ).values()
        ]
        return next(g.text for g in dealt if g.target_id == LAMP.target_id)

    assert secret([LAMP]) == secret([])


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


GUARDING = ("hide_object", "mislead_place", "mislead_player", "guard_action")


def test_half_of_the_bots_have_affairs_of_their_own() -> None:
    scene = load_manifest(REPO_ROOT / "assets" / "scene.json")
    names = {f"b{n}": f"B{n}" for n in range(10)} | {"h1": "Ana"}
    bots = [i for i in names if i != "h1"]
    goals = [Goal("object", "obj_owl", "an owl")]
    hiding = 0
    for seed in range(20):
        found = assign_counter_goals(bots, goals, names, scene, random.Random(seed))
        kinds = [g.kind for g in found.values()]
        assert sum(k in GUARDING for k in kinds) == 5
        assert any(g.target_id == "obj_owl" for g in found.values())
        hiding += kinds.count("hide_object")
    assert hiding / 20 < 4, "not all about objects"


def test_there_is_a_decoy_even_when_every_goal_is_guarded() -> None:
    """Or having something to guard would prove that somebody looks for it."""
    names = {"b1": "Mara", "b2": "Pip", "b3": "Ines"}
    for seed in range(20):
        found = assign_counter_goals(
            list(names), [LAMP, WELL], names, game_scene(), random.Random(seed)
        )
        assert {g.target_id for g in found.values()} == {"obj_lamp", "place_well", "obj_key"}


def test_more_bots_than_things_to_guard() -> None:
    names = {f"b{n}": f"B{n}" for n in range(10)}
    found = assign_counter_goals(list(names), [WELL], names, game_scene(), random.Random(1))
    assert len(found) == 10
    kinds = [g.kind for g in found.values()]
    assert kinds.count("hide_object") + kinds.count("mislead_place") == 3
    own = [k for k in kinds if k not in ("hide_object", "mislead_place")]
    assert max(own.count(k) for k in own) == 2, "as varied as it can be"


async def test_debug_messages_only_when_enabled() -> None:
    for debug in (False, True):
        s = Stage(debug=debug)
        await s.start()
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
    honesty = draw_honesty(len(cast) + 2, random.Random(1))
    picked = pick_personalities(honesty, random.Random(1))
    assert [p.honesty for p in picked] == honesty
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
    text = speakable("word " * (length // 5) + "\x1b[0m", 200)
    assert 0 < len(text) <= 200
    assert "\x1b" not in text


def test_counter_goal_text_names_the_id() -> None:
    goal = assign_counter_goals(["b"], [WELL], {"b": "B"}, game_scene(), random.Random(0))["b"]
    assert goal == CounterGoal("mislead_place", "place_well", goal.text)
    assert "place_well" in goal.text


def _gap(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return abs(a[0] - b[0]) + abs(a[2] - b[2])


def _near(player: Player) -> tuple[float, float]:
    return player.position[0], player.position[2]


async def test_nothing_interrupts_a_summary() -> None:
    s = Stage()
    await s.start()
    memory = s.bots[0]._memory  # pyright: ignore[reportPrivateUsage]
    for n in range(SUMMARIZE_ABOVE + 1):
        memory.add(f"line {n}")
    s.llm.hold = asyncio.Event()
    await s.run(0.2)
    s.bots[0]._notice(bot_module.Urgency.BOT_HEARD, "Pip hums.")  # pyright: ignore[reportPrivateUsage]
    await s.run(0.2)
    s.room.say(s.ana.id, f"hello {s.bot.name}", None)
    await s.run(0.2)
    triggers = [r.tags["trigger"] for r in s.llm.requests]
    assert triggers == ["summary", "bot_heard", "addressed"], "the bot thinks meanwhile"
    assert "in English" in s.llm.requests[0].system
    s.llm.replies.append(LLMReply(text="You counted lines."))
    s.llm.hold.set()
    await s.run(0.2)
    assert memory.summary == "You counted lines."


async def test_an_empty_summary_is_a_failure_and_tried_again_later() -> None:
    s = Stage()
    await s.start()
    s.put(s.ana, 200, 200)
    memory = s.bots[0]._memory  # pyright: ignore[reportPrivateUsage]
    for n in range(SUMMARIZE_ABOVE + 1):
        memory.add(f"line {n}")
    s.llm.replies.append(LLMReply())
    await s.run(bot_module.SUMMARY_RETRY_S - 1)
    assert len(s.llm.requests) == 1
    assert "line 0\n" in memory.text(), "nothing is forgotten"
    s.llm.replies.append(LLMReply(text="You counted lines."))
    await s.run(2)
    assert memory.summary == "You counted lines."


# ---------------------------------------------------------------------- after the first playtests


async def test_a_bot_is_reminded_of_its_lines_and_does_not_volunteer_them_again() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 1.5, 3.5)
    s.llm.will(call("say", text="Go and see the well."))
    s.room.say(s.ana.id, "hi", None)
    await s.run(20)
    s.llm.will(call("say", text="Go and see the well!"), call("move_to", target_id="obj_lamp"))
    s.bots[0]._notice(bot_module.Urgency.SAW, "A bird lands.")  # pyright: ignore[reportPrivateUsage]
    await s.run(5)
    assert '- "Go and see the well."' in s.llm.requests[-1].user.split("# Your last lines")[1]
    assert s.said() == ["Go and see the well."]
    assert s.bot.position != (1.5, 0, 3.5), "the rest of the plan stands"
    s.llm.will(call("say", text="Go and see the well."))
    s.room.say(s.ana.id, f"{s.bot.name}, what did you say?", None)
    await s.run(1)
    assert len(s.said()) == 2, "asked, it may repeat itself"


async def test_a_bot_that_agrees_to_something_sets_off_soon() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 1.5, 3.5)
    s.llm.will(
        call("say", text="Follow me!", replies=["Fine", "No"]),
        call("move_to", target_id="obj_lamp"),
    )
    s.room.say(s.ana.id, "show me the lamp", None)
    await s.run(1)
    assert s.said() == ["Follow me!"]
    assert s.bot.position == (1.5, 0, 3.5), "time to read"
    await s.run(4)
    assert s.bot.position != (1.5, 0, 3.5), "but not to reply"


async def test_a_bot_finds_what_it_hid_and_lies_low() -> None:
    s = Stage()
    await s.start()
    s.put(s.ana, 200, 200)
    bot, body = s.bots[0], s.bots[0]._body  # pyright: ignore[reportPrivateUsage]
    lamp = s.room.objects["obj_lamp"]
    lamp.held_by = s.bot.id
    body.do([Hide(), Drop()])
    await s.run(15, until=lambda: lamp.held_by is None)
    hidden = lamp.position
    assert "where you hid it" in bot._senses.describe()  # pyright: ignore[reportPrivateUsage]
    assert "you hid a lamp" in bot._memory.text().lower()  # pyright: ignore[reportPrivateUsage]

    s.put(s.bot, 1.5, 1.5)
    s.llm.requests.clear()
    body.do([Hide()])
    await s.run(15, until=lambda: body.describe() == "waiting")
    assert _gap(s.bot.position, hidden) < 3, "the same spot"
    here = s.bot.position
    await s.run(10)
    assert s.bot.position == here and body.busy

    lamp.position = (1.5, 0, 1.5)
    await s.run(0.3)
    assert "where you hid it" not in bot._senses.describe()  # pyright: ignore[reportPrivateUsage]
    s.put(s.ana, here[0], here[2])
    await s.run(0.3)
    body.do([Hide()])
    await s.run(0.1)
    assert body._spot != (here[0], here[2]), "found out: it needs another one"  # pyright: ignore[reportPrivateUsage]


# ---------------------------------------------------------------------- review of milestone 3


async def test_an_answer_that_arrives_with_a_new_question_is_dropped() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 1.5, 3.5)
    s.llm.hold = asyncio.Event()
    s.room.say(s.ana.id, "first", None)
    await s.run(0.1)
    s.llm.will(call("say", text="Too late."))
    s.llm.hold.set()
    s.room.say(s.ana.id, "second", None)  # same turn of the event loop, no tick in between
    for _ in range(10):
        await asyncio.sleep(0)
    assert s.said() == []
    s.llm.replies = []
    s.llm.will(call("say", text="Both."))
    await s.run(0.2)
    assert s.said() == ["Both."]


async def test_overheard_humans_go_before_bots_and_summaries() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 1.5, 8.5)  # out of conversation distance, within earshot
    memory = s.bots[0]._memory  # pyright: ignore[reportPrivateUsage]
    for n in range(SUMMARIZE_ABOVE + 1):
        memory.add(f"line {n}")
    s.llm.hold = asyncio.Event()
    await s.run(0.2)
    s.room.say(s.ana.id, "anyone here?", None)
    await s.run(0.2)
    assert [r.tags["trigger"] for r in s.llm.requests] == ["summary", "human_heard"]
    assert bot_module.Urgency.HUMAN_HEARD < bot_module.Urgency.BOT_HEARD


async def test_a_human_repeating_a_question_does_not_hammer_a_failing_model() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 1.5, 3.5)
    s.llm.replies = [LLMError("down")] * 3
    for _ in range(9):
        s.room.say(s.ana.id, "hello?", None)
        await s.run(1)
    assert len(s.llm.requests) == 2
    s.llm.replies = []
    s.llm.will(call("say", text="I am back."))
    await s.run(3)
    assert s.said()[-1] == "I am back.", "the question was kept"


async def test_an_answer_without_a_tool_call_is_a_failure() -> None:
    s = Stage()
    await s.start()
    s.llm.replies = [LLMReply(text="I would say hello.")]
    s.room.say(s.ana.id, f"hello {s.bot.name}", None)
    await s.run(0.2)
    assert s.said() == [lost_thread("en")]


async def test_speech_keeps_its_place_in_the_plan() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 5.5, 2.5)
    s.llm.will(
        call("say", text="Watch me."),
        call("pick_up", object_id="obj_lamp"),
        call("say", text="Got it."),
    )
    s.room.say(s.ana.id, s.bot.name, None)
    await s.run(0.2)
    assert s.said() == ["Watch me."]
    lamp = s.room.objects["obj_lamp"]
    await s.run(10, until=lambda: len(s.said()) > 1)
    assert s.said() == ["Watch me.", "Got it."]
    assert lamp.held_by == s.bot.id


@pytest.mark.parametrize("step", ["wait", "follow"])
async def test_a_conversation_does_not_use_up_a_timed_step(step: str) -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 1.5, 3.0)
    s.llm.will(call("wait", seconds=30) if step == "wait" else call("follow", player_id="Ana"))
    s.room.say(s.ana.id, "stay with me", None)
    await s.run(10)
    s.llm.hold = asyncio.Event()
    s.room.say(s.ana.id, "one more thing", None)
    await s.run(40)
    s.llm.will(call("say", text="Yes?"))
    s.llm.hold.set()
    s.llm.requests.clear()
    await s.run(28)  # about 12 s to read and reply, then most of the 20 s left
    assert s.llm.requests == []
    await s.run(8)
    assert [r.tags["trigger"] for r in s.llm.requests] == ["plan_ended"]


async def test_players_never_seen_have_no_known_position() -> None:
    s = Stage()
    await s.start()
    senses = s.bots[0]._senses  # pyright: ignore[reportPrivateUsage]
    s.put(s.bot, 200, 200)
    ben = s.room.join("Ben", FakeOutbox())
    senses.look()
    assert senses.where(ben.id) is None
    assert f"Ben ({ben.id}, human): somewhere out of sight, you have not seen them yet" in (
        senses.describe()
    )
    s.put(s.bot, 1.5, 3.5)
    s.put(ben, 200, 200)
    s.llm.will(call("follow", player_id=ben.id))
    s.room.say(s.ana.id, "follow Ben", s.bot.id)
    await s.run(0.3)
    assert "could not follow" in s.bots[0]._memory.text()  # pyright: ignore[reportPrivateUsage]


async def test_names_shared_between_players_and_things() -> None:
    s = Stage()
    await s.start()
    s.ana.name = "the well"
    cy = s.room.join("a lamp", FakeOutbox())
    senses = s.bots[0]._senses  # pyright: ignore[reportPrivateUsage]
    senses.look()
    assert senses.resolve("the well") is None, "ambiguous"
    assert senses.resolve("place_well") == "place_well"
    assert senses.resolve("A lamp", senses.objects) == "obj_lamp"
    assert senses.resolve("A lamp", senses.players) == cy.id


# ---------------------------------------------------------------------- pacing


def chats(s: Stage) -> list[tuple[str, str]]:
    return [(m.speaker_name, m.text) for m in s.out.of_type(ChatMsg) if m.speaker_id != s.ana.id]


def wants_to_say(bot: Bot, text: str, to: str | None = None) -> None:
    bot._body.say_next([Speak(text, to)])  # pyright: ignore[reportPrivateUsage]


async def test_bots_take_turns_and_leave_time_to_read_and_answer() -> None:
    s = Stage(bots=3)
    await s.start()
    for n, bot in enumerate(s.bots):
        s.put(bot.player, 1.5 + n, 3.5)
        wants_to_say(bot, "Do you want to see something?", s.ana.id)
    names = [b.player.name for b in s.bots]
    at: list[float] = []
    for _ in range(60 * 20):
        await s.run(0.05)
        if len(chats(s)) > len(at):
            at.append(s.clock.now)
    assert [name for name, _ in chats(s)] == names, "first come, first served, nobody forgotten"
    assert all(later - earlier >= 14 for earlier, later in itertools.pairwise(at))


async def test_answering_one_bot_keeps_the_others_waiting() -> None:
    s = Stage(bots=2)
    await s.start()
    a, b = s.bots
    s.put(a.player, 1.5, 3.5)
    s.put(b.player, 3.5, 3.5)
    wants_to_say(a, "Who are you?", s.ana.id)
    await s.run(0.1)
    wants_to_say(b, "Look at me!", s.ana.id)
    await s.run(10)
    s.llm.hold = asyncio.Event()
    s.room.say(s.ana.id, "I am Ana", a.player.id)
    await s.run(10)
    assert len(chats(s)) == 1, "a is thinking of an answer: b still waits"
    s.llm.will(call("say", text="Hello Ana."))
    s.llm.hold.set()
    await s.run(0.2)
    assert chats(s)[-1] == (a.player.name, "Hello Ana."), "a does not queue behind b"


async def two_pairs() -> tuple[Stage, Player]:
    """Ana and Ben side by side, each with a bot in front of them, everyone in earshot."""
    s = Stage(bots=2)
    await s.start()
    ben = s.room.join("Ben", FakeOutbox())
    s.put(ben, 3.5, 1.5)
    s.put(s.bots[0].player, 1.5, 3.5)
    s.put(s.bots[1].player, 3.5, 3.5)
    for bot in s.bots:  # only think when asked, or they use up the scripted replies
        bot._next_thought = float("inf")  # pyright: ignore[reportPrivateUsage]
    return s, ben


async def test_two_humans_each_get_their_answer() -> None:
    s, ben = await two_pairs()
    a, b = s.bots
    s.llm.will(call("say", text="Hello Ana."))
    s.llm.will(call("say", text="Hello Ben."))
    s.room.say(s.ana.id, "hi", a.player.id)
    s.room.say(ben.id, "hi", b.player.id)
    await s.run(1)
    said = [(n, t) for n, t in chats(s) if n != "Ben"]
    assert sorted(said) == sorted([(a.player.name, "Hello Ana."), (b.player.name, "Hello Ben.")]), (
        "one conversation does not silence the other"
    )


async def test_one_human_asking_two_bots_hears_both_in_turn() -> None:
    s = Stage(bots=2)
    await s.start()
    for n, bot in enumerate(s.bots):
        s.put(bot.player, 1.5 + n, 3.5)
        s.llm.will(call("say", text="Here I am.", replies=["Good", "Bad"]))
    for bot in s.bots:
        s.room.say(s.ana.id, "where are you?", bot.player.id)
    await s.run(1)
    assert len(chats(s)) == 1, "time to read the first one"
    await s.run(6)
    assert {n for n, _ in chats(s)} == {b.player.name for b in s.bots}


async def test_an_answer_is_never_dropped() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 1.5, 3.5)
    s.llm.will(call("say", text="Over there."))
    s.room.say(s.ana.id, "where is it?", s.bot.id)
    for _ in range(29):
        s.room.set_typing(s.ana.id, True)
        await s.run(1)
    assert s.said() == []
    for _ in range(3):
        s.room.set_typing(s.ana.id, True)
        await s.run(1)
    assert s.said() == ["Over there."]


async def test_an_answer_survives_someone_else_asking() -> None:
    s, ben = await two_pairs()
    bot = s.bots[0]
    s.room.set_typing(s.ana.id, True)
    s.llm.will(call("say", text="Hello Ana."))
    s.llm.will(call("say", text="Hello Ben."), call("move_to", target_id="obj_lamp"))
    s.room.say(s.ana.id, "hi", bot.player.id)
    s.room.set_typing(s.ana.id, True)  # more to say: the answer waits
    await s.run(1)
    s.room.say(ben.id, "hi", bot.player.id)
    await s.run(1)
    s.room.set_typing(s.ana.id, False)
    await s.run(10)
    texts = [t for n, t in chats(s) if n != "Ben"]
    assert sorted(texts) == ["Hello Ana.", "Hello Ben."]


async def test_an_answer_comes_before_the_moves_it_was_planned_after() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 1.5, 3.5)
    s.llm.will(call("pick_up", object_id="obj_lamp"), call("say", text="I will fetch it."))
    s.room.say(s.ana.id, "a lamp, please", s.bot.id)
    await s.run(0.5)
    assert s.said() == ["I will fetch it."]


async def test_whoever_was_answered_is_free_for_other_bots() -> None:
    s, ben = await two_pairs()
    a, b = s.bots
    s.llm.hold = asyncio.Event()
    s.room.say(s.ana.id, "hi", a.player.id)
    s.room.say(ben.id, "hi", a.player.id)
    s.llm.will(call("say", text="Hello both.", to=ben.id))
    s.llm.hold.set()
    await s.run(1)
    wants_to_say(b, "Ana, look!", s.ana.id)
    await s.run(8)
    assert chats(s)[-1] == (b.player.name, "Ana, look!")


async def test_a_line_nobody_had_time_for_is_dropped() -> None:
    s = Stage()
    await s.start()
    wants_to_say(s.bots[0], "Lovely evening.")
    for _ in range(40):
        s.room.set_typing(s.ana.id, True)
        await s.run(1)
    s.room.set_typing(s.ana.id, False)
    await s.run(5)
    assert s.said() == []
    assert "did not get to say" in s.bots[0]._memory.text()  # pyright: ignore[reportPrivateUsage]


async def test_a_bot_waits_while_a_human_types_to_it() -> None:
    s = Stage()
    await s.start()
    s.put(s.bot, 1.5, 3.5)
    s.bots[0]._body.do([Walk("obj_lamp")])  # pyright: ignore[reportPrivateUsage]
    s.room.set_typing(s.ana.id, True)
    await s.run(0.3)
    here = s.bot.position
    for _ in range(10):
        s.room.set_typing(s.ana.id, True)
        await s.run(3)
    assert s.bot.position == here
    await s.run(9)  # the client went silent: typing expires
    assert s.bot.position != here


async def test_humans_far_apart_do_not_hold_each_others_bots() -> None:
    s = Stage(bots=2)
    await s.start()
    far = FakeOutbox()
    ben = s.room.join("Ben", far)
    a, b = s.bots
    s.put(a.player, 1.5, 3.5)
    s.put(b.player, 101.5, 3.5)
    s.put(ben, 101.5, 1.5)
    s.room.set_typing(s.ana.id, True)
    wants_to_say(a, "Hello?", s.ana.id)
    wants_to_say(b, "Hello?", ben.id)
    await s.run(0.2)
    assert chats(s) == []
    assert len(far.of_type(ChatMsg)) == 1


async def test_only_the_addressee_gets_suggested_replies() -> None:
    s = Stage()
    await s.start()
    near = FakeOutbox()
    s.put(s.room.join("Ben", near), 2.5, 1.5)
    s.put(s.bot, 1.5, 3.5)
    replies = ["Yes", "Yes", " ", "No\nway", "Who asks?", "Bye"]
    s.llm.will(call("say", text="Lost?", to=s.ana.id, replies=replies))
    s.room.say(s.ana.id, "hi", s.bot.id)
    await s.run(0.2)
    assert s.out.of_type(ChatMsg)[-1].suggestions == ["Yes", "No way", "Who asks?"]
    assert near.of_type(ChatMsg)[-1].text == "Lost?"
    assert near.of_type(ChatMsg)[-1].suggestions == []


def test_malformed_suggestions_do_not_cost_the_line() -> None:
    for bad in ("Yes", None, 3, {"a": 1}):
        action = parse_action(call("say", text="Hi", replies=bad))
        assert isinstance(action, Say) and action.replies == []


async def test_pace_stretches_pauses() -> None:
    async def second_line_after(pace: float) -> float:
        s = Stage(pace=pace)
        await s.start()
        for text in ("Second.", "First."):
            wants_to_say(s.bots[0], text)
        await s.run(0.1)
        start = s.clock.now
        await s.run(20, until=lambda: len(s.said()) == 2)
        return s.clock.now - start

    assert await second_line_after(2) == pytest.approx(2 * await second_line_after(1), abs=0.3)


ORDINARY = (
    *("Before", "Encore", "Personne", "Aujourd'hui", "Todavía", "Außerdem", "Draußen"),
    *("Qualcosa", "Também", "Misschien"),
)
"""At least one for each language."""


@pytest.mark.parametrize(
    ("lines", "worn"),
    [
        (["Blueberry jam, Ana?", "Blueberry, yes!"], ""),  # too early to tell
        (["Blueberry jam?", "Blueberry!", "The road is long.", "No blueberry left."], "blueberry"),
        (["Hello, Barnaby.", "Barnaby!", "Is Barnaby here?", "Oh, Barnaby."], ""),  # a name
        (["I am {bot}.", "{bot}!", "Ask {bot}.", "Yes, {bot}."], ""),  # its own
        *(([f"{word}!"] * 4, "") for word in ORDINARY),
        (["Ma confiture !", "Goûte la confiture.", "Confiture ?", "Oui."], "confiture"),
        (["Pardon.", "Oh, pardon !", "Mille fois pardon.", "Oui."], "pardon"),
        (["Not with you.", "With you?", "Come with me.", "With whom?"], ""),  # too short
    ],
)
async def test_a_bot_is_told_which_words_wear_out(lines: list[str], worn: str) -> None:
    s = Stage()
    await s.start()
    s.room.join("Barnaby", FakeOutbox())
    s.bot.name = "Bartholomew"
    s.put(s.bot, 1.5, 3.5)
    s.bots[0]._own_lines.extend(line.format(bot="Bartholomew") for line in lines)  # pyright: ignore[reportPrivateUsage]
    s.room.say(s.ana.id, "hi", None)
    await s.run(1)
    prompt = s.llm.requests[-1].user
    assert ("leave them out now: " in prompt) == bool(worn)
    assert f"leave them out now: {worn}.\n" in prompt or not worn
