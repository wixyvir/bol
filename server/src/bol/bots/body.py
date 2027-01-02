"""A bot's body: carries out a plan on every tick, without ever waiting for the model."""

import math
import random
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from bol.bots.senses import Senses
from bol.game.room import Player, Room, WorldObject
from bol.world.fixtures import Fixture
from bol.world.navigation import Navigator, Point

WALK_SPEED = 2.0
"""Metres per second. Players walk at 4.5, so nobody can be outrun forever."""
FOLLOW_S = 30.0
FOLLOW_M = 2.0
REACH_M = 1.2
DELIVERY_LIMIT = 3
"""A bot on its way to put something somewhere may carry it this many times longer."""
DOOR_AHEAD_M = 0.9
"""How far before a closed door a bot opens it."""
HOLD_SPEECH_S = 30.0
"""A bot that does not get a word in for this long drops what it wanted to say, unless
somebody waits for it."""
REPATH_M = 0.75
"""Plan a new path once the target has moved this far."""
HIDE_S = 15.0
"""How long a bot lies low in its quiet spot when it has no other plan there."""
HIDEOUT_FREE_M = 6.0
"""With somebody this close to it, the quiet spot is not quiet anymore."""
STROLL_AFTER_S = 5.0
STROLL_M = 4.0
"""Roughly how far a stroll goes."""
LONELY_M = 12.0
"""With nobody this close, a stroll leads back to where people were last seen."""
QUIET_WITHIN_M = 30.0
"""How far a bot goes to find a quiet spot."""


@dataclass(frozen=True)
class Walk:
    target_id: str


@dataclass(frozen=True)
class Hide:
    """Walk to the bot's quiet spot."""


@dataclass(frozen=True)
class Follow:
    player_id: str


@dataclass(frozen=True)
class PickUp:
    object_id: str


@dataclass(frozen=True)
class Drop:
    pass


@dataclass(frozen=True)
class Give:
    player_id: str


@dataclass(frozen=True)
class Open:
    fixture_id: str


@dataclass(frozen=True)
class Close:
    fixture_id: str


@dataclass(frozen=True)
class PutIn:
    container_id: str


@dataclass(frozen=True)
class Use:
    target_id: str
    """A fixture, or an object that lies somewhere."""


@dataclass(frozen=True)
class Wait:
    seconds: float


@dataclass(frozen=True)
class Speak:
    text: str
    to: str | None
    replies: tuple[str, ...] = ()
    """Answers to suggest to the human it is said to."""
    stay: bool = False
    """Give them time to reply, even if it is not a question."""
    leaving: bool = False
    """It does something right after, such as leading the way: only leave them time to read."""
    answer: bool = False
    """A human asked for it: it may come late, but it is never dropped."""


Step = Speak | Walk | Hide | Follow | PickUp | Drop | Give | Open | Close | PutIn | Use | Wait


@dataclass(frozen=True)
class PlanEnded:
    """The plan finished, or a step failed and the rest was given up."""

    text: str
    ok: bool


class Voice(Protocol):
    """How the body speaks: when it is the bot's turn, or not at all."""

    def may_speak(self, speech: Speak) -> bool: ...

    def speak(self, speech: Speak) -> None: ...

    def keep_quiet(self, speech: Speak) -> None:
        """Give up on saying something."""
        ...


class Body:
    def __init__(
        self,
        room: Room,
        player: Player,
        senses: Senses,
        navigator: Navigator,
        rng: random.Random,
        carry_limit_s: float,
        voice: Voice,
    ) -> None:
        self._voice = voice
        self._room = room
        self._player = player
        self._senses = senses
        self._navigator = navigator
        self._rng = rng
        self._carry_limit_s = carry_limit_s
        self._plan: deque[Step] = deque()
        self._unsaid: deque[Speak] = deque()
        """Said as soon as it is the bot's turn, whatever the plan is doing."""
        self._unsaid_since: float | None = None
        self._done: list[str] = []
        self._step_started: float | None = None
        self._path: list[Point] | None = None
        self._path_goal: Point | None = None
        self._spot: Point | None = None
        self._forcing = False
        """Whether this step is about breaking a lock."""
        self._hideout: Point | None = None
        """The quiet spot it used last."""
        self._attending: str | None = None
        self._attend_until = 0.0
        self._idle_since: float | None = None
        self._stroll: list[Point] = []
        self._carrying: tuple[str, float] | None = None
        self._tired_of: dict[str, float] = {}

    # ------------------------------------------------------------------ orders

    @property
    def busy(self) -> bool:
        return bool(self._plan or self._unsaid)

    def do(self, steps: Iterable[Step]) -> None:
        """Replace the current plan."""
        self.hush()
        self._plan = deque(_without_needless_drops(steps))
        carries = self._room.held_object(self._player.id) is not None
        carries = carries or any(isinstance(s, PickUp) for s in self._plan)
        if self._plan and isinstance(self._plan[-1], Hide) and not carries:
            self._plan.append(Wait(HIDE_S))  # but not beside something it has just hidden there
        self._done = []
        self._next_step()

    def say_next(self, speeches: Iterable[Speak]) -> None:
        """Say something as soon as possible, without touching the plan."""
        self._unsaid.extend(speeches)

    def hush(self, asker: str | None = None) -> None:
        """Drop what is still waiting to be said, except answers: people wait for those. Only
        ``asker``, who has just said something new, gets a fresh answer instead."""
        planned = [s for s in self._plan if isinstance(s, Speak)]
        waiting = [*self._unsaid, *planned]
        kept = [s for s in waiting if s.answer and s.to != asker]
        for speech in waiting:
            if speech not in kept:
                self._voice.keep_quiet(speech)
        if not kept or not self._unsaid or kept[0] is not self._unsaid[0]:
            self._unsaid_since = None
        self._unsaid = deque(kept)
        if planned:
            self._plan = deque(s for s in self._plan if not isinstance(s, Speak))
            self._next_step()

    @property
    def attending(self) -> str | None:
        """The player who has the bot's attention, if any."""
        return self._attending

    def attend(self, player_id: str, until: float) -> None:
        """Stop, turn to someone and leave the plan on hold until then."""
        self._attending, self._attend_until = player_id, until
        self._path = None

    def keep_attending(self, until: float) -> None:
        """Attend the same player at least until then."""
        self._attend_until = max(self._attend_until, until)

    def stop_attending(self) -> None:
        self._attending = None

    def describe(self) -> str:
        """What the bot is up to, in words."""
        if not self._plan:
            return "not doing anything in particular"
        return ", then ".join(self._words(step) for step in self._plan)

    def _words(self, step: Step) -> str:
        name = self._senses.name_of
        match step:
            case Walk(target_id):
                return f"walking to {name(target_id)}"
            case Hide():
                return "walking to a quiet spot"
            case Follow(player_id):
                return f"following {name(player_id)}"
            case PickUp(object_id):
                return f"fetching {name(object_id)}"
            case Drop():
                return "putting down what you carry"
            case Give(player_id):
                return f"bringing what you carry to {name(player_id)}"
            case Open(fixture_id):
                return f"going to open {name(fixture_id)}"
            case Close(fixture_id):
                return f"going to close {name(fixture_id)}"
            case PutIn(container_id):
                return f"putting what you carry in {name(container_id)}"
            case Use(target_id):
                return f"using what you carry on {name(target_id)}"
            case Wait():
                return "waiting"
            case Speak():
                return "saying something"

    # ------------------------------------------------------------------ every tick

    def step(self, now: float, dt: float) -> tuple[PlanEnded | None, str | None]:
        """Advance the plan. Returns how it ended, if it did, and what got too heavy, if any."""
        tired = self._check_burden(now)
        if self._unsaid:
            if self._unsaid_since is None:
                self._unsaid_since = now
            if self._try_to_say(self._unsaid[0], self._unsaid_since, now):
                self._unsaid.popleft()
                self._unsaid_since = None
        if self._attending is not None:
            sighting = self._senses.players.get(self._attending)
            if sighting is not None and now < self._attend_until:
                if sighting.position is not None:
                    self._face(sighting.position)
                if not self._plan or not isinstance(self._plan[0], Speak):
                    if self._step_started is not None:
                        self._step_started += dt  # on hold: waiting and following do not run out
                    return None, tired
            else:
                self._attending = None
        if not self._plan:
            self._idle(now, dt)
            return None, tired
        self._idle_since = None
        if self._step_started is None:
            self._step_started = now
        result = self._run(self._plan[0], now, dt)
        if result is None:
            return None, tired
        if not result.ok:
            text = ", ".join([*self._done, result.text])
            self.do([])
            return PlanEnded(text, ok=False), tired
        if not isinstance(self._plan.popleft(), Speak):  # what it says, it remembers anyway
            self._done.append(result.text)
        self._next_step()
        if self._plan or not self._done:
            return None, tired
        text, self._done = ", ".join(self._done), []
        return PlanEnded(text, ok=True), tired

    def _next_step(self) -> None:
        self._step_started = None
        self._path = self._path_goal = self._spot = None
        self._forcing = False
        self._stroll = []

    def _run(self, step: Step, now: float, dt: float) -> PlanEnded | None:
        """One tick of a step; a result when it is over."""
        name = self._senses.name_of
        started = self._step_started if self._step_started is not None else now
        match step:
            case Wait(seconds):
                return PlanEnded("you waited a while", True) if now - started >= seconds else None
            case Speak():
                return PlanEnded("", True) if self._try_to_say(step, started, now) else None
            case Drop():
                held = self._room.held_object(self._player.id)
                self._room.drop(self._player.id)
                if held is None:
                    return PlanEnded("you had nothing to put down", False)
                if self._hideout and self._senses.distance(self._hideout) <= REACH_M:
                    self._senses.hid(held.id)
                    return PlanEnded(f"you hid {name(held.id)} in your quiet spot", True)
                return PlanEnded(f"you put down {name(held.id)}", True)
            case Hide():
                self._spot = self._spot or self._quiet_spot()
                if (arrived := self._walk(self._spot, REACH_M, dt)) is None:
                    return None
                held = self._room.held_object(self._player.id)
                if arrived and held is not None:
                    self._room.drop(self._player.id)
                    self._senses.hid(held.id)
                    return PlanEnded(f"you hid {name(held.id)} in your quiet spot", True)
                return PlanEnded("you reached a quiet spot", arrived)
            case Walk(target_id):
                if (arrived := self._approach(target_id, dt)) is None:
                    return None
                if not arrived:
                    return PlanEnded(f"you could not get to {name(target_id)}", False)
                return PlanEnded(f"you reached {name(target_id)}", True)
            case Follow(player_id):
                if now - started >= FOLLOW_S:
                    return PlanEnded(f"you followed {name(player_id)} for a while", True)
                sighting = self._senses.players.get(player_id)
                if (
                    sighting is None
                    or sighting.position is None
                    or self._walk(sighting.position, FOLLOW_M, dt) is False
                ):
                    return PlanEnded("you could not follow any further", False)
                if not sighting.visible and self._senses.distance(sighting.position) <= FOLLOW_M:
                    return PlanEnded(f"you lost sight of {name(player_id)}", False)
                return None
            case PickUp(object_id):
                return self._pick_up(object_id, now, dt)
            case Give(player_id):
                return self._give(player_id, dt)
            case Open(fixture_id):
                if (arrived := self._approach(fixture_id, dt)) is None:
                    return None
                return self._open(fixture_id) if arrived else self._no_way_to(fixture_id)
            case Close(fixture_id):
                return self._close(fixture_id, dt)
            case PutIn(container_id):
                return self._put_in(container_id, dt)
            case Use(target_id):
                return self._use(target_id, dt)

    def _try_to_say(self, speech: Speak, since: float, now: float) -> bool:
        """Say it if it is the bot's turn. True when it is dealt with, said or not."""
        waited = now - since >= HOLD_SPEECH_S
        if self._voice.may_speak(speech) or (waited and speech.answer):
            self._voice.speak(speech)
        elif waited:
            self._voice.keep_quiet(speech)
        else:
            return False
        return True

    def _pick_up(self, object_id: str, now: float, dt: float) -> PlanEnded | None:
        what = self._senses.name_of(object_id)
        held = self._room.held_object(self._player.id)
        if held is not None and held.id == object_id:
            return PlanEnded(f"you hold {what}", True)
        if self._tired_of.get(object_id, 0.0) > now:
            return PlanEnded(f"your arms are still too tired to carry {what} again", False)
        seen = self._senses.objects[object_id]
        if seen.position is None:
            return PlanEnded(f"you do not know where {what} is", False)
        if seen.held_by is not None:
            return PlanEnded(f"someone is carrying {what}", False)
        if (arrived := self._approach(object_id, dt)) is None:
            return None
        if arrived and seen.inside and not self._room.fixtures[seen.inside].is_open:
            opened = self._open(seen.inside)
            if opened is None or not opened.ok:
                return opened
        if arrived and self._room.interact(self._player.id, object_id, "take") == "picked_up":
            return PlanEnded(f"you picked up {what}", True)
        return PlanEnded(f"{what} was not there for you to take", False)

    def _give(self, player_id: str, dt: float) -> PlanEnded | None:
        who = self._senses.name_of(player_id)
        held = self._room.held_object(self._player.id)
        if held is None:
            return PlanEnded(f"you had nothing to give to {who}", False)
        if (arrived := self._approach(player_id, dt)) is None:
            return None
        if arrived and self._room.interact(self._player.id, player_id, "give") == "gave":
            return PlanEnded(f"you gave {self._senses.name_of(held.id)} to {who}", True)
        return PlanEnded(f"{who} did not take {self._senses.name_of(held.id)}", False)

    def _no_way_to(self, target_id: str) -> PlanEnded:
        return PlanEnded(f"you could not get to {self._senses.name_of(target_id)}", False)

    def _open(self, fixture_id: str) -> PlanEnded | None:
        """Within reach of it. Also uses the key or the axe, if that is what it takes."""
        me, what = self._player.id, self._senses.name_of(fixture_id)
        if self._room.is_forcing(me):
            return None
        entity = self._room.fixtures[fixture_id].entity
        outcome = self._room.interact(me, fixture_id, "open")
        if outcome == "locked":
            outcome = self._room.interact(me, fixture_id, "use")
            if outcome == "forcing":
                self._forcing = True
                return None
        match outcome:
            case "opened":
                text = f"you opened {what}"
            case "unlocked":
                text = f"you unlocked {what}"
            case "already_open":
                text = f"you broke {what} open" if self._forcing else f"{what} was already open"
            case "out_of_range":
                return self._no_way_to(fixture_id)
            case _:
                tools = [self._senses.name_of(t) for t in (entity.key, entity.forced_by) if t]
                return PlanEnded(f"{what} is locked: it takes {', or '.join(tools)}", False)
        if entity.kind == "container":
            content = self._senses.look_inside(fixture_id)
            text += f", with {self._senses.name_of(content)} inside" if content else ", but empty"
        return PlanEnded(text, True)

    def _close(self, fixture_id: str, dt: float) -> PlanEnded | None:
        what = self._senses.name_of(fixture_id)
        cells = self._room.fixtures[fixture_id].entity.cells
        cell_of = self._room.scene.grid.cell_of
        if self._spot is None and cell_of(*self._here) in cells:  # out of the doorway first
            around = [self._navigator.random_point_near(self._rng, self._here, 2) for _ in range(8)]
            free = [p for p in around if cell_of(*p) not in cells]
            self._spot = min(free, key=self._senses.distance, default=None)
        if self._spot is not None:
            arrived = self._walk(self._spot, 0.1, dt)
        else:
            arrived = self._approach(fixture_id, dt)
        if arrived is None:
            return None
        match self._room.interact(self._player.id, fixture_id, "close"):
            case "closed":
                return PlanEnded(f"you closed {what}", True)
            case "already_closed":
                return PlanEnded(f"{what} was already closed", True)
            case "doorway_blocked":
                return PlanEnded(f"{what} did not close: somebody stood in the way", False)
            case _:
                return self._no_way_to(fixture_id)

    def _put_in(self, container_id: str, dt: float) -> PlanEnded | None:
        me, where = self._player.id, self._senses.name_of(container_id)
        held = self._room.held_object(me)
        if held is None:
            return PlanEnded(f"you had nothing to put in {where}", False)
        if (arrived := self._approach(container_id, dt)) is None:
            return None
        if arrived and not self._room.fixtures[container_id].is_open:
            opened = self._open(container_id)
            if opened is None or not opened.ok:
                return opened
        what = self._senses.name_of(held.id)
        if arrived and (content := self._senses.look_inside(container_id)) is not None:
            # The game would swap them. Bots who only want free hands then go on forever.
            inside = self._senses.name_of(content)
            text = f"{where} is full, with {inside} inside: you still carry {what}"
            return PlanEnded(text, False)
        if not arrived or self._room.interact(me, container_id, "put_in") != "put_in":
            return self._no_way_to(container_id)
        self._senses.look_inside(container_id)
        self._senses.hid(held.id)
        return PlanEnded(f"you put {what} in {where}, which is open now", True)

    def _use(self, target_id: str, dt: float) -> PlanEnded | None:
        what = self._senses.name_of(target_id)
        if self._forcing:
            return self._open(target_id)
        held = self._room.held_object(self._player.id)
        if held is None:
            return PlanEnded(f"you had nothing in your hands to use on {what}", False)
        if (arrived := self._approach(target_id, dt)) is None:
            return None
        if not arrived:
            return self._no_way_to(target_id)
        fixture = self._room.fixtures.get(target_id)
        if fixture is None or not fixture.entity.opens:
            return self._use_on_fire_or_water(target_id, held)
        if held.id not in (fixture.entity.key, fixture.entity.forced_by):
            return PlanEnded(f"{self._senses.name_of(held.id)} is of no use on {what}", False)
        return self._open(target_id)

    def _use_on_fire_or_water(self, target_id: str, held: WorldObject) -> PlanEnded:
        """Says what changed and what is in the bot's hands now, or it may do the same again."""
        what, tool = self._senses.name_of(target_id), self._senses.name_of(held.id)
        fixture = self._room.fixtures.get(target_id)
        if fixture and fixture.entity.kind == "water" and held.condition == "full":
            return PlanEnded(f"{tool} was full already, and you still carry it", False)
        match self._room.interact(self._player.id, target_id, "use"):
            case "lit":
                return PlanEnded(f"you lit {what}, and still carry {tool}", True)
            case "lit_carried":
                return PlanEnded(f"you lit {tool} at {what}, and carry it burning", True)
            case "put_out":
                return PlanEnded(f"you put out {what}, and {tool} you carry is empty now", True)
            case "filled":
                return PlanEnded(f"you filled {tool} at {what}, and carry it full of water", True)
            case "already_burning":
                return PlanEnded(f"{what} was burning already", False)
            case "not_burning":
                return PlanEnded(f"{what} was not burning", False)
            case "empty":
                return PlanEnded(f"{tool} was empty: it takes water to put out {what}", False)
            case "out_of_range":
                return self._no_way_to(target_id)
            case _:
                return PlanEnded(f"{tool} is of no use on {what}", False)

    def _delivers(self) -> bool:
        return any(isinstance(s, Hide | Drop | Give | PutIn | Use) for s in self._plan)

    def _check_burden(self, now: float) -> str | None:
        """Objects cannot be taken from a holder, so a bot may not keep one forever."""
        limit = self._carry_limit_s * (DELIVERY_LIMIT if self._delivers() else 1)
        held = self._room.held_object(self._player.id)
        if held is None:
            self._carrying = None
        elif self._carrying is None or self._carrying[0] != held.id:
            self._carrying = (held.id, now)
        elif now - self._carrying[1] >= limit:
            self._room.drop(self._player.id)
            self._carrying = None
            self._tired_of[held.id] = now + self._carry_limit_s
            return held.id
        return None

    # ------------------------------------------------------------------ walking

    def _approach(self, target_id: str, dt: float) -> bool | None:
        """Walk up to an entity. True on arrival, False when impossible, None on the way."""
        where = self._senses.where(target_id)
        if where is None:
            return False
        radius = self._senses.radius_of(target_id)
        arrived = self._walk(where, max(radius - 0.5, REACH_M) if radius else REACH_M, dt)
        player = self._senses.players.get(target_id)
        if arrived and player is not None and not self._senses.sees_player(target_id):
            return False  # they were last seen here, but are gone
        return arrived

    def _walk(self, goal: Point, within: float, dt: float) -> bool | None:
        if self._navigator.is_at(self._here, goal, within):
            door = self._room.door_between(*self._here, *goal)
            if door is not None and _flat(door.entity.position) != goal and not self._opens(door):
                return False
            self._face(goal)
            self._path = None
            return True
        moved = self._path_goal is None or math.dist(self._path_goal, goal) > REPATH_M
        if not self._path or moved:
            self._path = self._navigator.find_path(self._here, goal, within)
            self._path_goal = goal
            if not self._path:
                return False
        return None if self._advance(self._path, dt) else False

    def _opens(self, door: Fixture) -> bool:
        """Open a door in passing. False when it stays closed."""
        self._room.interact(self._player.id, door.id, "open")
        return door.is_open

    def _advance(self, path: list[Point], dt: float, strolling: bool = False) -> bool:
        """Walk along the path, consuming it. Closed doors are opened in passing; False, and no
        step further, in front of one that stays closed."""
        left = WALK_SPEED * dt
        while path and left > 0:
            x, z = self._here
            tx, tz = path[0]
            distance = math.dist((x, z), (tx, tz))
            ahead = min(DOOR_AHEAD_M / distance, 1.0) if distance > 0 else 1.0
            door = self._room.door_between(x, z, x + (tx - x) * ahead, z + (tz - z) * ahead)
            # On a stroll, it has no business behind closed doors.
            if door is not None and (strolling or not self._opens(door)):
                path.clear()
                return False
            if distance > 0:
                self._face((tx, tz))
            if distance <= left:
                path.pop(0)
                left -= distance
            else:
                tx, tz = x + (tx - x) * left / distance, z + (tz - z) * left / distance
                left = 0
            self._player.position = (tx, self._player.position[1], tz)
        return True

    def _idle(self, now: float, dt: float) -> None:
        """Stroll around, so a bot without orders never looks switched off."""
        if self._idle_since is None:
            self._idle_since = now
        if self._stroll:
            self._advance(self._stroll, dt, strolling=True)
            if not self._stroll:
                self._idle_since = now
        elif now - self._idle_since >= STROLL_AFTER_S:
            self._idle_since = now
            goal = self._stroll_goal()
            self._stroll = self._navigator.find_path(self._here, goal, 0.5) or []

    def _stroll_goal(self) -> Point:
        near = self._navigator.random_point_near
        people = [s.position for s in self._senses.players.values() if s.position is not None]
        closest = min(people, key=self._senses.distance, default=None)
        if closest is None or self._senses.distance(closest) <= LONELY_M:
            points = [near(self._rng, self._here, 1.5 * STROLL_M) for _ in range(6)]
            return min(points, key=lambda p: abs(self._senses.distance(p) - STROLL_M))
        points = [near(self._rng, self._here, 2 * STROLL_M) for _ in range(6)]
        return min(points, key=lambda p: math.dist(p, closest))

    def _quiet_spot(self) -> Point:
        """The same as last time while nobody is near it, so that the bot finds again what it hid.
        Else, of a few random points, the one furthest from anything of interest."""
        busy = [s.position for s in self._senses.players.values() if s.position is not None]
        if self._hideout and all(math.dist(self._hideout, b) > HIDEOUT_FREE_M for b in busy):
            return self._hideout
        busy += [(p.position[0], p.position[2]) for p in self._room.scene.places]
        busy += [s.position for s in self._senses.objects.values() if s.position is not None]
        points = [
            self._navigator.random_point_near(self._rng, self._here, QUIET_WITHIN_M)
            for _ in range(12)
        ]
        self._hideout = max(points, key=lambda p: min((math.dist(p, b) for b in busy), default=0.0))
        return self._hideout

    def _face(self, point: Point) -> None:
        x, z = self._here
        if (x, z) != point:
            self._player.rotation = math.atan2(point[0] - x, point[1] - z)

    @property
    def _here(self) -> Point:
        return _flat(self._player.position)


def _flat(position: tuple[float, float, float]) -> Point:
    return position[0], position[2]


def _without_needless_drops(steps: Iterable[Step]) -> list[Step]:
    """Going to the quiet spot already leaves there what the bot carries."""
    kept: list[Step] = []
    for step in steps:
        moves = [s for s in kept if not isinstance(s, Speak)]
        if not (isinstance(step, Drop) and moves and isinstance(moves[-1], Hide)):
            kept.append(step)
    return kept
