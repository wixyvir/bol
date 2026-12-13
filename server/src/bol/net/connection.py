"""Per-client outbound queue, so one slow browser never stalls the room's tick loop."""

import asyncio
import contextlib
import logging

from fastapi import WebSocket
from starlette.websockets import WebSocketState

from bol.net.protocol import ServerMessage, SnapshotMsg

log = logging.getLogger(__name__)

SLOW_CLIENT_CLOSE_CODE = 4008


class WebSocketOutbox:
    """Implements :class:`bol.game.room.Outbox` on top of a WebSocket.

    Snapshots are disposable (the next one supersedes them), so they are dropped first when a
    client falls behind. If even reliable messages cannot be queued, the client is disconnected.
    """

    def __init__(self, ws: WebSocket, max_queue: int = 128) -> None:
        self._ws = ws
        self._queue: asyncio.Queue[ServerMessage | None] = asyncio.Queue(max_queue)
        self._max_queue = max_queue
        self._writer: asyncio.Task[None] | None = None
        self.closed = False

    def send(self, msg: ServerMessage) -> None:
        if self.closed:
            return
        if isinstance(msg, SnapshotMsg) and self._queue.qsize() > self._max_queue // 2:
            return
        try:
            self._queue.put_nowait(msg)
        except asyncio.QueueFull:
            log.warning("client too slow, disconnecting")
            self.closed = True
            # The writer will see the close request after draining what is already queued.
            asyncio.get_running_loop().create_task(self._close(SLOW_CLIENT_CLOSE_CODE))

    def start(self) -> None:
        self._writer = asyncio.create_task(self._write_loop(), name="ws-writer")

    async def aclose(self) -> None:
        """Flush queued messages, then stop the writer."""
        self.closed = True
        if self._writer is None:
            return
        with contextlib.suppress(asyncio.QueueFull):
            self._queue.put_nowait(None)
        try:
            await asyncio.wait_for(self._writer, timeout=2)
        except (TimeoutError, asyncio.CancelledError):
            self._writer.cancel()

    async def _write_loop(self) -> None:
        while (msg := await self._queue.get()) is not None:
            if self._ws.application_state != WebSocketState.CONNECTED:
                return
            try:
                await self._ws.send_text(msg.model_dump_json())
            except Exception:  # peer went away mid-send; the reader will clean up
                return

    async def _close(self, code: int) -> None:
        with contextlib.suppress(Exception):
            await self._ws.close(code)
