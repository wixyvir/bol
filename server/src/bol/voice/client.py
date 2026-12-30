"""The two small interfaces between the game and a speech provider, and Mistral behind them.

Everything else depends on :class:`Synthesizer` and :class:`Transcriber` only, so tests use fakes.
"""

import asyncio
import base64
import binascii
import json
import re
import struct
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, cast
from urllib.parse import urlencode

import httpx2
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import WebSocketException

from bol.config import VoiceSettings

SPEECH_HZ = 24_000
"""Of what bots say: 16-bit little-endian mono, for the browser."""
MIC_HZ = 16_000
"""Of what players say: the same, from the browser."""

VOICE_PAGE = 100
MAX_VOICE_PAGES = 10


class VoiceError(Exception):
    """The provider could not speak or listen: network, quota, bad response."""


class VoiceRefusedError(VoiceError):
    """This voice does not work, but others may: Mistral lists some that its model cannot use."""


@dataclass(frozen=True)
class Voice:
    id: str
    languages: frozenset[str]
    """Base codes, such as "en"."""
    gender: str = ""


class Synthesizer(Protocol):
    async def voices(self) -> list[Voice]: ...

    def speak(self, text: str, voice: Voice) -> AsyncGenerator[bytes]:
        """Audio at ``SPEECH_HZ``, piece by piece. Raises :class:`VoiceError`, or before any audio
        :class:`VoiceRefusedError`."""
        ...

    async def aclose(self) -> None: ...


class Transcriber(Protocol):
    async def transcribe(
        self,
        audio: AsyncIterator[bytes],
        language: str,
        words: Sequence[str],
        on_text: Callable[[str], None],
    ) -> str:
        """Write down audio at ``MIC_HZ`` as it comes in. ``words`` are names to expect, and
        ``on_text`` gets the text so far. Raises :class:`VoiceError`."""
        ...


# --------------------------------------------------------------------------- text-to-speech


class MistralSynthesizer:
    def __init__(
        self, settings: VoiceSettings, key: str, http_client: httpx2.AsyncClient | None = None
    ) -> None:
        self._model = settings.tts_model
        self._url = settings.base_url.rstrip("/")
        self._http = http_client or httpx2.AsyncClient(timeout=settings.timeout_s)
        self._headers = {"Authorization": f"Bearer {key}"}

    async def voices(self) -> list[Voice]:
        found: list[Voice] = []
        slugs: set[str] = set()
        params: dict[str, str | int] = {"type": "preset", "page_size": VOICE_PAGE}
        # Mistral moved the list to v2, next to a v1 that stays the base of everything else.
        url = re.sub(r"/v1$", "/v2", self._url) + "/audio/voices"
        entries: list[Mapping[str, Any]] = []
        try:
            for _ in range(MAX_VOICE_PAGES):
                response = await self._http.get(url, params=params, headers=self._headers)
                if response.status_code != 200:
                    raise VoiceError(f"voice list: HTTP {response.status_code}")
                page = response.json()
                page = page.get("result", page)
                entries += page["data"]
                if not page.get("next_page_token"):
                    break
                params["page_token"] = page["next_page_token"]
            slugs = {e["slug"] for e in entries if e.get("slug")}
            for entry in entries:
                if _is_a_mood(entry.get("slug") or "", slugs):
                    continue
                languages = frozenset(_base_code(code) for code in entry.get("languages") or ())
                found.append(Voice(entry["id"], languages, entry.get("gender") or ""))
        except httpx2.HTTPError as e:
            raise VoiceError(f"voice list: {type(e).__name__}: {e}") from e
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise VoiceError(f"voice list: unexpected answer ({type(e).__name__})") from e
        return found

    async def speak(self, text: str, voice: Voice) -> AsyncGenerator[bytes]:
        # No "language": Mistral refuses it for languages it does speak, and finds out by itself.
        body = {
            "model": self._model,
            "input": text,
            "voice_id": voice.id,
            "response_format": "pcm",  # the fastest to start
            "stream": True,
        }
        samples = FloatSamples()
        finished = False
        try:
            async with self._http.stream(
                "POST", f"{self._url}/audio/speech", json=body, headers=self._headers
            ) as response:
                if response.status_code != 200:
                    detail = (await response.aread())[:200].decode(errors="replace")
                    # 400 for a voice of another model, 404 for one that is gone
                    unusable = response.status_code == 400 and "requested voice" in detail
                    refused = unusable or response.status_code == 404
                    error = VoiceRefusedError if refused else VoiceError
                    raise error(f"HTTP {response.status_code}: {detail}")
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    event = json.loads(line.removeprefix("data:"))
                    if event.get("type") == "speech.audio.done":
                        finished = True
                        break
                    if event.get("type") == "speech.audio.delta":
                        audio = samples.to_int16(base64.b64decode(event["audio_data"]))
                        if audio:
                            yield audio
        except httpx2.HTTPError as e:
            raise VoiceError(f"{type(e).__name__}: {e}") from e
        except (ValueError, KeyError, TypeError, AttributeError, binascii.Error) as e:
            raise VoiceError(f"unexpected answer ({type(e).__name__})") from e
        if not finished:
            raise VoiceError("the audio stopped halfway")

    async def aclose(self) -> None:
        await self._http.aclose()


class FloatSamples:
    """Mistral streams 32-bit float samples; 16-bit ones sound the same at half the traffic."""

    def __init__(self) -> None:
        self._rest = b""

    def to_int16(self, chunk: bytes) -> bytes:
        data = self._rest + chunk  # a chunk may end in the middle of a sample
        whole = len(data) // 4 * 4
        self._rest = data[whole:]
        values = cast(tuple[float, ...], struct.unpack(f"<{whole // 4}f", data[:whole]))
        return struct.pack(
            f"<{len(values)}h", *(round(max(-1.0, min(1.0, v)) * 32767) for v in values)
        )


def _base_code(language: str) -> str:
    return re.split(r"[-_]", language)[0].lower()


def _is_a_mood(slug: str, slugs: set[str]) -> bool:
    """ "gb_jane_sad" is "gb_jane_neutral" on a bad day: a cast wants different people."""
    person, _, mood = slug.rpartition("_")
    return mood != "neutral" and f"{person}_neutral" in slugs


# --------------------------------------------------------------------------- speech-to-text


class MistralTranscriber:
    """One WebSocket per utterance: Mistral fixes the settings once audio has started."""

    def __init__(self, settings: VoiceSettings, key: str) -> None:
        base = re.sub(r"^http", "ws", settings.base_url.rstrip("/"))
        query = urlencode({"model": settings.stt_model})
        self._url = f"{base}/audio/transcriptions/realtime?{query}"
        self._timeout_s = settings.timeout_s
        self._headers = {"Authorization": f"Bearer {key}"}

    async def transcribe(
        self,
        audio: AsyncIterator[bytes],
        language: str,
        words: Sequence[str],
        on_text: Callable[[str], None],
    ) -> str:
        session = {
            "audio_format": {"encoding": "pcm_s16le", "sample_rate": MIC_HZ},
            "language": language,
            "context_bias": list(words),
        }
        try:
            async with connect(
                self._url,
                additional_headers=self._headers,
                open_timeout=self._timeout_s,
                close_timeout=1,
                compression=None,
            ) as ws:
                await ws.send(json.dumps({"type": "session.update", "session": session}))
                sender = asyncio.create_task(_send_audio(ws, audio))
                try:
                    return await self._read_text(ws, sender, on_text)
                finally:
                    sender.cancel()
                    await asyncio.gather(sender, return_exceptions=True)
        except (OSError, WebSocketException) as e:  # OSError includes timeouts
            raise VoiceError(f"{type(e).__name__}: {e}") from e

    async def _read_text(
        self, ws: ClientConnection, sender: asyncio.Task[None], on_text: Callable[[str], None]
    ) -> str:
        """Nothing to write down while somebody pauses is fine; once all audio is sent, an answer
        has to come."""
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(None) as limit:

            def wait_for_more(_: object = None) -> None:
                if sender.done() and not limit.expired():
                    limit.reschedule(loop.time() + self._timeout_s)

            sender.add_done_callback(wait_for_more)
            try:
                return await _read_text(ws, on_text, wait_for_more)
            finally:
                sender.remove_done_callback(wait_for_more)


async def _send_audio(ws: ClientConnection, audio: AsyncIterator[bytes]) -> None:
    async for chunk in audio:
        message = {"type": "input_audio.append", "audio": base64.b64encode(chunk).decode()}
        await ws.send(json.dumps(message))
    await ws.send(json.dumps({"type": "input_audio.flush"}))
    await ws.send(json.dumps({"type": "input_audio.end"}))


async def _read_text(
    ws: ClientConnection, on_text: Callable[[str], None], on_event: Callable[[], None]
) -> str:
    text = ""
    async for raw in ws:
        on_event()
        try:
            event = json.loads(raw)
            match event["type"]:
                case "transcription.text.delta":
                    text += event["text"]
                    on_text(text)
                case "transcription.done":
                    return event["text"] or text
                case "error":
                    raise VoiceError(f"refused: {event.get('error')}")
                case _:
                    pass
        except (ValueError, KeyError, TypeError) as e:
            raise VoiceError(f"unexpected answer ({type(e).__name__})") from e
    raise VoiceError("the connection closed before the end")
