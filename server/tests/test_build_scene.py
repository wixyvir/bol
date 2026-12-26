import sys

import numpy as np

from bol.config import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "tools"))

from build_scene import build, rasterize


def test_rasterize_square() -> None:
    # Two triangles covering x in [0, 2], z in [0, 1].
    tris = np.array(
        [[[0, 0, 0], [0, 0, 1], [2, 0, 1]], [[0, 0, 0], [2, 0, 1], [2, 0, 0]]], dtype=np.float32
    )
    grid = rasterize(tris, cell=0.5)
    assert (grid.width, grid.height, grid.origin) == (4, 2, (0.0, 0.0))
    assert all(r == "####" for r in grid.rows)


def test_committed_manifest_matches_glb() -> None:
    """Fails if scene.glb was changed without re-running tools/build_scene.py."""
    built = build(REPO_ROOT / "assets" / "scene.glb", "meadow", 0.5)
    committed = (REPO_ROOT / "assets" / "scene.json").read_text()
    assert built.model_dump_json(indent=2) + "\n" == committed
