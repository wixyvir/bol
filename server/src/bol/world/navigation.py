"""Pathfinding for bots: A* over the scene's walkable grid."""

import heapq
import math
import random
from collections.abc import Iterator

from bol.world.scene import SceneManifest

Point = tuple[float, float]
Cell = tuple[int, int]
Step = tuple[Cell, float]
"""A neighbouring cell and its distance, in cells."""

_DIAGONAL = math.sqrt(2)


class Navigator:
    """Finds walkable paths. Holds no state besides the grid, so all rooms share one."""

    def __init__(self, scene: SceneManifest) -> None:
        self._grid = scene.grid
        # Worked out once, so a search never holds up a tick: neighbours of each cell that can
        # be reached from the spawn points, with the length of the step.
        self._steps = self._flood([s.position for s in scene.spawns])
        self._cells = sorted(self._steps)  # sorted: same seed, same random points

    def random_point(self, rng: random.Random) -> Point:
        """The centre of a random cell that can be reached from the spawn points."""
        return self._centre(rng.choice(self._cells))

    def find_path(self, start: Point, goal: Point, within: float) -> list[Point] | None:
        """Waypoints from ``start`` to a spot at most ``within`` metres from ``goal``.

        The goal itself may be unwalkable (a well, a pond). An empty list means already there,
        ``None`` that no such spot can be reached. Every leg is a walkable straight line.
        """
        if math.dist(start, goal) <= within:
            return []
        first = self._grid.cell_of(*start)
        if first not in self._steps:
            return None
        came_from: dict[Cell, Cell | None] = {first: None}
        cost: dict[Cell, float] = {first: 0.0}
        closed: set[Cell] = set()
        queue: list[tuple[float, Cell]] = [(0.0, first)]
        size = self._grid.cell_size
        while queue:
            _, cell = heapq.heappop(queue)
            if cell in closed:
                continue
            closed.add(cell)
            if math.dist(self._centre(cell), goal) <= within:
                return self._straighten(start, self._trace(came_from, cell))
            for neighbour, length in self._steps[cell]:
                new_cost = cost[cell] + length * size
                if new_cost < cost.get(neighbour, math.inf):
                    cost[neighbour] = new_cost
                    came_from[neighbour] = cell
                    left = max(math.dist(self._centre(neighbour), goal) - within, 0.0)
                    heapq.heappush(queue, (new_cost + left, neighbour))
        return None

    def _trace(self, came_from: dict[Cell, Cell | None], last: Cell) -> list[Point]:
        path: list[Point] = []
        cell: Cell | None = last
        while cell is not None:
            path.append(self._centre(cell))
            cell = came_from[cell]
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

    def _neighbours(self, cell: Cell) -> Iterator[Step]:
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

    def _flood(self, starts: list[tuple[float, float, float]]) -> dict[Cell, list[Step]]:
        todo = [self._grid.cell_of(x, z) for x, _, z in starts]
        steps: dict[Cell, list[Step]] = {}
        while todo:
            cell = todo.pop()
            if cell not in steps:
                steps[cell] = list(self._neighbours(cell))
                todo += [neighbour for neighbour, _ in steps[cell]]
        return steps
