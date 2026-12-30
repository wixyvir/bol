"""Who may speak to whom, and when: bots leave people time to read, and take turns.

People read slowly and type even more slowly, while several bots can answer in a second. So a
bot that has something to say waits until the human it talks to, or everyone near if it talks to
nobody in particular, has read the last line, is not typing, and is not in the middle of a
conversation with another bot. Answers to a human go first.
"""

import math
from dataclasses import dataclass

from bol.game.room import Player, Room

READ_START_S = 2.0
READ_CHARS_PER_S = 14.0
"""An unhurried reader who also has a game to look at, maybe not in their first language."""
SPEAK_START_S = 1.5
SPEAK_CHARS_PER_S = 12.0
"""For who listens: the time until the first word, and a little slower than most voices speak."""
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
    asked: bool = False
    """The human waits for the bot, not the other way round."""


class Floor:
    def __init__(self, room: Room, pace: float) -> None:
        self._room = room
        self._pace = pace
        self._turns: dict[str, Turn] = {}
        self._queue: dict[str, set[str]] = {}
        """Bots with something to say and the humans it is for, first come first served."""

    def may_speak(self, bot: Player, to: str | None, answer: bool, now: float) -> bool:
        """Whether it is the bot's turn. Asking puts it in the queue.

        Only who a line is for has to be free, or everyone in earshot if it is for nobody in
        particular. Otherwise two people side by side, each waiting for another bot, would keep
        both bots silent. An ``answer`` does not queue: it only waits for people to read and type.
        """
        audience = self._audience(bot, to)
        for human in audience:
            if human.typing_until > now:
                return False
            turn = self._turns.get(human.id)
            mine = turn is not None and (answer or turn.bot_id == bot.id)
            if turn and now < (turn.read_at if mine else turn.until):
                return False
        if answer:
            return True
        ids = {h.id for h in audience}
        self._queue[bot.id] = ids  # a bot that asks again keeps its place
        for earlier, wanted in self._queue.items():
            if earlier == bot.id:
                break
            if earlier in self._room.players and ids & wanted:
                return False
        return True

    def taken(self, human_id: str, now: float) -> bool:
        """Someone is talking with this human already."""
        turn = self._turns.get(human_id)
        return turn is not None and now < turn.until

    def leave_queue(self, bot: Player) -> None:
        self._queue.pop(bot.id, None)

    def spoke(
        self,
        bot: Player,
        to: str | None,
        length: int,
        wants_reply: bool,
        now: float,
        aloud: int = 0,
    ) -> float:
        """The bot said ``length`` characters, suggested replies included, ``aloud`` of them out
        loud for those who listen. Returns when its turn ends."""
        self.leave_queue(bot)
        read = now + (READ_START_S + length / READ_CHARS_PER_S) * self._pace
        heard = max(read, now + SPEAK_START_S + aloud / SPEAK_CHARS_PER_S)
        think = REPLY_S * self._pace if wants_reply else 0.0
        end = read + think
        for human in self._listeners(bot):
            read_at = heard if human.listening else read
            until = read_at + think if human.id == to else read_at
            if human.id == to:
                end = until
            current = self._turns.get(human.id)
            answered = current is not None and current.asked and current.bot_id == bot.id
            if human.id == to or answered or current is None or current.until <= until:
                self._turns[human.id] = Turn(bot.id, read_at, until)
        return end

    def asked(self, human: Player, bot: Player, now: float) -> None:
        """A human talks to a bot: they picked who speaks next."""
        self._turns[human.id] = Turn(bot.id, now, now + ANSWER_WAIT_S, asked=True)
        self.leave_queue(bot)

    def _audience(self, bot: Player, to: str | None) -> list[Player]:
        listeners = self._listeners(bot)
        return [h for h in listeners if h.id == to] or listeners

    def _listeners(self, bot: Player) -> list[Player]:
        x, _, z = bot.position
        radius = self._room.game.chat_radius
        return [
            h
            for h in self._room.humans
            if math.hypot(h.position[0] - x, h.position[2] - z) <= radius
        ]
