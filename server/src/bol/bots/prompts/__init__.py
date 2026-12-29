"""Prompts live in Markdown files next to this module, so changes to them can be reviewed."""

import json
from collections.abc import Collection, Sequence
from functools import lru_cache
from importlib.resources import files
from string import Template

from bol.bots.counter_goals import CounterGoal
from bol.bots.personality import Personality
from bol.game.settings import Language, RoomTheme, Tone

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


_LANGUAGES: dict[Language, str] = {
    "en": "English",
    "fr": "French",
    "es": "Spanish",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
}

_LOST_THREAD: dict[Language, str] = {
    "en": "Sorry, I lost my train of thought. What were you saying?",
    "fr": "Pardon, j'ai perdu le fil. Vous disiez ?",
    "es": "Perdón, he perdido el hilo. ¿Qué decías?",
    "de": "Entschuldigung, ich habe den Faden verloren. Was hast du gesagt?",
    "it": "Scusa, ho perso il filo. Cosa dicevi?",
    "pt": "Desculpa, perdi o fio à meada. O que dizias?",
    "nl": "Sorry, ik ben de draad kwijt. Wat zei je?",
}


def lost_thread(language: Language) -> str:
    """Said when the model gives no answer to a human."""
    return _LOST_THREAD[language]


def _context(theme: RoomTheme) -> str:
    if not theme.context:
        return ""
    return f"The story of this game, which everyone here knows: {theme.context}"


@lru_cache
def _tones() -> dict[str, str]:
    return json.loads((files(__name__) / "tones.json").read_text(encoding="utf-8"))


@lru_cache
def sparks() -> tuple[str, ...]:
    """Random words that push each new character somewhere else."""
    return tuple(json.loads((files(__name__) / "sparks.json").read_text(encoding="utf-8")))


def mood(tones: Sequence[Tone]) -> str:
    return "\n".join(f"- {tone.capitalize()}. {_tones()[tone]}" for tone in tones)


def system_prompt(
    personality: Personality,
    name: str,
    goal: CounterGoal,
    scene: str,
    theme: RoomTheme,
    tones: Sequence[Tone],
) -> str:
    """``name`` is the bot's name in the room, which may differ from the character's."""
    return _template("system.md").substitute(
        name=name,
        role=personality.role,
        backstory=personality.backstory,
        traits=", ".join(personality.traits),
        speaking_style=personality.speaking_style,
        scene=scene,
        context=_context(theme),
        language=_LANGUAGES[theme.language],
        mood=f"The mood of this game, in what you say and do:\n{mood(tones)}" if tones else "",
        counter_goal=goal.text,
        motive=personality.motive,
        honesty=_HONESTY[personality.honesty],
    )


def casting_prompt(
    scene: str, theme: RoomTheme, tones: Sequence[Tone], avoid: Collection[str]
) -> str:
    """Asks for a new cast. ``avoid`` lists the characters of earlier rounds."""
    return _template("casting.md").substitute(
        scene=scene,
        context=_context(theme),
        language=_LANGUAGES[theme.language],
        mood=mood(tones) or "Whatever suits the place.",
        avoid="- They were in earlier games. Invent others, unlike them: " + "; ".join(avoid) + "."
        if avoid
        else "",
    )


def summary_prompt(name: str) -> str:
    return _template("summary.md").substitute(name=name)
