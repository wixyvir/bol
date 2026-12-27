"""Per-client outbound queue, so one slow browser never stalls the room's tick loop."""

import asyncio
import contextlib
import logging
from collections import deque

from fastapi import WebSocket
from starlette.websockets import WebSocketState

from bol.net.protocol import ServerMessage, SnapshotMsg

log = logging.getLogger(__name__)

SLOW_CLIENT_CLOSE_CODE = 4008
REPLACED_CLOSE_CODE = 4410


class WebSocketOutbox:
    """Implements :class:`bol.game.room.Outbox` on top of a WebSocket.

    Snapshots are disposable: each one supersedes the previous. So while the client is behind
    (more than half the queue used), a new snapshot replaces every snapshot still queued and
    reliable messages are never stuck behind stale positions. If reliable messages alone fill
    the queue, the client cannot keep up and is disconnected.
    """

    def __init__(self, ws: WebSocket, max_queue: int = 128) -> None:
        self._ws = ws
        self._queue: deque[ServerMessage] = deque()
        self._max_queue = max_queue
        self._ready = asyncio.Event()
        self._writer: asyncio.Task[None] | None = None
        self._closing: asyncio.Task[None] | None = None  # keeps the task referenced
        self._stopping = False
        self.closed = False

    def __len__(self) -> int:
        return len(self._queue)

    def send(self, msg: ServerMessage) -> None:
        if self.closed:
            return
        if isinstance(msg, SnapshotMsg) and len(self._queue) > self._max_queue // 2:
            self._queue = deque(m for m in self._queue if not isinstance(m, SnapshotMsg))
        if len(self._queue) >= self._max_queue:
            log.warning("client too slow, disconnecting")
            self._abort(SLOW_CLIENT_CLOSE_CODE)
            return
        self._queue.append(msg)
        self._ready.set()

    def replaced(self) -> None:
        self._abort(REPLACED_CLOSE_CODE)

    def _abort(self, code: int) -> None:
        """Drop whatever is queued and close the socket."""
        self.closed = True
        self._stopping = True
        self._queue.clear()
        self._ready.set()
        self._closing = asyncio.get_running_loop().create_task(self._close(code))

    def start(self) -> None:
        self._writer = asyncio.create_task(self._write_loop(), name="ws-writer")

    async def aclose(self) -> None:
        """Flush queued messages (up to 2 s), then stop the writer."""
        self.closed = True
        self._stopping = True
        self._ready.set()
        if self._writer is None:
            return
        try:
            await asyncio.wait_for(asyncio.shield(self._writer), timeout=2)
        except TimeoutError:
            self._writer.cancel()

    async def _write_loop(self) -> None:
        while True:
            await self._ready.wait()
            self._ready.clear()
            while self._queue:
                msg = self._queue.popleft()
                if self._ws.application_state != WebSocketState.CONNECTED:
                    return
                try:
                    await self._ws.send_text(msg.model_dump_json())
                except Exception:  # peer went away mid-send; the reader will clean up
                    return
            if self._stopping:
                return

    async def _close(self, code: int) -> None:
        with contextlib.suppress(Exception):
            await self._ws.close(code)
