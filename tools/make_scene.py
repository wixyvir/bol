"""Generate the scene, a cabin in the woods, as ``assets/scene.glb``.

All of it is made here, from low-poly shapes and a fixed random seed: change a number, run this
and then ``build_scene.py``, and look at the result. Node names decide what each node is:

* ``walk_*``  where one can walk; never drawn
* ``wall_*``  blocks sight
* ``roof_*``  hidden while your own avatar is under it
* ``flow_*``  falls and starts again, ``extras.fall`` metres further down
* ``obj_*``   interactable objects, ``extras.description``, ``tool`` when it is used for something,
  and ``role`` when that is with fire or water (tinder, light or vessel)
* ``fix_*``   stays in place, but one can do something with it: ``extras.kind`` (door, container,
  fire or water), ``description``, for a lock ``key`` and ``forced_by``, ``radius`` when it is
  reached from further away, and ``task`` when it can be somebody's goal. Children of a door or
  container are drawn closed; ``extras.turn`` is how far each one turns when it opens
* children of these with ``extras.when`` are only drawn in that state: burning, lit or full
* ``spot_*``  where an object can lie at the start of a round (empty node), ``extras.inside`` when
  that is in a container
* ``place_*`` places (empty node), ``extras.description``, ``radius``, and ``goal`` when players
  may have to find it
* ``spawn_*`` spawn points (empty node)
* anything else is decoration

X grows to the east and Z to the south, in metres. The map of it is in ``docs/milestone-6-map.svg``.

Usage: ``uv run --project server --group tools python tools/make_scene.py``
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from itertools import pairwise
from pathlib import Path

from lowpoly import Mesh, Placement, SceneWriter, Vec3

OUT = Path(__file__).resolve().parents[1] / "assets" / "scene.glb"

Flat = tuple[float, float]
Rect = tuple[float, float, float, float]
"""x0, z0, x1, z1"""

HALF = 40.0
CELL = 0.5
EDGE = 39.0
"""Nobody walks beyond this."""

CAMP: Flat = (0, 4)
CLEARING = 8.0
CABIN: Rect = (-23, -20, -13, -12)
WALL = 0.5
FRONT_DOOR = (-17.0, -15.5)
"""From x to x, in the southern wall."""
STOREROOM_X = -20.0
"""Western side of the wall between the storeroom and the main room."""
STOREROOM_DOOR = (-17.0, -15.5)
"""From z to z."""
POOL: Flat = (22, -26.5)
POOL_R = 5.0
CLIFF_X, CLIFF_Z = 7.0, -33.0
CAVE_MOUTH: Rect = (21, -34.5, 23, CLIFF_Z)
FALL: Rect = (20, -32, 24, -31)
"""Where the water comes down. Whoever stood in it would see nothing."""
CAVE: Rect = (17, -38.5, 26, -34.5)
STREAM_START = -22.0
STREAM_HALF = 1.5
BRIDGE_Z = 0.0
FORD_Z = 27.0
WELL: Flat = (-31, 1)
OAK: Flat = (-30, 28)
STONES: Flat = (33, 12)
TRUNK: Rect = (1, 31.4, 7, 32.6)

PATHS: list[list[Flat]] = [
    [(0, 4), (-16, -10)],
    [(0, 4), (-15, 3), (-29, 2)],
    [(0, 4), (-13, 17), (-28, 27)],
    [(0, 4), (4, 30)],
    [(0, 4), (20, 0), (27, 0), (32, 10)],
    [(0, 4), (13, -17), (16, -29), (16.5, -32)],
    [(4, 30), (18, 27), (29, 27), (33, 14)],
    [(-28, 27), (-10, 32), (4, 32)],
    [(-29, 2), (-28, -12), (-16, -10)],
    [(-16, -10), (-3, -19), (13, -21)],
]

PLACES: list[tuple[str, str, Flat, float, bool]] = [
    ("campfire", "the campfire", CAMP, 3.0, False),
    ("cabin", "the log cabin", (-18, -16), 4.5, False),
    ("waterfall", "the waterfall", POOL, 6.5, False),
    ("footbridge", "the wooden footbridge", (23.5, 0), 2.5, False),
    ("cave", "the cave behind the waterfall", (21.5, -36.5), 2.5, True),
    ("stones", "the circle of standing stones", STONES, 3.5, True),
    ("oak", "the hollow oak", OAK, 2.5, True),
    ("well", "the dry well", WELL, 2.5, True),
    ("trunk", "the fallen giant trunk", (4, 32), 3.0, True),
]

# Things that stand in the way, as rectangles.
FURNITURE: dict[str, Rect] = {
    "table": (-17.5, -18.5, -15.5, -17.5),
    "bed": (-19.5, -14.5, -18.5, -12.5),
    "stove": (-19.5, -19.5, -18.5, -18.5),
    "cupboard": (-14, -17.5, -13.5, -16),
    "strongbox": (-22.5, -19, -21.5, -18),
    "crates": (-22.5, -14, -21.5, -12.5),
    "barrel": (-29, 3, -28, 4),
    "fishing_chest": (14.5, -24.5, 15.5, -23.5),
}
BENCHES = [math.radians(a) for a in (30, 150, 270)]
BENCH_R = 2.75
SPAWN_R = 4.6
"""Small enough for everybody to hear each other at the start of a round: that takes 10 m."""

SPOTS: list[Vec3] = [
    (-16.4, 0.86, -18.0),  # the table in the cabin
    (-19.0, 0.62, -13.6),  # the bed
    (-22.0, 0.95, -13.2),  # the crates in the storeroom
    (-12.2, 0, -14.6),  # outside the cabin, by the wood pile
    (-2.6, 0, 7.6),  # near the campfire
    (6.6, 0, 1.6),
    (12.6, 0, -23.0),  # on the west bank of the pool
    (18.8, 0, -32.3),  # on the ledge behind the water
    (25.2, 0, -36.0),  # in the cave
    (21.0, 0, 1.6),  # by the footbridge
    (27.6, 0, -2.4),
    (33.0, 0, 12.0),  # amid the standing stones
    (35.6, 0, 15.4),
    (-28.2, 0, 27.0),  # by the hollow oak
    (-32.4, 0, 30.2),
    (-30.4, 0.86, 1.6),  # the edge of the well
    (-33.4, 0, -0.6),
    (2.4, 0, 30.8),  # by the fallen trunk
    (8.0, 0, 33.2),
    (30.0, 0, 27.6),  # beyond the stepping stones
    (-6.0, 0, 21.0),  # in the southern forest
    (-26.4, 0, -13.4),  # behind the cabin
]

# What is in a container lies here.
INSIDE: dict[str, Vec3] = {
    "fix_cupboard": (-13.76, 0.94, -16.75),
    "fix_strongbox": (-22.0, 0.24, -18.5),
    "fix_barrel": (-28.5, 0.72, 3.5),
    "fix_fishing_chest": (15.0, 0.2, -24.0),
}
RIM_OUT = ((0.46, 0.5), (0.4, 1.0))
"""Radius and height of the rain barrel, from its middle to its rim."""
TOOLS = ("key", "axe", "tinderbox", "bucket")
ROLES = {"tinderbox": "tinder", "lantern": "light", "bucket": "vessel"}
"""What does something with fire and water."""

GRASS, MEADOW, MOSS, DIRT = "#7fa650", "#8fb35a", "#5f8a45", "#c2a46d"
BANK, BED = "#a08f66", "#5b7f86"
BARK, DARK_BARK, WOOD, PALE_WOOD, PLANK = "#7a5636", "#5a3e28", "#9a6a3c", "#c59a63", "#ad7d4b"
PINE, DEEP_PINE, LEAF, AUTUMN = "#3f7a4a", "#2f6340", "#6f9f3f", "#c98a35"
STONE, DARK_STONE, PALE_STONE = "#8d8b92", "#65626c", "#aeaab0"
WATER, FOAM = "#4d9fd0", "#e4f4fb"
IRON, BRASS, RED, BLUE, CREAM, GLOW = (
    "#4a4c55",
    "#d9a53a",
    "#b83a35",
    "#3f6fb0",
    "#efe3c8",
    "#ffd98a",
)
FLAME, EMBER, GLASS = "#f0671f", "#ffa52e", "#a39a80"


# ------------------------------------------------------------------------------ the lie of the land


def stream_x(z: float) -> float:
    return 23.5 + 1.2 * math.sin((z + 21) / 8)


def to_segment(x: float, z: float, a: Flat, b: Flat) -> float:
    dx, dz = b[0] - a[0], b[1] - a[1]
    t = ((x - a[0]) * dx + (z - a[1]) * dz) / (dx * dx + dz * dz)
    t = max(0.0, min(1.0, t))
    return math.hypot(x - a[0] - t * dx, z - a[1] - t * dz)


def to_path(x: float, z: float) -> float:
    return min(to_segment(x, z, a, b) for path in PATHS for a, b in pairwise(path))


def to_shore(x: float, z: float) -> float:
    """Distance to the edge of the water, negative inside it."""
    pool = math.hypot(x - POOL[0], z - POOL[1]) - POOL_R
    return min(pool, abs(x - stream_x(z)) - STREAM_HALF) if z > STREAM_START else pool


def inside(x: float, z: float, r: Rect, margin: float = 0.0) -> bool:
    return r[0] - margin <= x < r[2] + margin and r[1] - margin <= z < r[3] + margin


def near(x: float, z: float, at: Flat, radius: float) -> bool:
    return math.hypot(x - at[0], z - at[1]) < radius


def walkable(x: float, z: float, trees: Sequence[Flat]) -> bool:
    if max(abs(x), abs(z)) > EDGE:
        return False
    if x > CLIFF_X and z < CLIFF_Z:
        return inside(x, z, CAVE_MOUTH) or inside(x, z, CAVE)
    if inside(x, z, FALL):
        return False
    if to_shore(x, z) < 0:
        on_bridge = z > STREAM_START and abs(z - BRIDGE_Z) < 1.25
        on_ford = z > STREAM_START and abs(z - FORD_Z) < 1
        if not (on_bridge or on_ford):
            return False
    if inside(x, z, CABIN):
        x0, z0, x1, z1 = CABIN
        outer = not (x0 + WALL <= x < x1 - WALL and z0 + WALL <= z < z1 - WALL)
        if outer and not (z >= z1 - WALL and FRONT_DOOR[0] <= x < FRONT_DOOR[1]):
            return False
        inner = STOREROOM_X <= x < STOREROOM_X + WALL
        if inner and not STOREROOM_DOOR[0] <= z < STOREROOM_DOOR[1]:
            return False
    if any(inside(x, z, r) for r in FURNITURE.values()) or inside(x, z, TRUNK):
        return False
    for a in BENCHES:
        side = (math.sin(a) * 0.9, -math.cos(a) * 0.9)
        mid = (CAMP[0] + BENCH_R * math.cos(a), CAMP[1] + BENCH_R * math.sin(a))
        ends = (mid[0] - side[0], mid[1] - side[1]), (mid[0] + side[0], mid[1] + side[1])
        if to_segment(x, z, *ends) < 0.4:
            return False
    if near(x, z, CAMP, 0.9) or near(x, z, WELL, 1.1) or near(x, z, OAK, 1.2):
        return False
    if any(near(x, z, stone, 0.6) for stone in standing_stones()):
        return False
    return not any(near(x, z, tree, 0.45) for tree in trees)


def standing_stones() -> list[Flat]:
    return [
        (STONES[0] + 2.9 * math.cos(k * math.pi / 3), STONES[1] + 2.9 * math.sin(k * math.pi / 3))
        for k in range(6)
    ]


def open_ground(x: float, z: float, margin: float) -> bool:
    """Away from everything that was put somewhere on purpose."""
    return (
        not near(x, z, CAMP, CLEARING + margin)
        and not inside(x, z, CABIN, margin + 1.5)
        and not (x > CLIFF_X - 1 and z < CLIFF_Z + 2 + margin)
        and to_shore(x, z) > margin
        and to_path(x, z) > margin + 0.4
        and not any(near(x, z, at, radius + margin) for _, _, at, radius, _ in PLACES)
        and not any(near(x, z, (sx, sz), 1 + margin) for sx, _, sz in SPOTS)
        and not any(inside(x, z, r, margin) for r in FURNITURE.values())
    )


def scatter(
    rng: random.Random, count: int, apart: float, fits: Callable[[float, float], bool], half: float
) -> list[Flat]:
    """Random points at least ``apart`` from each other."""
    points: list[Flat] = []
    for _ in range(count * 60):
        x, z = rng.uniform(-half, half), rng.uniform(-half, half)
        if fits(x, z) and all(math.hypot(x - a, z - b) >= apart for a, b in points):
            points.append((x, z))
            if len(points) == count:
                break
    return points


def rectangles(cells: list[list[bool]]) -> list[tuple[int, int, int, int]]:
    """Cover the walkable cells with few rectangles (i0, j0, i1, j1)."""
    left = [row[:] for row in cells]
    found: list[tuple[int, int, int, int]] = []
    for j, row in enumerate(left):
        i = 0
        while i < len(row):
            if not row[i]:
                i += 1
                continue
            end = i
            while end < len(row) and row[end]:
                end += 1
            bottom = j + 1
            while bottom < len(left) and all(left[bottom][i:end]):
                bottom += 1
            for k in range(j, bottom):
                left[k][i:end] = [False] * (end - i)
            found.append((i, j, end, bottom))
            i = end
    return found


# -------------------------------------------------------------------------------------- landscape


def walk_mesh(rng: random.Random, trees: Sequence[Flat]) -> Mesh:
    n = round(2 * HALF / CELL)
    cells = [
        [walkable(-HALF + (i + 0.5) * CELL, -HALF + (j + 0.5) * CELL, trees) for i in range(n)]
        for j in range(n)
    ]
    m = Mesh(rng, 0)
    for i0, j0, i1, j1 in rectangles(cells):
        x0, z0, x1, z1 = (-HALF + v * CELL for v in (i0, j0, i1, j1))
        m.face([(x0, 0, z1), (x1, 0, z1), (x1, 0, z0), (x0, 0, z0)], GRASS)
    return m


def ground(rng: random.Random) -> Mesh:
    m = Mesh(rng, 0.05)
    size, reach = 1.0, 48
    n = round(2 * reach / size)

    def height(x: float, z: float) -> float:
        shore = to_shore(x, z)
        if shore < -0.2:
            return -0.7
        under_a_floor = inside(x, z, CABIN, 1) or inside(x, z, CAVE, 1)
        return 0.0 if shore < 0.6 or not under_a_floor else -0.05

    grid: list[list[Vec3]] = []
    for j in range(n + 1):
        row: list[Vec3] = []
        for i in range(n + 1):
            x = -reach + i * size + rng.uniform(-0.3, 0.3)
            z = -reach + j * size + rng.uniform(-0.3, 0.3)
            row.append((x, height(x, z), z))
        grid.append(row)

    def color(a: Vec3, b: Vec3, c: Vec3) -> str:
        x, z = (a[0] + b[0] + c[0]) / 3, (a[2] + b[2] + c[2]) / 3
        if min(a[1], b[1], c[1]) < -0.5:
            return BED if max(a[1], b[1], c[1]) < -0.5 else BANK
        if inside(x, z, CAVE, 0.5) or inside(x, z, CAVE_MOUTH, 0.5):
            return DARK_STONE
        if near(x, z, CAMP, CLEARING - 1.5) or to_path(x, z) < 0.9:
            return DIRT
        if near(x, z, CAMP, CLEARING + 1.5) or to_path(x, z) < 2:
            return MEADOW
        return MOSS if rng.random() < 0.35 else GRASS

    for j in range(n):
        for i in range(n):
            a, b, c, d = grid[j][i], grid[j + 1][i], grid[j + 1][i + 1], grid[j][i + 1]
            for corners in ((a, b, c), (a, c, d)):
                m.face(corners, color(*corners))
    # Beyond, for the horizon only.
    far = 160.0
    for x0, z0, x1, z1 in (
        (-far, -far, far, -reach + 1),
        (-far, reach - 1, far, far),
        (-far, -reach, -reach + 1, reach),
        (reach - 1, -reach, far, reach),
    ):
        m.face([(x0, -0.06, z1), (x1, -0.06, z1), (x1, -0.06, z0), (x0, -0.06, z0)], GRASS)
    return m


def water(rng: random.Random) -> Mesh:
    m = Mesh(rng, 0.05)
    level = -0.22
    rim: list[Vec3] = []
    for k in range(18):
        a = -math.tau * k / 18
        rim.append((POOL[0] + 5.4 * math.cos(a), level, POOL[1] + 5.4 * math.sin(a)))
    centre = (POOL[0], level, POOL[1])
    for k in range(18):
        m.face([centre, rim[k], rim[(k + 1) % 18]], WATER)
    z = STREAM_START - 0.5
    while z < 48:
        end, half = z + 2, STREAM_HALF + 0.4
        a, b = stream_x(z), stream_x(end)
        m.face(
            [
                (a - half, level + 0.005, z),
                (b - half, level + 0.005, end),
                (b + half, level + 0.005, end),
                (a + half, level + 0.005, z),
            ],
            WATER,
        )
        z = end
    return m


def pine(rng: random.Random, tiers: int, color: str) -> Mesh:
    m = Mesh(rng, 0.1)
    m.column((0, -0.1, 0), 0.24, 0.16, 1.7, BARK, 6)
    level, radius = 1.2, 1.55
    for _ in range(tiers):
        m.column((0, level, 0), radius, 0, 2.0, color, 7, 0.12)
        level, radius = level + 1.05, radius * 0.74
    return m


def broadleaf(rng: random.Random, color: str) -> Mesh:
    m = Mesh(rng, 0.1)
    m.column((0, -0.1, 0), 0.26, 0.17, 2.3, DARK_BARK, 6)
    m.rock((0, 3.2, 0), (1.5, 1.3, 1.5), color)
    m.rock((0.8, 2.7, 0.3), (0.9, 0.75, 0.9), color)
    m.rock((-0.6, 2.8, -0.6), (0.9, 0.8, 0.9), color)
    return m


def grow(
    w: SceneWriter, rng: random.Random, name: str, models: list[Mesh], at: list[Flat], big: float
) -> None:
    """Plant the points, each with one of the models."""
    groups: list[list[Placement]] = [[] for _ in models]
    for x, z in at:
        scale = rng.uniform(0.8, 1.25) * big
        rng.choice(groups).append(((x, 0.0, z), rng.uniform(0, math.tau), scale))
    for n, (model, copies) in enumerate(zip(models, groups, strict=True), start=1):
        if copies:
            w.add(f"{name}_{n}", model, copies=copies)


def plant(w: SceneWriter, rng: random.Random, trees: list[Flat]) -> None:
    pines = [pine(rng, 3, PINE), pine(rng, 4, DEEP_PINE), pine(rng, 3, DEEP_PINE)]
    grow(w, rng, "tree", [*pines, broadleaf(rng, LEAF), broadleaf(rng, AUTUMN)], trees, 1.0)

    def beyond(x: float, z: float) -> bool:
        cliff = x > CLIFF_X - 2 and z < CLIFF_Z
        return max(abs(x), abs(z)) > HALF and not cliff and to_shore(x, z) > 1.5

    grow(w, rng, "far_tree", pines, scatter(rng, 420, 2.6, beyond, 68), 1.15)

    def meadow(x: float, z: float) -> bool:
        return open_ground(x, z, 0.3)

    fern = Mesh(rng, 0.12)
    for k in range(6):
        a = math.tau * k / 6
        c, s = math.cos(a), math.sin(a)
        for flip in (1, -1):
            leaf = [(0, 0.05, 0), (0.3 * c - 0.1 * s, 0.32, 0.3 * s + 0.1 * c)]
            leaf += [(0.62 * c, 0.16, 0.62 * s), (0.3 * c + 0.1 * s, 0.32, 0.3 * s - 0.1 * c)]
            fern.face(leaf[::flip], LEAF)
    bush = Mesh(rng, 0.12)
    bush.rock((0, 0.3, 0), (0.55, 0.45, 0.55), MOSS)
    bush.rock((0.4, 0.22, 0.15), (0.38, 0.32, 0.38), MOSS)
    tuft = Mesh(rng, 0.12)
    for k in range(4):
        a = k * 1.7
        tuft.column((0.12 * math.cos(a), 0, 0.12 * math.sin(a)), 0.05, 0, 0.35, LEAF, 3)
    stone = Mesh(rng, 0.08)
    stone.rock((0, 0.1, 0), (0.4, 0.28, 0.4), STONE)
    toadstool = Mesh(rng, 0.05)
    for x, z, k in ((0, 0, 1.0), (0.2, 0.1, 0.7), (-0.08, 0.2, 0.55)):
        toadstool.column((x, 0, z), 0.04 * k, 0.03 * k, 0.16 * k, CREAM, 5)
        toadstool.column((x, 0.14 * k, z), 0.13 * k, 0, 0.12 * k, RED, 6)
    for name, model, count in (
        ("fern", fern, 260),
        ("bush", bush, 110),
        ("tuft", tuft, 420),
        ("pebble", stone, 120),
        ("toadstool", toadstool, 60),
    ):
        grow(w, rng, name, [model], scatter(rng, count, 0.8, meadow, HALF + 3), 1.0)


# ------------------------------------------------------------------------------------- landmarks


def cliff(w: SceneWriter, rng: random.Random) -> None:
    """Solid boxes around the hollow of the cave, dressed with rocks."""
    x0, z0, x1, z1 = CAVE
    mx0, mz0, mx1, _ = CAVE_MOUTH
    top, back, far = 6.5, -50.0, 60.0
    parts: dict[str, list[Rect]] = {
        "west": [(CLIFF_X, back, x0, CLIFF_Z)],
        "east": [(x1, back, far, CLIFF_Z)],
        "back": [(x0, back, x1, z0)],
        "front": [(x0, mz0, mx0, CLIFF_Z), (mx1, mz0, x1, CLIFF_Z)],
    }
    assert mz0 == z1
    for name, rects in parts.items():
        m = Mesh(rng, 0.08)
        for a, b, c, d in rects:
            m.box((a, -0.8, b), (c, top, d), STONE)
        w.add(f"wall_cliff_{name}", m)

    skin = Mesh(rng, 0.1)

    def dress(x: float, z: float, tall: float, wide: float) -> None:
        color = rng.choice([STONE, STONE, DARK_STONE, PALE_STONE])
        skin.rock((x, tall / 2 - 0.4, z), (wide, tall * 0.62, wide), color)

    x = CLIFF_X
    while x < far:
        if not mx0 - 1.6 < x < mx1 + 1.6:
            dress(x, CLIFF_Z - 0.75 - rng.uniform(0, 0.3), rng.uniform(5, 8), rng.uniform(1.0, 1.2))
            dress(x + 0.6, CLIFF_Z - 0.5, rng.uniform(1.2, 2.6), 0.75)
        x += rng.uniform(1.3, 1.9)
    z = CLIFF_Z - 1
    while z > back:
        dress(CLIFF_X + 0.9, z, rng.uniform(4, 8), 1.3)
        z -= 1.8
    w.add("cliff_rocks", skin)

    heights = Mesh(rng, 0.1)
    for x in range(int(CLIFF_X) + 2, int(far), 4):
        for z in range(int(back), int(CLIFF_Z) - 5, 4):
            if x0 - 3 < x < x1 + 3 and z > z0 - 3:
                continue
            at = (x + rng.uniform(-1, 1), top - 0.2, z + rng.uniform(-1, 1))
            size = (rng.uniform(1.8, 3), rng.uniform(0.8, 3.2), rng.uniform(1.8, 3))
            heights.rock(at, size, rng.choice([STONE, MOSS, MOSS, DARK_STONE]))
    w.add("cliff_top", heights)

    roof = Mesh(rng, 0.1)
    roof.box((x0, 2.9, z0), (x1, top, mz0), DARK_STONE)
    roof.box((mx0, 2.5, mz0), (mx1, top, CLIFF_Z), DARK_STONE)
    for x in range(int(x0), int(x1) + 1, 2):
        for z in (-37.6, -35.6, -34.2):
            size = (1.8, rng.uniform(0.9, 1.6), 1.5)
            roof.rock((x, top, z), size, rng.choice([STONE, MOSS, PALE_STONE]))
    # The lip the water falls from.
    roof.box((19.9, 6.3, CLIFF_Z - 1), (24.1, 7.0, CLIFF_Z + 1.3), STONE)
    for x in (19.6, 24.4):
        roof.rock((x, 6.6, CLIFF_Z + 0.4), (0.9, 1.1, 1.3), DARK_STONE)
    roof.box((20.2, 7.0, CLIFF_Z - 6), (23.8, 7.1, CLIFF_Z + 1.35), WATER)
    w.add("roof_cave", roof)

    inner = Mesh(rng, 0.1)
    for x, z, size in ((17.6, -38, 0.7), (25.4, -38, 0.8), (17.5, -35, 0.5), (22, -38.3, 0.5)):
        inner.rock((x, 0.2, z), (size, size * 0.9, size * 0.8), DARK_STONE)
    for x, z, tall in ((18.6, -38.2, 1.5), (24.6, -38.3, 1.9), (25.7, -36.9, 1.1)):
        inner.column((x, 0, z), 0.28, 0, tall, STONE, 6, 0.15)
    w.add("cave_rocks", inner)


def waterfall(w: SceneWriter, rng: random.Random) -> None:
    z = CLIFF_Z + 1.35
    sheet = Mesh(rng, 0.06)
    for k in range(7):
        x = 20.2 + k * 0.52
        depth = rng.uniform(0, 0.12)
        sheet.box((x, -0.5, z + depth - 0.08), (x + 0.52, 7.05, z + depth + 0.08), WATER)
    w.add("wall_water", sheet)  # nobody sees through it, or the cave would be no secret
    for n in range(12):
        streak = Mesh(rng, 0.02)
        long = rng.uniform(1.0, 2.2)
        streak.block((0, 0, 0), (rng.uniform(0.12, 0.3), long, 0.08), FOAM)
        x = 20.4 + (n % 6) * 0.58 + rng.uniform(-0.1, 0.1)
        w.add(f"flow_{n + 1}", streak, (x, 7 - long, z + 0.24), {"fall": round(7.2 - long, 2)})
    foam = Mesh(rng, 0.03)
    for k in range(9):
        at = (20 + k * 0.5, -0.2, z + 0.45 + rng.uniform(-0.15, 0.35))
        foam.rock(at, (0.42, 0.2, 0.36), FOAM)
    w.add("foam", foam)
    banks = Mesh(rng, 0.1)
    for k in range(26):
        a = math.tau * k / 26
        x, z = POOL[0] + 5.35 * math.cos(a), POOL[1] + 5.35 * math.sin(a)
        if z < CLIFF_Z + 2.2 or near(x, z, (stream_x(-21), -21.5), 2):
            continue
        size = rng.uniform(0.22, 0.45)
        banks.rock((x, -0.05, z), (size, size * 0.7, size), rng.choice([STONE, PALE_STONE]))
    z = STREAM_START + 1.5
    while z < 46:
        for side in (-1, 1):
            if min(abs(z - BRIDGE_Z), abs(z - FORD_Z)) > 2 and rng.random() < 0.6:
                size = rng.uniform(0.18, 0.4)
                at = (stream_x(z) + side * (STREAM_HALF + 0.3), -0.05, z)
                banks.rock(at, (size, size * 0.7, size), rng.choice([STONE, PALE_STONE]))
        z += 1.1
    w.add("banks", banks)


def crossings(w: SceneWriter, rng: random.Random) -> None:
    bridge = Mesh(rng, 0.1)
    x = stream_x(BRIDGE_Z)
    for k in range(13):
        left = x - 2.6 + k * 0.4
        bridge.box((left, -0.12, -1.25), (left + 0.36, 0.0, 1.25), PLANK)
    for z in (-1.3, 1.3):
        bridge.log((x - 2.7, -0.2, z), (x + 2.7, -0.2, z), 0.14, DARK_BARK)
        bridge.log((x - 2.5, 0.9, z), (x + 2.5, 0.9, z), 0.07, WOOD)
        for k in range(4):
            post = x - 2.4 + k * 1.6
            bridge.log((post, -0.3, z), (post, 1.0, z), 0.08, BARK)
    w.add("bridge", bridge)
    ford = Mesh(rng, 0.08)
    x = stream_x(FORD_Z)
    for k in range(3):
        for z in (-0.5, 0.45):
            at = (x - 1.15 + k * 1.15, -0.55, FORD_Z + z + rng.uniform(-0.1, 0.1))
            ford.column(at, 0.58, 0.5, 0.55, PALE_STONE, 7, 0.1)
    w.add("stepping_stones", ford)


def camp(w: SceneWriter, rng: random.Random) -> None:
    m = Mesh(rng, 0.1)
    for k in range(10):
        a = math.tau * k / 10
        at = (CAMP[0] + 0.8 * math.cos(a), 0.08, CAMP[1] + 0.8 * math.sin(a))
        m.rock(at, (0.24, 0.2, 0.24), rng.choice([STONE, DARK_STONE]))
    m.column((CAMP[0], 0, CAMP[1]), 0.65, 0.6, 0.05, DARK_STONE, 9)
    for k in range(5):
        a = math.tau * k / 5
        foot = (CAMP[0] + 0.45 * math.cos(a), 0.05, CAMP[1] + 0.45 * math.sin(a))
        m.log(foot, (CAMP[0], 0.62, CAMP[1]), 0.07, DARK_BARK, 5)
    for a in BENCHES:
        x, z = CAMP[0] + BENCH_R * math.cos(a), CAMP[1] + BENCH_R * math.sin(a)
        dx, dz = math.sin(a) * 1.0, -math.cos(a) * 1.0
        m.log((x - dx, 0.28, z - dz), (x + dx, 0.28, z + dz), 0.28, BARK, 7)
    w.add("camp", m)


def chest(m: Mesh, at: Vec3, size: Vec3, floor: float, color: str, lining: str) -> None:
    """A box without a lid, with its floor at some height."""
    (x, y, z), (w, h, d), t = at, size, 0.07
    m.block((x, y, z), (w - t, floor, d - t), lining)
    for side in (-1, 1):
        m.block((x + side * (w - t) / 2, y, z), (t, h, d), color)
        m.block((x, y, z + side * (d - t) / 2), (w - 2 * t, h, t), color)


def fixtures(w: SceneWriter, rng: random.Random) -> None:
    """Doors, lids and leaves, all of them closed."""

    def fixture(
        name: str,
        kind: str,
        description: str,
        at: Flat,
        parts: list[tuple[Mesh, Vec3, Vec3]],
        **more: str | float,
    ) -> None:
        """Each part turns around its own origin, by so much around each axis."""
        x, z = at
        extras: dict[str, object] = {"kind": kind, "description": description, **more}
        w.add(f"fix_{name}", at=(x, 0, z), extras=extras)
        for n, (mesh, (px, py, pz), turn) in enumerate(parts):
            offset = round(px - x, 3), py, round(pz - z, 3)
            w.add(f"leaf_{name}_{n}", mesh, offset, {"turn": list(turn)}, parent=f"fix_{name}")

    def door(long: Vec3) -> Mesh:
        """A leaf of planks from its hinge to ``long``, along one axis."""
        m = Mesh(rng, 0.08)
        dx, _, dz = long
        reach = abs(dx + dz)
        thick = 0.045

        def plank(a: float, b: float, y0: float, y1: float, t: float, color: str) -> None:
            ends = [(dx / reach * v, dz / reach * v) for v in (a, b)]
            lo = tuple(min(e[k] for e in ends) - (t if long[2 * k] == 0 else 0) for k in (0, 1))
            hi = tuple(max(e[k] for e in ends) + (t if long[2 * k] == 0 else 0) for k in (0, 1))
            m.box((lo[0], y0, lo[1]), (hi[0], y1, hi[1]), color)

        for k in range(5):
            a = k * reach / 5
            plank(a, a + reach / 5 - 0.015, 0.02, 2.17, thick, PALE_WOOD if k % 2 else PLANK)
        for y in (0.35, 1.7):
            plank(0.03, reach - 0.05, y, y + 0.14, thick + 0.02, IRON)
        plank(reach - 0.2, reach - 0.1, 1.0, 1.12, thick + 0.03, BRASS)
        return m

    far = math.radians(165)  # nearly flat against the wall
    x = (FRONT_DOOR[0] + FRONT_DOOR[1]) / 2
    leaf = (door((-1.46, 0, 0)), (FRONT_DOOR[1] - 0.02, 0.0, CABIN[3] - 0.08), (0.0, far, 0.0))
    fixture("cabin_door", "door", "the cabin door", (x, CABIN[3] - WALL / 2), [leaf])
    z = (STOREROOM_DOOR[0] + STOREROOM_DOOR[1]) / 2
    hinge = STOREROOM_X + WALL - 0.08, 0.0, STOREROOM_DOOR[0] + 0.02
    leaf = (door((0, 0, 1.46)), hinge, (0.0, far, 0.0))
    fixture("storeroom_door", "door", "the storeroom door", (STOREROOM_X + WALL / 2, z), [leaf])

    wide = math.radians(110)
    x0, z0, x1, z1 = FURNITURE["cupboard"]
    leaves: list[tuple[Mesh, Vec3, Vec3]] = []
    for end, side in ((z0, 1), (z1, -1)):
        m = Mesh(rng, 0.06)
        m.box((-0.05, 0.08, min(0, side * 0.74)), (0, 1.86, max(0, side * 0.74)), PALE_WOOD)
        m.block((-0.08, 0.95, side * 0.62), (0.05, 0.12, 0.05), BRASS)
        leaves.append((m, (x0, 0.0, end), (0.0, -side * wide, 0.0)))
    at = (x0 + x1) / 2, (z0 + z1) / 2
    fixture("cupboard", "container", "the kitchen cupboard", at, leaves)

    x0, z0, x1, z1 = FURNITURE["strongbox"]
    x, z = (x0 + x1) / 2, (z0 + z1) / 2
    lid = Mesh(rng, 0.06)
    lid.box((0, 0, -0.42), (0.94, 0.14, 0.42), DARK_STONE)
    lid.box((0.92, -0.2, -0.1), (0.98, 0.08, 0.1), BRASS)
    for side in (-0.28, 0.28):
        lid.box((-0.01, -0.01, side - 0.05), (0.95, 0.16, side + 0.05), IRON)
    fixture(
        "strongbox",
        "container",
        "the iron strongbox",
        (x, z),
        [(lid, (x - 0.47, 0.6, z), (0.0, 0.0, wide))],
        key="obj_key",
        forced_by="obj_axe",
        task="See what is in the iron strongbox",
    )

    x, z = -28.5, 3.5
    lid = Mesh(rng, 0.06)
    lid.column((0, 0, 0.43), 0.44, 0.44, 0.06, PALE_WOOD, 10)
    lid.block((0, 0.06, 0.43), (0.12, 0.05, 0.3), WOOD)
    edge: Vec3 = (x, 1.0, z - 0.43)
    fixture("barrel", "container", "the rain barrel", (x, z), [(lid, edge, (-wide, 0.0, 0.0))])

    x, z = 15.0, -24.0
    lid = Mesh(rng, 0.06)
    lid.box((-0.52, 0, 0), (0.52, 0.14, 0.74), WOOD)
    for side in (-0.35, 0.35):
        lid.box((side - 0.045, -0.02, 0), (side + 0.045, 0.16, 0.76), IRON)
    edge = (x, 0.5, z - 0.37)
    leaf = (lid, edge, (-wide, 0.0, 0.0))
    fixture("fishing_chest", "container", "the fishing chest", (x, z), [leaf])

    fixture("campfire", "fire", "the campfire", CAMP, [], task="Light the campfire")
    flames(w)
    task = "Fill the wooden bucket at the waterfall"
    fixture("waterfall", "water", "the waterfall", POOL, [], radius=7.0, task=task)


def flames(w: SceneWriter) -> None:
    """Tongues of fire around the logs, each one a part that flickers on its own."""
    rng = random.Random(8)  # its own, so that the rest of the scene stays as it is
    for n in range(6):
        a = math.tau * n / 5
        out = 0.0 if n == 5 else 0.27
        tall = 1.35 if n == 5 else rng.uniform(0.65, 0.95)
        m = Mesh(rng, 0.03)
        # Brightest at the bottom. From one share of its height to the next, and as thick as this.
        for low, high, below, above, color in (
            (0.0, 0.3, 0.2, 0.18, GLOW),
            (0.3, 0.62, 0.18, 0.09, EMBER),
            (0.62, 1.0, 0.09, 0.0, FLAME),
        ):
            m.column((0, tall * low, 0), below, above, tall * (high - low), color, 5, 0)
        at = (round(out * math.cos(a), 3), 0.1, round(out * math.sin(a), 3))
        w.add(f"flame_{n}", m, at, {"when": "burning"}, parent="fix_campfire")


def cabin(w: SceneWriter, rng: random.Random) -> None:
    x0, z0, x1, z1 = CABIN
    tall, rows = 2.7, 7
    each = tall / rows

    def logs(m: Mesh, a: Flat, b: Flat, start: int = 0) -> None:
        """A wall of stacked logs, as thick as its cells of the grid."""
        for k in range(start, rows):
            color = WOOD if k % 2 else BARK
            lo = (min(a[0], b[0]), k * each, min(a[1], b[1]))
            hi = (max(a[0], b[0]), (k + 1) * each, max(a[1], b[1]))
            m.box(lo, hi, color)

    def shutters(m: Mesh, at: Vec3, along_x: bool) -> None:
        """A lit window with its cross."""
        x, y, z = at
        size: Vec3 = (1.1, 0.9, WALL + 0.06) if along_x else (WALL + 0.06, 0.9, 1.1)
        m.block((x, y, z), size, GLOW)
        bar: Vec3 = (0.08, 0.9, WALL + 0.12) if along_x else (WALL + 0.12, 0.9, 0.08)
        m.block((x, y, z), bar, DARK_BARK)
        sill: Vec3 = (1.3, 0.1, WALL + 0.2) if along_x else (WALL + 0.2, 0.1, 1.3)
        for level in (y - 0.1, y + 0.9):
            m.block((x, level, z), sill, DARK_BARK)

    south = Mesh(rng, 0.08)
    logs(south, (x0, z1 - WALL), (FRONT_DOOR[0], z1))
    logs(south, (FRONT_DOOR[1], z1 - WALL), (x1, z1))
    shutters(south, (-20.2, 1.1, z1 - WALL / 2), True)
    w.add("wall_cabin_south", south)
    north = Mesh(rng, 0.08)
    logs(north, (x0, z0), (x1, z0 + WALL))
    shutters(north, (-16.5, 1.2, z0 + WALL / 2), True)
    w.add("wall_cabin_north", north)
    west, east = Mesh(rng, 0.08), Mesh(rng, 0.08)
    logs(west, (x0, z0 + WALL), (x0 + WALL, z1 - WALL))
    logs(east, (x1 - WALL, z0 + WALL), (x1, z1 - WALL))
    shutters(east, (x1 - WALL / 2, 1.1, -14.4), False)
    w.add("wall_cabin_west", west)
    w.add("wall_cabin_east", east)
    inner = Mesh(rng, 0.08)
    logs(inner, (STOREROOM_X, z0 + WALL), (STOREROOM_X + WALL, STOREROOM_DOOR[0]))
    logs(inner, (STOREROOM_X, STOREROOM_DOOR[1]), (STOREROOM_X + WALL, z1 - WALL))
    w.add("wall_cabin_inner", inner)

    roof = Mesh(rng, 0.1)
    ridge, eaves, out = 5.0, tall - 0.1, 0.7
    mid = (z0 + z1) / 2
    strips = 9
    for k in range(strips):  # shingles, in overlapping strips from the eaves up
        for side in (-1, 1):
            edge = mid + side * ((z1 - z0) / 2 + out)
            a, b = k / strips, (k + 1) / strips
            low = (eaves + (ridge - eaves) * a + 0.1, edge + (mid - edge) * a)
            high = (eaves + (ridge - eaves) * b, edge + (mid - edge) * b)
            for n in range(6):
                left = x0 - out + n * (x1 - x0 + 2 * out) / 6
                right = left + (x1 - x0 + 2 * out) / 6
                face = [(left, *low), (right, *low), (right, *high), (left, *high)]
                shade = rng.choice(["#8a4b3a", "#7d4334", "#965544"])
                roof.face(face[::side], shade)
                lip = [(x, low[0] - 0.22, low[1]) for x in (left, right)]
                roof.face([*lip, face[1], face[0]][::side], shade)
                soffit = low[0] - 0.22, high[0] - 0.12
                under = [(x, soffit[z == high[1]], z) for x, _, z in face]
                roof.face(under[::-side], DARK_BARK)
    for x in (x0 + 0.1, x1 - 0.1):  # gables
        for flip in (1, -1):
            roof.face([(x, tall, z1), (x, ridge - 0.1, mid), (x, tall, z0)][::flip], WOOD)
    for a, b in ((FRONT_DOOR[0], FRONT_DOOR[1]),):
        roof.box((a, 2.25, z1 - WALL), (b, tall, z1), DARK_BARK)
    sill = (STOREROOM_X, 2.25, STOREROOM_DOOR[0])
    roof.box(sill, (STOREROOM_X + WALL, tall, STOREROOM_DOOR[1]), DARK_BARK)
    roof.block((-19, 2.6, -19), (0.8, 3.4, 0.8), DARK_STONE)
    roof.block((-19, 6.0, -19), (1.0, 0.2, 1.0), STONE)
    w.add("roof_cabin", roof)

    m = Mesh(rng, 0.09)
    for k in range(16):
        z = z0 + k * 0.5
        m.box((x0, -0.1, z), (x1, 0.01, z + 0.47), PALE_WOOD if k % 2 else PLANK)
    m.box((FRONT_DOOR[0] - 0.4, -0.1, z1), (FRONT_DOOR[1] + 0.4, 0.015, z1 + 1.0), PLANK)
    m.box((-18.2, 0.01, -16.6), (-14.8, 0.03, -14.0), RED)
    m.box((-17.9, 0.03, -16.3), (-15.1, 0.04, -14.3), CREAM)
    for n, r in FURNITURE.items():
        cx, cz = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        if n == "table":
            m.block((cx, 0.76, cz), (2.0, 0.1, 1.0), PALE_WOOD)
            for x in (-0.85, 0.85):
                for z in (-0.38, 0.38):
                    m.block((cx + x, 0, cz + z), (0.12, 0.76, 0.12), WOOD)
            m.block((cx - 0.4, 0, cz + 0.75), (0.45, 0.45, 0.4), WOOD)
        elif n == "bed":
            m.block((cx, 0, cz), (1.0, 0.4, 2.0), WOOD)
            m.block((cx, 0.4, cz - 0.05), (0.92, 0.2, 1.85), CREAM)
            m.block((cx, 0.42, cz - 0.4), (0.96, 0.2, 1.2), BLUE)
        elif n == "stove":
            m.block((cx, 0, cz), (0.9, 1.0, 0.9), IRON)
            m.block((cx, 0.35, cz + 0.42), (0.5, 0.35, 0.1), DARK_STONE)
            m.column((cx, 1.0, cz), 0.12, 0.12, 1.7, IRON, 7)
        elif n == "cupboard":
            m.box((r[2] - 0.06, 0, r[1]), (r[2], 1.9, r[3]), BARK)
            for z in (r[1], r[3] - 0.06):
                m.box((r[0], 0, z), (r[2] - 0.06, 1.9, z + 0.06), WOOD)
            for y, thick in ((0, 0.12), (0.88, 0.05), (1.82, 0.08)):
                m.box((r[0], y, r[1] + 0.06), (r[2] - 0.06, y + thick, r[3] - 0.06), WOOD)
        elif n == "strongbox":
            chest(m, (cx, 0, cz), (0.9, 0.6, 0.8), 0.24, IRON, DARK_BARK)
        elif n == "crates":
            m.block((cx, 0, cz + 0.05), (0.95, 0.85, 1.3), PLANK)
            m.block((cx, 0.85, cz + 0.05), (1.0, 0.06, 1.35), WOOD)
    m.block((-20.3, 1.5, -19.2), (0.4, 0.06, 0.6), WOOD)
    for k in range(3):  # wood pile against the eastern wall
        for n in range(6 - k):
            at = x1 + 0.2, 0.16 + k * 0.28, -18.9 + n * 0.32 + k * 0.16
            m.log(at, (at[0] + 0.7, at[1], at[2]), 0.15, PALE_WOOD, 6)
    w.add("cabin_inside", m)


def landmarks(w: SceneWriter, rng: random.Random) -> None:
    x, z = WELL
    well = Mesh(rng, 0.1)
    for k in range(10):
        a = math.tau * k / 10
        for row in range(2):
            turn = a + row * 0.3
            at = (x + 0.88 * math.cos(turn), 0.2 + row * 0.4, z + 0.88 * math.sin(turn))
            well.rock(at, (0.32, 0.27, 0.32), rng.choice([STONE, PALE_STONE]))
    well.column((x, 0, z), 0.8, 0.8, 0.06, "#1d1b20", 10)
    for side in (-1, 1):
        well.log((x + side, 0, z), (x + side, 2.1, z), 0.09, BARK)
    well.log((x - 1.05, 1.7, z), (x + 1.05, 1.7, z), 0.08, WOOD)
    for side in (-1, 1):
        slope = [(x - 1.3, 2.0, z + side * 0.9), (x + 1.3, 2.0, z + side * 0.9)]
        slope += [(x + 1.3, 2.6, z), (x - 1.3, 2.6, z)]
        well.face(slope[::side], "#8a4b3a")
        well.face(slope[::-side], DARK_BARK)
    w.add("well", well)

    x, z = OAK
    oak = Mesh(rng, 0.1)
    for k in range(9):  # a ring of bark, open towards the path
        a = math.tau * k / 9 + 0.6
        if k == 0:
            continue
        foot = (x + 0.95 * math.cos(a), -0.1, z - 0.95 * math.sin(a))
        oak.log(foot, (x + 0.72 * math.cos(a), 3.4, z - 0.72 * math.sin(a)), 0.36, DARK_BARK, 6)
    oak.column((x, 0, z), 0.8, 0.8, 0.05, "#2a1d14", 8)
    for k in range(5):
        a = math.tau * k / 5
        end = (x + 2.6 * math.cos(a), 5.2 + rng.uniform(-0.5, 0.5), z + 2.6 * math.sin(a))
        oak.log((x, 3.2, z), end, 0.24, DARK_BARK, 5)
        oak.rock((end[0], end[1] + 0.5, end[2]), (1.7, 1.2, 1.7), rng.choice([LEAF, "#87a846"]))
    oak.rock((x, 6.6, z), (2.3, 1.5, 2.3), LEAF)
    w.add("oak", oak)

    ring = Mesh(rng, 0.1)
    for n, (sx, sz) in enumerate(standing_stones()):
        tall = (2.6, 2.1, 2.9, 1.3, 2.4, 2.7)[n]
        ring.column((sx, -0.2, sz), 0.55, 0.38, tall, rng.choice([STONE, PALE_STONE]), 5, 0.15)
        ring.rock((sx, 0.02, sz), (0.6, 0.2, 0.6), MOSS)
    ring.column((*STONES[:1], -0.02, STONES[1]), 1.1, 1.0, 0.05, PALE_STONE, 9)
    w.add("standing_stones", ring)

    trunk = Mesh(rng, 0.1)
    x0, z0, x1, z1 = TRUNK
    mid = (z0 + z1) / 2
    trunk.log((x0 - 0.1, 0.62, mid), (x1 + 0.1, 0.5, mid), 0.66, DARK_BARK, 9)
    for k in range(7):
        a = math.tau * k / 7
        trunk.log(
            (x0 + 0.1, 0.65, mid),
            (x0 - 0.7, 0.65 + 1.0 * math.sin(a), mid + 1.0 * math.cos(a)),
            0.13,
            BARK,
            4,
        )
    for x in (2.2, 3.7, 5.3):
        trunk.rock((x, 1.12, mid + rng.uniform(-0.2, 0.2)), (0.7, 0.16, 0.45), MOSS)
    trunk.log((4.6, 0.8, mid), (5.4, 1.9, mid - 0.4), 0.14, DARK_BARK, 5)
    w.add("fallen_trunk", trunk)

    boxes = Mesh(rng, 0.08)
    x, z = -28.5, 3.5
    boxes.column((x, 0, z), 0.4, 0.46, 0.5, WOOD, 9)
    boxes.column((x, 0.44, z), 0.49, 0.49, 0.1, IRON, 9)
    staves = 10
    for k in range(staves):  # the upper half is hollow
        a, b = (math.tau * n / staves for n in (k, k + 1))
        corners = [(math.cos(t), -math.sin(t)) for t in (a, b)]
        low, high = ([(x + r * c, y, z + r * s) for c, s in corners] for r, y in RIM_OUT)
        boxes.face([low[0], low[1], high[1], high[0]], WOOD)
        rim = [(x + 0.35 * c, 1.0, z + 0.35 * s) for c, s in corners]
        boxes.face([high[0], high[1], rim[1], rim[0]], PALE_WOOD)
        deep = [(p[0], 0.72, p[2]) for p in rim]
        boxes.face([rim[0], rim[1], deep[1], deep[0]], BARK)
        boxes.face([deep[0], deep[1], (x, 0.72, z)], DARK_BARK)
    x, z = 15.0, -24.0
    chest(boxes, (x, 0, z), (1.0, 0.5, 0.7), 0.2, PLANK, DARK_BARK)
    for side in (-0.35, 0.35):
        for end in (-1, 1):
            boxes.block((x + side, 0, z + end * 0.36), (0.08, 0.49, 0.03), IRON)
    boxes.log((x + 0.8, 0, z + 0.3), (x + 0.3, 2.4, z - 0.2), 0.03, BARK, 4)
    w.add("boxes", boxes)


# --------------------------------------------------------------------------------------- objects


def objects(rng: random.Random) -> list[tuple[str, str, Mesh]]:
    """Id, description and model. A little larger than life, to be seen in the grass."""
    made: list[tuple[str, str, Mesh]] = []

    def new(name: str, description: str) -> Mesh:
        m = Mesh(rng, 0.06)
        made.append((name, description, m))
        return m

    m = new("key", "a heavy iron key")
    m.block((0.05, 0.03, 0), (0.42, 0.07, 0.07), IRON)
    for z in (-0.12, 0.12):
        m.block((-0.27, 0.03, z), (0.26, 0.07, 0.06), IRON)
    for x in (-0.38, -0.16):
        m.block((x, 0.03, 0), (0.06, 0.07, 0.24), IRON)
    for x in (0.14, 0.24):
        m.block((x, 0.03, 0.09), (0.05, 0.07, 0.14), IRON)

    m = new("axe", "a rusty axe")
    m.log((-0.45, 0.06, 0), (0.42, 0.06, 0), 0.04, WOOD, 5)
    m.block((0.34, 0.02, 0.1), (0.2, 0.08, 0.34), "#a4583a")
    m.block((0.34, 0.03, 0.29), (0.3, 0.06, 0.08), PALE_STONE)

    m = new("tinderbox", "a tin tinderbox")
    m.block((0, 0, 0), (0.34, 0.16, 0.24), PALE_STONE)
    m.block((0, 0.16, 0), (0.36, 0.04, 0.26), STONE)
    m.block((0, 0.07, 0.125), (0.08, 0.1, 0.03), RED)

    m = new("bucket", "a wooden bucket")
    m.column((0, 0, 0), 0.19, 0.25, 0.36, PLANK, 9)
    m.column((0, 0.355, 0), 0.21, 0.21, 0.01, DARK_BARK, 9)
    m.column((0, 0.2, 0), 0.235, 0.245, 0.05, IRON, 9)
    for side in (-1, 1):
        m.log((side * 0.24, 0.34, 0), (side * 0.12, 0.58, 0), 0.02, IRON, 4)
    m.log((-0.13, 0.58, 0), (0.13, 0.58, 0), 0.03, WOOD, 5)

    m = new("lantern", "a dented brass lantern")
    m.column((0, 0, 0), 0.18, 0.15, 0.08, BRASS, 7)
    m.column((0, 0.08, 0), 0.11, 0.11, 0.24, GLASS, 7)
    for k in range(4):
        a = math.tau * k / 4
        x, z = 0.14 * math.cos(a), 0.14 * math.sin(a)
        m.log((x, 0.06, z), (x, 0.34, z), 0.018, BRASS, 4)
    m.column((0, 0.32, 0), 0.18, 0.05, 0.14, BRASS, 7)
    m.log((-0.07, 0.46, 0), (0, 0.6, 0), 0.018, IRON, 4)
    m.log((0.07, 0.46, 0), (0, 0.6, 0), 0.018, IRON, 4)

    m = new("book", "a red leather book")
    m.block((0, 0, 0), (0.36, 0.03, 0.48), RED)
    m.block((0.01, 0.03, 0), (0.32, 0.08, 0.44), CREAM)
    m.block((0, 0.11, 0), (0.36, 0.03, 0.48), RED)
    m.block((-0.17, 0, 0), (0.04, 0.14, 0.48), RED)
    m.block((0.02, 0.14, 0), (0.14, 0.01, 0.2), BRASS)

    m = new("fiddle", "an old fiddle")
    m.column((-0.17, 0.02, 0), 0.19, 0.19, 0.09, "#a5552a", 9)
    m.column((0.1, 0.02, 0), 0.15, 0.15, 0.09, "#a5552a", 9)
    m.block((0.38, 0.05, 0), (0.42, 0.05, 0.06), DARK_BARK)
    m.block((0.6, 0.04, 0), (0.08, 0.08, 0.12), WOOD)
    m.log((-0.3, 0.14, 0.24), (0.5, 0.05, 0.2), 0.015, PALE_WOOD, 4)

    m = new("owl", "a carved wooden owl")
    m.column((0, 0, 0), 0.15, 0.17, 0.26, WOOD, 7)
    m.column((0, 0.26, 0), 0.17, 0.12, 0.16, PLANK, 7)
    for side in (-1, 1):
        m.column((side * 0.09, 0.4, 0), 0.045, 0, 0.1, WOOD, 4)
        m.block((side * 0.065, 0.29, 0.15), (0.09, 0.09, 0.03), CREAM)
        m.block((side * 0.065, 0.315, 0.165), (0.035, 0.04, 0.03), IRON)
        m.block((side * 0.16, 0.06, 0), (0.05, 0.2, 0.16), BARK)
    m.column((0, 0.24, 0.17), 0.03, 0, 0.06, BRASS, 4)

    m = new("mug", "a chipped blue mug")
    m.column((0, 0, 0), 0.13, 0.15, 0.27, BLUE, 8)
    m.column((0, 0.265, 0), 0.12, 0.12, 0.01, DARK_BARK, 8)
    m.block((0.2, 0.17, 0), (0.12, 0.04, 0.05), BLUE)
    m.block((0.2, 0.05, 0), (0.12, 0.04, 0.05), BLUE)
    m.block((0.25, 0.05, 0), (0.04, 0.16, 0.05), BLUE)

    m = new("blanket", "a patched wool blanket")
    for k, color in enumerate(("#7d5a86", CREAM, "#7d5a86")):
        m.block((0, k * 0.07, 0), (0.56 - k * 0.03, 0.065, 0.42 - k * 0.02), color)
    m.block((0.1, 0.205, 0.05), (0.16, 0.015, 0.14), RED)
    m.block((-0.14, 0.205, -0.08), (0.12, 0.015, 0.14), BRASS)

    m = new("basket", "a basket of mushrooms")
    m.column((0, 0, 0), 0.2, 0.28, 0.2, PALE_WOOD, 9)
    m.column((0, 0.195, 0), 0.25, 0.25, 0.01, DARK_BARK, 9)
    for x, z in ((-0.1, 0.05), (0.08, 0.1), (0.02, -0.1), (0.14, -0.05)):
        m.column((x, 0.18, z), 0.03, 0.03, 0.08, CREAM, 5)
        m.column((x, 0.25, z), 0.09, 0, 0.08, rng.choice([RED, "#b9793f"]), 6)
    m.log((-0.26, 0.18, 0), (-0.12, 0.46, 0), 0.02, WOOD, 4)
    m.log((0.26, 0.18, 0), (0.12, 0.46, 0), 0.02, WOOD, 4)
    m.log((-0.13, 0.46, 0), (0.13, 0.46, 0), 0.02, WOOD, 4)

    m = new("watch", "a stopped pocket watch")
    m.column((0, 0, 0), 0.19, 0.19, 0.06, BRASS, 12)
    m.column((0, 0.06, 0), 0.15, 0.15, 0.01, CREAM, 12)
    m.block((0, 0.07, -0.05), (0.02, 0.01, 0.1), IRON)
    m.block((0.035, 0.07, 0), (0.08, 0.01, 0.02), IRON)
    m.block((0, 0.01, -0.22), (0.07, 0.05, 0.07), BRASS)
    for k in range(5):
        m.block((0.06 + k * 0.06, 0.01, -0.28 - (k % 2) * 0.03), (0.05, 0.03, 0.03), BRASS)
    return made


def main() -> None:
    rng = random.Random(6)
    w = SceneWriter()
    trees = scatter(rng, 270, 2.3, lambda x, z: open_ground(x, z, 1.2), HALF - 1)
    w.add("walk_all", walk_mesh(rng, trees))
    w.add("ground", ground(rng))
    w.add("water", water(rng))
    plant(w, rng, trees)
    cliff(w, rng)
    waterfall(w, rng)
    crossings(w, rng)
    camp(w, rng)
    cabin(w, rng)
    landmarks(w, rng)
    fixtures(w, rng)

    for n, spot in enumerate(SPOTS, start=1):
        w.add(f"spot_{n:02}", at=spot)
    for container, spot in INSIDE.items():
        w.add(f"spot_in_{container}", at=spot, extras={"inside": container})
    for (name, description, mesh), spot in zip(
        objects(rng), SPOTS[::2] + SPOTS[1::2], strict=False
    ):
        extras: dict[str, object] = {"description": description}
        if name in TOOLS:
            extras["tool"] = True
        if name in ROLES:
            extras["role"] = ROLES[name]
        w.add(f"obj_{name}", mesh, spot, extras)
    own = random.Random(9)
    shine = Mesh(own, 0.02)
    shine.column((0, 0.085, 0), 0.125, 0.125, 0.23, GLOW, 7)
    w.add("glow_lantern", shine, extras={"when": "lit"}, parent="obj_lantern")
    surface = Mesh(own, 0.02)
    surface.column((0, 0.35, 0), 0.225, 0.225, 0.03, WATER, 9)
    w.add("water_in_bucket", surface, extras={"when": "full"}, parent="obj_bucket")
    for name, description, (x, z), radius, goal in PLACES:
        extras = {"description": description, "radius": radius, "goal": goal}
        w.add(f"place_{name}", at=(x, 0, z), extras=extras)
    for n in range(15):
        a = math.tau * n / 15
        x, z = CAMP[0] + SPAWN_R * math.cos(a), CAMP[1] + SPAWN_R * math.sin(a)
        w.add(f"spawn_{n + 1:02}", at=(round(x, 3), 0, round(z, 3)))

    w.save(OUT)
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes), {w.stats()}, {len(trees)} trees")


if __name__ == "__main__":
    main()
