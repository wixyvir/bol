"""Text that comes from models, made fit for the chat."""


def speakable(text: str, limit: int) -> str:
    """As a chat line: one line, no control characters, cut at a word."""
    line = " ".join("".join(c if c.isprintable() else " " for c in text).split()).strip('"')
    if len(line) <= limit:
        return line
    return line[: limit - 1].rsplit(" ", 1)[0] + "…"
