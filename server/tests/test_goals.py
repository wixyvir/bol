import random

import pytest

from bol.game.goals import assign_goals, possible_goals

from .conftest import game_scene, tiny_scene

FIVE = {f"p{i}": f"Player {i}" for i in range(5)}


@pytest.mark.parametrize("seed", range(50))
def test_targets_are_unique_and_never_yourself(seed: int) -> None:
    goals = assign_goals(list(FIVE), FIVE, game_scene(), random.Random(seed))
    assert goals.keys() == FIVE.keys()
    targets = [g.target_id for g in goals.values()]
    assert len(set(targets)) == len(targets)
    assert all(g.target_id != hunter for hunter, g in goals.items())


def test_every_kind_comes_up() -> None:
    kinds = {
        g.kind
        for seed in range(20)
        for g in assign_goals(list(FIVE), FIVE, game_scene(), random.Random(seed)).values()
    }
    assert kinds == {"player", "object", "place"}


def test_two_players_never_have_to_find_each_other() -> None:
    two = {"a": "Ana", "b": "Ben"}
    for seed in range(20):
        goals = assign_goals(list(two), two, game_scene(), random.Random(seed))
        assert "player" not in {g.kind for g in goals.values()}


@pytest.mark.parametrize("seed", range(50))
def test_matching_uses_scarce_targets_fully(seed: int) -> None:
    """Only players to find: a greedy draw could leave the last hunter with only themselves."""
    three = {"a": "Ana", "b": "Ben", "c": "Cy"}
    assert len(assign_goals(list(three), three, tiny_scene(), random.Random(seed))) == 3


def test_taken_targets_are_skipped_and_goals_can_run_out() -> None:
    taken = {"obj_lamp", "obj_key", "place_well"}
    solo = {"a": "Ana"}
    assert assign_goals(["a"], solo, game_scene(), random.Random(1), taken) == {}


def test_landmarks_are_never_goals() -> None:
    scene = game_scene()
    well = scene.places[0].model_copy(update={"goal": False})
    scene = scene.model_copy(update={"places": [well]})
    assert possible_goals("ana", {"ana": "Ana"}, scene)["place"] == []
