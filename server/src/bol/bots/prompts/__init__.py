"""Prompts live in Markdown files next to this module, so changes to them can be reviewed."""

from functools import lru_cache
from importlib.resources import files
from string import Template

from bol.bots.counter_goals import CounterGoal
from bol.bots.personality import Personality

_HONESTY = {
    "honest": "But you are honest: you never lie, not even for your secret. You may refuse to "
    "answer, and if someone is kind or insists, you let a hint slip.",
    "evasive": "You avoid outright lies. You dodge, change the subject and answer beside the "
    "point, and you give in a little to people you like.",
    "deceitful": "You lie easily and convincingly to protect your secret: false directions, "
    "invented stories, fake help. If you are caught, you invent something better.",
}


@lru_cache
def _template(name: str) -> Template:
    return Template((files(__name__) / name).read_text(encoding="utf-8"))


def system_prompt(personality: Personality, name: str, goal: CounterGoal, scene: str) -> str:
    """``name`` is the bot's name in the room, which may differ from the character's."""
    return _template("system.md").substitute(
        name=name,
        role=personality.role,
        backstory=personality.backstory,
        traits=", ".join(personality.traits),
        speaking_style=personality.speaking_style,
        scene=scene,
        counter_goal=goal.text,
        honesty=_HONESTY[personality.honesty],
    )


def summary_prompt(name: str) -> str:
    return _template("summary.md").substitute(name=name)
