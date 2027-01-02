"""Scene manifest (``assets/scene.json``) produced by ``tools/build_scene.py`` from the GLB.

Both the server and the client read the same manifest, so entity ids and positions always match
what is rendered.
"""

import math
from functools import cached_property
from itertools import accumulate
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

MANIFEST_VERSION = 2

Vec3 = tuple[float, float, float]
Names = dict[str, dict[str, str]]
"""Description by entity id and language; what a fixture asks for is under its id and ``.task``."""
Role = Literal["tinder", "light", "vessel"]
"""What an object is good for besides being carried: tinder lights fires and lights, a light can be
lit and passes the flame on, a vessel can be filled with water."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SceneEntity(_Model):
    id: str
    position: Vec3
    description: str = ""


class ObjectEntity(SceneEntity):
    tool: bool = Field(default=False, description="Needed for something: never starts locked away")
    role: Role | None = Field(default=None, description="What it does with fire and water, if any")


class SpotEntity(SceneEntity):
    inside: str | None = Field(default=None, description="The container it is in, if any")


class FixtureEntity(SceneEntity):
    """Something that stays in place, and that one can do something with."""

    kind: Literal["door", "container", "fire", "water"]
    radius: float | None = Field(
        default=None, gt=0, description="How close one has to be, in metres, if not arm's length"
    )
    task: str = Field(
        default="", description='What a player may have to do with it, e.g. "Light the campfire"'
    )
    cells: list[tuple[int, int]] = Field(
        default=[], description="Cells [i, j] of the grid that nobody passes while it is closed"
    )
    key: str | None = Field(default=None, description="The object that unlocks it, if it is locked")
    forced_by: str | None = Field(default=None, description="The object that breaks the lock")

    @property
    def lockable(self) -> bool:
        return self.key is not None or self.forced_by is not None

    @property
    def opens(self) -> bool:
        return self.kind in ("door", "container")


class PlaceEntity(SceneEntity):
    radius: float = Field(gt=0, description="Horizontal radius of the marker volume, in metres")
    goal: bool = Field(default=True, description="False for landmarks: finding them is no search")


class WalkGrid(_Model):
    """Top-down walkability grid over the XZ plane. ``rows[j][i]`` is ``#`` when walkable."""

    origin: tuple[float, float] = Field(description="World [x, z] of the corner of cell (0, 0)")
    cell_size: float = Field(gt=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    rows: list[str]

    @model_validator(mode="after")
    def _check_shape(self) -> Self:
        if len(self.rows) != self.height or any(len(r) != self.width for r in self.rows):
            raise ValueError("grid rows do not match width x height")
        if any(set(r) - {"#", "."} for r in self.rows):
            raise ValueError("grid rows may only contain '#' and '.'")
        return self

    def cell_of(self, x: float, z: float) -> tuple[int, int]:
        return (
            math.floor((x - self.origin[0]) / self.cell_size),
            math.floor((z - self.origin[1]) / self.cell_size),
        )

    def is_walkable(self, x: float, z: float) -> bool:
        return self._cell_walkable(*self.cell_of(x, z))

    def _cell_walkable(self, i: int, j: int) -> bool:
        return 0 <= i < self.width and 0 <= j < self.height and self.rows[j][i] == "#"

    def segment_walkable(self, x0: float, z0: float, x1: float, z1: float) -> bool:
        """True when every cell the straight segment crosses is walkable.

        Walks the grid with a DDA (Amanatides & Woo). When the segment passes exactly through
        a cell corner, both side cells must be walkable, so nobody squeezes between two
        diagonal obstacles.
        """
        i, j = self.cell_of(x0, z0)
        i_end, j_end = self.cell_of(x1, z1)
        if not self._cell_walkable(i, j):
            return False
        dx, dz = x1 - x0, z1 - z0
        step_i, step_j = (1 if dx > 0 else -1), (1 if dz > 0 else -1)
        cs, (ox, oz) = self.cell_size, self.origin
        t_max_x = ((ox + (i + (dx > 0)) * cs) - x0) / dx if dx else math.inf
        t_max_z = ((oz + (j + (dz > 0)) * cs) - z0) / dz if dz else math.inf
        t_dx = cs / abs(dx) if dx else math.inf
        t_dz = cs / abs(dz) if dz else math.inf

        for _ in range(abs(i_end - i) + abs(j_end - j)):
            if (i, j) == (i_end, j_end):
                break
            if math.isclose(t_max_x, t_max_z):
                if not (self._cell_walkable(i + step_i, j) and self._cell_walkable(i, j + step_j)):
                    return False
                i, j = i + step_i, j + step_j
                t_max_x += t_dx
                t_max_z += t_dz
            elif t_max_x < t_max_z:
                i += step_i
                t_max_x += t_dx
            else:
                j += step_j
                t_max_z += t_dz
            if not self._cell_walkable(i, j):
                return False
        return True

    def only_blocked_at(self, cells: list[tuple[int, int]]) -> Self:
        """The same cells, all of them free but these."""
        rows = [["#"] * self.width for _ in range(self.height)]
        for i, j in cells:
            rows[j][i] = "."
        return self.with_rows(["".join(row) for row in rows])

    def with_rows(self, rows: list[str]) -> Self:
        """Not ``model_copy``: that would keep what was worked out from the old rows."""
        return type(self)(**self.model_dump(exclude={"rows"}), rows=rows)

    @cached_property
    def _blocked(self) -> list[list[int]]:
        """Number of ``.`` cells above and to the left of each corner of the grid."""
        sums = [[0] * (self.width + 1)]
        for row in self.rows:
            line = accumulate((c == "." for c in row), initial=0)
            sums.append([a + b for a, b in zip(sums[-1], line, strict=True)])
        return sums

    def all_free_between(self, x0: float, z0: float, x1: float, z1: float) -> bool:
        """True when no cell of the whole rectangle between two points is ``.``. Much cheaper
        than following the line, and enough of an answer nearly everywhere."""
        (i0, j0), (i1, j1) = self.cell_of(x0, z0), self.cell_of(x1, z1)
        (i0, i1), (j0, j1) = sorted((i0, i1)), sorted((j0, j1))
        if i0 < 0 or j0 < 0 or i1 >= self.width or j1 >= self.height:
            return False
        s = self._blocked
        return s[j1 + 1][i1 + 1] - s[j0][i1 + 1] - s[j1 + 1][i0] + s[j0][i0] == 0


class SceneManifest(_Model):
    version: int = MANIFEST_VERSION
    name: str
    grid: WalkGrid
    sight: WalkGrid | None = Field(
        default=None, description="Same cells, ``#`` where one can see through; null for no walls"
    )
    spawns: list[SceneEntity] = Field(min_length=1)
    objects: list[ObjectEntity] = []
    spots: list[SpotEntity] = Field(
        default=[], description="Where objects can start; without any, they start where they are"
    )
    fixtures: list[FixtureEntity] = []
    places: list[PlaceEntity] = []

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.version != MANIFEST_VERSION:
            raise ValueError(f"unsupported manifest version {self.version}")
        ids = [e.id for e in (*self.spawns, *self.objects, *self.places, *self.spots)]
        ids += [f.id for f in self.fixtures]
        if len(ids) != len(set(ids)):
            raise ValueError("entity ids must be unique")
        for s in self.spawns:
            if not self.grid.is_walkable(s.position[0], s.position[2]):
                raise ValueError(f"spawn {s.id} is not on a walkable cell")
        self._check_fixtures()
        if self.spots:
            self._check_spots()
        return self

    def _check_fixtures(self) -> None:
        objects = {o.id: o for o in self.objects}
        for f in self.fixtures:
            if (f.kind == "door") != bool(f.cells):
                raise ValueError(f"{f.id}: a door blocks cells, and only a door")
            if f.kind == "door" and f.lockable:
                raise ValueError(f"{f.id}: doors have no lock, so nobody can be shut in or out")
            for tool in (f.key, f.forced_by):
                if tool is not None and (tool not in objects or not objects[tool].tool):
                    raise ValueError(f"{f.id} needs {tool}, which is no tool of this scene")
            needs = {"fire": "tinder", "water": "vessel"}.get(f.kind)
            if needs and not any(o.tool and o.role == needs for o in self.objects):
                raise ValueError(f"{f.id} is of no use without a tool that is a {needs}")
            if f.task and not (needs or f.lockable):
                raise ValueError(f"{f.id}: there is nothing to do with it that makes a goal")
        containers = sorted(f.id for f in self.fixtures if f.kind == "container")
        if sorted(s.inside for s in self.spots if s.inside) != containers:
            raise ValueError("every container needs exactly one spot inside")

    def _check_spots(self) -> None:
        """Whether every deal works out: one object behind each lock, which is never a tool, one
        in all but one of the other containers, and room for the rest."""
        locks = sum(f.lockable for f in self.fixtures)
        if sum(not o.tool for o in self.objects) < locks:
            raise ValueError("there are fewer objects that are no tools than locks")
        others = sum(f.kind == "container" for f in self.fixtures) - locks
        if len(self.open_spots) < len(self.objects) - locks - max(others - 1, 0):
            raise ValueError("there are fewer spots than objects")

    @property
    def open_spots(self) -> list[SpotEntity]:
        return [s for s in self.spots if s.inside is None]

    @cached_property
    def doorways(self) -> dict[str, WalkGrid]:
        """By door: the grid with nothing on it but the closed door."""
        return {f.id: self.grid.only_blocked_at(f.cells) for f in self.fixtures if f.kind == "door"}

    def crosses(self, door_id: str, x0: float, z0: float, x1: float, z1: float) -> bool:
        """Whether a straight line goes through a doorway."""
        doorway = self.doorways[door_id]
        return not (
            doorway.all_free_between(x0, z0, x1, z1) or doorway.segment_walkable(x0, z0, x1, z1)
        )

    def sees(self, x0: float, z0: float, x1: float, z1: float) -> bool:
        """True when no wall stands between two points, however far apart they are. Doors count
        as open: whether they are is up to each room."""
        return (
            self.sight is None
            or self.sight.all_free_between(x0, z0, x1, z1)
            or self.sight.segment_walkable(x0, z0, x1, z1)
        )

    def named(self, names: Names, language: str) -> Self:
        """The same scene with everything in it named in another language. Anything without
        a translation keeps its own description."""

        def rename[E: SceneEntity](entities: list[E]) -> list[E]:
            return [
                e.model_copy(
                    update={"description": names.get(e.id, {}).get(language, e.description)}
                )
                for e in entities
            ]

        return self.model_copy(
            update={
                "objects": rename(self.objects),
                "places": rename(self.places),
                "fixtures": [
                    f.model_copy(
                        update={"task": names.get(f"{f.id}.task", {}).get(language, f.task)}
                    )
                    for f in rename(self.fixtures)
                ],
            }
        )


def load_names(path: Path) -> Names:
    """Translations written by hand next to the scene; a scene can do without."""
    if not path.is_file():
        return {}
    return TypeAdapter(Names).validate_json(path.read_bytes())


def load_manifest(path: Path) -> SceneManifest:
    return SceneManifest.model_validate_json(path.read_bytes())
