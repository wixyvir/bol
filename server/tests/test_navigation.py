import math
import random

import pytest

from bol.config import REPO_ROOT
from bol.world.navigation import Navigator, Point
from bol.world.scene import SceneManifest, load_manifest

from .conftest import tiny_scene


def assert_walkable(scene: SceneManifest, start: Point, path: list[Point]) -> None:
    for a, b in zip([start, *path], path, strict=False):
        assert scene.grid.segment_walkable(*a, *b), f"{a} -> {b}"


def test_open_ground_is_a_straight_line() -> None:
    path = Navigator(tiny_scene()).find_path((1.5, 1.5), (1.5, 8.5), 0.8)
    assert path is not None
    assert len(path) == 1


def test_walks_around_a_hole() -> None:
    scene = tiny_scene()
    start, goal = (5.5, 6.5), (8.5, 7.5)
    path = Navigator(scene).find_path(start, goal, 0.8)
    assert path and len(path) > 1
    assert_walkable(scene, start, path)
    assert math.dist(path[-1], goal) <= 0.8


def test_already_there_and_unreachable() -> None:
    navigator = Navigator(tiny_scene())
    assert navigator.find_path((1.5, 1.5), (1.6, 1.5), 0.5) == []
    assert navigator.find_path((1.5, 1.5), (7.0, 7.0), 0.3) is None, "inside the hole"
    assert navigator.find_path((7.0, 7.0), (1.5, 1.5), 0.5) is None, "from inside the hole"


@pytest.mark.parametrize("seed", range(20))
def test_everything_in_the_real_scene_can_be_reached(seed: int) -> None:
    scene = load_manifest(REPO_ROOT / "assets" / "scene.json")
    navigator = Navigator(scene)
    start = navigator.random_point(random.Random(seed))
    targets = [(o.position, 1.2) for o in scene.objects]
    targets += [(p.position, p.radius - 0.5) for p in scene.places]
    for (x, _, z), within in targets:
        path = navigator.find_path(start, (x, z), within)
        assert path is not None
        assert_walkable(scene, start, path)
