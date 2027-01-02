"""Bots' secret goals, derived from the humans' goals.

Pure Python, like the humans' goals. Bots are told what to protect, never that somebody is
looking for it or who: this module is only given the goals, not their owners. Some guard
something nobody needs, so what a bot guards proves nothing. The others have affairs of their own,
or a round would be about nothing but hiding things.

Any bot can get any of them, so they ask for discretion, never for a lie: whether a bot may lie is
up to its honesty alone.
"""

import itertools
import math
import random
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Literal

from bol.game.goals import Goal
from bol.world.scene import Role, SceneManifest

CounterGoalKind = Literal[
    "hide_object",
    "mislead_place",
    "mislead_player",
    "guard_action",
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


def _guard_action(goal: Goal, scene: SceneManifest) -> CounterGoal:
    fixture = next(f for f in scene.fixtures if f.id == goal.target_id)
    what = f"{fixture.description or fixture.id} ({fixture.id})"

    def named(*ids: str | None) -> str:
        found = [o for o in scene.objects if o.id in ids]
        return " and ".join(f"{o.description or o.id} ({o.id})" for o in found)

    def with_role(role: Role) -> str:
        return named(*(o.id for o in scene.objects if o.role == role))

    match fixture.kind:
        case "fire":
            text = (
                f"You do not want a fire here tonight: {what} must stay out. Keep "
                f"{with_role('tinder')} out of people's hands, talk them out of it, and if it "
                f"burns all the same, put it out with {with_role('vessel')}, full of water."
            )
        case "water":
            text = (
                f"You do not want anybody to carry water away from {what}. Keep "
                f"{with_role('vessel')} out of people's hands, or give them something else to do."
            )
        case _:
            text = (
                f"Nobody should look into {what}. Keep what opens it out of people's hands, "
                f"{named(fixture.key, fixture.forced_by)}, or lead them away from it. If it is "
                "open, close it."
            )
    return CounterGoal("guard_action", goal.target_id, f"{text} Never say that you mind.")


def _counter(goal: Goal, scene: SceneManifest) -> CounterGoal:
    what = goal.description
    match goal.kind:
        case "object":
            return CounterGoal(
                "hide_object",
                goal.target_id,
                f"You want {what} ({goal.target_id}) for yourself. Keep it hidden: take it to "
                "your quiet spot, or put it in a container and close that, which is safer than "
                "the grass. Do not tell people where it is. Then leave it alone: going back to "
                "check shows everyone the way.",
            )
        case "place":
            return CounterGoal(
                "mislead_place",
                goal.target_id,
                f"You do not want people at {what} ({goal.target_id}). Keep them away from it: "
                "suggest somewhere else to go, or keep them busy.",
            )
        case "player":
            return CounterGoal(
                "mislead_player",
                goal.target_id,
                f"You owe {what} ({goal.target_id}) a favour. If anyone asks where {what} is, "
                "make sure that they do not find out from you.",
            )
        case "action":
            return _guard_action(goal, scene)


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
        "hear for more, and keep it to yourself that you are collecting it.",
    )


def _collector(bot_id: str) -> CounterGoal:
    return CounterGoal(
        "collector",
        bot_id,
        "You want to have held every object in this place at least once. Talk people out of what "
        "they carry, and keep it to yourself that it is a collection.",
    )


def _gather(bot_id: str) -> CounterGoal:
    return CounterGoal(
        "gather",
        bot_id,
        "You are sure that something is about to happen, and you want as many people as you can "
        "in one spot of your choice when it does. Bring them there, and keep your "
        "reason to yourself.",
    )


def _matchmaker(bot_id: str) -> CounterGoal:
    return CounterGoal(
        "matchmaker",
        bot_id,
        "You have decided that two people here belong together, as friends, rivals or more. Pick "
        "them, get them to talk to each other, and keep it to yourself that it is your plan.",
    )


_OWN_AFFAIRS = (_avoid_strangers, _gossip, _collector, _gather, _matchmaker)
"""For bots with nothing to guard, about half of them. A bot that players look for always gets the
first one, so it must also turn up when nobody looks for that bot."""


def _decoys(kinds: list[list[Goal]], targets: Collection[str], rng: random.Random) -> list[Goal]:
    """What nobody is looking for, one of each kind in turn: there are more objects than anything
    else, and they would crowd out the rest."""
    piles = [[g for g in kind if g.target_id not in targets] for kind in kinds]
    for pile in piles:
        rng.shuffle(pile)
    rng.shuffle(piles)
    return [g for turn in itertools.zip_longest(*piles) for g in turn if g is not None]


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
    kinds = [
        [Goal("object", o.id, o.description or o.id) for o in scene.objects],
        [Goal("place", p.id, p.description or p.id) for p in scene.places if p.goal],
        [Goal("player", i, n) for i, n in names.items() if i not in bot_ids],
        [Goal("action", f.id, f.task) for f in scene.fixtures if f.task],
    ]
    rng.shuffle(free)
    rng.shuffle(real)
    guards = max(math.ceil(len(free) / 2), len(real) + 1)  # at least one decoy, if it can be
    wanted = real + _decoys(kinds, targets, rng)
    wanted = wanted[:guards]
    for bot_id, goal in zip(free, wanted, strict=False):
        assigned[bot_id] = _counter(goal, scene)
    affairs = rng.sample(_OWN_AFFAIRS, len(_OWN_AFFAIRS))
    for bot_id, affair in zip(free[len(wanted) :], itertools.cycle(affairs), strict=False):
        assigned[bot_id] = affair(bot_id)
    return assigned
