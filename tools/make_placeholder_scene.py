"""Generate a placeholder low-poly scene (``assets/scene.glb``) until the Forma scene exists.

It follows the same node naming convention the real export must use, so the rest of the
pipeline (``build_scene.py``, server, client) does not change when the real scene lands:

* ``walk_*``  walkable floor meshes
* ``obj_*``   interactable objects, ``extras.description``
* ``place_*`` goal places (empty marker node), ``extras.description`` and ``extras.radius``
* ``spawn_*`` spawn points (empty node)
* anything else is decoration

Usage: ``uv run --project server --group tools python tools/make_placeholder_scene.py``
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pygltflib as gl

OUT = Path(__file__).resolve().parents[1] / "assets" / "scene.glb"

HALF = 20  # the meadow spans -20..20 m on X and Z
POND = (8.0, 6.0, 4.0)  # x, z, radius
WELL = (-6.0, -4.0)
TREES = [(-12, 8), (-14, -10), (12, -12), (15, 14), (-4, 15), (2, -15), (-16, 2), (16, -2)]
ROCKS = [(-9, -12, 1.2), (5, 12, 0.9), (-15, 14, 1.0)]

COLORS = {
    "grass": (0.42, 0.62, 0.30),
    "soil": (0.36, 0.30, 0.22),
    "water": (0.25, 0.50, 0.78),
    "bark": (0.40, 0.27, 0.17),
    "leaves": (0.20, 0.45, 0.22),
    "stone": (0.55, 0.55, 0.58),
    "brass": (0.85, 0.65, 0.20),
    "iron": (0.35, 0.36, 0.40),
    "paper": (0.80, 0.20, 0.25),
}


@dataclass
class MeshData:
    positions: list[tuple[float, float, float]] = field(default_factory=list)
    normals: list[tuple[float, float, float]] = field(default_factory=list)

    def tri(self, a: tuple[float, ...], b: tuple[float, ...], c: tuple[float, ...]) -> None:
        """Add one counter-clockwise triangle with a flat normal (low-poly look)."""
        va, vb, vc = np.array(a), np.array(b), np.array(c)
        n = np.cross(vb - va, vc - va)
        n = n / (np.linalg.norm(n) or 1.0)
        for v in (va, vb, vc):
            self.positions.append((float(v[0]), float(v[1]), float(v[2])))
            self.normals.append((float(n[0]), float(n[1]), float(n[2])))

    def quad(
        self, a: tuple[float, ...], b: tuple[float, ...], c: tuple[float, ...], d: tuple[float, ...]
    ) -> None:
        self.tri(a, b, c)
        self.tri(a, c, d)


def box(w: float, h: float, d: float) -> MeshData:
    """Axis-aligned box resting on y=0, centred on x/z."""
    m = MeshData()
    x, z = w / 2, d / 2
    p = [
        (-x, 0, -z),
        (x, 0, -z),
        (x, 0, z),
        (-x, 0, z),
        (-x, h, -z),
        (x, h, -z),
        (x, h, z),
        (-x, h, z),
    ]
    for a, b, c, dd in [
        (3, 2, 6, 7),
        (1, 0, 4, 5),
        (2, 1, 5, 6),
        (0, 3, 7, 4),
        (7, 6, 5, 4),
        (0, 1, 2, 3),
    ]:
        m.quad(p[a], p[b], p[c], p[dd])
    return m


def prism(radius: float, h: float, segments: int, top_radius: float | None = None) -> MeshData:
    """Cylinder or cone (``top_radius=0``) resting on y=0."""
    m = MeshData()
    tr = radius if top_radius is None else top_radius
    for i in range(segments):
        a0, a1 = 2 * math.pi * i / segments, 2 * math.pi * (i + 1) / segments
        b0 = (radius * math.cos(a0), 0, radius * math.sin(a0))
        b1 = (radius * math.cos(a1), 0, radius * math.sin(a1))
        t0 = (tr * math.cos(a0), h, tr * math.sin(a0))
        t1 = (tr * math.cos(a1), h, tr * math.sin(a1))
        if tr > 0:
            m.quad(b1, b0, t0, t1)
            m.tri((0, h, 0), t1, t0)
        else:
            m.tri(b1, b0, (0, h, 0))
        m.tri((0, 0, 0), b0, b1)
    return m


def ground() -> MeshData:
    """1 m tiles over the meadow, leaving holes under the pond, well, trees and rocks."""

    def blocked(cx: float, cz: float) -> bool:
        if math.hypot(cx - POND[0], cz - POND[1]) < POND[2]:
            return True
        if math.hypot(cx - WELL[0], cz - WELL[1]) < 1.2:
            return True
        if any(math.hypot(cx - tx, cz - tz) < 0.8 for tx, tz in TREES):
            return True
        return any(math.hypot(cx - rx, cz - rz) < r for rx, rz, r in ROCKS)

    m = MeshData()
    for i in range(-HALF, HALF):
        for j in range(-HALF, HALF):
            if not blocked(i + 0.5, j + 0.5):
                m.quad((i, 0, j), (i, 0, j + 1), (i + 1, 0, j + 1), (i + 1, 0, j))
    return m


class SceneWriter:
    def __init__(self) -> None:
        self.gltf = gl.GLTF2(scene=0, scenes=[gl.Scene(nodes=[])])
        self.blob = bytearray()
        self.materials: dict[str, int] = {}

    def _material(self, color: str) -> int:
        if color not in self.materials:
            r, g, b = COLORS[color]
            self.gltf.materials.append(
                gl.Material(
                    name=color,
                    pbrMetallicRoughness=gl.PbrMetallicRoughness(
                        baseColorFactor=[r, g, b, 1.0], metallicFactor=0.0, roughnessFactor=1.0
                    ),
                )
            )
            self.materials[color] = len(self.gltf.materials) - 1
        return self.materials[color]

    def _accessor(self, data: np.ndarray, target: int) -> int:
        while len(self.blob) % 4:
            self.blob.append(0)
        raw = data.astype(np.float32).tobytes()
        self.gltf.bufferViews.append(
            gl.BufferView(buffer=0, byteOffset=len(self.blob), byteLength=len(raw), target=target)
        )
        self.blob.extend(raw)
        self.gltf.accessors.append(
            gl.Accessor(
                bufferView=len(self.gltf.bufferViews) - 1,
                componentType=gl.FLOAT,
                count=len(data),
                type=gl.VEC3,
                min=data.min(axis=0).tolist(),
                max=data.max(axis=0).tolist(),
            )
        )
        return len(self.gltf.accessors) - 1

    def add_node(
        self,
        name: str,
        translation: tuple[float, float, float],
        parts: list[tuple[MeshData, str, tuple[float, float, float]]] | None = None,
        extras: dict[str, object] | None = None,
    ) -> None:
        """Add a node; each part is (mesh, colour, offset) merged into one glTF mesh."""
        mesh_index = None
        if parts:
            prims: list[gl.Primitive] = []
            for mesh, color, offset in parts:
                pos = np.array(mesh.positions) + np.array(offset)
                prims.append(
                    gl.Primitive(
                        attributes=gl.Attributes(
                            POSITION=self._accessor(pos, gl.ARRAY_BUFFER),
                            NORMAL=self._accessor(np.array(mesh.normals), gl.ARRAY_BUFFER),
                        ),
                        material=self._material(color),
                    )
                )
            self.gltf.meshes.append(gl.Mesh(name=name, primitives=prims))
            mesh_index = len(self.gltf.meshes) - 1
        self.gltf.nodes.append(
            gl.Node(name=name, translation=list(translation), mesh=mesh_index, extras=extras or {})
        )
        root = self.gltf.scenes[0]
        root.nodes = [*(root.nodes or []), len(self.gltf.nodes) - 1]

    def save(self, path: Path) -> None:
        self.gltf.buffers = [gl.Buffer(byteLength=len(self.blob))]
        self.gltf.set_binary_blob(bytes(self.blob))
        path.parent.mkdir(parents=True, exist_ok=True)
        self.gltf.save_binary(str(path))


def main() -> None:
    w = SceneWriter()
    w.gltf.asset = gl.Asset(generator="BOL make_placeholder_scene.py", version="2.0")

    w.add_node("walk_meadow", (0, 0, 0), [(ground(), "grass", (0, 0, 0))])
    # Solid base under the meadow so the holes cut for obstacles show soil, not sky.
    w.add_node("meadow_base", (0, -1.2, 0), [(box(2 * HALF, 1.0, 2 * HALF), "soil", (0, 0, 0))])
    w.add_node("pond", (POND[0], -0.15, POND[1]), [(prism(POND[2], 0.1, 16), "water", (0, 0, 0))])
    w.add_node(
        "well",
        (WELL[0], 0, WELL[1]),
        [
            (prism(1.0, 0.8, 8), "stone", (0, 0, 0)),
            (box(0.12, 1.8, 0.12), "bark", (-0.9, 0, 0)),
            (box(0.12, 1.8, 0.12), "bark", (0.9, 0, 0)),
            (box(2.0, 0.12, 0.12), "bark", (0, 1.8, 0)),
        ],
    )
    for n, (tx, tz) in enumerate(TREES, start=1):
        w.add_node(
            f"tree_{n}",
            (tx, 0, tz),
            [
                (box(0.5, 1.6, 0.5), "bark", (0, 0, 0)),
                (prism(1.6, 2.8, 7, top_radius=0.0), "leaves", (0, 1.4, 0)),
            ],
        )
    for n, (rx, rz, r) in enumerate(ROCKS, start=1):
        w.add_node(
            f"rock_{n}",
            (rx, 0, rz),
            [(prism(r, r * 0.9, 5, top_radius=r * 0.4), "stone", (0, 0, 0))],
        )

    w.add_node(
        "obj_lantern",
        (3, 0, -8),
        [(box(0.3, 0.45, 0.3), "brass", (0, 0, 0)), (box(0.1, 0.12, 0.1), "iron", (0, 0.45, 0))],
        {"description": "a dented brass lantern"},
    )
    w.add_node(
        "obj_key",
        (-11, 0, -3),
        [(box(0.5, 0.08, 0.15), "iron", (0, 0, 0))],
        {"description": "a heavy iron key"},
    )
    w.add_node(
        "obj_book",
        (11, 0, 11),
        [(box(0.35, 0.1, 0.5), "paper", (0, 0, 0))],
        {"description": "a red leather book"},
    )

    w.add_node(
        "place_well",
        (WELL[0], 0, WELL[1]),
        extras={"description": "the old stone well", "radius": 2.5},
    )
    w.add_node(
        "place_pond", (POND[0], 0, POND[1]), extras={"description": "the still pond", "radius": 5.5}
    )

    for n in range(5):
        a = 2 * math.pi * n / 5
        w.add_node(
            f"spawn_{n + 1}", (round(2.5 * math.cos(a), 3), 0, round(12 + 2.5 * math.sin(a), 3))
        )

    w.save(OUT)
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
