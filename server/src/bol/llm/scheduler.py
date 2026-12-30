"""Shares one language model between every bot of every room.

At most ``max_parallel`` calls run at once. When all slots are taken, the most urgent caller
goes next, so a human never waits behind bots' small talk.
"""

import asyncio
import heapq
import itertools
import time
from collections.abc import Callable

from bol.llm.client import LLM, LLMError, LLMReply, LLMRequest
from bol.llm.log import CallLog


class LLMScheduler:
    def __init__(
        self, llm: LLM, max_parallel: int, deadline_s: float, log: CallLog | None = None
    ) -> None:
        self._llm = llm
        self._free = max_parallel
        self._deadline_s = deadline_s
        self._log = log
        self._order = itertools.count()
        self._waiting: list[tuple[int, int, asyncio.Future[None]]] = []

    async def complete(
        self,
        request: LLMRequest,
        priority: int,
        check: Callable[[LLMReply], object] | None = None,
    ) -> LLMReply:
        """Run a call when a slot is free; lower ``priority`` numbers go first.

        Cancelling the caller cancels the call. Raises :class:`LLMError` on failure or when the
        answer takes longer than the deadline, retries included. A request with its own
        ``timeout_s`` never takes longer than that, waiting for a slot included.

        ``check`` raises :class:`LLMError` for an answer that is of no use, so that the log
        counts it as a failure.
        """
        if request.timeout_s is None:
            await self._acquire(priority)
            deadline_s = self._deadline_s
        else:
            asked = time.monotonic()
            try:
                async with asyncio.timeout(request.timeout_s):
                    await self._acquire(priority)
            except TimeoutError as e:
                raise LLMError(f"no free slot within {request.timeout_s:.0f} s") from e
            deadline_s = request.timeout_s - (time.monotonic() - asked)
        started = time.monotonic()
        reply: LLMReply | None = None
        status = "cancelled"
        try:
            async with asyncio.timeout(deadline_s):
                reply = await self._llm.complete(request)
            if check is not None:
                check(reply)
            status = "ok"
            return reply
        except TimeoutError as e:
            status = "timeout"
            raise LLMError(f"no answer within {deadline_s:.0f} s") from e
        except LLMError as e:
            status = str(e)
            raise
        finally:
            self._release()
            if self._log is not None:
                self._log.record(request, reply, status, time.monotonic() - started)

    async def _acquire(self, priority: int) -> None:
        if self._free > 0:
            self._free -= 1
            return
        turn: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        heapq.heappush(self._waiting, (priority, next(self._order), turn))
        try:
            await turn
        except asyncio.CancelledError:
            if turn.done() and not turn.cancelled():
                self._release()  # the slot was handed to us just before the cancellation
            raise

    def _release(self) -> None:
        while self._waiting:
            _, _, turn = heapq.heappop(self._waiting)
            if not turn.done():
                turn.set_result(None)  # the slot passes straight to the next in line
                return
        self._free += 1

    async def aclose(self) -> None:
        await self._llm.aclose()
        if self._log is not None:
            self._log.close()
