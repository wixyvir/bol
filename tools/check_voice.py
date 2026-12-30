"""Check the voice settings against the real provider: say a sentence, then write it down again.

It uses the key and models the game server would use, costs well under a cent, and leaves the
sentence in ``voice-check.wav``. Run it from ``server/``, where the ``.env`` file is::

    uv run python ../tools/check_voice.py          # in English
    uv run python ../tools/check_voice.py fr

It then tries the other voices with one word each. When speaking fails, it tries them in a few
ways and prints which ones work.
"""

from __future__ import annotations

import asyncio
import json
import struct
import sys
import time
import wave
from collections.abc import AsyncGenerator

import httpx2

from bol.config import Settings
from bol.voice.client import (
    MIC_HZ,
    SPEECH_HZ,
    MistralSynthesizer,
    MistralTranscriber,
    Voice,
    VoiceError,
    VoiceRefusedError,
)

SENTENCES = {
    "en": "Good evening. I saw the lantern near the old well, but I promised to say nothing.",
    "fr": "Bonsoir. J'ai vu la lanterne près du vieux puits, mais j'ai promis de ne rien dire.",
    "es": "Buenas tardes. Vi el farol cerca del viejo pozo, pero prometí no decir nada.",
    "de": "Guten Abend. Ich sah die Laterne am alten Brunnen, aber ich sage nichts.",
    "it": "Buonasera. Ho visto la lanterna al vecchio pozzo, ma non dico nulla.",
    "pt": "Boa noite. Vi a lanterna perto do velho poço, mas prometi não dizer nada.",
    "nl": "Goedenavond. Ik zag de lantaarn bij de oude put, maar ik beloofde niets te zeggen.",
}
CHUNK_S = 0.1


def for_microphone(speech: bytes) -> bytes:
    """From ``SPEECH_HZ`` to ``MIC_HZ``, by linear interpolation."""
    samples = struct.unpack(f"<{len(speech) // 2}h", speech)
    step = SPEECH_HZ / MIC_HZ
    out: list[int] = []
    for n in range(int((len(samples) - 1) / step)):
        at = n * step
        i = int(at)
        out.append(round(samples[i] + (samples[i + 1] - samples[i]) * (at - i)))
    return struct.pack(f"<{len(out)}h", *out)


async def in_real_time(audio: bytes) -> AsyncGenerator[bytes]:
    size = int(MIC_HZ * CHUNK_S) * 2
    for start in range(0, len(audio), size):
        yield audio[start : start + size]
        await asyncio.sleep(CHUNK_S)


async def probe(
    settings: Settings, voices: list[Voice], language: str, thorough: bool = True
) -> None:
    """One word per request, so all of this together still costs well under a cent."""
    print(f"\nWhat {settings.voice.tts_model} accepts:")
    url = f"{settings.voice.base_url.rstrip('/')}/audio/speech"
    ways: dict[str, dict[str, object]] = {
        "as the game": {"response_format": "pcm", "stream": True},
        "with language": {"response_format": "pcm", "stream": True, "language": language},
        "plain mp3": {},
    }
    if not thorough:
        ways = {"as the game": ways["as the game"]}
    headers = {"Authorization": f"Bearer {settings.voice_key}"}
    async with httpx2.AsyncClient(timeout=30, headers=headers) as http:
        for voice in voices[:12]:
            for way, options in ways.items():
                body = {"model": settings.voice.tts_model, "input": "Bravo.", "voice_id": voice.id}
                try:
                    response = await http.post(url, json=body | options)
                except httpx2.HTTPError as e:
                    result = type(e).__name__
                else:
                    result = f"HTTP {response.status_code}"
                    if response.status_code != 200:
                        result += " " + _message(response)
                print(f"  {voice.id} ({', '.join(sorted(voice.languages))}), {way}: {result}")


def _message(response: httpx2.Response) -> str:
    try:
        return str(response.json().get("message"))[:150]
    except (json.JSONDecodeError, AttributeError):
        return response.text[:150]


async def check(language: str) -> None:
    settings = Settings()
    if not settings.voice_key:
        raise SystemExit("no key: set VOICE_API_KEY, or LLM_API_KEY if it is a Mistral key")
    sentence = SENTENCES[language]
    synthesizer = MistralSynthesizer(settings.voice, settings.voice_key)
    try:
        voices = await synthesizer.voices()
        native = [v for v in voices if language in v.languages]
        print(f"{len(voices)} voices, {len(native)} of them native in {language!r}")
        if not voices:
            raise SystemExit("no voices to speak with")
        started, first, speech = 0.0, None, b""
        for voice in native + [v for v in voices if v not in native]:
            started = time.monotonic()
            try:
                async for chunk in synthesizer.speak(sentence, voice):
                    first = first or time.monotonic() - started
                    speech += chunk
                break
            except VoiceRefusedError:
                print(f"voice {voice.id} is refused; the game takes another one too")
            except VoiceError:
                await probe(settings, native or voices, language)
                raise
        if not speech:
            raise SystemExit("no voice works")
    finally:
        await synthesizer.aclose()
    with wave.open("voice-check.wav", "wb") as out:
        out.setparams((1, 2, SPEECH_HZ, 0, "NONE", ""))
        out.writeframes(speech)
    print(
        f"spoke for {len(speech) / 2 / SPEECH_HZ:.1f} s, first audio after {first or 0:.1f} s: "
        "listen to voice-check.wav"
    )
    ended = 0.0

    async def audio() -> AsyncGenerator[bytes]:
        nonlocal ended
        async for chunk in in_real_time(for_microphone(speech)):
            yield chunk
        ended = time.monotonic()

    transcriber = MistralTranscriber(settings.voice, settings.voice_key)
    text = await transcriber.transcribe(audio(), language, [], lambda _: None)
    print(f"said:  {sentence}\nheard: {text}\nready {time.monotonic() - ended:.1f} s after the end")
    foreign = [v for v in voices if v not in native]
    await probe(settings, native[:9] + foreign[:3], language, thorough=False)


if __name__ == "__main__":
    try:
        asyncio.run(check(sys.argv[1] if len(sys.argv) > 1 else "en"))
    except VoiceError as e:
        raise SystemExit(f"it does not work: {e}") from e
