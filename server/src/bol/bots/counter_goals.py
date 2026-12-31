"""Bots' secret goals, derived from the humans' goals.

Pure Python, like the humans' goals. Bots are told what to protect, never that somebody is
looking for it or who: this module is only given the goals, not their owners. Bots left over
guard something nobody needs, so what a bot guards proves nothing.
"""

import itertools
import random
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Literal

from bol.game.goals import Goal
from bol.world.scene import SceneManifest

CounterGoalKind = Literal[
    "hide_object",
    "mislead_place",
    "mislead_player",
    "avoid_strangers",
    "gossip",
    "collector",
    "gather",
    "matchmaker",
]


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
                "to where nobody looks, drop it there, and do not tell people where it is. Then "
                "leave it alone: going back to check shows everyone the way.",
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


def _gossip(bot_id: str) -> CounterGoal:
    return CounterGoal(
        "gossip",
        bot_id,
        "You want to know what everyone is really after. Get people to tell you, trade what you "
        "hear for more, and never admit that you are collecting it.",
    )


def _collector(bot_id: str) -> CounterGoal:
    return CounterGoal(
        "collector",
        bot_id,
        "You want to have held every object in this place at least once. Talk people out of what "
        "they carry, and do not let on that it is a collection.",
    )


def _gather(bot_id: str) -> CounterGoal:
    return CounterGoal(
        "gather",
        bot_id,
        "You are sure that something is about to happen, and you want as many people as you can "
        "in one spot of your choice when it does. Bring them there under some pretext.",
    )


def _matchmaker(bot_id: str) -> CounterGoal:
    return CounterGoal(
        "matchmaker",
        bot_id,
        "You have decided that two people here belong together, as friends, rivals or more. Pick "
        "them, and get them to talk to each other without noticing that it is your doing.",
    )


_OWN_AFFAIRS = (_avoid_strangers, _gossip, _collector, _gather, _matchmaker)
"""For bots with nothing to guard. A bot that players look for always gets the first one, so it
must also turn up when nobody looks for that bot."""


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
        *(Goal("place", p.id, p.description or p.id) for p in scene.places if p.goal),
        *(Goal("player", i, n) for i, n in names.items() if i not in bot_ids),
    ]
    decoys = [d for d in decoys if d.target_id not in targets]
    rng.shuffle(free)
    rng.shuffle(real)
    rng.shuffle(decoys)
    wanted = real + decoys
    for bot_id, goal in zip(free, wanted, strict=False):
        assigned[bot_id] = _counter(goal)
    affairs = rng.sample(_OWN_AFFAIRS, len(_OWN_AFFAIRS))
    for bot_id, affair in zip(free[len(wanted) :], itertools.cycle(affairs), strict=False):
        assigned[bot_id] = affair(bot_id)
    return assigned
