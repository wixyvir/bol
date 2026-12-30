from typing import get_args

import pytest
from pydantic import ValidationError

from bol.config import REPO_ROOT
from bol.game.settings import Language
from bol.world.scene import SceneEntity, SceneManifest, WalkGrid, load_manifest, load_names

from .conftest import game_scene, tiny_scene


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


@pytest.mark.parametrize(
    ("start", "end", "ok"),
    [
        ((0.5, 0.5), (5.5, 0.5), True),  # along a free row
        ((5.5, 6.5), (8.5, 6.5), False),  # through the hole
        ((5.5, 5.5), (8.5, 8.5), False),  # diagonal through the hole
        ((5.5, 6.5), (5.9, 6.5), True),  # stays on a walkable cell
        ((8.5, 5.5), (5.5, 5.5), True),  # row just above the hole
        ((5.5, 8.5), (5.5, 8.5), True),  # zero-length move
    ],
)
def test_segment_walkable(start: tuple[float, float], end: tuple[float, float], ok: bool) -> None:
    assert tiny_scene().grid.segment_walkable(*start, *end) is ok


def test_segment_cannot_squeeze_between_diagonal_cells() -> None:
    # Two blocked cells touching at a corner: the exact diagonal through that corner is refused.
    grid = WalkGrid(origin=(0, 0), cell_size=1, width=2, height=2, rows=["#.", ".#"])
    assert not grid.segment_walkable(0.5, 0.5, 1.5, 1.5)


def test_every_thing_to_find_is_named_in_every_language() -> None:
    scene = load_manifest(REPO_ROOT / "assets" / "scene.json")
    names = load_names(REPO_ROOT / "assets" / "names.json")
    things = {e.id for e in (*scene.objects, *scene.places)}
    assert names.keys() == things
    for translations in names.values():
        assert translations.keys() == set(get_args(Language)) - {"en"}


def test_what_has_no_translation_keeps_its_name() -> None:
    scene = game_scene().named({"obj_key": {"fr": "une clé"}}, "fr")
    assert [o.description for o in scene.objects] == ["une clé", "a lamp"]
    assert [p.description for p in scene.places] == ["the well"]
