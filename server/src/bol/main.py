"""FastAPI application factory and entry point."""

import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from bol import __version__
from bol.bots.crew import BotService
from bol.config import Settings, get_settings
from bol.game.manager import RoomManager
from bol.game.settings import Language
from bol.llm.client import LLM, OpenAILLM
from bol.llm.log import CallLog
from bol.llm.scheduler import LLMScheduler
from bol.net import http, ws
from bol.voice.budget import TalkBudget
from bol.voice.client import MistralSynthesizer, MistralTranscriber, Synthesizer, Transcriber
from bol.voice.speech import SpeechService
from bol.world.scene import SceneManifest, load_manifest, load_names

log = logging.getLogger("bol")


def create_app(
    settings: Settings | None = None,
    llm: LLM | None = None,
    synthesizer: Synthesizer | None = None,
    transcriber: Transcriber | None = None,
) -> FastAPI:
    """``llm`` and the two voice services replace the configured ones, for tests."""
    settings = settings or get_settings()
    scene_glb = settings.assets_dir / "scene.glb"
    scene_json = settings.assets_dir / "scene.json"
    scene = load_manifest(scene_json)  # fail fast at startup on a broken manifest
    names = load_names(settings.assets_dir / "names.json")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        key = settings.voice_key
        listens, speaks = transcriber, synthesizer
        if listens is None and key and settings.voice.stt_model:
            listens = MistralTranscriber(settings.voice, key)
        if speaks is None and key and settings.voice.tts_model:
            speaks = MistralSynthesizer(settings.voice, key)
        bots = _bot_service(settings, scene, llm)
        if bots is not None and speaks is not None:
            bots.speech = SpeechService(speaks)
        log.info(
            "voice: players can %s and %s",
            "hear bots" if bots is not None and bots.speech else "only read bots",
            "talk" if listens else "only type",
        )
        rooms = RoomManager(settings, scene, bots=bots, names=names, can_talk=listens is not None)
        app.state.speech = bots.speech if bots is not None else None
        app.state.transcriber = listens
        app.state.talk_budget = TalkBudget(settings.voice.talk_minutes_per_hour, time.monotonic)
        app.state.rooms = rooms
        app.state.settings = settings
        rooms.start()
        log.info(
            "rooms: %s can create one",
            "only people with the password" if settings.room_password else "anyone",
        )
        log.info("BOL %s ready, scene %r", __version__, scene.name)
        yield
        await rooms.shutdown()
        if bots is not None:
            await bots.aclose()

    app = FastAPI(title="BOL", version=__version__, lifespan=lifespan)
    app.include_router(http.router)
    app.include_router(ws.router)

    @app.get("/scene.glb", include_in_schema=False)
    async def scene_model() -> FileResponse:
        # Ask every time whether it changed: an old scene in a browser's cache breaks the game.
        headers = {"Cache-Control": "no-cache"}
        return FileResponse(scene_glb, media_type="model/gltf-binary", headers=headers)

    @app.get("/scene.json", include_in_schema=False)
    async def scene_manifest(language: Language = "en") -> SceneManifest:
        return scene.named(names, language)

    _mount_client(app, settings)
    return app


def _bot_service(settings: Settings, scene: SceneManifest, llm: LLM | None) -> BotService | None:
    config = settings.llm
    if settings.bot_count == 0:
        return None
    if llm is None:
        if not config.enabled:
            log.warning("LLM_API_KEY is not set: rounds are played without bots")
            return None
        llm = OpenAILLM(config)
        log.info(
            "%d bots per round unless the host decides otherwise, using %s",
            settings.bot_count,
            config.model,
        )
    call_log = CallLog(Path(config.log_path), config.model) if config.log_path else None
    description = settings.assets_dir / "scene.md"
    return BotService(
        LLMScheduler(llm, config.max_parallel, config.deadline_s, call_log),
        scene,
        description.read_text(encoding="utf-8").strip() if description.is_file() else scene.name,
        settings.bot_carry_limit_s,
        settings.bot_debug,
        settings.bot_pace,
        settings.bot_casting_timeout_s,
    )


def _mount_client(app: FastAPI, settings: Settings) -> None:
    """Serve the built client (production). In development Vite serves it and proxies here."""
    dist = settings.client_dist_dir
    index = dist / "index.html"
    if not index.is_file():
        log.info("no client build at %s; run the Vite dev server instead", dist)
        return
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="client-assets")

    @app.get("/", include_in_schema=False)
    @app.get("/r/{room_id}", include_in_schema=False)
    async def spa(room_id: str | None = None) -> FileResponse:
        return FileResponse(index)

    @app.get("/favicon.svg", include_in_schema=False)
    async def favicon() -> FileResponse:
        icon = dist / "favicon.svg"
        if not icon.is_file():
            raise HTTPException(404)
        return FileResponse(icon)


def run() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("httpx2").setLevel(logging.WARNING)  # it logs every model call
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_config=None,
        ws_max_size=settings.max_message_bytes,  # refuse oversized frames before buffering
    )


if __name__ == "__main__":
    run()
