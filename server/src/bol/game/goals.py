"""Secret goals: which target each human has to find.

Pure Python on purpose: goals decide who wins, so they never depend on the LLM. Targets are
unique within a round, two humans never share one.
"""

import random
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from bol.world.scene import SceneManifest

GoalKind = Literal["player", "object", "place", "action"]

MIN_PLAYERS_FOR_PLAYER_GOALS = 3
"""With two players, "find the other one" is not a search."""


@dataclass(frozen=True)
class Goal:
    kind: GoalKind
    target_id: str
    description: str
    """What the player has to find, e.g. "a dented brass lantern" or a player's name. For an action,
    what they have to do, e.g. "Light the campfire"; ``target_id`` is what they do it with."""


def possible_goals(
    player_id: str, players: Mapping[str, str], scene: SceneManifest
) -> dict[GoalKind, list[Goal]]:
    """Every goal ``player_id`` could get, by kind. ``players`` maps ids to display names."""
    goals: dict[GoalKind, list[Goal]] = {
        "object": [Goal("object", o.id, o.description or o.id) for o in scene.objects],
        "place": [Goal("place", p.id, p.description or p.id) for p in scene.places if p.goal],
        "action": [Goal("action", f.id, f.task) for f in scene.fixtures if f.task],
        "player": [],
    }
    if len(players) >= MIN_PLAYERS_FOR_PLAYER_GOALS:
        goals["player"] = [Goal("player", i, n) for i, n in players.items() if i != player_id]
    return goals


def assign_goals(
    hunters: Sequence[str],
    players: Mapping[str, str],
    scene: SceneManifest,
    rng: random.Random,
    taken: Collection[str] = (),
) -> dict[str, Goal]:
    """Give each hunter a random goal whose target nobody else has.

    Each hunter ranks the kinds, then the targets within a kind, at random, so kinds are equally
    likely however many targets each has. Bipartite matching (Kuhn's algorithm) then settles
    conflicts: a hunter only goes without a goal when there truly are not enough targets.
    """
    wishes: dict[str, list[Goal]] = {}
    for hunter in hunters:
        by_kind = list(possible_goals(hunter, players, scene).values())
        rng.shuffle(by_kind)
        wishes[hunter] = [
            goal
            for goals in by_kind
            for goal in rng.sample(goals, len(goals))
            if goal.target_id not in taken
        ]

    owner: dict[str, tuple[str, Goal]] = {}  # target id -> (hunter, goal)

    def settle(hunter: str, seen: set[str]) -> bool:
        for goal in wishes[hunter]:
            if goal.target_id in seen:
                continue
            seen.add(goal.target_id)
            current = owner.get(goal.target_id)
            if current is None or settle(current[0], seen):
                owner[goal.target_id] = (hunter, goal)
                return True
        return False

    for hunter in hunters:
        settle(hunter, set())
    return {hunter: goal for hunter, goal in owner.values()}
