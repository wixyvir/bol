import sys
from pathlib import Path

import pytest

from bol.config import REPO_ROOT
from bol.llm.client import LLMReply, LLMRequest
from bol.llm.log import CallLog

sys.path.insert(0, str(REPO_ROOT / "tools"))

from report_calls import report


def test_report_sums_up_without_quoting_players(tmp_path: Path) -> None:
    path = tmp_path / "calls.sqlite"
    calls = CallLog(path)
    for latency in (1.0, 2.0, 9.0):
        request = LLMRequest("s", "private words", tags={"round": "r-1", "trigger": "idle"})
        calls.record(request, LLMReply(prompt_tokens=10, completion_tokens=2), "ok", latency)
    calls.record(LLMRequest("s", "u", tags={"round": "r-1", "trigger": "idle"}), None, "timeout", 5)
    calls.close()
    lines = report(path)
    assert "Round r-1: 4 calls" in lines[0] and "30 tokens in, 6 out" in lines[0]
    assert lines[2].split() == ["idle", "4", "3", "0", "1", "2.0s", "9.0s"]
    assert "private" not in "\n".join(lines)


def test_no_log(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="no call log"):
        report(tmp_path / "missing.sqlite")
