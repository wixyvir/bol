"""The model client, the scheduler and the call log. No network: HTTP is faked."""

import asyncio
import json
import os
import sqlite3
import stat
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from bol.bots.actions import TOOL_DEFINITIONS
from bol.config import LLMSettings, Settings
from bol.llm.client import LLMError, LLMReply, LLMRequest, OpenAILLM, split_content
from bol.llm.log import CallLog
from bol.llm.scheduler import LLMScheduler
from bol.main import create_app


class GatedLLM:
    """Answers only when told to, and records the order in which calls start."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.gates: dict[str, asyncio.Event] = {}

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.started.append(request.user)
        await self.gates.setdefault(request.user, asyncio.Event()).wait()
        return LLMReply(text=request.user)

    async def aclose(self) -> None: ...


def ask(user: str) -> LLMRequest:
    return LLMRequest("system", user)


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_scheduler_caps_calls_and_serves_the_most_urgent_first() -> None:
    llm = GatedLLM()
    scheduler = LLMScheduler(llm, max_parallel=1, deadline_s=5)
    tasks = [asyncio.create_task(scheduler.complete(ask("small talk"), 4))]
    await settle()
    for name, priority in (("idle", 4), ("plan", 2), ("human", 0)):
        tasks.append(asyncio.create_task(scheduler.complete(ask(name), priority)))
    await settle()
    assert llm.started == ["small talk"]
    for name in ("small talk", "human", "plan", "idle"):
        llm.gates[name].set()  # only the running call has a gate: the order is checked here
        await settle()
    await asyncio.gather(*tasks)
    assert llm.started == ["small talk", "human", "plan", "idle"]


async def test_cancelled_callers_give_their_slot_back() -> None:
    llm = GatedLLM()
    scheduler = LLMScheduler(llm, max_parallel=1, deadline_s=5)
    running = asyncio.create_task(scheduler.complete(ask("a"), 1))
    await settle()
    waiting = asyncio.create_task(scheduler.complete(ask("b"), 1))
    await settle()
    running.cancel()
    await asyncio.sleep(0)  # the slot may have been handed over to b already...
    waiting.cancel()  # ...which is cancelled before it can use it
    await asyncio.gather(running, waiting, return_exceptions=True)
    llm.gates["c"] = asyncio.Event()
    llm.gates["c"].set()
    assert (await asyncio.wait_for(scheduler.complete(ask("c"), 1), 1)).text == "c"


async def test_a_call_past_the_deadline_is_an_error() -> None:
    scheduler = LLMScheduler(GatedLLM(), max_parallel=1, deadline_s=0.01)
    with pytest.raises(LLMError, match="no answer"):
        await scheduler.complete(ask("x"), 0)


async def test_calls_are_logged_with_their_outcome(tmp_path: Path) -> None:
    llm = GatedLLM()
    llm.gates["good"] = asyncio.Event()
    llm.gates["good"].set()
    path = tmp_path / "calls.sqlite"
    scheduler = LLMScheduler(llm, 2, 0.01, CallLog(path))
    await scheduler.complete(LLMRequest("s", "good", tags={"bot": "Mara", "round": "r-1"}), 0)
    with pytest.raises(LLMError):
        await scheduler.complete(ask("never"), 0)
    await scheduler.aclose()
    with sqlite3.connect(path) as db:
        rows = db.execute("SELECT status, bot, round_id, reply_text FROM llm_calls").fetchall()
    assert rows == [("ok", "Mara", "r-1", "good"), ("timeout", None, None, None)]


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_the_call_log_is_private(tmp_path: Path) -> None:
    fresh, old = tmp_path / "fresh.sqlite", tmp_path / "old.sqlite"
    old.touch(mode=0o644)
    for path in (fresh, old):
        CallLog(path).close()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)  # away from the developer's .env
    for name in ("BOL_BOT_COUNT", "LLM_LOG_PATH", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings()
    assert settings.bot_count == 3
    assert not settings.llm.enabled
    assert settings.llm.log_path == ""

    monkeypatch.setenv("BOL_BOT_COUNT", "5")
    monkeypatch.setenv("LLM_LOG_PATH", "calls.sqlite")
    assert Settings().bot_count == 5
    assert Settings().llm.log_path == "calls.sqlite"


@pytest.mark.parametrize("count", [0, 2])
@pytest.mark.parametrize("logged", [False, True])
def test_settings_decide_on_bots_and_log(
    settings: Settings, tmp_path: Path, count: int, logged: bool
) -> None:
    path = tmp_path / "calls.sqlite"
    llm_settings = LLMSettings(api_key=SecretStr(""), log_path=str(path) if logged else "")
    configured = settings.model_copy(
        update={"bot_count": count, "llm": llm_settings, "bot_casting_timeout_s": 0.05}
    )
    with TestClient(create_app(configured, llm=GatedLLM())) as client:
        room_id = client.post("/api/rooms").json()["room_id"]
        with client.websocket_connect(f"/ws/rooms/{room_id}") as ws:
            ws.send_json({"type": "join", "name": "Ana"})
            ws.send_json({"type": "start"})
            bots = 0
            while (msg := ws.receive_json())["type"] != "goal":
                bots += msg["type"] == "player_joined" and msg["player"]["kind"] == "bot"
    assert bots == count
    assert path.exists() == (logged and count > 0)


# ---------------------------------------------------------------------- client


def openai_llm(handler: Any, **settings: Any) -> OpenAILLM:
    config = LLMSettings(api_key=SecretStr("test"), base_url="http://llm.test/v1", **settings)
    transport = httpx2.MockTransport(handler)
    return OpenAILLM(config, httpx2.AsyncClient(transport=transport))


def completion(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "1",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [{"index": 0, "finish_reason": "tool_calls", "message": message}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
    }


async def test_client_sends_tools_and_reads_mistral_thinking_chunks() -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        message = {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": [{"type": "text", "text": "Who is this?"}]},
                {"type": "text", "text": "Hm."},
            ],
            "tool_calls": [
                {
                    "id": "abc",
                    "type": "function",
                    "function": {"name": "say", "arguments": '{"text": "Hello"}'},
                }
            ],
        }
        return httpx2.Response(200, json=completion(message))

    llm = openai_llm(handler)
    reply = await llm.complete(LLMRequest("sys", "usr", TOOL_DEFINITIONS))
    assert (reply.text, reply.reasoning) == ("Hm.", "Who is this?")
    assert [(c.name, c.arguments) for c in reply.tool_calls] == [("say", '{"text": "Hello"}')]
    assert (reply.prompt_tokens, reply.completion_tokens) == (12, 3)
    assert sent[0]["reasoning_effort"] == "low"
    assert sent[0]["tool_choice"] == "required"
    assert {t["function"]["name"] for t in sent[0]["tools"]} >= {"say", "move_to", "pick_up"}


async def test_a_request_can_ask_for_more_room() -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append({**json.loads(request.content), **request.extensions["timeout"]})
        return httpx2.Response(200, json=completion({"role": "assistant", "content": "ok"}))

    llm = openai_llm(handler, max_tokens=100, timeout_s=5)
    await llm.complete(ask("short"))
    await llm.complete(LLMRequest("s", "long", max_tokens=900, timeout_s=60))
    assert [(m["max_tokens"], m["read"]) for m in sent] == [(100, 5), (900, 60)]


async def test_a_request_can_have_its_own_deadline() -> None:
    scheduler = LLMScheduler(GatedLLM(), max_parallel=1, deadline_s=60)
    with pytest.raises(LLMError, match="no answer"):
        await scheduler.complete(LLMRequest("s", "x", timeout_s=0.01), 0)


async def test_client_leaves_out_what_is_not_set() -> None:
    sent: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        return httpx2.Response(200, json=completion({"role": "assistant", "content": "ok"}))

    llm = openai_llm(handler, reasoning_effort="")
    assert (await llm.complete(ask("x"))).text == "ok"
    assert not {"reasoning_effort", "tools", "tool_choice"} & sent[0].keys()


async def test_client_reports_failures_as_llm_errors() -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, json={"error": "no"})

    llm = openai_llm(handler, max_retries=0)
    with pytest.raises(LLMError, match="AuthenticationError"):
        await llm.complete(ask("x"))


@pytest.mark.parametrize("content", [None, 3, [], ["x"], [{"type": "image"}]])
def test_unexpected_content_is_empty(content: object) -> None:
    assert split_content(content) == ("", "")


async def test_an_answer_that_ran_out_of_room_says_so() -> None:
    for reason in ("length", "tool_calls"):
        body = completion({"role": "assistant", "content": "Well"})
        body["choices"][0]["finish_reason"] = reason

        def handler(_: httpx2.Request, body: dict[str, Any] = body) -> httpx2.Response:
            return httpx2.Response(200, json=body)

        llm = openai_llm(handler)
        reply = await llm.complete(LLMRequest("s", "u"))
        assert reply.cut_short is (reason == "length")
