"""One round: its state, timer, secret goals and finishers. No networking in here."""

from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Literal

from bol.game.goals import Goal
from bol.game.state import RoundState

EndReason = Literal["podium_full", "all_finished", "time_up"]


@dataclass
class Finisher:
    player_id: str
    name: str
    time_s: float
    goal: Goal


@dataclass
class Round:
    duration_s: float
    podium_size: int
    state: RoundState = RoundState.LOBBY
    started_at: float = 0.0
    end_reason: EndReason | None = None
    goals: dict[str, Goal] = field(default_factory=dict[str, Goal])
    """Goal per player id. Finishers keep theirs; players without an entry only watch."""
    finishers: list[Finisher] = field(default_factory=list[Finisher])
    """In finishing order: index 0 won."""
    _away: dict[str, tuple[str, Goal]] = field(default_factory=dict[str, tuple[str, Goal]])
    """Goals of players who left mid-round, by casefolded name (see :meth:`come_back`)."""

    @property
    def playing(self) -> bool:
        return self.state is RoundState.PLAYING

    def start(self, goals: dict[str, Goal], now: float) -> None:
        self.state = RoundState.PLAYING
        self.started_at = now
        self.end_reason = None
        self.goals = dict(goals)
        self.finishers = []
        self._away = {}

    def remaining_s(self, now: float) -> float | None:
        if not self.playing:
            return None
        return max(self.started_at + self.duration_s - now, 0.0)

    def has_finished(self, player_id: str) -> bool:
        return any(f.player_id == player_id for f in self.finishers)

    def taken_targets(self) -> set[str]:
        """Targets no new goal may use: they belong, or belonged, to someone this round."""
        away = [goal for _, goal in self._away.values()]
        return {
            g.target_id for g in [*self.goals.values(), *away, *(f.goal for f in self.finishers)]
        }

    def try_finish(self, player_id: str, name: str, target_id: str, now: float) -> bool:
        """Complete the player's goal if ``target_id`` is what they are looking for."""
        goal = self.goals.get(player_id)
        if (
            not self.playing
            or goal is None
            or goal.target_id != target_id
            or self.has_finished(player_id)
        ):
            return False
        self.finishers.append(Finisher(player_id, name, now - self.started_at, goal))
        return True

    def check_end(self, present: Collection[str], now: float) -> bool:
        """End the round if an end condition is met. True when it ended just now."""
        if not self.playing:
            return False
        hunters = [p for p in present if p in self.goals]
        if len(self.finishers) >= self.podium_size:
            self.end_reason = "podium_full"
        elif self.finishers and hunters and all(self.has_finished(p) for p in hunters):
            self.end_reason = "all_finished"
        elif self.remaining_s(now) == 0:
            self.end_reason = "time_up"
        else:
            return False
        self.state = RoundState.ENDED
        return True

    # A page refresh is a leave followed by a join under a new player id. Goals are kept by
    # name meanwhile, so refreshing neither rerolls a goal nor lets a finisher finish twice.

    def go_away(self, player_id: str, name: str) -> None:
        goal = self.goals.pop(player_id, None)
        if self.playing and goal is not None:
            self._away[name.casefold()] = (player_id, goal)

    def come_back(self, player_id: str, name: str) -> Goal | None:
        """Hand a returning player the goal they left with, under their new id."""
        entry = self._away.pop(name.casefold(), None)
        if not self.playing or entry is None:
            return None
        old_id, goal = entry
        self.goals[player_id] = goal
        for finisher in self.finishers:
            if finisher.player_id == old_id:
                finisher.player_id = player_id
        return goal
