"""Scene manifest (``assets/scene.json``) produced by ``tools/build_scene.py`` from the GLB.

Both the server and the client read the same manifest, so entity ids and positions always match
what is rendered.
"""

import math
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

MANIFEST_VERSION = 1

Vec3 = tuple[float, float, float]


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
        i, j = self.cell_of(x, z)
        return 0 <= i < self.width and 0 <= j < self.height and self.rows[j][i] == "#"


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


def load_manifest(path: Path) -> SceneManifest:
    return SceneManifest.model_validate_json(path.read_bytes())
