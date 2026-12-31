"""Sum up a call log after a playtest: how fast the model answered, how often and how reliably.

Turn the log on with ``LLM_LOG_PATH=bots.sqlite``, play, then::

    uv run --project server python tools/report_calls.py server/bots.sqlite

It prints numbers only, nothing that players said.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

_REFUSED = re.compile(r"^\[\d+:\d\d\] \(You could not do that.*$", re.MULTILINE)
_FAILED = re.compile(r"^\[\d+:\d\d\] Your plan failed.*$", re.MULTILINE)


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(int(len(ordered) * share), len(ordered) - 1)]


def actions(calls: list[tuple[object, ...]]) -> list[str]:
    """What bots chose to do, and how often that did not work out."""
    names: Counter[str] = Counter()
    # Read back from what bots remember, where each of these has the time it happened.
    refused: set[tuple[object, str]] = set()
    failed: set[tuple[object, str]] = set()
    for trigger, *_, tool_calls, prompt, bot in calls:
        if tool_calls and trigger != "casting":  # inventing characters is no action
            names.update(str(c["name"]) for c in json.loads(str(tool_calls)))
        refused |= {(bot, line) for line in _REFUSED.findall(str(prompt))}
        failed |= {(bot, line) for line in _FAILED.findall(str(prompt))}
    done = ", ".join(f"{name} {count}" for name, count in names.most_common())
    return [f"  actions: {done or 'none'}; {len(refused)} refused, {len(failed)} plans failed"]


def report(path: Path) -> list[str]:
    if not path.is_file():
        raise SystemExit(f"no call log at {path}")
    with sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True) as db:
        columns = {column[1] for column in db.execute("PRAGMA table_info(llm_calls)")}
        model = "model" if "model" in columns else "NULL"  # older logs do not say
        rows = db.execute(
            "SELECT round_id, trigger, status, latency_s, prompt_tokens, completion_tokens, at,"
            f" {model}, tool_calls, user_prompt, bot FROM llm_calls ORDER BY at"
        ).fetchall()
    rounds: dict[str, list[tuple[object, ...]]] = defaultdict(list)
    for round_id, *call in rows:
        rounds[round_id or "?"].append(tuple(call))
    lines: list[str] = []
    for round_id, calls in rounds.items():
        minutes = max((float(str(calls[-1][5])) - float(str(calls[0][5]))) / 60, 1 / 60)
        tokens = [sum(int(str(c[n] or 0)) for c in calls) for n in (3, 4)]
        used = sorted({str(c[6]) for c in calls if c[6]})
        models = f" ({', '.join(used)})" if used else ""
        lines += [
            f"Round {round_id}{models}: {len(calls)} calls in {minutes:.1f} min, "
            f"{tokens[0]} tokens in, {tokens[1]} out",
            f"  {'why':<12}{'calls':>6}{'ok':>6}{'cancelled':>11}{'failed':>8}{'p50':>8}{'p95':>8}",
        ]
        by_trigger: dict[str, list[tuple[object, ...]]] = defaultdict(list)
        for call in calls:
            by_trigger[str(call[0])].append(call)
        for trigger, group in sorted(by_trigger.items(), key=lambda g: -len(g[1])):
            ok = [float(str(c[2])) for c in group if c[1] == "ok"]
            cancelled = sum(c[1] == "cancelled" for c in group)
            times = f"{percentile(ok, 0.5):>7.1f}s{percentile(ok, 0.95):>7.1f}s" if ok else ""
            lines.append(
                f"  {trigger:<12}{len(group):>6}{len(ok):>6}{cancelled:>11}"
                f"{len(group) - len(ok) - cancelled:>8}{times}"
            )
        lines += actions(calls)
    return lines or ["The log is empty."]


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: report_calls.py <call log>")
    print("\n".join(report(Path(sys.argv[1]))))
