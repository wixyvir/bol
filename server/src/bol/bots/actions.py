"""The tools a bot's mind can call, and their validation.

The Pydantic models are both the tool definitions sent to the model and the check on what it
sends back. Whether an action makes sense in the world is checked later, by the bot.
"""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from bol.llm.client import ToolCall

HIDING_SPOT = "hiding_spot"
"""Special ``move_to`` target: a quiet spot far from everyone the bot can see."""


class Action(BaseModel):
    # Models sometimes add fields or send "5" for 5: tolerate what is harmless.
    model_config = ConfigDict(extra="ignore", frozen=True)

    thought: str = Field(default="", description="Your private reason, in a few words. Never heard")


class Say(Action):
    """Say something out loud. Everyone nearby hears it."""

    text: str = Field(
        min_length=1, description="One or two short sentences, 200 characters at most"
    )
    to: str | None = Field(default=None, description="Id of the player you are talking to, if any")


class MoveTo(Action):
    """Walk to an object, a place or a player."""

    target_id: str = Field(
        description=f"An id from the lists, or '{HIDING_SPOT}' for a quiet spot away from everyone"
    )


class Follow(Action):
    """Follow a player around for a while."""

    player_id: str


class PickUp(Action):
    """Walk to an object lying on the ground and pick it up. You can carry one object."""

    object_id: str


class Drop(Action):
    """Put down the object you carry, right where you stand."""


class Give(Action):
    """Walk to a player and hand them the object you carry."""

    player_id: str


class Wait(Action):
    """Stay where you are for a while."""

    seconds: float = Field(default=5, ge=0, le=30)


_TOOLS: dict[str, type[Action]] = {
    "say": Say,
    "move_to": MoveTo,
    "follow": Follow,
    "pick_up": PickUp,
    "drop": Drop,
    "give": Give,
    "wait": Wait,
}


def _definition(name: str, model: type[Action]) -> Mapping[str, Any]:
    schema = model.model_json_schema()
    description = schema.pop("description", "")
    schema.pop("title", None)
    for prop in schema["properties"].values():
        prop.pop("title", None)
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": schema},
    }


TOOL_DEFINITIONS: tuple[Mapping[str, Any], ...] = tuple(
    _definition(name, model) for name, model in _TOOLS.items()
)


class InvalidActionError(Exception):
    pass


def parse_action(call: ToolCall) -> Action:
    model = _TOOLS.get(call.name)
    if model is None:
        raise InvalidActionError(f"unknown tool {call.name!r}")
    try:
        return model.model_validate_json(call.arguments or "{}")
    except ValidationError as e:
        error = e.errors()[0]
        where = ".".join(str(p) for p in error["loc"])
        raise InvalidActionError(f"{call.name}: {where} {error['msg']}".strip()) from e
