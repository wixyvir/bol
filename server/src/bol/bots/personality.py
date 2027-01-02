"""Who a bot is. The model invents a new cast for each round, see :mod:`bol.bots.casting`; the
hand-written characters here stand in when it cannot."""

import random
import re
from collections.abc import Collection, Sequence
from functools import lru_cache
from importlib.resources import files
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from bol.net.protocol import DisplayName

Honesty = Literal["honest", "evasive", "deceitful"]
"""How far they go for their secret: refuse to lie, dodge the question, or lie outright."""


class Personality(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: DisplayName
    role: str = Field(description="Who they are in the scene, e.g. 'the well keeper'")
    backstory: str
    traits: list[str] = Field(min_length=1)
    honesty: Honesty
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


def draw_honesty(count: int, rng: random.Random) -> list[Honesty]:
    """As many of each as can be, in random order: about one in three may lie."""
    honesty: list[Honesty] = []
    while len(honesty) < count:
        honesty += rng.sample(get_args(Honesty), 3)
    return honesty[:count]


def pick_personalities(
    honesty: Sequence[Honesty],
    rng: random.Random,
    taken: Collection[str] = (),
    earlier: Collection[str] = (),
) -> list[Personality]:
    """Random written characters, each as honest as asked. They repeat, or have a name in
    ``taken``, only when no other is left; those in ``earlier`` come back when no other is as
    honest."""
    gone = {name.casefold() for name in taken}
    seen = {name.casefold() for name in earlier}
    cast = written_personalities()
    picked: list[Personality] = []
    for wanted in honesty:

        def drawbacks(p: Personality, wanted: Honesty = wanted) -> tuple[bool, bool, bool]:
            name = p.name.casefold()
            return name in gone, p.honesty != wanted, name in seen

        best = min(rng.sample(cast, len(cast)), key=drawbacks)
        gone.add(best.name.casefold())
        picked.append(best.model_copy(update={"honesty": wanted}))
    return picked


def mentions(text: str, name: str) -> bool:
    """Whether a text names someone, as a word of its own: "always" does not name Al."""
    return re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE) is not None
