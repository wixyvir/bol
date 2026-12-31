"""A stand-in for Mistral: a language model that answers by dice roll, voices that hum, and a
transcriber that only counts seconds.

It lets you see bots walk, carry things and answer without an API key, and lets the browser
tests cover the whole path to the model. Bots make no sense with it: that needs a real model.

Usage::

    uv run --project server python tools/fake_llm.py          # listens on :8009
    LLM_BASE_URL=http://127.0.0.1:8009/v1 LLM_API_KEY=fake \\
        VOICE_BASE_URL=http://127.0.0.1:8009/v1 uv run --project server bol-server
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import random
import re
import struct
from collections.abc import AsyncGenerator
from typing import Any

import uvicorn
from fastapi import FastAPI, WebSocket
from fastapi.responses import StreamingResponse

LATENCY_S = 0.6
SMALL_TALK = ["Nice weather for a secret.", "Did you hear that?", "I was here first, you know."]

FIRST = ["Zo", "Bel", "Kor", "Mi", "Tan", "Ru"]
LAST = ["ra", "vin", "dle", "sha", "bo", "lette"]

app = FastAPI()


def invent(brief: str, rng: random.Random) -> list[tuple[str, dict[str, Any]]]:
    """A cast, given the numbered lines written by ``bol.bots.casting``."""
    numbers = [int(n) for n in re.findall(r"^(\d+)\. ", brief, re.MULTILINE)]
    names = rng.sample([a + b for a in FIRST for b in LAST], len(numbers))
    characters = [
        {
            "number": number,
            "name": name,
            "role": "someone made up on the spot",
            "backstory": f"{name} came out of a random number generator.",
            "traits": ["random"],
            "honesty": rng.choice(["honest", "evasive", "deceitful"]),
            "tie": f"You owe {names[n - 1]} a coin.",
            "tie_other_side": f"{name} owes you a coin.",
            "speaking_style": "In set phrases.",
            "motive": "You were told to.",
        }
        for n, (number, name) in enumerate(zip(numbers, names, strict=True))
    ]
    return [
        (
            "cast",
            {
                "setting": "A gaming table.",
                "story": "The dice have been rolled.",
                "characters": characters,
            },
        )
    ]


def decide(situation: str, rng: random.Random) -> list[tuple[str, dict[str, Any]]]:
    """Tool calls for a bot, given the user prompt written by ``bol.bots.bot``."""
    happened = situation.split("# What just happened")[-1]
    if "answer them with say" in happened:
        heard = re.findall(r'^- (.+) said to you: "(.*)"$', happened, re.MULTILINE)
        who, what = heard[-1] if heard else ("", "that")
        return [
            (
                "say",
                {
                    "text": f"You ask me about “{what[:80]}”? Who knows.",
                    "to": who,
                    "replies": ["You know more than that.", "Never mind.", "Who might know?"],
                },
            )
        ]
    around = situation.split("# What you remember")[0]
    carrying = "You carry nothing." not in around
    objects = re.findall(r"\((obj_\w+)\): \d+ m away", around)
    places = re.findall(r"\((place_\w+)\)", around)
    closed = re.findall(r"\((fix_\w+)\): .*, closed", around)
    containers = re.findall(r"\((fix_\w+)\): .*inside", around)
    usable = re.findall(r"\((fix_\w+)\): .*call use", around)
    calls: list[tuple[str, dict[str, Any]]] = []
    if rng.random() < 0.3:
        calls.append(("say", {"text": rng.choice(SMALL_TALK), "thought": "Someone has to talk."}))
    if usable:
        calls.append(("use", {"target_id": usable[0], "thought": "It fits."}))
    elif carrying and containers and rng.random() < 0.5:
        where = rng.choice(containers)
        calls += [("put_in", {"container_id": where}), ("close", {"target_id": where})]
    elif carrying:
        calls += [("move_to", {"target_id": "hiding_spot", "thought": "Hide it."})]
    elif closed and rng.random() < 0.3:
        calls.append(("open", {"target_id": rng.choice(closed), "thought": "What is in there?"}))
    elif objects and rng.random() < 0.5:
        calls.append(("pick_up", {"object_id": rng.choice(objects), "thought": "Mine now."}))
    elif places:
        calls.append(("move_to", {"target_id": rng.choice(places), "thought": "A little walk."}))
    return calls or [("wait", {"seconds": 5})]


@app.post("/v1/chat/completions")
async def chat_completions(body: dict[str, Any]) -> dict[str, Any]:
    await asyncio.sleep(LATENCY_S)
    message: dict[str, Any] = {"role": "assistant", "content": ""}
    if tools := body.get("tools"):
        request = body["messages"][-1]["content"]
        answer = invent if tools[0]["function"]["name"] == "cast" else decide
        message["tool_calls"] = [
            {
                "id": f"call{n}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
            for n, (name, arguments) in enumerate(answer(request, random.Random()))
        ]
    else:
        message["content"] = "You remember very little of it."
    return {
        "id": "fake",
        "object": "chat.completion",
        "created": 0,
        "model": body.get("model", "fake"),
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


VOICES = [("Hum", "female", 330), ("Drone", "male", 140), ("Whistle", "female", 520)]
SPEECH_HZ = 24_000
CHARS_PER_S = 15


@app.get("/v2/audio/voices")
async def voices() -> dict[str, Any]:
    data = [
        {"id": name, "name": name, "type": "preset", "languages": ["en-US"], "gender": gender}
        for name, gender, _ in VOICES
    ]
    return {"data": data, "next_page_token": None}


@app.post("/v1/audio/speech")
async def speech(body: dict[str, Any]) -> StreamingResponse:
    """One hum per word, as streamed float samples, faster than they play."""
    hz = next(hz for name, _, hz in VOICES if name == body["voice_id"])
    seconds = len(body["input"]) / CHARS_PER_S
    words = len(body["input"].split())

    def sample(n: int) -> float:
        t = n / SPEECH_HZ
        return 0.25 * math.sin(2 * math.pi * hz * t) * abs(math.sin(math.pi * words * t / seconds))

    async def events() -> AsyncGenerator[str]:
        await asyncio.sleep(0.3)
        total, step = int(seconds * SPEECH_HZ), SPEECH_HZ // 5
        for start in range(0, total, step):
            samples = [sample(n) for n in range(start, min(start + step, total))]
            audio = base64.b64encode(struct.pack(f"<{len(samples)}f", *samples)).decode()
            event = {"type": "speech.audio.delta", "audio_data": audio}
            yield f"event: speech.audio.delta\ndata: {json.dumps(event)}\n\n"
            await asyncio.sleep(0.02)
        yield 'event: speech.audio.done\ndata: {"type": "speech.audio.done", "usage": {}}\n\n'

    return StreamingResponse(events(), media_type="text/event-stream")


@app.websocket("/v1/audio/transcriptions/realtime")
async def transcribe(ws: WebSocket) -> None:
    await ws.accept()
    await ws.send_json({"type": "session.created", "session": {}})
    heard, text = 0, ""
    while (message := await ws.receive_json())["type"] != "input_audio.end":
        if message["type"] == "session.update":
            await ws.send_json({"type": "session.updated", "session": message["session"]})
        elif message["type"] == "input_audio.append":
            heard += len(base64.b64decode(message["audio"]))
            if not text:
                text = "I can hear you"
                await ws.send_json({"type": "transcription.text.delta", "text": text})
    if heard:
        end = f", for {heard / 32_000:.0f} seconds."
        await ws.send_json({"type": "transcription.text.delta", "text": end})
        text += end
    await ws.send_json({"type": "transcription.done", "text": text})
    await ws.close()


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, port=int(os.environ.get("FAKE_LLM_PORT", "8009")), log_level="warning")
