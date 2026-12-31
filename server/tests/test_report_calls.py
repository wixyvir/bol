import sqlite3
import sys
from pathlib import Path

import pytest

from bol.config import REPO_ROOT
from bol.llm.client import LLMReply, LLMRequest, ToolCall
from bol.llm.log import CallLog

sys.path.insert(0, str(REPO_ROOT / "tools"))

from report_calls import report


def test_report_sums_up_without_quoting_players(tmp_path: Path) -> None:
    path = tmp_path / "calls.sqlite"
    calls = CallLog(path, "some-model")
    for latency in (1.0, 2.0, 9.0):
        request = LLMRequest("s", "private words", tags={"round": "r-1", "trigger": "idle"})
        calls.record(request, LLMReply(prompt_tokens=10, completion_tokens=2), "ok", latency)
    calls.record(LLMRequest("s", "u", tags={"round": "r-1", "trigger": "idle"}), None, "timeout", 5)
    calls.close()
    lines = report(path)
    assert "Round r-1 (some-model): 4 calls" in lines[0] and "30 tokens in, 6 out" in lines[0]
    assert lines[2].split() == ["idle", "4", "3", "0", "1", "2.0s", "9.0s"]
    assert "private" not in "\n".join(lines)


def test_report_counts_what_bots_do_and_what_went_wrong(tmp_path: Path) -> None:
    path = tmp_path / "calls.sqlite"
    calls = CallLog(path)
    failed = "[1:02] Your plan failed: the chest is locked."
    refused = '[0:30] (You could not do that: unknown tool "fly")'
    for prompt in (f"{refused}\n{failed}", f"{refused}\n{failed}\n[1:40] Your plan failed: no."):
        request = LLMRequest("s", prompt, tags={"round": "r-1", "bot": "Mo", "trigger": "idle"})
        reply = LLMReply(tool_calls=(ToolCall("open", "{}"), ToolCall("say", "{}")))
        calls.record(request, reply, "ok", 1)
    cast = LLMRequest("s", "u", tags={"round": "r-1", "trigger": "casting"})
    calls.record(cast, LLMReply(tool_calls=(ToolCall("cast", "{}"),)), "ok", 1)
    calls.close()
    assert report(path)[-1] == "  actions: open 2, say 2; 1 refused, 2 plans failed"


def test_a_log_from_before_models_were_recorded(tmp_path: Path) -> None:
    path = tmp_path / "calls.sqlite"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE llm_calls (id INTEGER PRIMARY KEY, at REAL, round_id TEXT, bot TEXT,"
            " trigger TEXT, status TEXT, latency_s REAL, prompt_tokens INTEGER,"
            " completion_tokens INTEGER, system_prompt TEXT, user_prompt TEXT, reply_text TEXT,"
            " reasoning TEXT, tool_calls TEXT  -- a comment\n)"
        )
        db.execute(
            "INSERT INTO llm_calls (at, round_id, status, latency_s, system_prompt, user_prompt)"
            " VALUES (1, 'r-1', 'ok', 1, 's', 'u')"
        )
    db.close()
    assert "Round r-1: 1 calls" in report(path)[0]

    calls = CallLog(path, "some-model")  # the server goes on with the same file
    calls.record(LLMRequest("s", "u", tags={"round": "r-2"}), None, "timeout", 5)
    calls.close()
    assert any(line.startswith("Round r-2 (some-model): 1 calls") for line in report(path))


def test_no_log(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="no call log"):
        report(tmp_path / "missing.sqlite")
