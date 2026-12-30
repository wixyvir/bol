"""What bots say out loud.

A line is only spoken when somebody within earshot listens. The audio is kept for a moment under
an unguessable id, which goes with the chat message to the players who listen, and only to them;
their browsers fetch it over HTTP. So audio never holds up the game's WebSocket.
"""

import asyncio
import logging
import random
import secrets
import time
from collections import Counter
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing

from bol.voice.client import Synthesizer, Voice, VoiceError, VoiceRefusedError

log = logging.getLogger(__name__)

KEEP_S = 60.0
FIRST_AUDIO_S = 8.0
"""Later than this, the conversation has moved on: the line stays silent."""
SPEAK_S = 60.0
MAX_PARALLEL = 5
RETRY_VOICES_S = 30.0


class Speech:
    """One line, still being spoken or complete. Any number of listeners can read it."""

    def __init__(self, at: float) -> None:
        self.at = at
        self._chunks: list[bytes] = []
        self._done = False
        self._more = asyncio.Event()

    def add(self, chunk: bytes) -> None:
        self._chunks.append(chunk)
        self._wake()

    def finish(self) -> None:
        self._done = True
        self._wake()

    def _wake(self) -> None:
        self._more.set()
        self._more = asyncio.Event()

    async def stream(self) -> AsyncGenerator[bytes]:
        sent = 0
        while True:
            if sent < len(self._chunks):
                sent += 1
                yield self._chunks[sent - 1]
            elif self._done:
                return
            else:
                await self._more.wait()


class SpeechService:
    """Created once per server."""

    def __init__(
        self, synthesizer: Synthesizer, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._synthesizer = synthesizer
        self._clock = clock
        self._speeches: dict[str, Speech] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._slots = asyncio.Semaphore(MAX_PARALLEL)
        self._voices: list[Voice] = []
        self._refused: set[str] = set()
        self._loading = asyncio.Lock()
        self._retry_at = 0.0

    def get(self, speech_id: str) -> Speech | None:
        speech = self._speeches.get(speech_id)
        return speech if speech and self._clock() - speech.at < KEEP_S else None

    def say(self, text: str, voice: Callable[[], Awaitable[Voice | None]]) -> str:
        """Start speaking, and return the id of the speech at once."""
        now = self._clock()
        speech_id, speech = secrets.token_urlsafe(16), Speech(now)
        self._speeches[speech_id] = speech
        asyncio.get_running_loop().call_later(KEEP_S, self._speeches.pop, speech_id, None)
        task = asyncio.create_task(self._speak(speech, text, voice), name="speech")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return speech_id

    async def _speak(
        self,
        speech: Speech,
        text: str,
        find_voice: Callable[[], Awaitable[Voice | None]],
    ) -> None:
        try:
            async with asyncio.timeout(FIRST_AUDIO_S) as limit, self._slots:
                while (voice := await find_voice()) is not None:
                    try:
                        async with aclosing(self._synthesizer.speak(text, voice)) as audio:
                            async for chunk in audio:
                                if limit.when() is not None:
                                    limit.reschedule(None)
                                speech.add(chunk)
                                if self._clock() - speech.at > SPEAK_S:
                                    raise VoiceError("this takes far too long")
                        return
                    except VoiceRefusedError as e:
                        log.info("voice %s is of no use: %s", voice.id, e)
                        self._refused.add(voice.id)  # the bot gets another one, for good
        except TimeoutError:
            log.warning("a line stays silent: no audio within %.0f s", FIRST_AUDIO_S)
        except VoiceError as e:
            log.warning("a line stays silent: %s", e)
        except Exception:
            log.exception("a line stays silent")
        finally:
            speech.finish()

    async def voices(self) -> list[Voice]:
        """The provider's voices, asked for once, but for those it refused to use. Empty while it
        does not answer."""
        async with self._loading:
            if not self._voices and self._clock() >= self._retry_at:
                self._retry_at = self._clock() + RETRY_VOICES_S
                try:
                    self._voices = await self._synthesizer.voices()
                except VoiceError as e:
                    log.warning("bots have no voices: %s", e)
                else:
                    log.info("%d voices for bots", len(self._voices))
            return [v for v in self._voices if v.id not in self._refused]

    async def aclose(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self._synthesizer.aclose()


class CastVoices:
    """The voices of one round's bots: each keeps its own, and they differ as far as possible."""

    def __init__(self, service: SpeechService, language: str, rng: random.Random) -> None:
        self._service = service
        self._language = language
        # Its own dice: whether anybody listens must not change the rest of the round.
        self._rng = random.Random(rng.random())
        self._taken: dict[str, Voice] = {}

    def say(self, bot_id: str, gender: str, text: str) -> str:
        async def voice() -> Voice | None:
            return self._cast(bot_id, gender, await self._service.voices())

        return self._service.say(text, voice)

    def _cast(self, bot_id: str, gender: str, voices: list[Voice]) -> Voice | None:
        if self._taken.get(bot_id) not in voices:  # none yet, or one that turned out useless
            self._taken.pop(bot_id, None)
            if voices:
                self._taken[bot_id] = self._pick(gender, voices)
        return self._taken.get(bot_id)

    def _pick(self, gender: str, voices: list[Voice]) -> Voice:
        """The right gender first, then a voice nobody has yet, then a native speaker. Some
        languages have a single native voice: the others speak it with an accent."""
        used = Counter(v.id for v in self._taken.values())

        def fit(voice: Voice) -> tuple[bool, int, bool]:
            wrong = bool(gender) and bool(voice.gender) and voice.gender != gender
            return wrong, used[voice.id], self._language not in voice.languages

        best = min(map(fit, voices))
        return self._rng.choice([v for v in voices if fit(v) == best])
