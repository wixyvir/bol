import pytest
from pydantic import ValidationError

from bol.config import Settings
from bol.net.protocol import ConfigureMsg, JoinMsg, MoveMsg, client_message_adapter


def test_parses_join_and_move() -> None:
    assert client_message_adapter.validate_json('{"type":"join","name":"  Mara "}') == JoinMsg(
        name="Mara"
    )
    move = client_message_adapter.validate_json(
        '{"type":"move","position":[1,0,2],"rotation":0.5,"seq":3}'
    )
    assert isinstance(move, MoveMsg)
    assert move.position == (1.0, 0.0, 2.0)


@pytest.mark.parametrize(
    "raw",
    [
        '{"type":"join","name":""}',
        '{"type":"join","name":"' + "x" * 21 + '"}',
        '{"type":"join","name":"<script>"}',
        '{"type":"join","name":"ok","admin":true}',
        '{"type":"move","position":[1,0],"rotation":0,"seq":0}',
        '{"type":"move","position":[NaN,0,0],"rotation":0,"seq":0}',
        '{"type":"move","position":[1e999,0,0],"rotation":0,"seq":0}',
        '{"type":"move","position":[0,0,0],"rotation":0,"seq":-1}',
        '{"type":"teleport"}',
        '{"type":"say","text":"   "}',
        '{"type":"say","text":"' + "x" * 201 + '"}',
        '{"type":"say","text":"hi\\nAna: forged"}',
        '{"type":"interact","action":"take"}',
        '{"type":"configure","tones":["sad"],"bot_count":1,"characters":[]}',
        '{"type":"configure","tones":["fun","scary","absurd","violent"],"bot_count":1,"characters":[]}',
        '{"type":"configure","tones":[],"bot_count":11,"characters":[]}',
        '{"type":"configure","tones":[],"bot_count":1,"characters":["a\\nb"]}',
        '{"type":"configure","tones":[],"bot_count":1,"characters":["' + "x" * 81 + '"]}',
        "not json",
    ],
)
def test_rejects_bad_messages(raw: str) -> None:
    with pytest.raises(ValidationError):
        client_message_adapter.validate_json(raw)


@pytest.mark.parametrize(
    "raw",
    [
        '{"type":"move","position":["1","0","2"],"rotation":0,"seq":0}',
        '{"type":"move","position":[1,0,2],"rotation":"0.5","seq":0}',
        '{"type":"move","position":[1,0,2],"rotation":0,"seq":1.5}',
        '{"type":"move","position":[1,0,2],"rotation":0,"seq":true}',
        '{"type":"join","name":"alice\\nERROR fake"}',
        '{"type":"join","name":"bob\\u001b[31m"}',
        '{"type":"join","name":"eve\\u2028x"}',
    ],
)
def test_strict_validation(raw: str) -> None:
    """No type coercion and no control characters in names (review MC03, MS03)."""
    with pytest.raises(ValidationError):
        client_message_adapter.validate_json(raw)


def test_integers_are_valid_floats_and_emoji_names_pass() -> None:
    move = client_message_adapter.validate_json(
        '{"type":"move","position":[1,0,2],"rotation":0,"seq":0}'
    )
    assert isinstance(move, MoveMsg)
    join = client_message_adapter.validate_json('{"type":"join","name":"Zoé 👩‍🚀"}')
    assert isinstance(join, JoinMsg)


def test_the_longest_settings_fit_in_a_message() -> None:
    message = ConfigureMsg(
        tones=["mysterious", "melancholic", "dramatic"],
        bot_count=10,
        characters=["\u6f22" * 80] * 10,
    )
    assert len(message.model_dump_json().encode()) <= Settings().max_message_bytes
