import pytest
from pydantic import ValidationError

from bol.config import REPO_ROOT
from bol.world.scene import SceneEntity, SceneManifest, WalkGrid, load_manifest

from .conftest import tiny_scene


def test_committed_manifest_is_valid() -> None:
    manifest = load_manifest(REPO_ROOT / "assets" / "scene.json")
    assert len(manifest.spawns) >= 5, "need one spawn per human"
    assert all(o.id.startswith("obj_") for o in manifest.objects)
    assert all(p.id.startswith("place_") for p in manifest.places)


@pytest.mark.parametrize(
    ("x", "z", "walkable"),
    [
        (0.5, 0.5, True),
        (6.5, 6.5, False),  # the hole
        (-0.1, 0.5, False),  # outside the grid
        (9.99, 9.99, True),
        (10.0, 5.0, False),
    ],
)
def test_is_walkable(x: float, z: float, walkable: bool) -> None:
    assert tiny_scene().grid.is_walkable(x, z) is walkable


def test_grid_shape_is_checked() -> None:
    with pytest.raises(ValidationError, match="width x height"):
        WalkGrid(origin=(0, 0), cell_size=1, width=3, height=2, rows=["###"])


def test_spawn_must_be_walkable() -> None:
    scene = tiny_scene()
    with pytest.raises(ValidationError, match="not on a walkable cell"):
        SceneManifest(
            name="bad", grid=scene.grid, spawns=[SceneEntity(id="spawn_x", position=(6.5, 0, 6.5))]
        )


def test_ids_must_be_unique() -> None:
    scene = tiny_scene()
    with pytest.raises(ValidationError, match="unique"):
        SceneManifest(name="bad", grid=scene.grid, spawns=[scene.spawns[0], scene.spawns[0]])
