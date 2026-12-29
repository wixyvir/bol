"""Who may speak to whom, and when: bots leave people time to read, and take turns.

People read slowly and type even more slowly, while several bots can answer in a second. So a
bot that has something to say waits until every human who would hear it has read the last line,
is not typing, and is not in the middle of a conversation with another bot.
"""

import math
from dataclasses import dataclass

from bol.game.room import Player, Room

READ_START_S = 2.0
READ_CHARS_PER_S = 14.0
"""An unhurried reader who also has a game to look at, maybe not in their first language."""
REPLY_S = 10.0
"""Time to think of an answer. Typing extends it, see :attr:`Player.typing_until`."""
ANSWER_WAIT_S = 45.0
"""How long a human who asked something is kept free for the answer."""


@dataclass(frozen=True)
class Turn:
    """A bot has a human's attention."""

    bot_id: str
    read_at: float
    """When the human should have read its last line."""
    until: float
    """When other bots may speak up."""


class Floor:
    def __init__(self, room: Room, pace: float) -> None:
        self._room = room
        self._pace = pace
        self._turns: dict[str, Turn] = {}
        self._queue: list[str] = []
        """Bots with something to say, first come first served."""

    def may_speak(self, bot: Player, now: float) -> bool:
        """Whether it is the bot's turn. Asking puts it in the queue."""
        if bot.id not in self._queue:
            self._queue.append(bot.id)
        humans = self._listeners(bot)
        for human in humans:
            if human.typing_until > now:
                return False
            turn = self._turns.get(human.id)
            if turn and now < (turn.read_at if turn.bot_id == bot.id else turn.until):
                return False
        ids = {h.id for h in humans}
        for earlier in self._queue[: self._queue.index(bot.id)]:
            other = self._room.players.get(earlier)
            if other and ids & {h.id for h in self._listeners(other)}:
                return False
        return True

    def taken(self, human_id: str, now: float) -> bool:
        """Someone is talking with this human already."""
        turn = self._turns.get(human_id)
        return turn is not None and now < turn.until

    def leave_queue(self, bot: Player) -> None:
        if bot.id in self._queue:
            self._queue.remove(bot.id)

    def spoke(
        self, bot: Player, to: str | None, length: int, wants_reply: bool, now: float
    ) -> float:
        """The bot said ``length`` characters. Returns when its turn ends."""
        self.leave_queue(bot)
        read_at = now + (READ_START_S + length / READ_CHARS_PER_S) * self._pace
        end = read_at + (REPLY_S * self._pace if wants_reply else 0.0)
        for human in self._listeners(bot):
            until = end if human.id == to else read_at
            current = self._turns.get(human.id)
            if human.id == to or current is None or current.until <= until:
                self._turns[human.id] = Turn(bot.id, read_at, until)
        return end

    def asked(self, human: Player, bot: Player, now: float) -> None:
        """A human talks to a bot: they picked who speaks next."""
        self._turns[human.id] = Turn(bot.id, now, now + ANSWER_WAIT_S)
        self.leave_queue(bot)
        self._queue.insert(0, bot.id)

    def _listeners(self, bot: Player) -> list[Player]:
        x, _, z = bot.position
        radius = self._room.game.chat_radius
        return [
            h
            for h in self._room.humans
            if math.hypot(h.position[0] - x, h.position[2] - z) <= radius
        ]
