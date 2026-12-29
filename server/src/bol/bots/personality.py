"""Who a bot is. Hand-written for now; milestone 4 generates the same model with the LLM."""

import random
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


@lru_cache
def written_personalities() -> tuple[Personality, ...]:
    raw = (files("bol.bots") / "personalities.json").read_bytes()
    return tuple(TypeAdapter(list[Personality]).validate_json(raw))


def pick_personalities(count: int, rng: random.Random) -> list[Personality]:
    """A random cast. Characters only repeat when there are more bots than characters."""
    cast = written_personalities()
    picked: list[Personality] = []
    while len(picked) < count:
        picked += rng.sample(cast, min(count - len(picked), len(cast)))
    return picked
