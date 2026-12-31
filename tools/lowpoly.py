"""Low-poly shapes and a small GLB writer for ``make_scene.py`` (tools only).

Every triangle has one flat colour, stored per vertex, so the whole scene shares one material and
draws in few calls. Meshes have no normals: the glTF rule for that is flat shading.
"""

from __future__ import annotations

import json
import math
import random
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import numpy.typing as npt
import pygltflib as gl

Vec3 = tuple[float, float, float]
Placement = tuple[Vec3, float, float]
"""Position, turn around the vertical axis in radians, scale."""


def linear(color: str) -> tuple[int, int, int]:
    """``#rrggbb`` as seen on screen, as the linear bytes glTF expects."""
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (
        round(255 * (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)) for c in channels
    )
    return r, g, b


class Mesh:
    """A bag of coloured triangles."""

    def __init__(self, rng: random.Random, grain: float = 0.06) -> None:
        self._rng = rng
        self._grain = grain
        """How much the brightness varies from one face to the next."""
        self.positions: list[Vec3] = []
        self.colors: list[tuple[int, int, int]] = []

    def face(self, points: Sequence[Vec3], color: str) -> None:
        """A flat, convex polygon, counter-clockwise seen from its visible side."""
        shade = 1 + self._rng.uniform(-self._grain, self._grain)
        r, g, b = (min(255, round(c * shade)) for c in linear(color))
        for i in range(1, len(points) - 1):
            self.positions += [points[0], points[i], points[i + 1]]
            self.colors += [(r, g, b)] * 3

    def add(self, other: Mesh, at: Vec3 = (0, 0, 0), turn: float = 0.0, scale: float = 1.0) -> None:
        """Copy another mesh into this one."""
        c, s = math.cos(turn) * scale, math.sin(turn) * scale
        for x, y, z in other.positions:
            self.positions.append((at[0] + c * x + s * z, at[1] + y * scale, at[2] - s * x + c * z))
        self.colors += other.colors

    def box(self, lo: Vec3, hi: Vec3, color: str) -> None:
        (x0, y0, z0), (x1, y1, z1) = lo, hi
        self.face([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)], color)
        self.face([(x1, y0, z0), (x0, y0, z0), (x0, y1, z0), (x1, y1, z0)], color)
        self.face([(x1, y0, z1), (x1, y0, z0), (x1, y1, z0), (x1, y1, z1)], color)
        self.face([(x0, y0, z0), (x0, y0, z1), (x0, y1, z1), (x0, y1, z0)], color)
        self.face([(x0, y1, z1), (x1, y1, z1), (x1, y1, z0), (x0, y1, z0)], color)
        self.face([(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)], color)

    def block(self, at: Vec3, size: Vec3, color: str) -> None:
        """A box standing on ``at``."""
        (x, y, z), (w, h, d) = at, size
        self.box((x - w / 2, y, z - d / 2), (x + w / 2, y + h, z + d / 2), color)

    def column(
        self,
        at: Vec3,
        bottom: float,
        top: float,
        height: float,
        color: str,
        sides: int = 7,
        wobble: float = 0.0,
    ) -> None:
        """A prism or, with ``top`` 0, a cone. ``wobble`` makes it irregular."""
        x, y, z = at
        turn = self._rng.uniform(0, math.tau)

        def ring(radius: float, level: float) -> list[Vec3]:
            points: list[Vec3] = []
            for i in range(sides):
                a = turn + math.tau * i / sides
                r = radius * (1 + self._rng.uniform(-wobble, wobble))
                points.append((x + r * math.cos(a), level, z - r * math.sin(a)))
            return points

        low = ring(bottom, y)
        if top == 0:
            tip = (x, y + height, z)
            for i in range(sides):
                self.face([low[i], low[(i + 1) % sides], tip], color)
        else:
            high = ring(top, y + height)
            for i in range(sides):
                j = (i + 1) % sides
                self.face([low[i], low[j], high[j]], color)
                self.face([low[i], high[j], high[i]], color)
            self.face(high, color)

    def log(self, start: Vec3, end: Vec3, radius: float, color: str, sides: int = 6) -> None:
        """A round beam between two points."""
        a, b = np.array(start, float), np.array(end, float)
        axis = (b - a) / np.linalg.norm(b - a)
        side = np.cross(axis, (0, 1, 0) if abs(axis[1]) < 0.9 else (1, 0, 0))
        side /= np.linalg.norm(side)
        up = np.cross(side, axis)

        def ring(centre: npt.NDArray[np.float64]) -> list[Vec3]:
            points: list[Vec3] = []
            for i in range(sides):
                t = math.tau * i / sides
                x, y, z = centre + radius * (math.cos(t) * side + math.sin(t) * up)
                points.append((float(x), float(y), float(z)))
            return points

        p, q = ring(a), ring(b)
        for i in range(sides):
            j = (i + 1) % sides
            self.face([p[j], p[i], q[i], q[j]], color)
        self.face(p, color)
        self.face(q[::-1], color)

    def rock(self, at: Vec3, size: Vec3, color: str) -> None:
        """A rough lump centred on ``at``: an icosahedron pushed out of shape."""
        g = (1 + math.sqrt(5)) / 2
        corners = [(-1, g, 0), (1, g, 0), (-1, -g, 0), (1, -g, 0), (0, -1, g), (0, 1, g)]
        corners += [(0, -1, -g), (0, 1, -g), (g, 0, -1), (g, 0, 1), (-g, 0, -1), (-g, 0, 1)]
        faces = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4)]
        faces += [(11, 10, 2), (10, 7, 6), (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8)]
        faces += [(3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
        turn, unit = self._rng.uniform(0, math.tau), math.hypot(1, g)
        points: list[Vec3] = []
        for x, y, z in corners:
            k = self._rng.uniform(0.82, 1.12) / unit
            c, s = math.cos(turn), math.sin(turn)
            points.append(
                (
                    at[0] + size[0] * k * (c * x + s * z),
                    at[1] + size[1] * k * y,
                    at[2] + size[2] * k * (c * z - s * x),
                )
            )
        for i, j, k in faces:
            self.face([points[i], points[j], points[k]], color)


class SceneWriter:
    def __init__(self) -> None:
        self._gltf = gl.GLTF2(scene=0, scenes=[gl.Scene(nodes=[])])
        self._gltf.asset = gl.Asset(generator="BOL make_scene.py", version="2.0")
        self._gltf.materials.append(
            gl.Material(
                name="flat",
                pbrMetallicRoughness=gl.PbrMetallicRoughness(metallicFactor=0, roughnessFactor=1),
            )
        )
        self._blob = bytearray()

    def add(
        self,
        name: str,
        mesh: Mesh | None = None,
        at: Vec3 = (0, 0, 0),
        extras: dict[str, object] | None = None,
        copies: Sequence[Placement] = (),
        parent: str | None = None,
    ) -> None:
        """Add a node. With ``copies``, its mesh is drawn once at each of them. With ``parent``,
        an earlier node, it moves along with that one and ``at`` counts from there."""
        node = gl.Node(name=name, translation=list(at), extras=extras or {})
        if mesh is not None:
            self._gltf.meshes.append(gl.Mesh(name=name, primitives=[self._primitive(mesh)]))
            node.mesh = len(self._gltf.meshes) - 1
        if copies:
            turns = [(0.0, math.sin(t / 2), 0.0, math.cos(t / 2)) for _, t, _ in copies]
            node.extensions = {
                "EXT_mesh_gpu_instancing": {
                    "attributes": {
                        "TRANSLATION": self._floats([p for p, _, _ in copies], gl.VEC3),
                        "ROTATION": self._floats(turns, gl.VEC4),
                        "SCALE": self._floats([(s, s, s) for _, _, s in copies], gl.VEC3),
                    }
                }
            }
            self._gltf.extensionsUsed = ["EXT_mesh_gpu_instancing"]
        self._gltf.nodes.append(node)
        above = next((n for n in self._gltf.nodes if n.name == parent), None) if parent else None
        if above is None:
            root = self._gltf.scenes[0]
            root.nodes = [*(root.nodes or []), len(self._gltf.nodes) - 1]
        else:
            above.children = [*(above.children or []), len(self._gltf.nodes) - 1]

    def _primitive(self, mesh: Mesh) -> gl.Primitive:
        # Faces of the same colour share their corners.
        index: dict[tuple[Vec3, tuple[int, int, int]], int] = {}
        order: list[int] = []
        for (x, y, z), color in zip(mesh.positions, mesh.colors, strict=True):
            key = ((round(x, 3), round(y, 3), round(z, 3)), color)
            order.append(index.setdefault(key, len(index)))
        colors = np.array([(*c, 255) for _, c in index], np.uint8)
        wide = len(index) > 0xFFFF
        attributes = gl.Attributes(
            POSITION=self._floats([p for p, _ in index], gl.VEC3, gl.ARRAY_BUFFER)
        )
        attributes.COLOR_0 = self._accessor(
            colors, gl.UNSIGNED_BYTE, gl.VEC4, gl.ARRAY_BUFFER, normalized=True
        )
        return gl.Primitive(
            attributes=attributes,
            indices=self._accessor(
                np.array(order, np.uint32 if wide else np.uint16).reshape(-1, 1),
                gl.UNSIGNED_INT if wide else gl.UNSIGNED_SHORT,
                gl.SCALAR,
                gl.ELEMENT_ARRAY_BUFFER,
            ),
            material=0,
        )

    def _floats(self, rows: Sequence[Sequence[float]], kind: str, target: int | None = None) -> int:
        return self._accessor(np.array(rows, np.float32), gl.FLOAT, kind, target)

    def _accessor(
        self,
        data: npt.NDArray[np.generic],
        component: int,
        kind: str,
        target: int | None,
        normalized: bool = False,
    ) -> int:
        while len(self._blob) % 4:
            self._blob.append(0)
        raw = data.tobytes()
        self._gltf.bufferViews.append(
            gl.BufferView(buffer=0, byteOffset=len(self._blob), byteLength=len(raw), target=target)
        )
        self._blob.extend(raw)
        accessor = gl.Accessor(
            bufferView=len(self._gltf.bufferViews) - 1,
            componentType=component,
            count=len(data),
            type=kind,
            normalized=normalized,
        )
        if component == gl.FLOAT:
            accessor.min = np.min(data, axis=0).tolist()  # pyright: ignore[reportArgumentType, reportCallIssue]
            accessor.max = np.max(data, axis=0).tolist()  # pyright: ignore[reportArgumentType, reportCallIssue]
        self._gltf.accessors.append(accessor)
        return len(self._gltf.accessors) - 1

    def save(self, path: Path) -> None:
        self._gltf.buffers = [gl.Buffer(byteLength=len(self._blob))]
        self._gltf.set_binary_blob(bytes(self._blob))
        self._gltf.save_binary(str(path))

    def stats(self) -> str:
        """What a client has to draw, copies included."""
        triangles = 0
        for node in self._gltf.nodes:
            if node.mesh is None:
                continue
            count = self._gltf.accessors[
                self._gltf.meshes[node.mesh].primitives[0].indices or 0
            ].count
            copies = 1
            if instancing := (node.extensions or {}).get("EXT_mesh_gpu_instancing"):
                copies = self._gltf.accessors[instancing["attributes"]["TRANSLATION"]].count
            triangles += (count or 0) // 3 * (copies or 1)
        return json.dumps({"meshes": len(self._gltf.meshes), "triangles": triangles})
