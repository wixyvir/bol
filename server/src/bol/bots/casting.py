"""Invents the cast of a round: one call to the model writes a shared story, then all characters
from it, so they belong together and differ from each other. Whatever goes wrong, every slot gets
a character: written ones step in.
"""

import json
import logging
import random
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Literal, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
)

from bol.bots.counter_goals import CounterGoal
from bol.bots.personality import (
    Honesty,
    Personality,
    draw_honesty,
    mentions,
    pick_personalities,
)
from bol.bots.prompts import casting_prompt, sparks
from bol.game.settings import GameSettings, RoomTheme
from bol.llm.client import LLMError, LLMReply, LLMRequest
from bol.llm.scheduler import LLMScheduler

log = logging.getLogger(__name__)

TOOL_NAME = "cast"

TOKENS_BASE = 6000
TOKENS_PER_CHARACTER = 900
"""Far more than a cast takes: the model reasons first, at times drafting all of it, and with no
room left for the answer the whole wait was for nothing. The timeout is what bounds the wait."""
CUT_SHORT = "the answer was cut short"
MAX_SETTING_CHARS = 300
MAX_STORY_CHARS = 1000
MAX_TIES_TOLD = 2
"""How many characters may have a tie to the same one, who hears about each of them."""
SAME_MATTER = 0.6
"""How alike two sentences are when they tell the same tie. In logged casts, repeated ones were
above 0.7 and those with something of their own below 0.5."""
INSPIRATIONS = 3
PRIORITY = 0
"""As urgent as an answer to a human: a whole room is waiting."""


@dataclass(frozen=True)
class Cast:
    personalities: list[Personality]
    """One per secret, in the same order."""
    invented: int
    """How many are new; the others are written ones."""
    story: str = ""
    """What this place is and what they are all caught up in, besides the room's context."""


class _Character(BaseModel):
    """What the model writes. Too long is cut rather than refused."""

    model_config = ConfigDict(extra="ignore")

    number: int = Field(description="The number of the line this character is for")
    name: str
    role: str
    backstory: str
    traits: list[str]
    honesty: Honesty
    voice: Literal["female", "male", ""] = Field(
        default="", description="The voice that suits them; empty if either would"
    )
    tie: str = Field(default="", description="What is between them and another character")
    tie_other_side: str = Field(default="", description="The same, told to that other character")
    speaking_style: str
    motive: str

    @field_validator("name")
    @classmethod
    def _plain_name(cls, v: str) -> str:
        return " ".join(v.split()).strip("\"'.")

    @field_validator("role")
    @classmethod
    def _only_the_role(cls, v: str, info: ValidationInfo) -> str:
        """Models like to write "You are Al, the baker", in any language: keep "the baker"."""
        name = info.data.get("name")
        if not name:
            return v
        return re.sub(rf"^\W*(\w+\s+){{0,3}}{re.escape(name)}\s*[,:]\s*", "", v).rstrip(" .")

    @field_validator("role", "backstory", "speaking_style", "motive")
    @classmethod
    def _short(cls, v: str) -> str:
        text = " ".join(v.split())
        if not text:
            raise ValueError("must not be empty")
        return text[:400]

    @field_validator("tie", "tie_other_side", mode="before")
    @classmethod
    def _optional(cls, v: object) -> str:
        """A bonus: without a usable one, the character still plays."""
        return " ".join(v.split())[:400] if isinstance(v, str) else ""

    @field_validator("voice", mode="before")
    @classmethod
    def _any_voice(cls, v: object) -> object:
        """Not worth losing a character over either."""
        return v if v in ("female", "male") else ""

    @field_validator("traits")
    @classmethod
    def _few(cls, v: list[str]) -> list[str]:
        return [" ".join(t.split())[:60] for t in v if t.strip()][:6]


def _tool() -> Mapping[str, Any]:
    character = _Character.model_json_schema()
    character.pop("description", None)
    character.pop("title", None)
    for prop in character["properties"].values():
        prop.pop("title", None)
    character["required"] += ["voice", "tie", "tie_other_side"]  # asked for, but not insisted on
    return {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": "Hand in the story and its whole cast.",
            "parameters": {
                "type": "object",
                "properties": {
                    "setting": {
                        "type": "string",
                        "description": "What this place is in the story, in one sentence",
                    },
                    "story": {
                        "type": "string",
                        "description": "What everybody here knows, in 3 to 5 sentences",
                    },
                    "characters": {"type": "array", "items": character},
                },
                "required": ["setting", "story", "characters"],
            },
        },
    }


TOOL: Mapping[str, Any] = _tool()


async def invent_cast(
    scheduler: LLMScheduler,
    secrets: Sequence[CounterGoal],
    settings: GameSettings,
    theme: RoomTheme,
    scene: str,
    rng: random.Random,
    avoid: Collection[str] = (),
    earlier_stories: Collection[str] = (),
    timeout_s: float = 120.0,
    tags: Mapping[str, str] | None = None,
    players: Collection[str] = (),
    things: Collection[str] = (),
) -> Cast:
    """A character for each secret. ``avoid`` lists earlier characters, as "name, role",
    ``players`` the names of the humans, which no character may take, and ``things`` the objects
    the story can be about."""
    drawn = draw_honesty(len(secrets), rng)
    # Ideas go to random slots, so the host cannot tell what their own characters hide.
    slots = rng.sample(range(len(secrets)), min(len(settings.characters), len(secrets)))
    ideas = dict(zip(slots, settings.characters, strict=False))
    request = LLMRequest(
        system=casting_prompt(
            scene,
            theme,
            settings.tones,
            rng.sample(sparks(), INSPIRATIONS),
            avoid,
            earlier_stories,
            things,
        ),
        user=_brief(secrets, drawn, ideas),
        tools=(TOOL,),
        tags={**(tags or {}), "trigger": "casting"},
        max_tokens=TOKENS_BASE + TOKENS_PER_CHARACTER * len(secrets),
        timeout_s=timeout_s,
    )
    found: dict[int, Personality] = {}
    other_sides: dict[int, str] = {}
    story = ""

    def read(reply: LLMReply) -> None:
        nonlocal story, found, other_sides
        story, found, other_sides = _read(reply, len(secrets), players)

    try:
        await scheduler.complete(request, PRIORITY, read)
        if not story:  # the characters were still written together: better than strangers
            log.warning("the cast came without a story")
    except LLMError as e:
        log.warning("no new characters from the model: %s", e)
    for n in found.keys() - ideas.keys():  # the draw decides who may lie, not the model
        if found[n].honesty != drawn[n]:
            log.info("%s was written %s, not %s", found[n].name, found[n].honesty, drawn[n])
            found[n] = found[n].model_copy(update={"honesty": drawn[n]})
    missing = [n for n in range(len(secrets)) if n not in found]
    if missing:
        log.warning("%d of %d characters are written ones", len(missing), len(secrets))
        earlier = [a.split(",")[0] for a in avoid]
        taken = [*players, *(p.name for p in found.values())]
        spare = pick_personalities([drawn[n] for n in missing], rng, taken, earlier)
        found |= dict(zip(missing, spare, strict=True))
    everyone = [found[n] for n in range(len(secrets))]
    return Cast(_tied(everyone, other_sides), len(everyone) - len(missing), story)


def _tied(everyone: Sequence[Personality], other_sides: Mapping[int, str]) -> list[Personality]:
    """Tell both ends of every tie about it. One to someone who did not make it into the cast is
    forgotten. When two characters are tied to each other over the same matter, each already has
    their side of it, and is not told twice.

    The model often hands a character the other side of the tie somebody has to them, instead of
    the other side of their own: that one is for them to hear."""
    ties: list[list[str]] = [[] for _ in everyone]
    told: list[list[str]] = [[] for _ in everyone]

    def tell(n: int, about: Personality, side: str) -> None:
        own = everyone[n].tie
        known = side in told[n] or (mentions(own, about.name) and _same_matter(side, own))
        if not known and len(told[n]) < MAX_TIES_TOLD:
            told[n].append(side)

    for n, p in enumerate(everyone):
        side = other_sides.get(n, "")
        others = [(m, o) for m, o in enumerate(everyone) if m != n]
        other = next((m for m, o in others if mentions(p.tie, o.name)), None)
        if other is not None:
            ties[n].append(p.tie)
            if mentions(side, p.name):
                tell(other, p, side)
        if not mentions(side, p.name):
            tied = (o for _, o in others if mentions(side, o.name) and mentions(o.tie, p.name))
            if (source := next(tied, None)) is not None:
                tell(n, source, side)
    return [
        p.model_copy(update={"tie": " ".join(own + heard)})
        for p, own, heard in zip(everyone, ties, told, strict=True)
    ]


def _same_matter(a: str, b: str) -> bool:
    return SequenceMatcher(None, a.casefold(), b.casefold()).ratio() >= SAME_MATTER


def _brief(
    secrets: Sequence[CounterGoal], drawn: Sequence[Honesty], ideas: Mapping[int, str]
) -> str:
    """The numbered lines. Honesty is drawn, because models left alone keep writing the same
    few characters. Only an idea from the host goes first: "a born liar" cannot be drawn honest."""
    lines: list[str] = []
    for n, secret in enumerate(secrets):
        if n in ideas:
            idea = f"Idea from the host: {json.dumps(ideas[n], ensure_ascii=False)}. "
            honest = "whatever suits the idea"
        else:
            idea, honest = "", drawn[n]
        lines.append(f"{n + 1}. {idea}Honesty: {honest}. Secret aim: {secret.text}")
    return "\n".join(lines)


def _read(
    reply: LLMReply, count: int, players: Collection[str]
) -> tuple[str, dict[int, Personality], dict[int, str]]:
    """The story, characters by slot, and the other side of their ties. Unusable ones are
    left out, not the whole cast."""
    call = next((c for c in reply.tool_calls if c.name == TOOL_NAME), None)
    if call is None:
        raise LLMError(CUT_SHORT if reply.cut_short else "the answer contains no cast")
    try:
        arguments: Any = json.loads(call.arguments)
    except ValueError as e:
        raise LLMError(CUT_SHORT if reply.cut_short else "the cast is not valid JSON") from e
    entries: object = None
    setting: object = None
    story: object = None
    if isinstance(arguments, dict):
        fields = cast(dict[str, Any], arguments)
        entries, setting, story = (fields.get(k) for k in ("characters", "setting", "story"))
    if not isinstance(entries, list):
        raise LLMError("the cast has no characters")
    found: dict[int, Personality] = {}
    other_sides: dict[int, str] = {}
    names = {name.casefold() for name in players}
    for entry in cast(list[Any], entries):
        try:
            character = _Character.model_validate(entry)
            personality = Personality(**character.model_dump(exclude={"number", "tie_other_side"}))
        except ValidationError as e:
            error = e.errors()[0]
            log.info("unusable character: %s %s", error["loc"], error["msg"])
            continue
        slot = character.number - 1
        if not 0 <= slot < count or slot in found or personality.name.casefold() in names:
            continue
        found[slot] = personality
        other_sides[slot] = character.tie_other_side
        names.add(personality.name.casefold())
    if not found:
        raise LLMError("no character in the cast is usable")
    told = _text(story, MAX_STORY_CHARS)
    if told:  # a setting alone is no story
        told = f"{_text(setting, MAX_SETTING_CHARS)} {told}".strip()
    return told, found, other_sides


def _text(value: object, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""
