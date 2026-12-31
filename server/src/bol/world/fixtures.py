"""Doors and containers: what state they are in, and what may be done with them.

Pure Python: whether somebody is close enough, and what they carry, is up to the room.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from bol.world.scene import FixtureEntity, SceneManifest

FixtureStatus = Literal["open", "closed", "locked"]
Change = Literal["opened", "closed", "unlocked", "forced"]

FORCE_S = 5.0
"""How long breaking a lock takes. Whoever does it has to stay there with the tool in hand."""


@dataclass
class Fixture:
    entity: FixtureEntity
    status: FixtureStatus
    last_change: tuple[Change, str] | None = None
    """What happened to it last this round, and the id of who did it."""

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

    def _change(self, status: FixtureStatus, how: Change, by: str) -> None:
        self.status = status
        self.last_change = how, by


def fixtures_at_start(scene: SceneManifest) -> dict[str, Fixture]:
    return {f.id: Fixture(f, status="locked" if f.lockable else "closed") for f in scene.fixtures}


def closed_doors(fixtures: Iterable[Fixture]) -> list[Fixture]:
    return [f for f in fixtures if f.entity.kind == "door" and not f.is_open]
