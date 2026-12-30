"""Push-to-talk: what a player says into the microphone becomes a normal chat message.

The browser sends audio while the player holds the key. It goes to the transcriber as it comes, so
the text is ready soon after the key is released; then the room treats it like typed text.
Nothing is stored.
"""

import asyncio
import logging
from collections.abc import AsyncGenerator
from typing import Literal

from bol.game.room import Player, Room
from bol.game.text import speakable
from bol.net.protocol import CaptionMsg
from bol.voice.budget import TalkBudget
from bol.voice.client import MIC_HZ, Transcriber, VoiceError

log = logging.getLogger(__name__)

BYTES_PER_S = MIC_HZ * 2
MAX_TALK_S = 20.0
FINISH_S = 6.0
"""How long the rest of the text may take once the player is done talking."""
MIN_TALK_S = 0.3
"""Shorter is a key pressed by mistake."""
SLACK_S = 2.0
"""Audio held up by the network may arrive in a burst, but never faster than real time for long:
transcription is paid by the minute."""
MAX_AT_ONCE = 2
"""Somebody may talk again while their last sentence is still being written down."""
MAX_SPOKEN_CHARS = 400
PIECE_BYTES = BYTES_PER_S // 20
"""Audio goes to the transcriber in pieces of at least this much, however small it came in."""


class _Utterance:
    def __init__(self, talk_id: int, at: float, after: "_Utterance | None") -> None:
        self.id = talk_id
        self.at = at
        self.after = after
        """What the player said before, if it is still being written down: it is sent first."""
        self.settled = asyncio.Event()
        self.received = 0
        self.ended = False
        self.task: asyncio.Task[None] | None = None
        self._audio = bytearray()
        self._more = asyncio.Event()
        self.finished = asyncio.Event()

    def feed(self, chunk: bytes) -> None:
        self.received += len(chunk)
        self._audio += chunk
        self._more.set()

    def end(self) -> None:
        if not self.ended:
            self.ended = True
            self._more.set()
            self.finished.set()

    async def audio(self) -> AsyncGenerator[bytes]:
        ended = False
        while not ended:
            await self._more.wait()
            self._more.clear()
            ended = self.ended
            if len(self._audio) >= PIECE_BYTES or (ended and self._audio):
                piece = bytes(self._audio)
                self._audio.clear()
                yield piece


class Talk:
    """The microphone of one player, for as long as their connection lasts."""

    def __init__(
        self, room: Room, player: Player, transcriber: Transcriber | None, budget: TalkBudget
    ) -> None:
        self._room = room
        self._player = player
        self._outbox = player.outbox
        self._transcriber = transcriber
        self._budget = budget
        self._clock = room.clock
        self._current: _Utterance | None = None
        self._last: _Utterance | None = None
        self._running: set[_Utterance] = set()

    def start(self, talk_id: int) -> None:
        self.stop()
        if self._transcriber is None or len(self._running) >= MAX_AT_ONCE:
            self._caption(talk_id, "failed")
            return
        if not self._budget.open(self._room.id):
            log.warning("room %s: no more talking for now, the budget is used up", self._room.id)
            self._caption(talk_id, "failed")
            return
        after = self._last if self._last in self._running else None
        utterance = self._current = self._last = _Utterance(talk_id, self._clock(), after)
        self._running.add(utterance)
        self._room.set_typing(self._player.id, True)  # bots do not talk over people
        utterance.task = asyncio.create_task(
            self._run(utterance, self._transcriber), name=f"talk-{self._player.id}"
        )

    def feed(self, chunk: bytes) -> None:
        """Audio outside a talk is what was on its way when it ended: ignore it."""
        utterance = self._current
        if utterance is None:
            return
        chunk = chunk[: len(chunk) // 2 * 2]
        if not chunk:
            return
        elapsed = self._clock() - utterance.at
        if utterance.received + len(chunk) > (elapsed + SLACK_S) * BYTES_PER_S:
            return
        self._room.set_typing(self._player.id, True)
        utterance.feed(chunk)
        self._budget.spend(self._room.id, len(chunk) / BYTES_PER_S)
        if utterance.received >= MAX_TALK_S * BYTES_PER_S:
            self.stop()  # what they said so far is sent

    def stop(self) -> None:
        """The player released the key."""
        utterance, self._current = self._current, None
        if utterance is None:
            return
        if utterance.received < MIN_TALK_S * BYTES_PER_S:
            self._drop(utterance)
        else:
            utterance.end()

    def close(self) -> None:
        self._current = None
        for utterance in list(self._running):
            self._cancel(utterance)

    def _drop(self, utterance: _Utterance) -> None:
        self._cancel(utterance)
        self._let_bots_talk(utterance)
        self._caption(utterance.id, "nothing")

    def _cancel(self, utterance: _Utterance) -> None:
        if utterance.task is not None:
            utterance.task.cancel()
        self._settle(utterance)  # a task cancelled before its first step never gets to it

    def _settle(self, utterance: _Utterance) -> None:
        """It is over, however it ended."""
        if utterance in self._running:
            self._running.remove(utterance)
            self._budget.close()
            utterance.settled.set()

    def _let_bots_talk(self, utterance: _Utterance) -> None:
        """Unless the player is already saying something else."""
        self._room.set_typing(self._player.id, bool(self._running - {utterance}))

    async def _run(self, utterance: _Utterance, transcriber: Transcriber) -> None:
        def on_text(text: str) -> None:
            self._caption(utterance.id, "live", speakable(text, MAX_SPOKEN_CHARS))

        work = asyncio.create_task(
            transcriber.transcribe(
                utterance.audio(), self._room.theme.language, self._words(), on_text
            )
        )
        try:
            async with asyncio.timeout(MAX_TALK_S * 2) as limit:
                ended = asyncio.create_task(utterance.finished.wait())
                try:
                    await asyncio.wait({work, ended}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    ended.cancel()
                limit.reschedule(asyncio.get_running_loop().time() + FINISH_S)
                text = speakable(await work, MAX_SPOKEN_CHARS)
        except TimeoutError:
            self._fail(utterance, "no text in time")
        except VoiceError as e:
            self._fail(utterance, str(e))
        except Exception:
            log.exception("could not write down what a player said")
            self._fail(utterance, "see above")
        else:
            after, utterance.after = utterance.after, None
            if after is not None:
                await after.settled.wait()  # it was already finished: this cannot take long
            self._say(utterance, text)
        finally:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
            self._settle(utterance)
            if self._current is utterance:  # it ended before the player did
                self._current = None

    def _say(self, utterance: _Utterance, text: str) -> None:
        if not self._still_here:
            return
        self._caption(utterance.id, "said" if text else "nothing")
        if text:
            self._room.say(self._player.id, text)
        self._let_bots_talk(utterance)

    def _fail(self, utterance: _Utterance, why: str) -> None:
        log.warning("could not write down what a player said: %s", why)
        if self._still_here:
            self._let_bots_talk(utterance)
            self._caption(utterance.id, "failed")

    @property
    def _still_here(self) -> bool:
        """They have not left, nor come back on another connection."""
        player = self._player
        return self._room.players.get(player.id) is player and player.outbox is self._outbox

    def _caption(
        self, talk_id: int, state: Literal["live", "said", "nothing", "failed"], text: str = ""
    ) -> None:
        self._outbox.send(CaptionMsg(talk_id=talk_id, state=state, text=text))

    def _words(self) -> list[str]:
        """Names are what transcription gets wrong, and saying one is how to call a bot."""
        names = [p.name for p in self._room.players.values() if p is not self._player]
        return list(dict.fromkeys(names))
