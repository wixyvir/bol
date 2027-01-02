"""A bot: its body moves on every tick, its mind asks the model only when something happens."""

import asyncio
import logging
import random
import re
from collections import Counter, deque
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from enum import IntEnum

from bol.bots import actions
from bol.bots.body import (
    Body,
    Close,
    Drop,
    Follow,
    Give,
    Hide,
    Open,
    PickUp,
    PutIn,
    Speak,
    Step,
    Use,
    Wait,
    Walk,
)
from bol.bots.counter_goals import CounterGoal
from bol.bots.floor import ANSWER_WAIT_S, Floor
from bol.bots.memory import Memory
from bol.bots.personality import Personality, mentions
from bol.bots.prompts import lost_thread, ordinary_words, summary_prompt, system_prompt
from bol.bots.senses import Senses
from bol.game.room import Player, Room
from bol.game.text import speakable
from bol.llm.client import LLMError, LLMReply, LLMRequest
from bol.llm.scheduler import LLMScheduler
from bol.net.protocol import BotDebugMsg, ChatMsg, InteractionMsg, ServerMessage
from bol.voice.speech import CastVoices
from bol.world.navigation import Navigator

log = logging.getLogger(__name__)

LOOK_EVERY_S = 0.2
CONVERSATION_M = 5.0
"""Within this distance, what a human says goes to the player standing closest to them."""
NEAR_HUMANS_M = 15.0

IDLE_NEAR_S = (12.0, 25.0)
IDLE_ALONE_S = (30.0, 50.0)
"""How long an idle bot waits before it thinks of something to do (random in the range)."""
GAP_NEAR_S = 8.0
GAP_ALONE_S = 12.0
"""Shortest time between two thoughts, unless a human talks to the bot. Both this and the idle
time near humans are multiplied by the pace, and stretched in a crowd: ten bots with half as many
ideas each are still a lively place, and the model keeps up."""
FAILURE_GAP_S = (5.0, 60.0)
"""Pause after a failed call: starts at the first value, doubles up to the second. A human who
speaks to the bot only waits for the first, so the bot recovers soon after the model does."""

SUMMARY_RETRY_S = 30.0
"""Pause after a summary that failed. The notes it was about are kept meanwhile."""

APPROACH_COOLDOWN_S = 40.0
MAX_BOT_TALK = 4
"""Answers to other bots in a row before a bot drops the conversation..."""
BOT_TALK_RESET_S = 30.0
"""...until a human speaks or this much time has passed."""
MAX_ANSWERING = 2
"""How many bots consider answering a line that is for nobody in particular."""
MAX_SAYS = 2
MAX_SAY_CHARS = 200
"""Longer lines are cut. Bots are asked for about half of it."""
MAX_REPLIES = 3
MAX_REPLY_CHARS = 60
OWN_LINES = 8
"""How many of its last lines a bot is reminded of, so as not to repeat itself."""
SAME_LINE = 0.8
"""Two lines at least this similar (0 to 1) are the same line."""
WORN_LETTERS = 6
WORN_LINES = 3
"""A word this long, in this many of its last lines and in half of them, has become a tic.
Shorter ones are mostly grammar, such as "vous" or "avec", which no bot can do without."""
MAX_EVENTS = 8
"""Events one thought is told about; older ones are still in the bot's memory."""


class Urgency(IntEnum):
    """Why a bot thinks. Lower goes first, here and in the scheduler."""

    ADDRESSED = 0
    HUMAN_HEARD = 1
    BOT_HEARD = 2
    PLAN_ENDED = 3
    SAW = 4
    IDLE = 5
    SUMMARY = 6


@dataclass
class Trigger:
    """What the next thought is about; several events merge into one."""

    urgency: Urgency
    events: list[str] = field(default_factory=list[str])

    def merge(self, urgency: Urgency, events: list[str]) -> None:
        self.urgency = min(self.urgency, urgency)
        self.events = [*self.events, *events][-MAX_EVENTS:]


HOME_M = 25.0
"""Bots start within this distance of the players, or a round would begin with a search for them."""


class Bot:
    """Also the player's outbox: a bot hears exactly the messages a client would get. And the
    voice of its body, which decides when a planned line comes up."""

    def __init__(
        self,
        room: Room,
        personality: Personality,
        scheduler: LLMScheduler,
        navigator: Navigator,
        rng: random.Random,
        carry_limit_s: float,
        floor: Floor,
        pace: float,
        bot_id: str | None = None,
        crowd: float = 1.0,
        voices: CastVoices | None = None,
    ) -> None:
        self._voices = voices
        self._floor = floor
        self._pace = pace
        self._crowd = crowd
        self._asker: str | None = None
        """The human who last spoke to the bot."""
        self.personality = personality
        x, z = navigator.random_point_near(rng, _middle(room), HOME_M)
        self.player = room.add_bot(personality.name, self, (x, 0.0, z), bot_id)
        self._room = room
        self._scheduler = scheduler
        self._rng = rng
        self._senses = Senses(room, self.player)
        self._body = Body(
            room, self.player, self._senses, navigator, rng, carry_limit_s, voice=self
        )
        self._memory = Memory()
        self._own_lines: deque[str] = deque(maxlen=OWN_LINES)
        self._summary: asyncio.Task[None] | None = None
        self._next_summary = 0.0
        self._goal: CounterGoal | None = None
        self._system = ""
        self._tags: dict[str, str] = {}
        self._pending: Trigger | None = None
        self._thinking_about: Trigger | None = None
        self._task: asyncio.Task[None] | None = None
        self._next_look = 0.0
        self._next_thought = 0.0
        self._retry_at = 0.0
        self._idle_at = 0.0
        self._failures = 0
        self._bot_talk = 0
        self._bot_talk_at = 0.0
        self._greeted: dict[str, float] = {}
        # For the debug overlay
        self._thought = ""
        self._actions = ""
        self._last_trigger = ""
        self._latency_s = 0.0

    # ------------------------------------------------------------------ round

    def start(
        self,
        goal: CounterGoal,
        scene_description: str,
        round_id: str,
        story: str = "",
        knows: Collection[str] = (),
    ) -> None:
        """``knows``: the objects in closed containers that it knows about."""
        self._goal = goal
        self._system = system_prompt(
            self.personality,
            self.player.name,
            goal,
            scene_description,
            self._room.theme,
            self._room.settings.tones,
            story,
        )
        self._tags = {"round": round_id, "bot": self.player.name}
        self._senses.look_around(knows)
        self._senses.look()
        # Spread the first thoughts, so bots do not all move and speak at once.
        self._idle_at = self._room.clock() + self._rng.uniform(1.0, 10.0)

    def stop(self) -> None:
        """Stop thinking. The body stays where it is."""
        if self._summary is not None:
            self._summary.cancel()
            self._summary = None
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self._pending = self._thinking_about = None
        self.player.thinking = False

    # ------------------------------------------------------------------ outbox: what it hears

    def send(self, msg: ServerMessage) -> None:
        match msg:
            case ChatMsg():
                self._hear(msg)
            case InteractionMsg(outcome="received"):
                giver = self._senses.name_of(msg.target_id)
                what = self._senses.name_of(msg.object_id or "")
                by_bot = self._room.players[msg.target_id].kind == "bot"
                self._notice(
                    Urgency.BOT_HEARD if by_bot else Urgency.HUMAN_HEARD,
                    f"{giver} hands you {what}. You carry it now.",
                )
            case _:
                pass

    def replaced(self) -> None:
        """Bots have no connection to replace."""

    def _hear(self, msg: ChatMsg) -> None:
        speaker = self._room.players.get(msg.speaker_id)
        if not self._room.round.playing or speaker is None:
            return
        if speaker is self.player:
            self._remember(f'You said: "{msg.text}"')
            self._own_lines.append(msg.text)
            return
        addressees = self._addressees(msg)
        to_me = self.player.id in addressees
        if to_me:
            whom = "to you"
        elif addressees:
            whom = f"to {' and '.join(self._senses.name_of(a) for a in addressees)}"
        else:
            whom = "nearby, not to you in particular"
        line = f'{msg.speaker_name} said {whom}: "{msg.text}"'
        now = self._room.clock()
        if speaker.kind == "human":
            self._bot_talk = 0
            if to_me:
                self._asker = speaker.id
                self._floor.asked(speaker, self.player, now)
                self._body.hush(speaker.id)  # what it was about to say came before the question
                self._body.attend(speaker.id, now + ANSWER_WAIT_S)
                self._notice(Urgency.ADDRESSED, line)
            elif addressees:  # let them talk
                self._remember(line)
            elif self._among_nearest(speaker, MAX_ANSWERING):
                self._notice(Urgency.HUMAN_HEARD, line)
            else:
                self._remember(line)
            return
        if now - self._bot_talk_at > BOT_TALK_RESET_S:
            self._bot_talk = 0
        if to_me and self._bot_talk < MAX_BOT_TALK:
            self._bot_talk += 1
            self._bot_talk_at = now
            self._notice(Urgency.BOT_HEARD, line)
        else:  # bots remember other bots' chatter, but it never sets off a chain reaction
            self._remember(line)

    def _addressees(self, msg: ChatMsg) -> list[str]:
        """Who a line is for: addressed explicitly, called by name, or else the player standing
        right in front of the human who speaks."""
        if msg.to is not None:
            return [msg.to]
        others = [p for p in self._room.players.values() if p.id != msg.speaker_id]
        named = [p.id for p in others if mentions(msg.text, p.name)]
        speaker = self._room.players[msg.speaker_id]
        if named or speaker.kind == "bot":  # bots say who they talk to
            return named
        nearest = self._in_front_of(speaker)
        return [nearest.id] if nearest else []

    def _among_nearest(self, speaker: Player, count: int) -> bool:
        """Whether this is one of the ``count`` bots closest to the speaker. Ids settle ties."""
        bots = [p for p in self._room.players.values() if p.kind == "bot"]
        bots.sort(key=lambda p: (_gap(p.position, speaker.position), p.id))
        return self.player in bots[:count]

    def _in_front_of(self, human: Player) -> Player | None:
        """The player closest to a human, within conversation distance."""
        others = [p for p in self._room.players.values() if p is not human]
        nearest = min(others, key=lambda p: _gap(p.position, human.position))
        return nearest if _gap(nearest.position, human.position) <= CONVERSATION_M else None

    # ------------------------------------------------------------------ every tick

    def step(self, dt: float) -> None:
        now = self._room.clock()
        if now >= self._next_look:
            self._next_look = now + LOOK_EVERY_S
            self._look(now)
            self._wait_for_typing(now)
        ended, too_heavy = self._body.step(now, dt)
        if too_heavy is not None:
            what = self._senses.name_of(too_heavy)
            self._remember(f"Your arms got tired, so you put down {what} where you stood.")
        if ended is not None:
            result = f"{ended.text}." if ended.ok else f"Your plan failed: {ended.text}."
            self._notice(Urgency.PLAN_ENDED, result[0].upper() + result[1:])
        self._consider(now)

    def _look(self, now: float) -> None:
        for seen in self._senses.look():
            mine = self._goal is not None and (
                self._goal.target_id in (seen.object_id, seen.fixture_id)
            )
            if seen.human_id is not None:
                if now < self._greeted.get(seen.human_id, 0.0):
                    continue
                self._greeted[seen.human_id] = now + APPROACH_COOLDOWN_S
            taken = seen.human_id is not None and self._floor.taken(seen.human_id, now)
            if mine or (seen.human_id is not None and not taken):
                self._notice(Urgency.SAW, seen.text)
            else:
                self._remember(seen.text)

    def _wait_for_typing(self, now: float) -> None:
        """Stop for a human who is typing to the bot, so it does not walk off meanwhile."""
        for human in self._room.humans:
            if human.typing_until <= now:
                continue
            if self._body.attending == human.id:
                self._body.keep_attending(human.typing_until)
            elif self._body.attending is None and self._in_front_of(human) is self.player:
                self._body.attend(human.id, human.typing_until)

    def _remember(self, line: str) -> None:
        passed = max(self._room.clock() - self._room.round.started_at, 0.0)
        self._memory.add(f"[{int(passed // 60)}:{int(passed % 60):02}] {line}")

    def _notice(self, urgency: Urgency, event: str) -> None:
        """Remember an event and think about it, soon or at once."""
        self._remember(event)
        if self._pending is None:
            self._pending = Trigger(urgency, [event])
        else:
            self._pending.merge(urgency, [event])
        # At once, not on the next tick: an answer arriving in between must not be acted on.
        if self._thinking_about is not None and self._outranks(self._pending, self._thinking_about):
            self._interrupt_thought()

    # ------------------------------------------------------------------ mind

    def _consider(self, now: float) -> None:
        """Start a thought if there is a reason to and the time has come."""
        if not self._room.round.playing:
            return  # this very step may have ended the round
        if self._memory.wants_summary and self._summary is None and now >= self._next_summary:
            self._summary = asyncio.create_task(self._summarize())
        if self._thinking_about is not None:
            return  # _notice() interrupts it if something more urgent happens
        if self._pending is None:
            if not self._body.busy and not self._body.attending and now >= self._idle_at:
                self._think(Trigger(Urgency.IDLE, ["Nothing in particular."]), now)
            return
        human_waits = self._pending.urgency is Urgency.ADDRESSED
        if self._body.attending and not human_waits:
            return  # in a conversation: the rest can wait
        if now >= (self._retry_at if human_waits else self._next_thought):
            trigger, self._pending = self._pending, None
            self._think(trigger, now)

    @staticmethod
    def _outranks(new: Trigger, current: Trigger) -> bool:
        # A human who adds something also restarts the answer: it must cover all they said.
        return new.urgency is Urgency.ADDRESSED or new.urgency < current.urgency

    def _interrupt_thought(self) -> None:
        if self._task is not None:
            self._task.cancel()
        dropped, self._thinking_about = self._thinking_about, None
        self._task = None
        self.player.thinking = False
        if dropped is None or self._pending is None:
            return
        if dropped.urgency < Urgency.IDLE:  # still worth mentioning, in the order it happened
            self._pending = Trigger(
                min(dropped.urgency, self._pending.urgency), dropped.events + self._pending.events
            )

    def _think(self, trigger: Trigger, now: float) -> None:
        self._thinking_about = trigger
        self._last_trigger = trigger.urgency.name.lower()
        self.player.thinking = trigger.urgency is Urgency.ADDRESSED
        self._task = asyncio.create_task(self._run_thought(trigger, now))

    async def _run_thought(self, trigger: Trigger, started: float) -> None:
        # Cancelled by _interrupt_thought() or stop(), which also clean up. Cancelling works even
        # when the answer is already there, and nothing below the await suspends, so a superseded
        # thought can never act.
        try:
            reply = await self._scheduler.complete(
                LLMRequest(
                    self._system,
                    self._situation(trigger),
                    actions.TOOL_DEFINITIONS,
                    self._tags | {"trigger": self._last_trigger},
                ),
                trigger.urgency,
            )
            if not reply.tool_calls:
                raise LLMError("the answer contains no tool call")
            self._act(reply, trigger)
            self._failures = 0
        except LLMError as e:
            self._fail(trigger, e)
        except Exception:
            log.exception("bot %s failed to think", self.player.name)
            self._fail(trigger, None)
        now = self._room.clock()
        self._latency_s = now - started
        self._thinking_about = None
        self._task = None
        self.player.thinking = False
        near = self._senses.humans_within(NEAR_HUMANS_M)
        gap = (GAP_NEAR_S * self._pace if near else GAP_ALONE_S) * self._crowd
        if self._failures:
            first, longest = FAILURE_GAP_S
            gap = max(gap, min(first * 2 ** (self._failures - 1), longest))
            self._retry_at = now + first
        self._next_thought = now + gap
        idle = (
            self._rng.uniform(*IDLE_NEAR_S) * self._pace
            if near
            else self._rng.uniform(*IDLE_ALONE_S) * self._crowd
        )
        self._idle_at = max(now + idle, self._next_thought)

    async def _summarize(self) -> None:
        """Runs beside the bot's thoughts: it takes long, and a busy bot, always interrupted, is
        the one that needs it most."""
        up_to, notes = self._memory.to_summarize()
        prompt = summary_prompt(self.player.name, self._room.theme.language)
        try:
            reply = await self._scheduler.complete(
                LLMRequest(prompt, notes, tags=self._tags | {"trigger": "summary"}),
                Urgency.SUMMARY,
                _check_summary,
            )
            self._memory.summarized(up_to, reply.text)
        except LLMError as e:
            log.warning("bot %s could not sum up its memory: %s", self.player.name, e)
            self._next_summary = self._room.clock() + SUMMARY_RETRY_S
        except Exception:
            log.exception("bot %s failed to sum up its memory", self.player.name)
            self._next_summary = self._room.clock() + SUMMARY_RETRY_S
        self._summary = None

    def _fail(self, trigger: Trigger, error: LLMError | None) -> None:
        self._failures += 1
        if error is not None:
            log.warning("bot %s got no answer from the model: %s", self.player.name, error)
        self._thought, self._actions = "", "(no answer from the model)"
        if trigger.urgency is Urgency.ADDRESSED:
            self._body.say_next(
                [Speak(lost_thread(self._room.theme.language), self._asker, stay=True, answer=True)]
            )

    def _situation(self, trigger: Trigger) -> str:
        left = self._room.round.remaining_s(self._room.clock()) or 0.0
        parts = [
            f"# Around you\n{self._senses.describe()}",
            f"# What you remember\n{self._memory.text() or 'Nothing yet.'}",
            *self._already_said(),
            f"# What you are doing\nYou are {self._body.describe()}. "
            f"{left / 60:.0f} minutes are left.",
            "# What just happened\n" + "\n".join(f"- {e}" for e in trigger.events),
        ]
        if trigger.urgency is Urgency.ADDRESSED:
            parts.append(
                "Someone is talking to you and waiting: answer them with say, each of them if "
                "there are several. If they ask you to do something and you agree, also do it "
                "now, with the tool for it."
            )
        elif self._body.busy:
            parts.append("What do you do, if anything? To carry on as before, call wait.")
        else:
            parts.append("What do you do next?")
        return "\n\n".join(parts)

    def _already_said(self) -> list[str]:
        if not self._own_lines:
            return []
        lines = "\n".join(f'- "{line}"' for line in self._own_lines)
        text = (
            f"# Your last lines\n{lines}\nPeople heard these. Do not make the same point again, "
            "and use none of these phrases: move on to something else."
        )
        if worn := self._worn_words():
            text += f" You keep saying the same words, leave them out now: {', '.join(worn)}."
        return [text]

    def _worn_words(self) -> list[str]:
        """Words that come back in most of its lines, other than names and ordinary ones: a
        character who sells jam must not offer some in every sentence."""
        senses = self._senses
        named = [*senses.players, *senses.objects, *senses.places, *senses.fixtures]
        names = " ".join([*map(senses.name_of, named), self.player.name])
        known = ordinary_words().union(_words(names))
        often = Counter(w for line in self._own_lines for w in set(_words(line)) - known)
        least = max(WORN_LINES, len(self._own_lines) / 2)
        return sorted(w for w, count in often.items() if count >= least)

    def _is_old_news(self, text: str) -> bool:
        return any(
            SequenceMatcher(None, text.casefold(), line.casefold()).ratio() >= SAME_LINE
            for line in self._own_lines
        )

    # ------------------------------------------------------------------ acting

    def _act(self, reply: LLMReply, trigger: Trigger) -> None:
        thoughts: list[str] = []
        done: list[str] = []
        steps: list[Step] = []
        for call in reply.tool_calls:
            try:
                action = actions.parse_action(call)
                if not isinstance(action, actions.Say):
                    steps.append(self._step_for(action))
                elif sum(isinstance(s, Speak) for s in steps) < MAX_SAYS:
                    speech = self._speech(action, trigger)
                    if trigger.urgency is not Urgency.ADDRESSED and self._is_old_news(speech.text):
                        done.append("say DROPPED: said before")  # better quiet than a parrot
                        continue
                    steps.append(speech)
            except actions.InvalidActionError as e:
                log.info("bot %s: ignored %s: %s", self.player.name, call.name, e)
                self._remember(f"(You could not do that: {e})")
                done.append(f"{call.name} REFUSED: {e}")
                continue
            if action.thought:
                thoughts.append(action.thought)
            done.append(f"{call.name}({_arguments(action)})")
        self._thought = " / ".join(thoughts) or reply.text or reply.reasoning
        self._actions = "\n".join(done) or "(did nothing)"

        speeches = [s for s in steps if isinstance(s, Speak)]
        moves = [s for s in steps if not isinstance(s, Speak)]
        if trigger.urgency is Urgency.ADDRESSED and speeches and not isinstance(steps[0], Speak):
            # The plan is on hold while someone waits for an answer, so the answer comes first.
            steps.remove(speeches[0])
            steps.insert(0, speeches[0])
        carry_on = self._body.busy and trigger.urgency is not Urgency.PLAN_ENDED
        if moves and not (carry_on and all(isinstance(s, Wait) for s in moves)):
            if trigger.urgency is Urgency.ADDRESSED and not isinstance(moves[0], Wait):
                steps = [replace(s, leaving=True) if isinstance(s, Speak) else s for s in steps]
            self._body.do(steps)
            if not speeches:
                self._body.stop_attending()
            return
        if trigger.urgency is Urgency.ADDRESSED and speeches:
            speeches[-1] = replace(speeches[-1], stay=True)  # it has nowhere to go
        self._body.say_next(speeches)

    def _speech(self, action: actions.Say, trigger: Trigger) -> Speak:
        text = speakable(action.text, MAX_SAY_CHARS)
        if not text:
            raise actions.InvalidActionError("nothing to say")
        # A made-up addressee is ignored, not the speech: someone may be waiting for an answer.
        to = self._senses.resolve(action.to, self._senses.players) if action.to else None
        if to is None and trigger.urgency is Urgency.ADDRESSED:
            to = self._asker
        replies = [speakable(r, MAX_REPLY_CHARS) for r in action.replies]
        return Speak(
            text,
            to,
            tuple(dict.fromkeys(r for r in replies if r))[:MAX_REPLIES],
            answer=trigger.urgency is Urgency.ADDRESSED,
        )

    # ------------------------------------------------------------------ voice

    def may_speak(self, speech: Speak) -> bool:
        now = self._room.clock()
        return self._floor.may_speak(self.player, speech.to, speech.answer, now)

    def speak(self, speech: Speak) -> None:
        now = self._room.clock()
        self._room.say(
            self.player.id,
            speech.text,
            speech.to,
            speech.replies,
            self._aloud(speech.text),
        )
        wants_reply = not speech.leaving and (
            speech.stay or bool(speech.replies) or "?" in speech.text
        )
        length = len(speech.text) + sum(map(len, speech.replies))
        until = self._floor.spoke(
            self.player, speech.to, length, wants_reply, now, aloud=len(speech.text)
        )
        listener = self._room.players.get(speech.to or "")
        if listener is not None and listener.kind == "human":
            self._body.attend(listener.id, until)

    def _aloud(self, text: str) -> Callable[[], str] | None:
        voices = self._voices
        if voices is None:
            return None
        return lambda: voices.say(self.player.id, self.personality.voice, text)

    def keep_quiet(self, speech: Speak) -> None:
        self._floor.leave_queue(self.player)
        self._remember(f'(You did not get to say: "{speech.text}")')

    # ------------------------------------------------------------------ plans

    def _step_for(self, action: actions.Action) -> Step:
        match action:
            case actions.MoveTo(target_id=actions.HIDING_SPOT):
                return Hide()
            case actions.MoveTo(target_id=target):
                return Walk(self._target(target))
            case actions.Follow(player_id=target):
                return Follow(self._target(target, self._senses.players))
            case actions.PickUp(object_id=target):
                return PickUp(self._target(target, self._senses.objects))
            case actions.Give(player_id=target):
                return Give(self._target(target, self._senses.players))
            case actions.Open(target_id=target):
                return Open(self._target(target, self._fixtures("door", "container")))
            case actions.Close(target_id=target):
                return Close(self._target(target, self._fixtures("door", "container")))
            case actions.PutIn(container_id=target):
                return PutIn(self._target(target, self._fixtures("container")))
            case actions.Use(target_id=target):
                return Use(self._target(target, self._senses.fixtures | self._senses.objects))
            case actions.Drop():
                return Drop()
            case actions.Wait(seconds=seconds):
                return Wait(seconds)
            case _:
                raise actions.InvalidActionError(f"cannot do {type(action).__name__}")

    def _fixtures(self, *kinds: str) -> dict[str, object]:
        return {f.id: f for f in self._room.scene.fixtures if f.kind in kinds}

    def _target(self, reference: str, among: Mapping[str, object] | None = None) -> str:
        found = self._senses.resolve(reference, among)
        if found is None:
            raise actions.InvalidActionError(f"{reference!r} is not something you can do that with")
        return found

    # ------------------------------------------------------------------ debugging

    def debug(self) -> BotDebugMsg:
        return BotDebugMsg(
            bot_id=self.player.id,
            name=self.player.name,
            secret=self._goal.text if self._goal else "",
            plan=self._body.describe(),
            thinking=self._thinking_about is not None,
            trigger=self._last_trigger,
            thought=self._thought,
            actions=self._actions,
            latency_s=self._latency_s,
        )


def _middle(room: Room) -> tuple[float, float]:
    """The middle of the spawn points, where everyone starts."""
    spawns = [s.position for s in room.scene.spawns]
    return sum(x for x, _, _ in spawns) / len(spawns), sum(z for _, _, z in spawns) / len(spawns)


def _gap(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return ((a[0] - b[0]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"\w+", text.casefold()) if len(w) >= WORN_LETTERS]


def _check_summary(reply: LLMReply) -> None:
    if not reply.text:
        raise LLMError("empty summary")


def _arguments(action: actions.Action) -> str:
    fields = action.model_dump(exclude={"thought"}, exclude_none=True, exclude_defaults=True)
    return ", ".join(f"{k}={v!r}" for k, v in fields.items())
