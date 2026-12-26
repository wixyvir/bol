"""FastAPI application factory and entry point."""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from bol import __version__
from bol.config import Settings, get_settings
from bol.game.manager import RoomManager
from bol.net import http, ws
from bol.world.scene import load_manifest

log = logging.getLogger("bol")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    scene_glb = settings.assets_dir / "scene.glb"
    scene_json = settings.assets_dir / "scene.json"
    scene = load_manifest(scene_json)  # fail fast at startup on a broken manifest

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        rooms = RoomManager(settings, scene)
        app.state.rooms = rooms
        app.state.settings = settings
        rooms.start()
        log.info("BOL %s ready, scene %r", __version__, scene.name)
        yield
        await rooms.shutdown()

    app = FastAPI(title="BOL", version=__version__, lifespan=lifespan)
    app.include_router(http.router)
    app.include_router(ws.router)

    @app.get("/scene.glb", include_in_schema=False)
    async def scene_model() -> FileResponse:
        return FileResponse(scene_glb, media_type="model/gltf-binary")

    @app.get("/scene.json", include_in_schema=False)
    async def scene_manifest() -> FileResponse:
        return FileResponse(scene_json, media_type="application/json")

    _mount_client(app, settings)
    return app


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
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_config=None,
        ws_max_size=settings.max_message_bytes,  # refuse oversized frames before buffering
    )


if __name__ == "__main__":
    run()
