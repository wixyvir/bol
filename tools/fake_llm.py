"""A stand-in for the language model: an OpenAI-compatible server that answers by dice roll.

It lets you see bots walk, carry things and answer without an API key, and lets the browser
tests cover the whole path to the model. Bots make no sense with it: that needs a real model.

Usage::

    uv run --project server python tools/fake_llm.py          # listens on :8009
    LLM_BASE_URL=http://127.0.0.1:8009/v1 LLM_API_KEY=fake uv run --project server bol-server
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
from typing import Any

import uvicorn
from fastapi import FastAPI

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
    calls: list[tuple[str, dict[str, Any]]] = []
    if rng.random() < 0.3:
        calls.append(("say", {"text": rng.choice(SMALL_TALK), "thought": "Someone has to talk."}))
    if carrying:
        calls += [("move_to", {"target_id": "hiding_spot", "thought": "Hide it."}), ("drop", {})]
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


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, port=int(os.environ.get("FAKE_LLM_PORT", "8009")), log_level="warning")
