import asyncio
import json
from typing import Any, cast

from fastapi import WebSocket
from starlette.websockets import WebSocketState

from bol.net.connection import SLOW_CLIENT_CLOSE_CODE, WebSocketOutbox
from bol.net.protocol import ErrorMsg, PlayerLeftMsg, SnapshotMsg


class StuckWebSocket:
    """Fake socket whose sends block until released, like a browser that stopped reading."""

    def __init__(self) -> None:
        self.application_state = WebSocketState.CONNECTED
        self.release = asyncio.Event()
        self.sent: list[dict[str, Any]] = []
        self.closed_with: int | None = None

    async def send_text(self, text: str) -> None:
        await self.release.wait()
        self.sent.append(json.loads(text))

    async def close(self, code: int = 1000) -> None:
        self.closed_with = code
        self.application_state = WebSocketState.DISCONNECTED


def _snapshot(tick: int) -> SnapshotMsg:
    return SnapshotMsg(tick=tick, server_time=float(tick), entities=[], objects=[])


def _outbox(ws: StuckWebSocket, max_queue: int = 8) -> WebSocketOutbox:
    return WebSocketOutbox(cast(WebSocket, ws), max_queue=max_queue)


async def test_congested_queue_keeps_only_the_latest_snapshot() -> None:
    ws = StuckWebSocket()
    out = _outbox(ws)
    out.start()
    await asyncio.sleep(0)
    for tick in range(1, 6):
        out.send(_snapshot(tick))
    out.send(PlayerLeftMsg(player_id="p1"))
    for tick in range(6, 10):
        out.send(_snapshot(tick))

    # The writer holds tick 1 in flight; the queue drops stale snapshots, keeps the reliable one.
    ws.release.set()
    await out.aclose()
    assert any(m["type"] == "player_left" for m in ws.sent)
    snapshot_ticks: list[int] = [m["tick"] for m in ws.sent if m["type"] == "snapshot"]
    assert snapshot_ticks[-1] == 9, "the newest snapshot is delivered"
    assert len(snapshot_ticks) < 9, "stale snapshots were dropped"
    assert snapshot_ticks == sorted(snapshot_ticks)


async def test_reliable_overflow_disconnects_the_client() -> None:
    ws = StuckWebSocket()
    out = _outbox(ws, max_queue=4)
    out.start()
    await asyncio.sleep(0)
    for i in range(10):
        out.send(ErrorMsg(code="bad_message", message=str(i)))
    await asyncio.sleep(0.01)
    assert out.closed
    assert ws.closed_with == SLOW_CLIENT_CLOSE_CODE
    out.send(_snapshot(1))  # sending after close is a no-op, never raises
    assert len(out) == 0
    ws.release.set()
    await out.aclose()


async def test_send_never_blocks_the_caller() -> None:
    ws = StuckWebSocket()
    out = _outbox(ws, max_queue=1000)
    out.start()
    loop = asyncio.get_running_loop()
    start = loop.time()
    for tick in range(500):
        out.send(_snapshot(tick))
    assert loop.time() - start < 0.5
    ws.release.set()
    await out.aclose()
