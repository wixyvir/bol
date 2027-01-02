from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from bol.config import REPO_ROOT, LLMSettings, Settings, VoiceSettings
from bol.game.room import MovementRules, Room
from bol.main import create_app
from bol.net.protocol import ServerMessage
from bol.world.scene import (
    FixtureEntity,
    ObjectEntity,
    PlaceEntity,
    SceneEntity,
    SceneManifest,
    SpotEntity,
    WalkGrid,
)


class FakeOutbox:
    def __init__(self) -> None:
        self.sent: list[ServerMessage] = []
        self.was_replaced = False

    def send(self, msg: ServerMessage) -> None:
        self.sent.append(msg)

    def replaced(self) -> None:
        self.was_replaced = True

    def of_type[T](self, cls: type[T]) -> list[T]:
        return [m for m in self.sent if isinstance(m, cls)]


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def tiny_scene() -> SceneManifest:
    """A 10 x 10 m floor (1 m cells) with a 2 x 2 m hole at cells (6..7, 6..7)."""
    rows = ["#" * 10 for _ in range(10)]
    for j in (6, 7):
        rows[j] = "######..##"
    return SceneManifest(
        name="tiny",
        grid=WalkGrid(origin=(0.0, 0.0), cell_size=1.0, width=10, height=10, rows=rows),
        spawns=[
            SceneEntity(id="spawn_1", position=(1.5, 0.0, 1.5)),
            SceneEntity(id="spawn_2", position=(3.5, 0.0, 1.5)),
        ],
    )


def game_scene() -> SceneManifest:
    """The tiny scene with two objects and a place to find."""
    return tiny_scene().model_copy(
        update={
            "objects": [
                ObjectEntity(id="obj_key", position=(1.5, 0.0, 8.5), description="a key"),
                ObjectEntity(id="obj_lamp", position=(8.5, 0.0, 2.5), description="a lamp"),
            ],
            "places": [
                PlaceEntity(
                    id="place_well", position=(4.5, 0.0, 8.5), description="the well", radius=1.5
                )
            ],
        }
    )


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def room(clock: FakeClock) -> Room:
    return Room(
        id="testroom",
        scene=tiny_scene(),
        rules=MovementRules(max_speed=5.0, tolerance=1.0, burst_s=1.0),
        max_humans=3,
        tick_hz=20,
        clock=clock,
    )


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        assets_dir=REPO_ROOT / "assets",
        client_dist_dir=tmp_path / "no-client",
        max_humans=2,
        room_password=SecretStr(""),  # nor their password
        tick_hz=20,
        llm=LLMSettings(api_key=SecretStr("")),  # never the developer's own key
        voice=VoiceSettings(api_key=SecretStr("")),
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


def cabin_scene() -> SceneManifest:
    """Two rooms of 10 x 5 m, north and south of a wall with one door, and three containers."""
    rows = ["#" * 10 for _ in range(11)]
    rows[5] = "....#....."
    grid = WalkGrid(origin=(0.0, 0.0), cell_size=1.0, width=10, height=11, rows=rows)
    objects = {
        "obj_key": "a key",
        "obj_axe": "an axe",
        "obj_owl": "an owl",
        "obj_mug": "a mug",
        "obj_book": "a book",
        "obj_lamp": "a lamp",
    }
    containers = {"fix_cupboard": (1.5, 8.5), "fix_chest": (8.5, 1.5), "fix_strongbox": (8.5, 8.5)}
    return SceneManifest(
        name="cabin",
        grid=grid,
        sight=grid,
        spawns=[SceneEntity(id=f"spawn_{n}", position=(1.5 + n, 0, 1.5)) for n in range(3)],
        objects=[
            ObjectEntity(
                id=i, position=(0, 0, 0), description=d, tool=i in ("obj_key", "obj_axe")
            )
            for i, d in objects.items()
        ],
        spots=[
            *(SpotEntity(id=f"spot_{n}", position=(n + 1.5, 0, 9.5)) for n in range(8)),
            *(SpotEntity(id=f"spot_{i}", position=(x, 0.5, z), inside=i)
              for i, (x, z) in containers.items()),
        ],
        fixtures=[
            FixtureEntity(
                id="fix_door", kind="door", position=(4.5, 0, 5.5), description="the door",
                cells=[(4, 5)],
            ),
            *(
                FixtureEntity(
                    id=i,
                    kind="container",
                    position=(x, 0, z),
                    description=f"the {i.removeprefix('fix_')}",
                    key="obj_key" if i == "fix_strongbox" else None,
                    forced_by="obj_axe" if i == "fix_strongbox" else None,
                )
                for i, (x, z) in containers.items()
            ),
        ],
    )  # fmt: skip


def camp_scene() -> SceneManifest:
    """The tiny floor with a fire, a spring one reaches from 3 m away, and what goes with them. The
    objects start where they are."""
    return SceneManifest(
        name="camp",
        grid=tiny_scene().grid,
        spawns=tiny_scene().spawns,
        objects=[
            ObjectEntity(
                id="obj_tinder", position=(0.5, 0, 0.5), description="a tinderbox", tool=True,
                role="tinder",
            ),
            ObjectEntity(
                id="obj_bucket", position=(1.5, 0, 0.5), description="a bucket", tool=True,
                role="vessel",
            ),
            ObjectEntity(
                id="obj_lantern", position=(2.5, 0, 0.5), description="a lantern", role="light"
            ),
            ObjectEntity(id="obj_mug", position=(3.5, 0, 0.5), description="a mug"),
        ],
        fixtures=[
            FixtureEntity(
                id="fix_fire", kind="fire", position=(1.5, 0, 4.5), description="the campfire",
                task="Light the campfire",
            ),
            FixtureEntity(
                id="fix_spring", kind="water", position=(8.5, 0, 4.5), description="the spring",
                radius=3, task="Fill the bucket",
            ),
        ],
        places=[
            PlaceEntity(
                id="place_fire", position=(1.5, 0, 4.5), description="the campfire", radius=2,
                goal=False,
            )
        ],
    )  # fmt: skip
