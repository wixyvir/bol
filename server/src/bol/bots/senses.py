"""What a bot can see. Bots get no more than a player would: things out of sight are only known
from where they were last seen, so a hidden object is hidden from bots too. Walls block their view.
"""

import math
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from bol.game.room import Player, Room, WorldObject
from bol.world.fixtures import Condition, Fixture, FixtureStatus

SIGHT_M = 15.0
"""Same as the distance at which players can read name tags."""
APPROACH_M = 4.0
AWAY_M = 7.0
"""A human "comes close" below ``APPROACH_M``, and only again after being ``AWAY_M`` away."""
LANDMARK_M = 4.0
INSIDE_M = 4.0
"""How close one has to be to see what an open container holds."""

_VERBS = {
    "opened": ("opens", "opens"),
    "closed": ("closes", "closes"),
    "unlocked": ("unlocks", "is unlocked"),
    "forced": ("breaks open", "is broken open"),
    "lit": ("lights", "starts to burn"),
    "put_out": ("puts out", "is put out"),
    "burnt_out": ("", "has burnt down and goes out"),
}
"""What somebody does to a fixture, and what it does when nobody is seen to do it."""


@dataclass
class Sighting:
    position: tuple[float, float] | None = None
    """Where it was last seen; ``None`` when the bot has never seen it this round."""
    held_by: str | None = None
    visible: bool = False
    inside: str | None = None
    """The container it was seen in."""
    condition: Condition | None = None
    fills: int = 0


@dataclass
class FixtureSighting:
    status: FixtureStatus
    visible: bool = False
    looked: bool = False
    """Whether the bot knows what is inside, or that there is nothing."""


@dataclass(frozen=True)
class Noticed:
    """Something that just changed in front of the bot."""

    text: str
    object_id: str | None = None
    human_id: str | None = None
    fixture_id: str | None = None


def _sighting(obj: WorldObject) -> Sighting:
    """Something that lies right in front of the bot."""
    return Sighting(
        _flat(obj.position),
        visible=True,
        inside=obj.inside,
        condition=obj.condition,
        fills=obj.fills,
    )


class Senses:
    def __init__(self, room: Room, bot: Player) -> None:
        self._room = room
        self._bot = bot
        self.objects: dict[str, Sighting] = {}
        self.fixtures: dict[str, FixtureSighting] = {}
        self.look_around()
        self.players: dict[str, Sighting] = {}
        self._close: set[str] = set()
        self._object_names = {o.id: o.description or o.id for o in room.scene.objects}
        self._fixture_names = {f.id: f.description or f.id for f in room.scene.fixtures}
        self._places = {p.id: p for p in room.scene.places}
        self._roles = {o.id: o.role for o in room.scene.objects if o.role is not None}
        self._water = next((f.id for f in room.scene.fixtures if f.kind == "water"), None)
        self._hidden: dict[str, tuple[float, float]] = {}
        """Where the bot hid objects itself."""

    def look_around(self, knows: Collection[str] = ()) -> None:
        """Bots live here: they saw where every object lay just before the round, except for what
        is in containers, unless the bot ``knows`` about it. Call it when the objects are back in
        place; it tells them nothing about what players do later."""
        self.fixtures = {f.id: FixtureSighting(f.status) for f in self._room.fixtures.values()}
        self.objects = {}
        for o in self._room.objects.values():
            if o.inside is None:
                self.objects[o.id] = Sighting(_flat(o.position))
            elif o.id in knows:
                self.objects[o.id] = Sighting(_flat(o.position), inside=o.inside)
                self.fixtures[o.inside].looked = True
            else:
                self.objects[o.id] = Sighting()

    def look(self) -> list[Noticed]:
        """Update sightings and report what changed."""
        noticed: list[Noticed] = []
        for player in self._room.players.values():
            if player.id == self._bot.id:
                continue
            seen = self.players.setdefault(player.id, Sighting())
            seen.visible = self._sees(_flat(player.position))
            if seen.visible:
                seen.position = _flat(player.position)
            if player.kind == "human":
                noticed += self._notice_approach(player, seen.visible)
        for gone in self.players.keys() - self._room.players.keys():
            del self.players[gone]
            self._close.discard(gone)

        for fixture in self._room.fixtures.values():
            noticed += self._look_at_fixture(fixture)
        for obj in self._room.objects.values():
            holder = self._room.players.get(obj.held_by) if obj.held_by else None
            where = _flat(holder.position if holder else obj.position)
            seen = self.objects[obj.id]
            was_visible, held_before = seen.visible, seen.held_by
            seen.visible = self._sees_at(where, obj.inside)
            if not seen.visible:
                if was_visible and held_before and obj.inside and self._sees(where):
                    # Too far to look inside, but the bot saw them do it.
                    self._saw_put_away(obj.id, obj.inside, where)
                    if held_before != self._bot.id:
                        noticed.append(self._notice_put_away(obj.id, held_before, obj.inside))
                elif gone := self._notice_gone(obj.id, seen):
                    noticed.append(gone)
                continue
            seen.position, seen.held_by, seen.inside = where, obj.held_by, obj.inside
            before = seen.condition, seen.fills
            seen.condition, seen.fills = obj.condition, obj.fills
            # A full bucket filled again is as full as before, but somebody did it.
            if was_visible and obj.condition and before != (obj.condition, obj.fills):
                noticed += self._notice_condition(obj.id, obj.condition, obj.held_by)
            if (
                was_visible
                and held_before != obj.held_by
                and self._bot.id
                not in (
                    held_before,
                    obj.held_by,
                )
            ):
                noticed.append(
                    self._notice_put_away(obj.id, held_before, obj.inside)
                    if held_before and obj.inside
                    else self._notice_object(obj.id, held_before, obj.held_by)
                )
        return noticed

    def _look_at_fixture(self, fixture: Fixture) -> list[Noticed]:
        seen = self.fixtures[fixture.id]
        was_visible, before = seen.visible, seen.status
        where = _flat(fixture.entity.position)
        me = _flat(self._bot.position)
        door = self._room.door_between(*me, *where)
        seen.visible = (
            self.distance(where) <= SIGHT_M
            and self._room.scene.sees(*me, *where)
            and (door is None or door is fixture)
        )
        if not seen.visible:
            return []
        seen.status = fixture.status
        if fixture.is_open and self.distance(where) <= INSIDE_M:
            seen.looked = True
        if not was_visible or before == seen.status or fixture.last_change is None:
            return []
        how, by = fixture.last_change
        if by == self._bot.id:
            return []
        actor = self.players.get(by)
        does, happens = _VERBS[how]
        what = self._fixture_names[fixture.id]
        inside = self.content_of(fixture.id)
        return [
            Noticed(
                f"{self.name_of(by)} {does} {what}."
                if actor and actor.visible
                else f"{what[0].upper()}{what[1:]} {happens}.",
                inside,
                fixture_id=fixture.id,
            )
        ]

    def _notice_condition(
        self, object_id: str, condition: Condition | None, holder: str | None
    ) -> list[Noticed]:
        if holder == self._bot.id:
            return []
        what = self._object_names[object_id]
        if condition == "full":
            text = f"{self.name_of(holder or '')} fills {what} with water."
            return [Noticed(text, object_id, fixture_id=self._water)]
        if holder is None:
            return [Noticed(f"{what[0].upper()}{what[1:]} is lit.", object_id)]
        return [Noticed(f"{self.name_of(holder)} lights {what}.", object_id)]

    def _notice_gone(self, object_id: str, seen: Sighting) -> Noticed | None:
        """Something is not where the bot saw it last: now it knows that it does not know."""
        if seen.position is None:
            return None
        what = self._object_names[object_id]
        if seen.held_by is not None:
            holder = self.players.get(seen.held_by)
            if holder is not None and not holder.visible:
                return None
            text = f"{self.name_of(seen.held_by)} does not have {what} anymore."
        elif self._sees_at(seen.position, seen.inside):
            text = f"{what[0].upper()}{what[1:]} is not where you last saw it."
        else:
            return None
        self.objects[object_id] = Sighting()
        return Noticed(text, object_id)

    def _notice_put_away(self, object_id: str, by: str, container_id: str) -> Noticed:
        what, where = self._object_names[object_id], self._fixture_names[container_id]
        return Noticed(f"{self.name_of(by)} puts {what} in {where}.", object_id)

    def _saw_put_away(self, object_id: str, container_id: str, where: tuple[float, float]) -> None:
        seen = self.objects[object_id]
        self.objects[object_id] = Sighting(where, inside=container_id, condition=seen.condition)
        self.fixtures[container_id].looked = True

    def _notice_approach(self, human: Player, visible: bool) -> list[Noticed]:
        away = self.distance(_flat(human.position))
        if away > AWAY_M:
            self._close.discard(human.id)
        elif visible and away <= APPROACH_M and human.id not in self._close:
            self._close.add(human.id)
            return [Noticed(f"{human.name} comes up close to you.", human_id=human.id)]
        return []

    def _notice_object(self, object_id: str, before: str | None, now: str | None) -> Noticed:
        what = self._object_names[object_id]
        if now is not None:
            how = "picks up" if before is None else "is handed"
            return Noticed(f"{self.name_of(now)} {how} {what}.", object_id)
        return Noticed(f"{self.name_of(before or '')} puts down {what}.", object_id)

    def hid(self, object_id: str) -> None:
        """The bot just put an object down in its quiet spot, or in a container."""
        obj = self._room.objects[object_id]
        self._hidden[object_id] = _flat(obj.position)
        self.objects[object_id] = _sighting(obj)

    def look_inside(self, fixture_id: str) -> str | None:
        """The bot stands at an open container: what it holds, if anything."""
        for object_id, seen in self.objects.items():
            if seen.inside == fixture_id:
                self.objects[object_id] = Sighting()
        seen = self.fixtures[fixture_id]
        seen.status, seen.looked = "open", True
        content = self._room.content_of(fixture_id)
        if content is None:
            return None
        self.objects[content.id] = _sighting(content)
        return content.id

    def content_of(self, fixture_id: str) -> str | None:
        """What the bot believes a container holds."""
        return next((i for i, seen in self.objects.items() if seen.inside == fixture_id), None)

    # ------------------------------------------------------------------ lookups

    @property
    def places(self) -> Iterable[str]:
        """Ids of the places."""
        return self._places.keys()

    def _sees(self, point: tuple[float, float]) -> bool:
        me = _flat(self._bot.position)
        return math.dist(me, point) <= SIGHT_M and self._room.sees(*me, *point)

    def _sees_at(self, point: tuple[float, float], inside: str | None) -> bool:
        """Whether the bot would see something there, or in that container."""
        if inside is not None and (
            not self._room.fixtures[inside].is_open or self.distance(point) > INSIDE_M
        ):
            return False
        return self._sees(point)

    def sees_player(self, player_id: str) -> bool:
        player = self._room.players.get(player_id)
        return player is not None and self._sees(_flat(player.position))

    def distance(self, point: tuple[float, float]) -> float:
        return math.dist(_flat(self._bot.position), point)

    def humans_within(self, metres: float) -> bool:
        return any(
            p.kind == "human" and self.distance(_flat(p.position)) <= metres
            for p in self._room.players.values()
        )

    def name_of(self, entity_id: str) -> str:
        """Display name of anything with an id."""
        if player := self._room.players.get(entity_id):
            return player.name
        if place := self._places.get(entity_id):
            return place.description or place.id
        if fixture := self._fixture_names.get(entity_id):
            return fixture
        return self._object_names.get(entity_id, "someone")

    def resolve(self, reference: str, among: Mapping[str, object] | None = None) -> str | None:
        """The id behind what the model wrote: an id, or an unambiguous name.

        ``among`` narrows it down to players or objects. Players can pick the name of an object
        or a place, so a name that fits several things means none of them. Only a place and what
        stands there may share one, such as the campfire: they are in the same spot.
        """
        everything = [*self.players, *self.objects, *self._places, *self.fixtures]
        ids = [*among] if among is not None else everything
        if reference in ids:
            return reference
        if reference in self._places:
            matches = [i for i in ids if i in self.fixtures and self._twins(i, reference)]
            return matches[0] if len(matches) == 1 else None
        wanted = reference.strip().casefold()
        matches = [i for i in ids if self.name_of(i).casefold() == wanted]
        if len(matches) == 2 and self._twins(*matches):
            return next(i for i in matches if i in self._places)
        return matches[0] if len(matches) == 1 else None

    def _twins(self, one: str, other: str) -> bool:
        """Whether these are a place and the fixture it is named after."""
        return (one in self._places) != (other in self._places) and (
            (one in self.fixtures) != (other in self.fixtures)
            and self.name_of(one) == self.name_of(other)
        )

    def radius_of(self, target_id: str) -> float | None:
        """How close one has to be to a place or fixture, when it is not just next to it."""
        if place := self._places.get(target_id):
            return place.radius
        fixture = self._room.fixtures.get(target_id)
        return fixture.entity.radius if fixture else None

    def where(self, target_id: str) -> tuple[float, float] | None:
        """Where the bot believes something is; ``None`` when it has no idea."""
        if place := self._places.get(target_id):
            return _flat(place.position)
        if fixture := self._room.fixtures.get(target_id):
            return _flat(fixture.entity.position)
        sighting = self.players.get(target_id) or self.objects.get(target_id)
        return sighting.position if sighting else None

    # ------------------------------------------------------------------ description

    def describe(self) -> str:
        """The surroundings as text for the model, with the ids its tools accept."""
        me = _flat(self._bot.position)
        carried = self._room.held_object(self._bot.id)
        lines = [
            f"You are {self._landmark(me)}. You carry "
            + (
                f"{self._object_names[carried.id]} ({carried.id})"
                f"{self._condition(carried.id, carried.condition)}."
                if carried
                else "nothing."
            ),
            "",
            "Players:",
        ]
        for player_id, seen in self.players.items():
            player = self._room.players.get(player_id)
            if player is None:
                continue
            lines.append(f"- {player.name} ({player_id}, {player.kind}): {self._whereabouts(seen)}")
        lines += ["", "Objects:"]
        for object_id, seen in self.objects.items():
            if carried and object_id == carried.id:
                where = "in your hands"
            elif seen.held_by and seen.held_by != self._bot.id:
                verb = "carried by" if seen.visible else "last seen carried by"
                where = f"{verb} {self.name_of(seen.held_by)}"
            else:
                where = self._whereabouts(seen)
                if seen.position is None:
                    continue  # nothing to say about it, and no reason to give away that it exists
                if seen.inside:
                    where = f"in {self._fixture_names[seen.inside]}"
                if object_id in self._hidden and seen.position == self._hidden[object_id]:
                    where += ", where you hid it"
            where += self._condition(object_id, seen.condition)
            if (
                carried
                and (self._roles.get(carried.id), self._roles.get(object_id)) == ("tinder", "light")
                and seen.held_by is None
                and seen.condition is None
            ):
                where += f". Your {_bare(self._object_names[carried.id])} lights it: call use"
            lines.append(f"- {self._object_names[object_id]} ({object_id}): {where}")
        if self.fixtures:
            lines += ["", "Things here:"]
            lines += [self._fixture_line(f, carried) for f in self.fixtures]
        lines += ["", "Places:"]
        for place_id, place in self._places.items():
            away = self.distance(_flat(place.position))
            lines.append(
                f"- {place.description or place_id} ({place_id})"
                + (f": {away:.0f} m away" if away <= SIGHT_M else "")
            )
        return "\n".join(lines)

    def _condition(self, object_id: str, condition: Condition | None) -> str:
        """Spelled out either way: small models act on what they read."""
        match self._roles.get(object_id):
            case "light":
                return ", lit" if condition == "lit" else ", not lit"
            case "vessel":
                return ", full of water" if condition == "full" else ", empty"
            case _:
                return ""

    def _fire_or_water(self, fixture_id: str, carried: WorldObject | None) -> str:
        """The state of a fire or of water, and what the bot can do with what it carries. It is
        not offered to undo what it did itself, or it would go on forever."""
        seen, entity = self.fixtures[fixture_id], self._room.fixtures[fixture_id].entity
        role = self._roles.get(carried.id) if carried else None
        condition = carried.condition if carried else None
        your = f"Your {_bare(self._object_names[carried.id])}" if carried else ""
        if entity.kind == "water":
            can_fill = role == "vessel" and condition != "full"
            return "always flowing" + (
                f". {your} can be filled there: call use" if can_fill else ""
            )
        state = seen.status if seen.visible else f"{seen.status} when you last saw it"
        if seen.status == "burning":
            if role == "vessel" and condition == "full" and not self._lit_it(fixture_id):
                return f"{state}. {your} puts it out: call use"
            if role == "light" and condition != "lit":
                return f"{state}. {your} can be lit there: call use"
            return state
        if role == "tinder" or (role == "light" and condition == "lit"):
            doused = self._room.fixtures[fixture_id].last_change == ("put_out", self._bot.id)
            return state if doused else f"{state}. {your} lights it: call use"
        tinder = [self._object_names[i] for i, r in self._roles.items() if r == "tinder"]
        lights = [
            f"{self._object_names[i]} that is lit" for i, r in self._roles.items() if r == "light"
        ]
        return f"{state}. It takes {', or '.join([*tinder, *lights])}"

    def _lit_it(self, fixture_id: str) -> bool:
        return self._room.fixtures[fixture_id].last_change == ("lit", self._bot.id)

    def _fixture_line(self, fixture_id: str, carried: WorldObject | None) -> str:
        entity = self._room.fixtures[fixture_id].entity
        seen = self.fixtures[fixture_id]
        point = _flat(entity.position)
        away = f"{self.distance(point):.0f} m away, {self._landmark(point)}"
        line = f"- {self._fixture_names[fixture_id]} ({fixture_id}): {away}, "
        if not entity.opens:
            return line + self._fire_or_water(fixture_id, carried)
        state: str = seen.status
        if entity.kind == "container":
            inside = self.content_of(fixture_id)
            if inside is not None:
                state += f", {self._object_names[inside]} inside"
            elif seen.looked:
                state += ", empty when you last looked"
            elif seen.status == "open":
                state += ", too far to see what is inside"
            else:
                state += ", you do not know what is inside"
        if seen.status == "locked":
            tools = [t for t in (entity.key, entity.forced_by) if t is not None]
            if carried and carried.id in tools:
                state += f". Your {_bare(self._object_names[carried.id])} opens it: call use"
            else:
                state += ". It takes " + ", or ".join(self._object_names[t] for t in tools)
        return line + state

    def _whereabouts(self, seen: Sighting) -> str:
        if seen.position is None:
            return "somewhere out of sight, you have not seen them yet"
        spot = f"{self.distance(seen.position):.0f} m away, {self._landmark(seen.position)}"
        return spot if seen.visible else f"out of sight, last known {spot}"

    def _landmark(self, point: tuple[float, float]) -> str:
        if not self._places:
            return "in the open"
        place = min(
            self._places.values(), key=lambda p: math.dist(_flat(p.position), point) - p.radius
        )
        gap = math.dist(_flat(place.position), point) - place.radius
        name = place.description or place.id
        if gap <= 0:
            return f"at {name}"
        if gap <= LANDMARK_M:
            return f"near {name}"
        # Still named when it is far: that is how a bot tells others where something lies.
        away = f"{gap:.0f} m from {name}" if gap <= SIGHT_M else f"{name} is the closest place"
        return f"in the open, {away}"


def _bare(name: str) -> str:
    """The name without its English article; other languages keep theirs."""
    return name.removeprefix("an ").removeprefix("a ")


def _flat(position: tuple[float, float, float]) -> tuple[float, float]:
    return position[0], position[2]
