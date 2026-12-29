"""Invents the cast of a round: one call to the model writes all characters at once, so they
differ from each other. Whatever goes wrong, every slot gets a character: written ones step in.
"""

import json
import logging
import random
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from bol.bots.counter_goals import CounterGoal
from bol.bots.personality import Personality, pick_personalities
from bol.bots.prompts import casting_prompt, sparks
from bol.game.settings import GameSettings, RoomTheme
from bol.llm.client import LLMError, LLMReply, LLMRequest
from bol.llm.scheduler import LLMScheduler

log = logging.getLogger(__name__)

TOOL_NAME = "cast"
Honesty = Literal["honest", "evasive", "deceitful"]

TOKENS_BASE = 1500
TOKENS_PER_CHARACTER = 350
PRIORITY = 0
"""As urgent as an answer to a human: a whole room is waiting."""


@dataclass(frozen=True)
class Cast:
    personalities: list[Personality]
    """One per secret, in the same order."""
    invented: int
    """How many are new; the others are written ones."""


class _Character(BaseModel):
    """What the model writes. Too long is cut rather than refused."""

    model_config = ConfigDict(extra="ignore")

    number: int = Field(description="The number of the line this character is for")
    name: str
    role: str
    backstory: str
    traits: list[str]
    honesty: Honesty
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
    return {
        "type": "function",
        "function": {
            "name": TOOL_NAME,
            "description": "Hand in the whole cast.",
            "parameters": {
                "type": "object",
                "properties": {"characters": {"type": "array", "items": character}},
                "required": ["characters"],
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
    timeout_s: float = 60.0,
    tags: Mapping[str, str] | None = None,
) -> Cast:
    """A character for each secret. ``avoid`` lists earlier characters, as "name, role"."""
    request = LLMRequest(
        system=casting_prompt(scene, theme, settings.tones, avoid),
        user=_brief(secrets, settings.characters, rng),
        tools=(TOOL,),
        tags={**(tags or {}), "trigger": "casting"},
        max_tokens=TOKENS_BASE + TOKENS_PER_CHARACTER * len(secrets),
        timeout_s=timeout_s,
    )
    found: dict[int, Personality] = {}
    try:
        found = _read(await scheduler.complete(request, PRIORITY), len(secrets))
    except LLMError as e:
        log.warning("no new characters from the model: %s", e)
    missing = [n for n in range(len(secrets)) if n not in found]
    if missing:
        log.warning("%d of %d characters are written ones", len(missing), len(secrets))
        names = [p.name for p in found.values()] + [a.split(",")[0] for a in avoid]
        spare = pick_personalities(len(missing), rng, names)
        return Cast(
            [found[n] if n in found else spare.pop() for n in range(len(secrets))], len(found)
        )
    return Cast([found[n] for n in range(len(secrets))], len(found))


def _brief(secrets: Sequence[CounterGoal], ideas: Sequence[str], rng: random.Random) -> str:
    """The numbered lines. Honesty and seeds are drawn here: left alone, models keep writing the
    same few characters."""
    honesty: list[Honesty] = []
    while len(honesty) < len(secrets):
        honesty += rng.sample(get_args(Honesty), 3)
    words = rng.sample(sparks(), len(secrets))
    # Ideas go to random slots, so the host cannot tell what their own characters hide.
    slots = rng.sample(range(len(secrets)), min(len(ideas), len(secrets)))
    idea_for = dict(zip(slots, ideas, strict=False))
    lines: list[str] = []
    for n, secret in enumerate(secrets):
        if n in idea_for:
            seed = f"Idea from the host: {json.dumps(idea_for[n], ensure_ascii=False)}"
            honest = "whatever suits the idea"
        else:
            seed, honest = f"Inspiration: {words[n]}", honesty[n]
        lines.append(f"{n + 1}. {seed}. Honesty: {honest}. Secret aim: {secret.text}")
    return "\n".join(lines)


def _read(reply: LLMReply, count: int) -> dict[int, Personality]:
    """Characters by slot. Unusable ones are left out, not the whole cast with them."""
    call = next((c for c in reply.tool_calls if c.name == TOOL_NAME), None)
    if call is None:
        raise LLMError("the answer contains no cast")
    try:
        arguments: Any = json.loads(call.arguments)
    except ValueError as e:
        raise LLMError("the cast is not valid JSON") from e
    entries: object = None
    if isinstance(arguments, dict):
        entries = cast(dict[str, Any], arguments).get("characters")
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
    return found
