"""Bots' secret goals, derived from the humans' goals.

Pure Python, like the humans' goals. Bots are told what to protect, never that somebody is
looking for it or who: this module is only given the goals, not their owners. Bots left over
guard something nobody needs, so what a bot guards proves nothing.
"""

import random
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Literal

from bol.game.goals import Goal
from bol.world.scene import SceneManifest

CounterGoalKind = Literal["hide_object", "mislead_place", "mislead_player", "avoid_strangers"]


@dataclass(frozen=True)
class CounterGoal:
    kind: CounterGoalKind
    target_id: str
    text: str
    """Told to the bot, in the second person."""


def _counter(goal: Goal) -> CounterGoal:
    what = goal.description
    match goal.kind:
        case "object":
            return CounterGoal(
                "hide_object",
                goal.target_id,
                f"You want {what} ({goal.target_id}) for yourself. Keep it hidden: carry it off "
                "to where nobody looks, drop it there, and do not tell people where it is.",
            )
        case "place":
            return CounterGoal(
                "mislead_place",
                goal.target_id,
                f"You do not want people at {what} ({goal.target_id}). Keep them away from it: "
                "send them somewhere else, or keep them busy.",
            )
        case "player":
            return CounterGoal(
                "mislead_player",
                goal.target_id,
                f"You owe {what} ({goal.target_id}) a favour. If anyone asks where {what} is, "
                "make sure that they do not find out from you.",
            )


def _avoid_strangers(bot_id: str) -> CounterGoal:
    return CounterGoal(
        "avoid_strangers",
        bot_id,
        "You do not want strangers to get close to you. Keep your distance, walk away when "
        "someone comes near, and be cagey about who you are.",
    )


def assign_counter_goals(
    bot_ids: Collection[str],
    goals: Collection[Goal],
    names: Mapping[str, str],
    scene: SceneManifest,
    rng: random.Random,
) -> dict[str, CounterGoal]:
    """One counter-goal per bot. A bot that is itself a target always avoids strangers."""
    targets = {g.target_id for g in goals}
    assigned = {b: _avoid_strangers(b) for b in bot_ids if b in targets}
    free = [b for b in bot_ids if b not in assigned]
    real = [g for g in goals if g.target_id not in assigned]
    decoys = [
        *(Goal("object", o.id, o.description or o.id) for o in scene.objects),
        *(Goal("place", p.id, p.description or p.id) for p in scene.places),
        *(Goal("player", i, n) for i, n in names.items() if i not in bot_ids),
    ]
    decoys = [d for d in decoys if d.target_id not in targets]
    rng.shuffle(free)
    rng.shuffle(real)
    rng.shuffle(decoys)
    wanted = real + decoys
    for bot_id, goal in zip(free, wanted, strict=False):
        assigned[bot_id] = _counter(goal)
    for bot_id in free[len(wanted) :]:
        assigned[bot_id] = _avoid_strangers(bot_id)
    return assigned
