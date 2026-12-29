"""Scene manifest (``assets/scene.json``) produced by ``tools/build_scene.py`` from the GLB.

Both the server and the client read the same manifest, so entity ids and positions always match
what is rendered.
"""

import math
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

MANIFEST_VERSION = 1

Vec3 = tuple[float, float, float]
Names = dict[str, dict[str, str]]
"""Description by entity id and language."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SceneEntity(_Model):
    id: str
    position: Vec3
    description: str = ""


class PlaceEntity(SceneEntity):
    radius: float = Field(gt=0, description="Horizontal radius of the marker volume, in metres")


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


class SceneManifest(_Model):
    version: int = MANIFEST_VERSION
    name: str
    grid: WalkGrid
    spawns: list[SceneEntity] = Field(min_length=1)
    objects: list[SceneEntity] = []
    places: list[PlaceEntity] = []

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.version != MANIFEST_VERSION:
            raise ValueError(f"unsupported manifest version {self.version}")
        ids = [e.id for e in (*self.spawns, *self.objects, *self.places)]
        if len(ids) != len(set(ids)):
            raise ValueError("entity ids must be unique")
        for s in self.spawns:
            if not self.grid.is_walkable(s.position[0], s.position[2]):
                raise ValueError(f"spawn {s.id} is not on a walkable cell")
        return self

    def named(self, names: Names, language: str) -> Self:
        """The same scene with its objects and places named in another language. Anything without
        a translation keeps its own description."""

        def rename[E: SceneEntity](entities: list[E]) -> list[E]:
            return [
                e.model_copy(
                    update={"description": names.get(e.id, {}).get(language, e.description)}
                )
                for e in entities
            ]

        return self.model_copy(
            update={"objects": rename(self.objects), "places": rename(self.places)}
        )


def load_names(path: Path) -> Names:
    """Translations written by hand next to the scene; a scene can do without."""
    if not path.is_file():
        return {}
    return TypeAdapter(Names).validate_json(path.read_bytes())


def load_manifest(path: Path) -> SceneManifest:
    return SceneManifest.model_validate_json(path.read_bytes())
