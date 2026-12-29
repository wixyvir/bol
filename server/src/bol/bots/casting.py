"""Invents the cast of a round: one call to the model writes a shared story, then all characters
from it, so they belong together and differ from each other. Whatever goes wrong, every slot gets
a character: written ones step in.
"""

import json
import logging
import random
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from bol.bots.counter_goals import CounterGoal
from bol.bots.personality import Personality, mentions, pick_personalities
from bol.bots.prompts import casting_prompt, sparks
from bol.game.settings import GameSettings, RoomTheme
from bol.llm.client import LLMError, LLMReply, LLMRequest
from bol.llm.scheduler import LLMScheduler

log = logging.getLogger(__name__)

TOOL_NAME = "cast"
Honesty = Literal["honest", "evasive", "deceitful"]

TOKENS_BASE = 1800
TOKENS_PER_CHARACTER = 400
MAX_STORY_CHARS = 1000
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
    """What they are all caught up in, besides the room's context."""


class _Character(BaseModel):
    """What the model writes. Too long is cut rather than refused."""

    model_config = ConfigDict(extra="ignore")

    number: int = Field(description="The number of the line this character is for")
    name: str
    role: str
    backstory: str
    traits: list[str]
    honesty: Honesty
    tie: str = Field(default="", description="What is between them and another character")
    speaking_style: str
    motive: str

    @field_validator("name")
    @classmethod
    def _plain_name(cls, v: str) -> str:
        return " ".join(v.split()).strip("\"'.")

    @field_validator("role", "backstory", "speaking_style", "motive")
    @classmethod
    def _short(cls, v: str) -> str:
        text = " ".join(v.split())
        if not text:
            raise ValueError("must not be empty")
        return text[:400]

    @field_validator("tie", mode="before")
    @classmethod
    def _optional(cls, v: object) -> str:
        """A bonus: without a usable one, the character still plays."""
        return " ".join(v.split())[:400] if isinstance(v, str) else ""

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
    character["required"].append("tie")  # asked for, but not insisted on
    return {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": "Hand in the story and its whole cast.",
            "parameters": {
                "type": "object",
                "properties": {
                    "story": {
                        "type": "string",
                        "description": "What everybody here knows, in 3 to 5 sentences",
                    },
                    "characters": {"type": "array", "items": character},
                },
                "required": ["story", "characters"],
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
    timeout_s: float = 60.0,
    tags: Mapping[str, str] | None = None,
) -> Cast:
    """A character for each secret. ``avoid`` lists earlier characters, as "name, role"."""
    request = LLMRequest(
        system=casting_prompt(
            scene, theme, settings.tones, rng.sample(sparks(), INSPIRATIONS), avoid, earlier_stories
        ),
        user=_brief(secrets, settings.characters, rng),
        tools=(TOOL,),
        tags={**(tags or {}), "trigger": "casting"},
        max_tokens=TOKENS_BASE + TOKENS_PER_CHARACTER * len(secrets),
        timeout_s=timeout_s,
    )
    found: dict[int, Personality] = {}
    story = ""

    def read(reply: LLMReply) -> None:
        nonlocal story, found
        story, found = _read(reply, len(secrets))

    try:
        await scheduler.complete(request, PRIORITY, read)
        if not story:  # the characters were still written together: better than strangers
            log.warning("the cast came without a story")
    except LLMError as e:
        log.warning("no new characters from the model: %s", e)
    missing = [n for n in range(len(secrets)) if n not in found]
    if missing:
        log.warning("%d of %d characters are written ones", len(missing), len(secrets))
        names = [p.name for p in found.values()] + [a.split(",")[0] for a in avoid]
        spare = pick_personalities(len(missing), rng, names)
        found |= {n: spare.pop() for n in missing}
    everyone = [found[n] for n in range(len(secrets))]
    return Cast(
        [_with_known_tie(p, everyone) for p in everyone], len(everyone) - len(missing), story
    )


def _with_known_tie(personality: Personality, everyone: Sequence[Personality]) -> Personality:
    """Forget a tie to someone who did not make it into the cast."""
    if any(mentions(personality.tie, p.name) for p in everyone if p is not personality):
        return personality
    return personality.model_copy(update={"tie": ""})


def _brief(secrets: Sequence[CounterGoal], ideas: Sequence[str], rng: random.Random) -> str:
    """The numbered lines. Honesty is drawn here, because models left alone keep writing the same
    few characters. Only an idea from the host goes first: "a born liar" cannot be drawn honest."""
    honesty: list[Honesty] = []
    while len(honesty) < len(secrets):
        honesty += rng.sample(get_args(Honesty), 3)
    # Ideas go to random slots, so the host cannot tell what their own characters hide.
    slots = rng.sample(range(len(secrets)), min(len(ideas), len(secrets)))
    idea_for = dict(zip(slots, ideas, strict=False))
    lines: list[str] = []
    for n, secret in enumerate(secrets):
        if n in idea_for:
            idea = f"Idea from the host: {json.dumps(idea_for[n], ensure_ascii=False)}. "
            honest = "whatever suits the idea"
        else:
            idea, honest = "", honesty[n]
        lines.append(f"{n + 1}. {idea}Honesty: {honest}. Secret aim: {secret.text}")
    return "\n".join(lines)


def _read(reply: LLMReply, count: int) -> tuple[str, dict[int, Personality]]:
    """The story, and characters by slot. Unusable ones are left out, not the whole cast."""
    call = next((c for c in reply.tool_calls if c.name == TOOL_NAME), None)
    if call is None:
        raise LLMError("the answer contains no cast")
    try:
        arguments: Any = json.loads(call.arguments)
    except ValueError as e:
        raise LLMError("the cast is not valid JSON") from e
    entries: object = None
    story: object = None
    if isinstance(arguments, dict):
        fields = cast(dict[str, Any], arguments)
        entries, story = fields.get("characters"), fields.get("story")
    if not isinstance(entries, list):
        raise LLMError("the cast has no characters")
    found: dict[int, Personality] = {}
    names: set[str] = set()
    for entry in cast(list[Any], entries):
        try:
            character = _Character.model_validate(entry)
            personality = Personality(**character.model_dump(exclude={"number"}))
        except ValidationError as e:
            error = e.errors()[0]
            log.info("unusable character: %s %s", error["loc"], error["msg"])
            continue
        slot = character.number - 1
        if not 0 <= slot < count or slot in found or personality.name.casefold() in names:
            continue
        found[slot] = personality
        names.add(personality.name.casefold())
    if not found:
        raise LLMError("no character in the cast is usable")
    return " ".join(story.split())[:MAX_STORY_CHARS] if isinstance(story, str) else "", found
