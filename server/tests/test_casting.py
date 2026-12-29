"""New characters for each round, and what the host decides about them."""

import asyncio
import json
import random
from typing import Any, get_args

import pytest

from bol.bots.casting import invent_cast
from bol.bots.counter_goals import CounterGoal
from bol.bots.prompts import lost_thread, mood
from bol.game.goals import Goal
from bol.game.settings import GameSettings, Language, RoomTheme, Tone
from bol.game.state import RoundState
from bol.llm.client import LLMReply, ToolCall
from bol.llm.scheduler import LLMScheduler
from bol.net.protocol import ErrorMsg, GoalMsg, PlayerJoinedMsg, RoundMsg, SettingsMsg

from .conftest import FakeOutbox
from .test_bots import ScriptedLLM, Stage

SECRETS = [CounterGoal("gossip", f"b{n}", f"Secret number {n}.") for n in range(3)]


def character(number: int, name: str, **changes: Any) -> dict[str, Any]:
    return {
        "number": number,
        "name": name,
        "role": "a test character",
        "backstory": "Written by a test.",
        "traits": ["patient"],
        "honesty": "honest",
        "speaking_style": "Plainly.",
        "motive": "You love tests.",
    } | changes


def cast_call(*characters: object, story: object = "The bridge is out.") -> ToolCall:
    return ToolCall("cast", json.dumps({"story": story, "characters": characters}))


async def invent(
    call: ToolCall | None,
    settings: GameSettings | None = None,
    theme: RoomTheme | None = None,
    avoid: tuple[str, ...] = (),
) -> tuple[list[str], int, ScriptedLLM]:
    llm = ScriptedLLM()
    llm.cast = call
    cast = await invent_cast(
        LLMScheduler(llm, 1, 5),
        SECRETS,
        settings or GameSettings(),
        theme or RoomTheme(),
        "A test floor.",
        random.Random(1),
        avoid,
    )
    return [p.name for p in cast.personalities], cast.invented, llm


# ---------------------------------------------------------------------- inventing


async def test_characters_go_to_the_secret_they_were_written_for() -> None:
    call = cast_call(character(3, "Cy"), character(1, "Al"), character(2, "Bo"))
    names, invented, _ = await invent(call)
    assert (names, invented) == (["Al", "Bo", "Cy"], 3)


@pytest.mark.parametrize(
    "bad",
    [
        "not a character",
        character(2, ""),
        character(2, "x" * 21),
        character(2, "<b>Bo</b>"),
        character(2, "al"),  # taken
        character(2, "Bo", honesty="sometimes"),
        character(2, "Bo", traits=[]),
        character(2, "Bo", motive=" "),
        character(9, "Bo"),
        character(1, "Bo"),  # that line has its character
    ],
)
async def test_a_bad_character_is_replaced_alone(bad: object) -> None:
    names, invented, _ = await invent(cast_call(character(1, "Al"), bad, character(3, "Cy")))
    assert (names[0], names[2], invented) == ("Al", "Cy", 2)
    assert names[1] not in ("", "Al", "Bo", "Cy")


@pytest.mark.parametrize(
    "call",
    [
        None,
        ToolCall("say", "{}"),
        ToolCall("cast", '{"characters": [{"num'),  # cut short
        ToolCall("cast", "[]"),
        ToolCall("cast", "[1]"),
        ToolCall("cast", '"text"'),
        ToolCall("cast", '{"characters": 3}'),
        cast_call(),
    ],
)
async def test_written_characters_step_in(call: ToolCall | None) -> None:
    names, invented, _ = await invent(call, avoid=("Mara, the well keeper",))
    assert invented == 0
    assert len(set(names)) == 3
    assert "Mara" not in names


async def test_what_the_model_is_told() -> None:
    settings = GameSettings(tones=("scary",), characters=('a "pirate"',))
    theme = RoomTheme("fr", "Everyone missed the last train.")
    _, _, llm = await invent(None, settings, theme, ("Mara, the well keeper",))
    request = llm.castings[0]
    assert "Scary. " in request.system and "Romantic. " not in request.system
    assert "Everyone missed the last train." in request.system
    assert "in French" in request.system
    assert "inspiration" not in request.system, "the context alone decides"
    subject, stage, tone = (
        request.system.index(s) for s in ("Everyone missed", "A test floor.", "Scary. ")
    )
    assert subject < stage < tone
    assert "Mara, the well keeper" in request.system
    lines = request.user.splitlines()
    assert [line[:2] for line in lines] == ["1.", "2.", "3."]
    assert all(s.text in line for s, line in zip(SECRETS, lines, strict=True))
    assert request.user.count(r'Idea from the host: "a \"pirate\""') == 1


async def test_without_a_context_random_words_start_the_story() -> None:
    prompts = {(await invent(None))[2].castings[0].system for _ in range(2)}
    assert len(prompts) == 1, "drawn from the room's own dice"
    assert "as inspiration: " in prompts.pop()


async def test_everyone_shares_the_story_and_knows_their_tie() -> None:
    s = Stage(bots=3)
    s.llm.cast = cast_call(
        character(1, "Al", tie="You suspect Bo."),
        character(2, "Bo", tie="You miss Zed."),  # who is not in this cast
        character(3, "Cy", tie=7),
    )
    s.room.theme = RoomTheme("en", "A valley cut off from the world.")
    await s.start()
    systems = {b.player.name: b._system for b in s.bots}  # pyright: ignore[reportPrivateUsage]
    assert systems.keys() == {"Al", "Bo", "Cy"}
    for system in systems.values():
        assert "A valley cut off from the world.\nThe bridge is out." in system
        assert "Zed" not in system
    assert "You suspect Bo." in systems["Al"]

    s.clock.advance(s.room.round.duration_s)
    s.room.step()
    s.llm.cast = cast_call(*(character(n, f"N{n}") for n in (1, 2, 3)), story=None)
    await s.start()
    assert "- The bridge is out." in s.llm.castings[-1].system, "not the same story again"
    assert all("The bridge" not in b._system for b in s.bots)  # pyright: ignore[reportPrivateUsage]


def test_every_tone_and_language_is_covered() -> None:
    for tone in get_args(Tone):
        assert len(mood([tone])) > 20
    lines = {lost_thread(language) for language in get_args(Language)}
    assert len(lines) == len(get_args(Language))


# ---------------------------------------------------------------------- in a room


async def test_the_round_waits_for_its_characters() -> None:
    s = Stage(bots=2)
    s.llm.hold_casting = asyncio.Event()
    s.llm.cast = cast_call(character(1, "Al"), character(2, "Bo"))
    assert s.room.start_round(s.ana.id)
    await asyncio.sleep(0)
    assert s.room.state is RoundState.GENERATING
    assert s.out.of_type(RoundMsg)[-1].state is RoundState.GENERATING
    assert not s.out.of_type(GoalMsg)
    s.room.step()
    assert not s.room.start_round(s.ana.id)
    assert not s.room.configure(s.ana.id, [], 1, [])
    assert [m.code for m in s.out.of_type(ErrorMsg)] == ["round_running"] * 2

    late = FakeOutbox()
    ben = s.room.join("Ben", late)
    s.clock.advance(30)
    s.llm.hold_casting.set()
    await _settle()
    assert s.room.state is RoundState.PLAYING
    assert s.room.round.remaining_s(s.clock()) == s.room.round.duration_s
    assert [m.player.name for m in s.out.of_type(PlayerJoinedMsg)] == ["Ben", "Al", "Bo"]
    targets = {s.room.round.goals[p.id].target_id for p in (s.ana, ben)}
    assert len(targets) == 2, "whoever joined meanwhile plays too"
    assert len(late.of_type(GoalMsg)) == 1
    assert "You love tests." in s.bots[0]._system  # pyright: ignore[reportPrivateUsage]
    assert len(s.out.of_type(ErrorMsg)) == 2, "nothing to apologise for"


async def test_a_goal_names_the_character_once_it_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Stage(bots=2)

    def deal(hunters: list[str], names: dict[str, str], *_: object) -> dict[str, Goal]:
        target = next(i for i in names if i != s.ana.id)
        return {hunters[0]: Goal("player", target, names[target])}

    monkeypatch.setattr("bol.game.room.assign_goals", deal)
    s.llm.cast = cast_call(character(1, "Al"), character(2, "Bo"))
    await s.start()
    goal = s.out.of_type(GoalMsg)[-1].goal
    assert goal is not None and goal.description == "Al"


async def test_a_refresh_while_waiting_keeps_the_goal() -> None:
    s = Stage()
    s.llm.hold_casting = asyncio.Event()
    s.room.start_round(s.ana.id)
    goal = s.room.round.goals[s.ana.id]
    s.room.leave(s.ana.id)
    out = FakeOutbox()
    again = s.room.join("Ana", out, s.ana.resume_token)
    assert again.id == s.ana.id
    s.llm.hold_casting.set()
    await _settle()
    assert s.room.state is RoundState.PLAYING
    assert s.room.round.goals[again.id].target_id == goal.target_id
    assert [m.reason for m in out.of_type(GoalMsg)] == ["assigned"]


async def test_a_target_who_leaves_while_waiting_is_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = Stage(bots=2)
    ben = s.room.join("Ben", FakeOutbox())
    lamp, key = Goal("object", "obj_lamp", "a lamp"), Goal("object", "obj_key", "a key")
    deals = iter([{s.ana.id: Goal("player", ben.id, "Ben"), ben.id: lamp}, {s.ana.id: key}])
    monkeypatch.setattr("bol.game.room.assign_goals", lambda *_: next(deals))  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    s.llm.hold_casting = asyncio.Event()
    s.room.start_round(s.ana.id)
    s.room.leave(ben.id)
    s.llm.hold_casting.set()
    await _settle()
    assert s.room.round.goals[s.ana.id] == key


async def test_closing_the_room_stops_the_casting() -> None:
    s = Stage()
    s.llm.hold_casting = asyncio.Event()
    s.room.start_round(s.ana.id)
    await asyncio.sleep(0)
    await s.room.stop()
    s.llm.hold_casting.set()
    await _settle()
    assert s.room.state is RoundState.GENERATING and not s.bots


async def test_the_host_hears_when_nothing_new_was_invented_and_casts_are_not_repeated() -> None:
    s = Stage(bots=2)
    await s.start()
    assert s.out.of_type(ErrorMsg)[-1].code == "no_new_characters"
    first = {b.personality.name for b in s.bots}
    s.clock.advance(s.room.round.duration_s)
    s.room.step()
    await s.start()
    assert not first & {b.personality.name for b in s.bots}
    assert all(name in s.llm.castings[-1].system for name in first)


async def test_bots_speak_the_language_of_the_room() -> None:
    s = Stage()
    s.room.theme = RoomTheme("fr", "A train station at night.")
    s.room.settings = GameSettings(("romantic",), 1)
    await s.start()
    s.room.say(s.ana.id, f"bonjour {s.bot.name}", None)
    await s.run(0.5)
    system = s.llm.requests[0].system
    assert "Speak French" in system
    assert "A train station at night." in system
    assert "Romantic. " in system
    s.llm.replies.append(LLMReply())  # no tool call: a failure
    s.room.say(s.ana.id, f"{s.bot.name} ?", None)
    await s.run(10, until=lambda: bool(s.said()))
    assert s.said() == [lost_thread("fr")]


# ---------------------------------------------------------------------- settings


async def test_only_the_host_configures_and_only_they_see_the_ideas() -> None:
    s = Stage()
    out = FakeOutbox()
    ben = s.room.join("Ben", out)
    assert not s.room.configure(ben.id, ["fun"], 5, [])
    assert out.of_type(ErrorMsg)[-1].code == "not_host"
    assert s.room.configure(s.ana.id, ["fun", "scary", "fun"], 5, ["a pirate"])
    seen = s.out.of_type(SettingsMsg)[-1]
    assert (seen.tones, seen.bot_count, seen.max_bots) == (["fun", "scary"], 5, 10)
    assert seen.characters == ["a pirate"]
    assert out.of_type(SettingsMsg)[-1] == seen.model_copy(update={"characters": []})
    s.room.leave(s.ana.id)
    assert out.of_type(SettingsMsg)[-1].characters == ["a pirate"], "Ben is the host now"


async def test_the_host_decides_how_many_bots_play() -> None:
    s = Stage(bots=1)
    s.room.configure(s.ana.id, [], 10, [])
    await s.start()
    assert len(s.bots) == 10
    assert len({p.name for p in s.room.players.values()}) == 11
    s.clock.advance(s.room.round.duration_s)
    s.room.step()
    s.room.configure(s.ana.id, [], 0, [])
    s.room.start_round(s.ana.id)
    assert s.room.state is RoundState.PLAYING, "nothing to wait for"
    assert len(s.room) == 1


async def test_a_crowd_does_not_answer_all_at_once() -> None:
    s = Stage(bots=10)
    await s.start()
    s.put(s.ana, 1.5, 1.5)
    for n, bot in enumerate(s.bots):  # within earshot, but too far for a conversation
        s.put(bot.player, 7.5, 1.5 + n * 0.1)
    s.llm.requests.clear()
    s.room.say(s.ana.id, "Hello? Anyone?", None)
    await s.run(2)
    assert len(s.llm.requests) == 2


async def _settle() -> None:
    for _ in range(20):
        await asyncio.sleep(0)
