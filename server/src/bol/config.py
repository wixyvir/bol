"""Runtime settings, read from environment variables (prefix ``BOL_``) or a ``.env`` file."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from bol.game.settings import MAX_BOTS

REPO_ROOT = Path(__file__).resolve().parents[3]

MISTRAL_URL = "https://api.mistral.ai/v1"


class LLMSettings(BaseSettings):
    """The bots' language model: any OpenAI-compatible endpoint. Prefix ``LLM_``."""

    model_config = SettingsConfigDict(env_prefix="LLM_", env_file=".env", extra="ignore")

    api_key: SecretStr = SecretStr("")
    """Without a key there are no bots. For a local server that needs none, set any value."""
    base_url: str = MISTRAL_URL
    model: str = "mistral-5-flash"
    reasoning_effort: str = "low"
    """Mistral 5 Flash defaults to ``high``, far too slow for a conversation, and cannot turn
    reasoning off. Set it empty for endpoints that do not know the parameter."""
    max_tokens: int = Field(default=2000, gt=0)
    """Per answer, reasoning included."""
    max_parallel: int = Field(default=5, ge=1)
    """Calls running at the same time, for all rooms together."""
    timeout_s: float = Field(default=20.0, gt=0)
    """For one attempt."""
    max_retries: int = Field(default=2, ge=0)
    deadline_s: float = Field(default=30.0, gt=0)
    """For one answer, retries included."""
    log_path: str = ""
    """SQLite file recording every call, for tuning; empty for none.
    It contains what players say near bots."""

    @property
    def enabled(self) -> bool:
        return bool(self.api_key.get_secret_value())


class VoiceSettings(BaseSettings):
    """Bots that speak and players who talk, through Mistral. Prefix ``VOICE_``."""

    model_config = SettingsConfigDict(env_prefix="VOICE_", env_file=".env", extra="ignore")

    api_key: SecretStr = SecretStr("")
    """Not needed when ``LLM_API_KEY`` is a Mistral key, see :attr:`Settings.voice_key`."""
    base_url: str = MISTRAL_URL
    tts_model: str = "voxtral-mini-tts-3-0"
    """Text-to-speech, for bots. Empty: nobody can hear them."""
    stt_model: str = "voxtral-mini-transcribe-realtime-3"
    """Speech-to-text, for players. Empty: everybody types."""
    timeout_s: float = Field(default=10.0, gt=0)
    """To connect, and between two pieces of an answer."""
    talk_minutes_per_hour: float = Field(default=120.0, gt=0)
    """How much players may talk, for all rooms together: transcription is paid by the minute."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BOL_", env_file=".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8000

    assets_dir: Path = REPO_ROOT / "assets"
    """Folder holding ``scene.glb`` (rendered by the client) and ``scene.json`` (the manifest)."""

    client_dist_dir: Path = REPO_ROOT / "client" / "dist"
    """Built client bundle. Served by the API server when present (production)."""

    room_password: SecretStr = SecretStr("")
    """Asked to create a room, never to join one. Empty: anyone who reaches the server can."""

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

    bot_count: int = Field(default=3, ge=0, le=MAX_BOTS)
    """Bots per round until the host chooses; 0 turns bots off for the whole server. They need a
    language model, see :class:`LLMSettings`."""
    bot_casting_timeout_s: float = Field(default=120.0, gt=0)
    """How long players wait for new characters before written ones step in."""
    bot_carry_limit_s: float = Field(default=45.0, gt=0)
    """How long a bot can hold an object before it has to put it down."""
    bot_pace: float = Field(default=1.0, ge=0.25, le=5)
    """Stretches the pauses bots make around humans: 2 is twice as calm, 0.5 twice as lively."""
    bot_debug: bool = False
    """Show every player what bots think and hide. For development only."""
    llm: LLMSettings = Field(default_factory=LLMSettings)
    voice: VoiceSettings = Field(default_factory=VoiceSettings)

    empty_room_ttl_s: float = 120.0
    """How long an empty room survives, so a page refresh or a late friend can still join."""
    max_rooms: int = 200
    max_message_bytes: int = 4096
    """Largest WebSocket frame accepted, in bytes (also enforced by Uvicorn before buffering)."""
    join_timeout_s: float = 15.0
    """How long a new connection may wait before sending ``join``."""

    @property
    def voice_key(self) -> str:
        """Empty: this server has no voice. The bots' key only goes to where it is from."""
        own = self.voice.api_key.get_secret_value()
        if own or self.llm.base_url.rstrip("/") != self.voice.base_url.rstrip("/"):
            return own
        return self.llm.api_key.get_secret_value()


@lru_cache
def get_settings() -> Settings:
    return Settings()
