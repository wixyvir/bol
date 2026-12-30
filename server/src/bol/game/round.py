"""One round: its state, timer, secret goals and finishers. No networking in here."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Literal

from bol.game.goals import Goal
from bol.game.state import RoundState

EndReason = Literal["podium_full", "all_finished", "nobody_searching", "time_up"]


@dataclass
class Finisher:
    player_id: str
    time_s: float


@dataclass
class Round:
    duration_s: float
    podium_size: int
    rejoin_grace_s: float = 30.0
    """How long the round waits for a searcher who left, so a page refresh never ends it."""
    state: RoundState = RoundState.LOBBY
    started_at: float = 0.0
    end_reason: EndReason | None = None
    goals: dict[str, Goal] = field(default_factory=dict[str, Goal])
    """Goal per player id. Kept for finishers and for players who left, who may come back;
    players without an entry only watch."""
    names: dict[str, str] = field(default_factory=dict[str, str])
    """Display names of everyone who got a goal, so the podium can list those who left."""
    finishers: list[Finisher] = field(default_factory=list[Finisher])
    """In finishing order: index 0 won."""
    _left_at: dict[str, float] = field(default_factory=dict[str, float])

    @property
    def playing(self) -> bool:
        return self.state is RoundState.PLAYING

    def prepare(self, goals: Mapping[str, Goal], names: Mapping[str, str]) -> None:
        """Goals are dealt, but nobody plays yet."""
        self.state = RoundState.GENERATING
        self.end_reason = None
        self.goals = dict(goals)
        self.names = {player_id: names[player_id] for player_id in goals}
        self.finishers = []
        self._left_at = {}

    def play(self, now: float) -> None:
        self.state = RoundState.PLAYING
        self.started_at = now

    def remaining_s(self, now: float) -> float | None:
        if not self.playing:
            return None
        return max(self.started_at + self.duration_s - now, 0.0)

    def has_finished(self, player_id: str) -> bool:
        return any(f.player_id == player_id for f in self.finishers)

    def taken_targets(self) -> set[str]:
        """Targets no new goal may use: they belong to someone this round, present or not."""
        return {g.target_id for g in self.goals.values()}

    def set_goal(self, player_id: str, name: str, goal: Goal) -> None:
        self.goals[player_id] = goal
        self.names[player_id] = name

    def try_finish(self, player_id: str, target_id: str, now: float) -> bool:
        """Complete the player's goal if ``target_id`` is what they are looking for."""
        goal = self.goals.get(player_id)
        if (
            not self.playing
            or self.remaining_s(now) == 0  # past the deadline, even if no tick noticed yet
            or goal is None
            or goal.target_id != target_id
            or self.has_finished(player_id)
        ):
            return False
        self.finishers.append(Finisher(player_id, now - self.started_at))
        return True

    def check_end(self, present: Collection[str], now: float) -> bool:
        """End the round if an end condition is met. True when it ended just now."""
        if not self.playing:
            return False
        searching = any(
            not self.has_finished(p) and (p in present or self._may_return(p, now))
            for p in self.goals
        )
        if len(self.finishers) >= self.podium_size:
            self.end_reason = "podium_full"
        elif present and not searching:
            self.end_reason = "all_finished" if self.finishers else "nobody_searching"
        elif self.remaining_s(now) == 0:
            self.end_reason = "time_up"
        else:
            return False
        self.state = RoundState.ENDED
        return True

    def _may_return(self, player_id: str, now: float) -> bool:
        left_at = self._left_at.get(player_id)
        return left_at is not None and now - left_at < self.rejoin_grace_s

    def go_away(self, player_id: str, now: float) -> None:
        self._left_at[player_id] = now

    def come_back(self, player_id: str, name: str) -> None:
        self._left_at.pop(player_id, None)
        if player_id in self.goals:
            self.names[player_id] = name
