from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from bol.config import REPO_ROOT, LLMSettings, Settings, VoiceSettings
from bol.game.room import MovementRules, Room
from bol.main import create_app
from bol.net.protocol import ServerMessage
from bol.world.scene import PlaceEntity, SceneEntity, SceneManifest, WalkGrid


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
                SceneEntity(id="obj_key", position=(1.5, 0.0, 8.5), description="a key"),
                SceneEntity(id="obj_lamp", position=(8.5, 0.0, 2.5), description="a lamp"),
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
        tick_hz=20,
        llm=LLMSettings(api_key=SecretStr("")),  # never the developer's own key
        voice=VoiceSettings(api_key=SecretStr("")),
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c
