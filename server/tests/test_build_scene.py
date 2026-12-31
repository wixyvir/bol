import sys

import numpy as np
import pytest

from bol.config import REPO_ROOT
from bol.world.scene import PlaceEntity, SceneEntity

from .conftest import tiny_scene

sys.path.insert(0, str(REPO_ROOT / "tools"))

from build_scene import build, check_reachable, rasterize, see_through


def test_rasterize_square() -> None:
    # Two triangles covering x in [0, 2], z in [0, 1].
    tris = np.array(
        [[[0, 0, 0], [0, 0, 1], [2, 0, 1]], [[0, 0, 0], [2, 0, 1], [2, 0, 0]]], dtype=np.float32
    )
    grid = rasterize(tris, cell=0.5)
    assert (grid.width, grid.height, grid.origin) == (4, 2, (0.0, 0.0))
    assert all(r == "####" for r in grid.rows)


def _box(x0: float, z0: float, x1: float, z1: float) -> list[list[list[float]]]:
    """Top and one upright side of a wall."""
    top = [[[x0, 2, z0], [x0, 2, z1], [x1, 2, z1]], [[x0, 2, z0], [x1, 2, z1], [x1, 2, z0]]]
    return [*top, [[x0, 0, z0], [x0, 2, z0], [x0, 2, z1]]]


def test_walls_block_exactly_the_cells_they_stand_on() -> None:
    floor = rasterize(np.array(_box(0, 0, 3, 2), dtype=np.float32), cell=0.5)
    sight = see_through([np.array(_box(1, 0, 1.5, 1.5), dtype=np.float32)], floor)
    assert sight is not None
    assert sight.rows == ["##.###"] * 3 + ["######"]
    assert see_through([], floor) is None


def test_a_thin_sheet_blocks_sight_too() -> None:
    floor = rasterize(np.array(_box(0, 0, 3, 2), dtype=np.float32), cell=0.5)
    sheet = [[[0.6, 0, 0.8], [2.4, 0, 0.8], [2.4, 2, 0.8]]]
    sight = see_through([np.array(sheet, dtype=np.float32)], floor)
    assert sight is not None
    assert sight.rows == ["######", "#....#", "######", "######"]


def test_a_scene_with_something_out_of_reach_is_refused() -> None:
    scene = tiny_scene()
    lost = SceneEntity(id="spot_lost", position=(30, 0, 30))
    check_reachable(scene)
    tiny_place = PlaceEntity(id="place_tiny", position=(1.5, 0, 1.5), radius=0.25)
    check_reachable(scene.model_copy(update={"places": [tiny_place]}))
    with pytest.raises(SystemExit, match="spot_lost"):
        check_reachable(scene.model_copy(update={"spots": [lost]}))


def test_committed_manifest_matches_glb() -> None:
    """Fails if scene.glb was changed without re-running tools/build_scene.py."""
    built = build(REPO_ROOT / "assets" / "scene.glb", "woods", 0.5)
    committed = (REPO_ROOT / "assets" / "scene.json").read_text()
    assert built.model_dump_json(indent=2) + "\n" == committed
