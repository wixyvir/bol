"""Build ``assets/scene.json`` (the scene manifest) from ``assets/scene.glb``.

Reads nodes by naming convention (see ``make_scene.py``) and rasterises the ``walk_*`` meshes into
a top-down walkability grid, and the ``wall_*`` meshes into a grid of what blocks sight. The build
fails when something cannot be reached from the spawn points. The server validates the output with
``bol.world.scene.SceneManifest`` before writing, so a broken export fails here, not at runtime.

Usage: ``uv run --project server --group tools python tools/build_scene.py [--cell 0.5]``
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np
import numpy.typing as npt
import pygltflib as gl
from gltf_io import FloatArray, mesh_triangles, world_matrices

from bol.world.navigation import Navigator
from bol.world.scene import PlaceEntity, SceneEntity, SceneManifest, WalkGrid

ASSETS = Path(__file__).resolve().parents[1] / "assets"
DEFAULT_PLACE_RADIUS = 2.0
REACH_M = 1.2
"""How close a bot walks up to an object before taking it."""


def rasterize(tris: FloatArray, cell: float) -> WalkGrid:
    """Mark a cell walkable when its centre lies inside any walk triangle (projected on XZ)."""
    xz = tris[:, :, [0, 2]].astype(np.float64)
    lo, hi = xz.reshape(-1, 2).min(axis=0), xz.reshape(-1, 2).max(axis=0)
    origin = np.floor(lo / cell) * cell
    width = math.ceil((hi[0] - origin[0]) / cell)
    height = math.ceil((hi[1] - origin[1]) / cell)
    walk = np.zeros((height, width), dtype=bool)

    for a, b, c in xz:
        if abs(np.linalg.det(np.array([b - a, c - a]))) < 1e-9:
            continue  # upright: seen from above, it covers nothing
        tmin, tmax = np.minimum(np.minimum(a, b), c), np.maximum(np.maximum(a, b), c)
        i0, j0 = np.floor((tmin - origin) / cell - 0.5).astype(int)
        i1, j1 = np.ceil((tmax - origin) / cell - 0.5).astype(int)
        i0, j0, i1, j1 = max(i0, 0), max(j0, 0), min(i1, width - 1), min(j1, height - 1)
        if i1 < i0 or j1 < j0:
            continue
        ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1))
        px = origin[0] + (ii + 0.5) * cell
        pz = origin[1] + (jj + 0.5) * cell
        inside = _inside_triangle(px, pz, a, b, c)
        walk[j0 : j1 + 1, i0 : i1 + 1] |= inside

    return WalkGrid(
        origin=(float(origin[0]), float(origin[1])),
        cell_size=cell,
        width=width,
        height=height,
        rows=_rows(walk),
    )


def _rows(free: npt.NDArray[np.bool_]) -> list[str]:
    return ["".join("#" if v else "." for v in row) for row in free]


def see_through(walls: list[FloatArray], walk: WalkGrid) -> WalkGrid | None:
    """The cells of the walkable grid that no wall covers. A wall may be a thin sheet."""
    if not walls:
        return None
    cell = walk.cell_size
    free = np.ones((walk.height, walk.width), dtype=bool)

    def block(x: float, z: float) -> None:
        i = math.floor((x - walk.origin[0]) / cell)
        j = math.floor((z - walk.origin[1]) / cell)
        if 0 <= i < walk.width and 0 <= j < walk.height:
            free[j, i] = False

    for tris in walls:
        solid = rasterize(tris, cell)
        covered = [
            (solid.origin[0] + (i + 0.5) * cell, solid.origin[1] + (j + 0.5) * cell)
            for j, row in enumerate(solid.rows)
            for i, c in enumerate(row)
            if c == "#"
        ]
        size = np.ptp(tris.reshape(-1, 3), axis=0)
        if not covered or min(size[0], size[2]) < cell:
            covered += _outline(tris, cell / 5)
        for x, z in covered:
            block(x, z)
    return walk.model_copy(update={"rows": _rows(free)})


def _outline(tris: FloatArray, step: float) -> list[tuple[float, float]]:
    """Points (x, z) all along the edges: a sheet covers the middle of a cell only by luck."""
    points: list[tuple[float, float]] = []
    for a, b, c in tris[:, :, [0, 2]].astype(np.float64):
        for p, q in ((a, b), (b, c), (c, a)):
            for t in np.linspace(0, 1, 1 + math.ceil(math.dist(p, q) / step)):
                x, z = p + t * (q - p)
                points.append((float(x), float(z)))
    return points


def check_reachable(scene: SceneManifest) -> None:
    navigator = Navigator(scene)
    x, _, z = scene.spawns[0].position
    targets = [(e, REACH_M) for e in (*scene.spawns, *scene.objects, *scene.spots)]
    targets += [(p, max(p.radius - 0.5, REACH_M)) for p in scene.places]
    for entity, within in targets:
        at = (entity.position[0], entity.position[2])
        if navigator.find_path((x, z), at, within) is None:
            raise SystemExit(f"{entity.id} cannot be reached from {scene.spawns[0].id}")


def _inside_triangle(
    px: npt.NDArray[np.float64],
    pz: npt.NDArray[np.float64],
    a: npt.NDArray[np.float64],
    b: npt.NDArray[np.float64],
    c: npt.NDArray[np.float64],
) -> npt.NDArray[np.bool_]:
    def edge(p: npt.NDArray[np.float64], q: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
        return (q[0] - p[0]) * (pz - p[1]) - (q[1] - p[1]) * (px - p[0])

    e0, e1, e2 = edge(a, b), edge(b, c), edge(c, a)
    eps = 1e-9
    return ((e0 >= -eps) & (e1 >= -eps) & (e2 >= -eps)) | ((e0 <= eps) & (e1 <= eps) & (e2 <= eps))


def _extras(node: gl.Node) -> dict[str, object]:
    return node.extras if isinstance(node.extras, dict) else {}  # pyright: ignore[reportUnknownVariableType]


def build(glb: Path, name: str, cell: float) -> SceneManifest:
    gltf = gl.GLTF2().load(str(glb))
    if gltf is None:
        raise SystemExit(f"cannot read {glb}")
    worlds = world_matrices(gltf)
    walk: list[FloatArray] = []
    walls: list[FloatArray] = []
    spots: list[SceneEntity] = []
    spawns: list[SceneEntity] = []
    objects: list[SceneEntity] = []
    places: list[PlaceEntity] = []

    for idx, m in worlds.items():
        node = gltf.nodes[idx]
        node_name = node.name or ""
        pos = (round(float(m[0, 3]), 3), round(float(m[1, 3]), 3), round(float(m[2, 3]), 3))
        extras = _extras(node)
        description = str(extras.get("description", ""))
        if node_name.startswith("walk_") and node.mesh is not None:
            walk.append(mesh_triangles(gltf, node.mesh, m))
        elif node_name.startswith("wall_") and node.mesh is not None:
            walls.append(mesh_triangles(gltf, node.mesh, m))
        elif node_name.startswith("spot_"):
            spots.append(SceneEntity(id=node_name, position=pos))
        elif node_name.startswith("spawn_"):
            spawns.append(SceneEntity(id=node_name, position=pos))
        elif node_name.startswith("obj_"):
            objects.append(SceneEntity(id=node_name, position=pos, description=description))
        elif node_name.startswith("place_"):
            radius = extras.get("radius", DEFAULT_PLACE_RADIUS)
            places.append(
                PlaceEntity(
                    id=node_name,
                    position=pos,
                    description=description,
                    radius=float(radius)
                    if isinstance(radius, int | float)
                    else DEFAULT_PLACE_RADIUS,
                    goal=extras.get("goal") is not False,
                )
            )

    if not walk:
        raise SystemExit("the scene has no walk_* mesh")
    grid = rasterize(np.concatenate(walk), cell)
    key = lambda e: e.id  # noqa: E731
    scene = SceneManifest(
        name=name,
        grid=grid,
        sight=see_through(walls, grid),
        spawns=sorted(spawns, key=key),
        objects=sorted(objects, key=key),
        places=sorted(places, key=key),
        spots=sorted(spots, key=key),
    )
    check_reachable(scene)
    return scene


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--glb", type=Path, default=ASSETS / "scene.glb")
    parser.add_argument("--out", type=Path, default=ASSETS / "scene.json")
    parser.add_argument("--name", default="woods")
    parser.add_argument("--cell", type=float, default=0.5, help="grid cell size in metres")
    args = parser.parse_args()
    manifest = build(args.glb, args.name, args.cell)
    args.out.write_text(manifest.model_dump_json(indent=2) + "\n")
    walkable = sum(r.count("#") for r in manifest.grid.rows)
    print(
        f"wrote {args.out}: {manifest.grid.width}x{manifest.grid.height} grid "
        f"({walkable} walkable), {len(manifest.spawns)} spawns, "
        f"{len(manifest.objects)} objects, {len(manifest.places)} places, "
        f"{len(manifest.spots)} spots"
    )


if __name__ == "__main__":
    main()
