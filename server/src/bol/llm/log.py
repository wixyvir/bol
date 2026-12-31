"""Optional SQLite log of every model call, to replay and tune bots after a playtest.

It contains everything players typed near a bot, so it is off unless a path is configured, and
only the account running the server can read the file.
"""

import json
import logging
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bol.llm.client import LLMReply, LLMRequest

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY,
    at REAL NOT NULL,              -- Unix time when the call ended
    round_id TEXT,
    bot TEXT,
    trigger TEXT,                  -- why the bot was thinking
    status TEXT NOT NULL,          -- ok, cancelled, timeout or an error message
    latency_s REAL NOT NULL,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    system_prompt TEXT NOT NULL,
    user_prompt TEXT NOT NULL,
    reply_text TEXT,
    reasoning TEXT,
    tool_calls TEXT,               -- JSON list of {name, arguments}
    model TEXT                     -- as configured; empty in logs from before it was recorded
)
"""


class CallLog:
    """Writes from one background thread, so a slow disk never delays the game loop."""

    def __init__(self, path: Path, model: str = "") -> None:
        self._model = model
        self._writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="llm-log")
        self._db = self._writer.submit(self._open, path).result()  # fail at startup, not later

    @staticmethod
    def _open(path: Path) -> sqlite3.Connection:
        # Created private rather than fixed afterwards; SQLite gives its journal the same mode.
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        os.chmod(path, 0o600)  # a file from before may be readable by others
        db = sqlite3.connect(path)
        db.execute(_SCHEMA)
        if "model" not in {column[1] for column in db.execute("PRAGMA table_info(llm_calls)")}:
            db.execute("ALTER TABLE llm_calls ADD COLUMN model TEXT")
        db.commit()
        return db

    def record(
        self, request: LLMRequest, reply: LLMReply | None, status: str, latency_s: float
    ) -> None:
        calls = (
            [{"name": c.name, "arguments": c.arguments} for c in reply.tool_calls]
            if reply
            else None
        )
        row = (
            time.time(),
            request.tags.get("round"),
            request.tags.get("bot"),
            request.tags.get("trigger"),
            status,
            latency_s,
            reply and reply.prompt_tokens,
            reply and reply.completion_tokens,
            request.system,
            request.user,
            reply and reply.text,
            reply and reply.reasoning,
            json.dumps(calls, ensure_ascii=False) if calls is not None else None,
            self._model or None,
        )
        self._writer.submit(self._insert, row)

    def _insert(self, row: tuple[object, ...]) -> None:
        try:
            with self._db:
                marks = ", ".join("?" * len(row))
                self._db.execute(
                    "INSERT INTO llm_calls (at, round_id, bot, trigger, status, latency_s,"
                    " prompt_tokens, completion_tokens, system_prompt, user_prompt, reply_text,"
                    f" reasoning, tool_calls, model) VALUES ({marks})",
                    row,
                )
        except sqlite3.Error:
            log.exception("could not log a model call")

    def close(self) -> None:
        self._writer.submit(self._db.close)
        self._writer.shutdown(wait=True)
