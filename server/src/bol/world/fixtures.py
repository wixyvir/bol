"""What stays in place: doors, containers, fire and water. What state they are in, and what may be
done with them.

Pure Python: whether somebody is close enough, and what they carry, is up to the room.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from bol.world.scene import FixtureEntity, Role, SceneManifest

FixtureStatus = Literal["open", "closed", "locked", "out", "burning", "flowing"]
"""Doors and containers have the first three, a fire the next two, and water is always there."""
Change = Literal["opened", "closed", "unlocked", "forced", "lit", "put_out", "burnt_out"]
Condition = Literal["lit", "full"]
"""What may be special about an object: a light that burns, a vessel full of water."""

FORCE_S = 5.0
"""How long breaking a lock takes. Whoever does it has to stay there with the tool in hand."""
BURN_S = 120.0
"""How long a fire burns. It goes out by itself, so that lighting it stays possible for others."""


@dataclass
class Fixture:
    entity: FixtureEntity
    status: FixtureStatus
    last_change: tuple[Change, str] | None = None
    """What happened to it last this round, and the id of who did it, empty for nobody."""
    burns_until: float = 0.0

    @property
    def id(self) -> str:
        return self.entity.id

    @property
    def is_open(self) -> bool:
        return self.status == "open"

    def open(self, by: str) -> Literal["opened", "already_open", "locked"]:
        if self.is_open:
            return "already_open"
        if self.status == "locked":
            return "locked"
        self._change("open", "opened", by)
        return "opened"

    def close(
        self, by: str, in_the_way: bool
    ) -> Literal["closed", "already_closed", "doorway_blocked"]:
        if not self.is_open:
            return "already_closed"
        if in_the_way:
            return "doorway_blocked"
        self._change("closed", "closed", by)  # a lock that was opened stays open
        return "closed"

    def use(
        self, tool_id: str | None, by: str
    ) -> Literal["unlocked", "forcing", "already_open", "cannot_use"]:
        """The key works at once. Another tool takes time: ``force`` when that is over."""
        if tool_id is None or tool_id not in (self.entity.key, self.entity.forced_by):
            return "cannot_use"
        if self.status != "locked":
            return "already_open" if self.is_open else "cannot_use"
        if tool_id != self.entity.key:
            return "forcing"
        self._change("open", "unlocked", by)
        return "unlocked"

    def force(self, by: str) -> None:
        self._change("open", "forced", by)

    def kindle(
        self, role: Role | None, condition: Condition | None, by: str, now: float
    ) -> tuple[
        Literal[
            "lit",
            "lit_carried",
            "put_out",
            "filled",
            "already_burning",
            "not_burning",
            "empty",
            "cannot_use",
        ],
        Condition | None,
    ]:
        """Use what somebody carries on fire or water. Also returns what becomes of it."""
        burning = self.status == "burning"
        match self.entity.kind, role:
            case "water", "vessel":
                return "filled", "full"
            case "fire", "light" if condition != "lit":
                return ("lit_carried", "lit") if burning else ("not_burning", condition)
            case "fire", "tinder" | "light":
                if burning:
                    return "already_burning", condition
                self._change("burning", "lit", by)
                self.burns_until = now + BURN_S
                return "lit", condition
            case "fire", "vessel":
                if condition != "full":
                    return "empty", condition
                if not burning:
                    return "not_burning", condition
                self._change("out", "put_out", by)
                return "put_out", None
            case _:
                return "cannot_use", condition

    def burn_down(self, now: float) -> None:
        if self.status == "burning" and now >= self.burns_until:
            self._change("out", "burnt_out", "")

    def _change(self, status: FixtureStatus, how: Change, by: str) -> None:
        self.status = status
        self.last_change = how, by


def fixtures_at_start(scene: SceneManifest) -> dict[str, Fixture]:
    return {f.id: Fixture(f, _status_at_start(f)) for f in scene.fixtures}


def _status_at_start(entity: FixtureEntity) -> FixtureStatus:
    match entity.kind:
        case "fire":
            return "out"
        case "water":
            return "flowing"
        case _:
            return "locked" if entity.lockable else "closed"


def closed_doors(fixtures: Iterable[Fixture]) -> list[Fixture]:
    return [f for f in fixtures if f.entity.kind == "door" and not f.is_open]
