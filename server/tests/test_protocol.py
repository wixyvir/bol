import pytest
from pydantic import ValidationError

from bol.net.protocol import JoinMsg, MoveMsg, client_message_adapter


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
        "not json",
    ],
)
def test_rejects_bad_messages(raw: str) -> None:
    with pytest.raises(ValidationError):
        client_message_adapter.validate_json(raw)
