from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from bol.config import Settings
from bol.game.manager import RoomManager
from bol.main import create_app


def _create_room(client: TestClient) -> str:
    resp = client.post("/api/rooms")
    assert resp.status_code == 201
    body = resp.json()
    assert body["path"] == f"/r/{body['room_id']}"
    return body["room_id"]


def _next(ws: WebSocketTestSession, type_: str) -> dict[str, Any]:
    """Read messages until one of the given type arrives (snapshots stream continuously)."""
    for _ in range(200):
        msg = ws.receive_json()
        if msg["type"] == type_:
            return msg
    raise AssertionError(f"no {type_} message received")


def test_healthz(client: TestClient) -> None:
    assert client.get("/healthz").json()["status"] == "ok"


def test_room_lookup(client: TestClient) -> None:
    room_id = _create_room(client)
    assert client.get(f"/api/rooms/{room_id}").json() == {
        "room_id": room_id,
        "humans": 0,
        "max_humans": 2,
        "round_state": "lobby",
        "language": "en",
        "context": "",
    }
    assert client.get("/api/rooms/nope0").status_code == 404


def test_a_room_has_a_language_and_a_context(client: TestClient) -> None:
    new = {"language": "fr", "context": "  Un village de pêcheurs,\naprès la tempête. "}
    created = client.post("/api/rooms", json=new)
    assert created.status_code == 201
    path = f"/api/rooms/{created.json()['room_id']}"
    context = "Un village de pêcheurs, après la tempête."
    assert client.get(path).json()["language"] == "fr"
    assert client.get(path).json()["context"] == context
    with client.websocket_connect(f"/ws/rooms/{created.json()['room_id']}") as ws:
        ws.send_json({"type": "join", "name": "Ana"})
        settings = _next(ws, "settings")
        assert (settings["language"], settings["context"]) == ("fr", context)
        ws.send_json({"type": "configure", "tones": ["fun"], "bot_count": 4, "characters": []})
        settings = _next(ws, "settings")
        assert (settings["tones"], settings["bot_count"], settings["max_bots"]) == (["fun"], 0, 0)


@pytest.mark.parametrize(
    "new", [{"language": "xx"}, {"context": "x" * 501}, {"context": "a\u001bb"}, {"tone": "fun"}]
)
def test_bad_room_settings_are_refused(client: TestClient, new: dict[str, str]) -> None:
    assert client.post("/api/rooms", json=new).status_code == 422


def test_anyone_can_create_a_room_without_a_server_password(client: TestClient) -> None:
    assert client.get("/api/config").json() == {"needs_password": False}
    assert client.post("/api/rooms", json={"password": "whatever"}).status_code == 201


def test_the_server_password_guards_creating_rooms_only(settings: Settings) -> None:
    locked = settings.model_copy(update={"room_password": SecretStr("sésame")})
    with TestClient(create_app(locked)) as client:
        assert client.get("/api/config").json() == {"needs_password": True}
        assert client.post("/api/rooms").status_code == 403
        for wrong in ("", "sesame", "sésame ", "SÉSAME"):
            assert client.post("/api/rooms", json={"password": wrong}).status_code == 403
        surrogate = b'{"password": "\\ud800"}'  # valid JSON, but not text that can be encoded
        assert client.post("/api/rooms", content=surrogate).status_code == 422
        assert client.get("/healthz").json()["rooms"] == 0

        created = client.post("/api/rooms", json={"language": "fr", "password": "sésame"})
        assert created.status_code == 201
        room_id = created.json()["room_id"]
        assert "password" not in client.get(f"/api/rooms/{room_id}").json()
        with client.websocket_connect(f"/ws/rooms/{room_id}") as ws:  # the link is enough
            ws.send_json({"type": "join", "name": "Ana"})
            assert _next(ws, "welcome")


def test_the_server_password_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOL_ROOM_PASSWORD", "sesame")
    settings = Settings()
    assert settings.room_password.get_secret_value() == "sesame"
    assert "sesame" not in repr(settings)


def test_scene_names_come_in_the_language_of_the_room(client: TestClient) -> None:
    def names(url: str) -> set[str]:
        scene = client.get(url).json()
        return {e["description"] for e in scene["objects"] + scene["places"]}

    assert "a heavy iron key" in names("/scene.json")
    assert "une lourde clé en fer" in names("/scene.json?language=fr")
    assert client.get("/scene.json?language=xx").status_code == 422


def test_scene_files_are_served(client: TestClient) -> None:
    model = client.get("/scene.glb")
    assert model.content[:4] == b"glTF"
    assert model.headers["cache-control"] == "no-cache", "or browsers show the old scene"
    assert client.get("/scene.json").json()["version"] == 2


def test_two_players_see_each_other_move(client: TestClient) -> None:
    room_id = _create_room(client)
    with (
        client.websocket_connect(f"/ws/rooms/{room_id}") as ana,
        client.websocket_connect(f"/ws/rooms/{room_id}") as ben,
    ):
        ana.send_json({"type": "join", "name": "Ana"})
        ana_id = _next(ana, "welcome")["player_id"]
        ben.send_json({"type": "join", "name": "Ben"})
        welcome = _next(ben, "welcome")
        assert [p["name"] for p in welcome["players"]] == ["Ana", "Ben"]
        assert _next(ana, "player_joined")["player"]["name"] == "Ben"

        spawn = _next(ana, "snapshot")["entities"][0]["position"]
        target = [spawn[0] + 0.2, spawn[1], spawn[2]]
        ana.send_json({"type": "move", "position": target, "rotation": 1.25, "seq": 1})

        for _ in range(100):
            snap = _next(ben, "snapshot")
            ana_state = next(e for e in snap["entities"] if e["id"] == ana_id)
            if ana_state["rotation"] == 1.25:
                assert ana_state["position"] == pytest.approx(target)
                break
        else:
            raise AssertionError("Ben never saw Ana move")

    assert client.get(f"/api/rooms/{room_id}").json()["humans"] == 0


def test_round_over_the_wire(client: TestClient) -> None:
    room_id = _create_room(client)
    with (
        client.websocket_connect(f"/ws/rooms/{room_id}") as ana,
        client.websocket_connect(f"/ws/rooms/{room_id}") as ben,
    ):
        ana.send_json({"type": "join", "name": "Ana"})
        assert _next(ana, "round")["state"] == "lobby"
        ben.send_json({"type": "join", "name": "Ben"})
        _next(ben, "welcome")
        ben.send_json({"type": "start"})
        assert _next(ben, "error")["code"] == "not_host"

        ana.send_json({"type": "start"})
        for ws in (ana, ben):
            assert _next(ws, "goal")["goal"]["completed"] is False
        assert client.get(f"/api/rooms/{room_id}").json()["round_state"] == "playing"

        ben.send_json({"type": "say", "text": "found anything?"})
        assert _next(ana, "chat")["text"] == "found anything?"
        ana.send_json({"type": "interact", "action": "take", "target_id": "obj_nope"})
        assert _next(ana, "interaction")["outcome"] == "unknown_target"
        ana.send_json({"type": "drop"})
        assert _next(ana, "snapshot")["entities"]


def test_a_newcomer_is_told_of_every_door_and_of_what_they_can_see(client: TestClient) -> None:
    room_id = _create_room(client)
    with client.websocket_connect(f"/ws/rooms/{room_id}") as ana:
        ana.send_json({"type": "join", "name": "Ana"})
        world = _next(ana, "world")
        assert {f["status"] for f in world["fixtures"]} == {
            "closed",
            "locked",
            "out",
            "flowing",
        }
        assert 0 < len(world["objects"]) < 12, "the rest is out of sight or in a container"


def test_reconnecting_replaces_the_old_connection(client: TestClient) -> None:
    room_id = _create_room(client)
    with client.websocket_connect(f"/ws/rooms/{room_id}") as old:
        old.send_json({"type": "join", "name": "Ana"})
        first = _next(old, "welcome")
        with client.websocket_connect(f"/ws/rooms/{room_id}") as new:
            token = first["resume_token"]
            new.send_json({"type": "join", "name": "Ana", "resume_token": token})
            again = _next(new, "welcome")
            assert again["player_id"] == first["player_id"]
            assert [p["name"] for p in again["players"]] == ["Ana"]
            assert _closed_with(old) == 4410
            old.close()
            _next(new, "snapshot")
            assert client.get(f"/api/rooms/{room_id}").json()["humans"] == 1


def test_unknown_room_is_rejected(client: TestClient) -> None:
    with client.websocket_connect("/ws/rooms/doesnotexist") as ws:
        assert ws.receive_json()["code"] == "room_not_found"
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4404


def test_first_message_must_be_join(client: TestClient) -> None:
    room_id = _create_room(client)
    with client.websocket_connect(f"/ws/rooms/{room_id}") as ws:
        ws.send_json({"type": "move", "position": [0, 0, 0], "rotation": 0, "seq": 0})
        assert ws.receive_json()["code"] == "not_joined"


def test_bad_message_after_join_keeps_connection(client: TestClient) -> None:
    room_id = _create_room(client)
    with client.websocket_connect(f"/ws/rooms/{room_id}") as ws:
        ws.send_json({"type": "join", "name": "Ana"})
        _next(ws, "welcome")
        ws.send_text('{"type":"move"}')
        assert _next(ws, "error")["code"] == "bad_message"
        assert _next(ws, "snapshot")


def test_full_room_is_rejected(client: TestClient) -> None:
    room_id = _create_room(client)  # max_humans=2 in the test settings
    with (
        client.websocket_connect(f"/ws/rooms/{room_id}") as a,
        client.websocket_connect(f"/ws/rooms/{room_id}") as b,
        client.websocket_connect(f"/ws/rooms/{room_id}") as c,
    ):
        for i, ws in enumerate((a, b)):
            ws.send_json({"type": "join", "name": f"p{i}"})
            _next(ws, "welcome")
        c.send_json({"type": "join", "name": "late"})
        assert _next(c, "error")["code"] == "room_full"


def _closed_with(ws: WebSocketTestSession) -> int:
    with pytest.raises(WebSocketDisconnect) as exc:
        for _ in range(200):
            ws.receive_json()
    return exc.value.code


def test_join_timeout_closes_the_connection(settings: Settings) -> None:
    with TestClient(create_app(settings.model_copy(update={"join_timeout_s": 0.2}))) as client:
        room_id = _create_room(client)
        with client.websocket_connect(f"/ws/rooms/{room_id}") as ws:
            assert ws.receive_json()["code"] == "not_joined"
            assert _closed_with(ws) == 4400
        assert client.get(f"/api/rooms/{room_id}").json()["humans"] == 0


def test_oversized_frame_is_measured_in_bytes(client: TestClient) -> None:
    """1,500 characters of 3-byte UTF-8 is 4,500 bytes, over the 4,096 byte limit (MS01)."""
    room_id = _create_room(client)
    with client.websocket_connect(f"/ws/rooms/{room_id}") as ws:
        ws.send_text('{"type":"join","name":"' + "€" * 1500 + '"}')
        assert ws.receive_json()["code"] == "bad_message"
        assert _closed_with(ws) == 4400
    assert client.get(f"/api/rooms/{room_id}").json()["humans"] == 0


def test_room_closed_while_waiting_for_join(client: TestClient) -> None:
    """A join must not land in a room the janitor removed meanwhile (MK01)."""
    room_id = _create_room(client)
    rooms = cast(RoomManager, cast(FastAPI, client.app).state.rooms)
    with client.websocket_connect(f"/ws/rooms/{room_id}") as ws:
        assert client.portal is not None
        client.portal.call(rooms.close, room_id)
        ws.send_json({"type": "join", "name": "Ana"})
        assert _next(ws, "error")["code"] == "room_not_found"
        assert _closed_with(ws) == 4404


def test_room_ids_are_long_enough_to_resist_guessing(client: TestClient) -> None:
    assert len(_create_room(client)) == 10
