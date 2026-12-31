"""Pathfinding for bots: A* over the scene's walkable grid."""

import heapq
import math
import random
from collections.abc import Iterator

from bol.world.scene import SceneManifest

Point = tuple[float, float]
Cell = tuple[int, int]
Step = tuple[int, float]
"""A neighbouring cell, as its place in ``Navigator._cells``, and its distance in metres."""

_DIAGONAL = math.sqrt(2)
_OCTILE = math.hypot(1, _DIAGONAL - 1)
"""At most this much longer than the straight line is the way over a grid."""


_HURRY = 1.4
"""How much the search prefers cells near the goal. Above 1 it may miss the very shortest way,
by a few percent, but it looks at far fewer cells."""


class Navigator:
    """Finds walkable paths. Holds no state besides the grid, so all rooms share one."""

    def __init__(self, scene: SceneManifest) -> None:
        self._grid = scene.grid
        self._scene = scene
        # Worked out once, so a search never holds up a tick: neighbours of each cell that can
        # be reached from the spawn points, with the length of the step.
        reached = self._flood([s.position for s in scene.spawns])
        self._cells = sorted(reached)  # sorted: same seed, same random points
        self._index = {cell: n for n, cell in enumerate(self._cells)}
        self._centres = [self._centre(cell) for cell in self._cells]
        size = self._grid.cell_size
        self._steps: list[tuple[Step, ...]] = [
            tuple((self._index[c], length * size) for c, length in reached[cell])
            for cell in self._cells
        ]

    def random_point(self, rng: random.Random) -> Point:
        """The centre of a random cell that can be reached from the spawn points."""
        return rng.choice(self._centres)

    def random_point_near(self, rng: random.Random, near: Point, radius: float) -> Point:
        """A random reachable point about ``radius`` from ``near`` at most. Anywhere, only when
        nothing that near can be reached."""
        for _ in range(30):
            away, angle = radius * math.sqrt(rng.random()), rng.uniform(0, math.tau)
            x, z = near[0] + away * math.cos(angle), near[1] + away * math.sin(angle)
            if (n := self._index.get(self._grid.cell_of(x, z))) is not None:
                return self._centres[n]
        # Rare: next to nothing around ``near`` can be reached, so look at every cell.
        around = [c for c in self._centres if math.dist(c, near) <= radius]
        return rng.choice(around) if around else self.random_point(rng)

    def find_path(self, start: Point, goal: Point, within: float) -> list[Point] | None:
        """Waypoints from ``start`` to a spot at most ``within`` metres from ``goal``, on the same
        side of the wall. Closed doors do not count: whoever walks has to open them.

        The goal itself may be unwalkable (a well, a pond). An empty list means already there,
        ``None`` that no such spot can be reached. Every leg is a walkable straight line.
        """
        if self.is_at(start, goal, within):
            return []
        first = self._index.get(self._grid.cell_of(*start))
        ends = self._cells_within(goal, within)
        if first is None or not ends:
            return None  # said at once: searching everywhere for nothing would take a whole tick
        gx, gz = goal
        centres, steps = self._centres, self._steps
        slack = within * _OCTILE
        came_from: dict[int, int] = {first: -1}
        cost: dict[int, float] = {first: 0.0}
        closed: set[int] = set()
        queue: list[tuple[float, float, int]] = [(0.0, 0.0, first)]
        while queue:
            _, walked, cell = heapq.heappop(queue)
            if cell in closed:
                continue
            closed.add(cell)
            if cell in ends:
                return self._straighten(start, self._trace(came_from, cell))
            walked = -walked
            for neighbour, length in steps[cell]:
                new_cost = walked + length
                if neighbour in closed or new_cost >= cost.get(neighbour, math.inf):
                    continue
                cost[neighbour] = new_cost
                came_from[neighbour] = cell
                x, z = centres[neighbour]
                dx, dz = abs(x - gx), abs(z - gz)
                left = dx + (_DIAGONAL - 1) * dz if dx > dz else dz + (_DIAGONAL - 1) * dx
                # Of two equally good cells, the one further along comes first.
                heapq.heappush(
                    queue, (new_cost + _HURRY * max(left - slack, 0.0), -new_cost, neighbour)
                )
        return None

    def is_at(self, point: Point, goal: Point, within: float) -> bool:
        """Close enough, with no wall in between."""
        return math.dist(point, goal) <= within and self._scene.sees(*point, *goal)

    def _cells_within(self, goal: Point, within: float) -> set[int]:
        (i0, j0), (i1, j1) = (
            self._grid.cell_of(goal[0] + d * within, goal[1] + d * within) for d in (-1, 1)
        )
        found: set[int] = set()
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                n = self._index.get((i, j))
                if n is not None and self.is_at(self._centres[n], goal, within):
                    found.add(n)
        return found

    def _trace(self, came_from: dict[int, int], last: int) -> list[Point]:
        path: list[Point] = []
        while last >= 0:
            path.append(self._centres[last])
            last = came_from[last]
        return path[::-1]

    def _straighten(self, start: Point, path: list[Point]) -> list[Point]:
        """Drop waypoints that a straight walkable line can skip, so bots do not zigzag."""
        result: list[Point] = []
        here, i = start, 0
        while i < len(path):
            while i + 1 < len(path) and self._grid.segment_walkable(*here, *path[i + 1]):
                i += 1
            here = path[i]
            result.append(here)
            i += 1
        return result

    def _centre(self, cell: Cell) -> Point:
        (ox, oz), size = self._grid.origin, self._grid.cell_size
        return (ox + (cell[0] + 0.5) * size, oz + (cell[1] + 0.5) * size)

    def _walkable(self, i: int, j: int) -> bool:
        return self._grid.is_walkable(*self._centre((i, j)))

    def _neighbours(self, cell: Cell) -> Iterator[tuple[Cell, float]]:
        i, j = cell
        for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if self._walkable(i + di, j + dj):
                yield (i + di, j + dj), 1.0
        for di, dj in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            # Same rule as WalkGrid.segment_walkable: no squeezing past a corner.
            if (
                self._walkable(i + di, j + dj)
                and self._walkable(i + di, j)
                and self._walkable(i, j + dj)
            ):
                yield (i + di, j + dj), _DIAGONAL

    def _flood(
        self, starts: list[tuple[float, float, float]]
    ) -> dict[Cell, list[tuple[Cell, float]]]:
        todo = [self._grid.cell_of(x, z) for x, _, z in starts]
        steps: dict[Cell, list[tuple[Cell, float]]] = {}
        while todo:
            cell = todo.pop()
            if cell not in steps:
                steps[cell] = list(self._neighbours(cell))
                todo += [neighbour for neighbour, _ in steps[cell]]
        return steps
