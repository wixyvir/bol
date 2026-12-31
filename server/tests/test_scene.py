import math
from typing import get_args

import pytest
from pydantic import ValidationError

from bol.config import REPO_ROOT
from bol.game.room import GameRules
from bol.game.settings import Language
from bol.world.scene import (
    SceneEntity,
    SceneManifest,
    SpotEntity,
    WalkGrid,
    load_manifest,
    load_names,
)

from .conftest import camp_scene, game_scene, tiny_scene


def test_committed_manifest_is_valid() -> None:
    manifest = load_manifest(REPO_ROOT / "assets" / "scene.json")
    assert len(manifest.spawns) >= 15, "need one spawn per human and bot"
    at = [s.position for s in manifest.spawns]
    apart = max(math.dist(a, b) for a in at for b in at)
    assert apart < GameRules().chat_radius, "everybody hears each other at the start"
    assert (len(manifest.objects), len(manifest.spots)) == (12, 26), "22 and 4 inside"
    size = manifest.grid.width * manifest.grid.cell_size, manifest.grid.height
    assert size == (78, 156), "80 m from edge to edge, less the border nobody can enter"
    names = [
        "campfire",
        "cabin",
        "waterfall",
        "footbridge",
        "cave",
        "stones",
        "oak",
        "well",
        "trunk",
    ]
    assert {p.id for p in manifest.places} == {f"place_{n}" for n in names}
    assert sum(p.goal for p in manifest.places) >= 5, "need one place to find per human"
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
    things = {e.id for e in (*scene.objects, *scene.places, *scene.fixtures)}
    things |= {f"{f.id}.task" for f in scene.fixtures if f.task}
    assert names.keys() == things
    for translations in names.values():
        assert translations.keys() == set(get_args(Language)) - {"en"}


def walled() -> SceneManifest:
    """The tiny scene with a wall across the middle, open at one end."""
    scene = tiny_scene()
    rows = (
        ["#" * 10] * 4 + ["########.."[::-1].replace("#", "x").replace(".", "#")] + ["#" * 10] * 5
    )
    sight = scene.grid.model_copy(update={"rows": [r.replace("x", ".") for r in rows]})
    return scene.model_copy(update={"sight": sight})


def test_walls_block_sight() -> None:
    scene = walled()
    assert tiny_scene().sees(5.5, 1.5, 5.5, 8.5), "no walls, no limits"
    assert not scene.sees(5.5, 1.5, 5.5, 8.5)
    assert not scene.sees(5.5, 8.5, 5.5, 1.5)
    assert scene.sees(5.5, 1.5, 8.5, 1.5), "same side"
    assert scene.sees(0.5, 1.5, 0.5, 8.5), "through the opening"
    assert scene.sees(0.5, 1.5, 1.5, 8.5), "at an angle too"


def test_the_quick_look_agrees_with_the_line() -> None:
    sight = walled().sight
    assert sight is not None
    centres = [(i + 0.5, j + 0.5) for i in range(10) for j in range(10)]
    for a in centres:
        for b in centres:
            if sight.all_free_between(*a, *b):
                assert sight.segment_walkable(*a, *b)
    assert not sight.all_free_between(-1, 0, 5, 5), "outside the grid it does not know"


def test_the_cabin_and_the_cave_hide_who_is_inside() -> None:
    scene = load_manifest(REPO_ROOT / "assets" / "scene.json")
    assert not scene.sees(-15, -14, -25, -14)
    assert scene.sees(-16.2, -14, -16.2, -8), "the door stands open"
    assert not scene.sees(21.5, -37, 14, -29)
    assert not scene.sees(21.5, -37, 21.5, -29), "not through the water either"
    assert scene.sees(0, 4, 8, 4)


def test_there_must_be_a_spot_for_every_object() -> None:
    scene = game_scene()
    spots = [SpotEntity(id="spot_1", position=(1.5, 0, 1.5))]
    with pytest.raises(ValidationError, match="fewer spots"):
        SceneManifest.model_validate({**scene.model_dump(), "spots": spots})


def test_what_has_no_translation_keeps_its_name() -> None:
    camp = camp_scene().named({"fix_fire.task": {"fr": "Allumer le feu"}}, "fr")
    assert [f.task for f in camp.fixtures] == ["Allumer le feu", "Fill the bucket"]
    scene = game_scene().named({"obj_key": {"fr": "une clé"}}, "fr")
    assert [o.description for o in scene.objects] == ["une clé", "a lamp"]
    assert [p.description for p in scene.places] == ["the well"]
