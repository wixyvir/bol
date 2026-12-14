"""Small helpers to read and write GLB files with pygltflib and numpy (tools only)."""

from __future__ import annotations

from typing import Any

import numpy as np
import numpy.typing as npt
import pygltflib as gl

FloatArray = npt.NDArray[np.float32]

_COMPONENT_DTYPES: dict[int, Any] = {
    gl.BYTE: np.int8,
    gl.UNSIGNED_BYTE: np.uint8,
    gl.SHORT: np.int16,
    gl.UNSIGNED_SHORT: np.uint16,
    gl.UNSIGNED_INT: np.uint32,
    gl.FLOAT: np.float32,
}
_TYPE_SIZES = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def read_accessor(gltf: gl.GLTF2, index: int) -> npt.NDArray[Any]:
    """Return accessor data as an array of shape (count, components)."""
    acc = gltf.accessors[index]
    view = gltf.bufferViews[acc.bufferView or 0]
    blob = gltf.binary_blob()
    if blob is None:
        raise ValueError("only GLB files with an embedded binary buffer are supported")
    dtype = np.dtype(_COMPONENT_DTYPES[acc.componentType])
    ncomp = _TYPE_SIZES[acc.type]
    start = (view.byteOffset or 0) + (acc.byteOffset or 0)
    stride = view.byteStride or dtype.itemsize * ncomp
    out = np.empty((acc.count, ncomp), dtype=dtype)
    for i in range(acc.count):  # handles interleaved buffers; scenes are small
        off = start + i * stride
        out[i] = np.frombuffer(blob, dtype=dtype, count=ncomp, offset=off)
    return out


def node_matrix(node: gl.Node) -> npt.NDArray[np.float64]:
    """Local 4x4 transform of a node (column-vector convention)."""
    if node.matrix:
        return np.array(node.matrix, dtype=np.float64).reshape(4, 4).T
    t = np.array(node.translation or [0, 0, 0], dtype=np.float64)
    x, y, z, w = node.rotation or [0, 0, 0, 1]
    s = np.array(node.scale or [1, 1, 1], dtype=np.float64)
    r = np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )
    m = np.eye(4)
    m[:3, :3] = r * s
    m[:3, 3] = t
    return m


def world_matrices(gltf: gl.GLTF2) -> dict[int, npt.NDArray[np.float64]]:
    """World transform of every node reachable from the default scene."""
    out: dict[int, npt.NDArray[np.float64]] = {}
    scene = gltf.scenes[gltf.scene or 0]

    def visit(idx: int, parent: npt.NDArray[np.float64]) -> None:
        node = gltf.nodes[idx]
        m = parent @ node_matrix(node)
        out[idx] = m
        for child in node.children or []:
            visit(child, m)

    for root in scene.nodes or []:
        visit(root, np.eye(4))
    return out


def mesh_triangles(gltf: gl.GLTF2, mesh_index: int, world: npt.NDArray[np.float64]) -> FloatArray:
    """All triangles of a mesh in world space, shape (n, 3, 3)."""
    tris: list[FloatArray] = []
    for prim in gltf.meshes[mesh_index].primitives:
        if prim.mode not in (None, gl.TRIANGLES) or prim.attributes.POSITION is None:
            continue
        pos = read_accessor(gltf, prim.attributes.POSITION).astype(np.float64)
        pos = (np.c_[pos, np.ones(len(pos))] @ world.T)[:, :3]
        if prim.indices is not None:
            idx = read_accessor(gltf, prim.indices).reshape(-1).astype(np.int64)
        else:
            idx = np.arange(len(pos))
        tris.append(pos[idx].reshape(-1, 3, 3).astype(np.float32))
    return np.concatenate(tris) if tris else np.zeros((0, 3, 3), dtype=np.float32)
