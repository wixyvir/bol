"""Who a bot is. The model invents a new cast for each round, see :mod:`bol.bots.casting`; the
hand-written characters here stand in when it cannot."""

import random
import re
from collections.abc import Collection
from functools import lru_cache
from importlib.resources import files
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from bol.net.protocol import DisplayName


class Personality(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: DisplayName
    role: str = Field(description="Who they are in the scene, e.g. 'the well keeper'")
    backstory: str
    traits: list[str] = Field(min_length=1)
    honesty: Literal["honest", "evasive", "deceitful"]
    """How far they go for their secret: refuse to lie, dodge the question, or lie outright."""
    speaking_style: str
    voice: Literal["female", "male", ""] = ""
    """What they sound like to players who listen; empty for no preference."""
    tie: str = ""
    """What is between them and other characters of the cast, in the second person."""
    motive: str = ""
    """Why their secret matters to them, in the second person. Written characters have neither."""


@lru_cache
def written_personalities() -> tuple[Personality, ...]:
    raw = (files("bol.bots") / "personalities.json").read_bytes()
    return tuple(TypeAdapter(list[Personality]).validate_json(raw))


def pick_personalities(
    count: int, rng: random.Random, avoid: Collection[str] = ()
) -> list[Personality]:
    """A random written cast. Names in ``avoid`` come last; characters only repeat when there are
    more bots than characters."""
    cast = written_personalities()
    avoided = {name.casefold() for name in avoid}
    fresh = [p for p in cast if p.name.casefold() not in avoided]
    used = [p for p in cast if p.name.casefold() in avoided]
    picked = rng.sample(fresh, len(fresh)) + rng.sample(used, len(used))
    while len(picked) < count:
        picked += rng.sample(cast, len(cast))
    return picked[:count]


def mentions(text: str, name: str) -> bool:
    """Whether a text names someone, as a word of its own: "always" does not name Al."""
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE) is not None
