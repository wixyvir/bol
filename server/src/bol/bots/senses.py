"""What a bot can see. Bots get no more than a player would: things out of sight are only known
from where they were last seen, so a hidden object is hidden from bots too. Walls block their view.
"""

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from bol.game.room import Player, Room

SIGHT_M = 15.0
"""Same as the distance at which players can read name tags."""
APPROACH_M = 4.0
AWAY_M = 7.0
"""A human "comes close" below ``APPROACH_M``, and only again after being ``AWAY_M`` away."""
LANDMARK_M = 4.0


@dataclass
class Sighting:
    position: tuple[float, float] | None = None
    """Where it was last seen; ``None`` when the bot has never seen it this round."""
    held_by: str | None = None
    visible: bool = False


@dataclass(frozen=True)
class Noticed:
    """Something that just changed in front of the bot."""

    text: str
    object_id: str | None = None
    human_id: str | None = None


class Senses:
    def __init__(self, room: Room, bot: Player) -> None:
        self._room = room
        self._bot = bot
        self.objects: dict[str, Sighting] = {}
        self.look_around()
        self.players: dict[str, Sighting] = {}
        self._close: set[str] = set()
        self._object_names = {o.id: o.description or o.id for o in room.scene.objects}
        self._places = {p.id: p for p in room.scene.places}
        self._hidden: dict[str, tuple[float, float]] = {}
        """Where the bot hid objects itself."""

    def look_around(self) -> None:
        """Bots live here: they saw where every object lay just before the round. Call it when
        the objects are back in place; it tells them nothing about what players do later."""
        self.objects = {o.id: Sighting(_flat(o.position)) for o in self._room.objects.values()}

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

        for obj in self._room.objects.values():
            holder = self._room.players.get(obj.held_by) if obj.held_by else None
            where = _flat(holder.position if holder else obj.position)
            seen = self.objects[obj.id]
            was_visible, held_before = seen.visible, seen.held_by
            seen.visible = self._sees(where)
            if not seen.visible:
                continue
            seen.position, seen.held_by = where, obj.held_by
            if (
                was_visible
                and held_before != obj.held_by
                and self._bot.id
                not in (
                    held_before,
                    obj.held_by,
                )
            ):
                noticed.append(self._notice_object(obj.id, held_before, obj.held_by))
        return noticed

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
        """The bot just put an object down in its quiet spot."""
        where = _flat(self._room.objects[object_id].position)
        self._hidden[object_id] = where
        self.objects[object_id] = Sighting(where, visible=True)

    # ------------------------------------------------------------------ lookups

    @property
    def places(self) -> Iterable[str]:
        """Ids of the places."""
        return self._places.keys()

    def _sees(self, point: tuple[float, float]) -> bool:
        me = _flat(self._bot.position)
        return math.dist(me, point) <= SIGHT_M and self._room.scene.sees(*me, *point)

    def distance(self, point: tuple[float, float]) -> float:
        return math.dist(_flat(self._bot.position), point)

    def humans_within(self, metres: float) -> bool:
        return any(
            p.kind == "human" and self.distance(_flat(p.position)) <= metres
            for p in self._room.players.values()
        )

    def name_of(self, entity_id: str) -> str:
        """Display name of a player, object or place."""
        if player := self._room.players.get(entity_id):
            return player.name
        if place := self._places.get(entity_id):
            return place.description or place.id
        return self._object_names.get(entity_id, "someone")

    def resolve(self, reference: str, among: Mapping[str, object] | None = None) -> str | None:
        """The id behind what the model wrote: an id, or an unambiguous name.

        ``among`` narrows it down to players or objects. Players can pick the name of an object
        or a place, so a name that fits several things means none of them.
        """
        ids = [*(among if among is not None else [*self.players, *self.objects, *self._places])]
        if reference in ids:
            return reference
        wanted = reference.strip().casefold()
        matches = [i for i in ids if self.name_of(i).casefold() == wanted]
        return matches[0] if len(matches) == 1 else None

    def where(self, target_id: str) -> tuple[float, float] | None:
        """Where the bot believes something is; ``None`` when it has no idea."""
        if place := self._places.get(target_id):
            return _flat(place.position)
        sighting = self.players.get(target_id) or self.objects.get(target_id)
        return sighting.position if sighting else None

    # ------------------------------------------------------------------ description

    def describe(self) -> str:
        """The surroundings as text for the model, with the ids its tools accept."""
        me = _flat(self._bot.position)
        carried = self._room.held_object(self._bot.id)
        lines = [
            f"You are {self._landmark(me)}. You carry "
            + (f"{self._object_names[carried.id]} ({carried.id})." if carried else "nothing."),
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
                if object_id in self._hidden and seen.position == self._hidden[object_id]:
                    where += ", where you hid it"
            lines.append(f"- {self._object_names[object_id]} ({object_id}): {where}")
        lines += ["", "Places:"]
        for place_id, place in self._places.items():
            away = self.distance(_flat(place.position))
            lines.append(
                f"- {place.description or place_id} ({place_id})"
                + (f": {away:.0f} m away" if away <= SIGHT_M else "")
            )
        return "\n".join(lines)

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


def _flat(position: tuple[float, float, float]) -> tuple[float, float]:
    return position[0], position[2]
