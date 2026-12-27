"""What a bot remembers of the round: recent lines word for word, older ones as a summary."""

from dataclasses import dataclass, field

MAX_LINES = 80
"""Hard limit, in case summaries keep failing."""
SUMMARIZE_ABOVE = 45
KEEP_RECENT = 20


@dataclass
class Memory:
    summary: str = ""
    _lines: list[tuple[int, str]] = field(default_factory=list[tuple[int, str]])
    """Numbered, so a summary knows which lines it covers even if more arrived meanwhile."""
    _count: int = 0

    def add(self, line: str) -> None:
        self._count += 1
        self._lines.append((self._count, line))
        del self._lines[:-MAX_LINES]

    @property
    def wants_summary(self) -> bool:
        return len(self._lines) > SUMMARIZE_ABOVE

    def to_summarize(self) -> tuple[int, str]:
        """Everything but the recent lines, and the number of the last line included."""
        old = self._lines[:-KEEP_RECENT]
        return old[-1][0], self._join(old)

    def summarized(self, up_to: int, summary: str) -> None:
        self.summary = summary
        self._lines = [(n, line) for n, line in self._lines if n > up_to]

    def text(self) -> str:
        return self._join(self._lines)

    def _join(self, lines: list[tuple[int, str]]) -> str:
        return "\n".join([*([self.summary] if self.summary else []), *(line for _, line in lines)])
