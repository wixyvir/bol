"""Runtime settings, read from environment variables (prefix ``BOL_``) or a ``.env`` file."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BOL_", env_file=".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8000

    assets_dir: Path = REPO_ROOT / "assets"
    """Folder holding ``scene.glb`` (rendered by the client) and ``scene.json`` (the manifest)."""

    client_dist_dir: Path = REPO_ROOT / "client" / "dist"
    """Built client bundle. Served by the API server when present (production)."""

    tick_hz: int = Field(default=20, ge=1, le=60)
    max_humans: int = Field(default=5, ge=1)

    max_speed: float = 6.0
    """Max player speed in metres per second, used to validate client position updates."""
    speed_tolerance: float = 1.5
    """Multiplier on ``max_speed`` that absorbs network jitter before a move is rejected."""
    move_burst_s: float = 0.25
    """Movement credit a player can bank, in seconds at the tolerated speed (jitter budget)."""

    round_duration_s: float = Field(default=600.0, gt=0)
    podium_size: int = Field(default=3, ge=1)
    """The round ends once this many humans have completed their goal."""
    rejoin_grace_s: float = Field(default=30.0, ge=0)
    """How long a round waits for a searcher who left before it can end without them."""
    interact_range: float = Field(default=2.0, gt=0)
    """Reach for objects and players, in metres. Places use their own radius from the scene."""
    chat_radius: float = Field(default=10.0, gt=0)
    """How far a chat message carries, in metres."""

    empty_room_ttl_s: float = 120.0
    """How long an empty room survives, so a page refresh or a late friend can still join."""
    max_rooms: int = 200
    max_message_bytes: int = 4096
    """Largest WebSocket frame accepted, in bytes (also enforced by Uvicorn before buffering)."""
    join_timeout_s: float = 15.0
    """How long a new connection may wait before sending ``join``."""


@lru_cache
def get_settings() -> Settings:
    return Settings()
