"""Optional voice: who hears bots, who may talk, and what happens when the provider fails."""

import asyncio
import base64
import json
import random
import struct
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Sequence
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.testclient import WebSocketTestSession
from websockets.asyncio.server import ServerConnection, serve

from bol.bots.casting import invent_cast
from bol.config import LLMSettings, Settings, VoiceSettings
from bol.game.room import Room
from bol.game.settings import GameSettings, RoomTheme
from bol.llm.scheduler import LLMScheduler
from bol.main import create_app
from bol.net.protocol import CaptionMsg, ChatMsg, WelcomeMsg
from bol.voice.budget import MAX_PARALLEL, TalkBudget
from bol.voice.client import (
    FloatSamples,
    MistralSynthesizer,
    MistralTranscriber,
    Voice,
    VoiceError,
    VoiceRefusedError,
)
from bol.voice.speech import KEEP_S, CastVoices, Speech, SpeechService
from bol.voice.talk import BYTES_PER_S, MAX_TALK_S, Talk

from .conftest import FakeClock, FakeOutbox
from .test_bots import ScriptedLLM, Stage, call
from .test_casting import SECRETS, cast_call, character

ANNA = Voice("anna", frozenset({"en"}), "female")
BERT = Voice("bert", frozenset({"en"}), "male")
CHLOE = Voice("chloe", frozenset({"fr"}), "female")


class FakeSynthesizer:
    def __init__(self) -> None:
        self.spoken: list[tuple[str, str]] = []
        self.known = [ANNA, BERT, CHLOE]
        self.error: VoiceError | None = None
        self.asked_voices = 0
        self.refused: set[str] = set()
        self.hold: asyncio.Event | None = None

    async def voices(self) -> list[Voice]:
        self.asked_voices += 1
        if self.error is not None:
            raise self.error
        return self.known

    async def speak(self, text: str, voice: Voice) -> AsyncGenerator[bytes]:
        self.spoken.append((text, voice.id))
        if voice.id in self.refused:
            raise VoiceRefusedError("not available for this model")
        yield b"\x01\x00"
        if self.hold is not None:
            await self.hold.wait()
        yield b"\x02\x00"

    async def aclose(self) -> None: ...


class FakeTranscriber:
    def __init__(self, text: str = "Where is the lamp?") -> None:
        self.text = text
        self.error: VoiceError | None = None
        self.heard = b""
        self.words: Sequence[str] = ()
        self.hold: asyncio.Event | None = None
        self.answers: list[asyncio.Future[str]] = []
        """When set, each call takes the next one as its answer."""

    async def transcribe(
        self,
        audio: AsyncIterator[bytes],
        language: str,
        words: Sequence[str],
        on_text: Callable[[str], None],
    ) -> str:
        self.words = words
        answer = self.answers.pop(0) if self.answers else None
        async for chunk in audio:
            self.heard += chunk
            on_text("Where")
        if self.hold is not None:
            await self.hold.wait()
        if answer is not None:
            return await answer
        if self.error is not None:
            raise self.error
        return self.text


async def settle() -> None:
    for _ in range(30):
        await asyncio.sleep(0)


async def read(speech: Speech | None) -> bytes:
    assert speech is not None
    return b"".join([chunk async for chunk in speech.stream()])


# ---------------------------------------------------------------------- hearing bots


class VoiceStage(Stage):
    def __init__(self, bots: int = 1, pace: float = 1.0) -> None:
        super().__init__(bots, pace=pace)
        self.synthesizer = FakeSynthesizer()
        self.speech = SpeechService(self.synthesizer, self.clock)
        assert self.room.bots is not None
        self.room.bots._service.speech = self.speech  # pyright: ignore
        self.room.can_listen = True

    async def bot_says(self, text: str) -> ChatMsg:
        self.put(self.bot, 2.5, 1.5)
        self.llm.will(call("say", text=text, to="Ana"))
        self.room.say(self.ana.id, "Hello?")
        await self.run(5, until=lambda: bool(self.said()))
        return next(m for m in self.out.of_type(ChatMsg) if m.speaker_id == self.bot.id)


async def test_nobody_pays_for_speech_that_nobody_asked_to_hear() -> None:
    s = VoiceStage()
    await s.start()
    msg = await s.bot_says("Good evening.")
    assert msg.speech_id is None
    assert s.synthesizer.spoken == [] and s.synthesizer.asked_voices == 0


async def test_only_who_listens_gets_the_speech() -> None:
    s = VoiceStage()
    ben_out = FakeOutbox()
    ben = s.room.join("Ben", ben_out)
    await s.start()
    s.put(ben, 2.5, 2.5)
    s.room.set_listening(s.ana.id, True)
    msg = await s.bot_says("Good evening.")
    assert msg.speech_id is not None
    assert [m.speech_id for m in ben_out.of_type(ChatMsg)] == [None, None]
    assert await read(s.speech.get(msg.speech_id)) == b"\x01\x00\x02\x00"
    assert [text for text, _ in s.synthesizer.spoken] == ["Good evening."]


async def test_a_listener_out_of_earshot_costs_nothing() -> None:
    s = VoiceStage()
    ben = s.room.join("Ben", FakeOutbox())
    await s.start()
    s.room.game = s.room.game.__class__(chat_radius=3)
    s.put(ben, 9.5, 9.5)
    s.room.set_listening(ben.id, True)
    await s.bot_says("Good evening.")
    assert s.synthesizer.spoken == []


async def test_text_arrives_even_when_speech_fails() -> None:
    s = VoiceStage()
    s.synthesizer.error = VoiceError("no quota")
    await s.start()
    s.room.set_listening(s.ana.id, True)
    msg = await s.bot_says("Good evening.")
    assert msg.text == "Good evening." and msg.speech_id is not None
    assert await read(s.speech.get(msg.speech_id)) == b""


async def test_bots_wait_until_a_listener_has_heard_the_line() -> None:
    line = "x" * 120
    turns: list[float] = []
    for listening in (False, True):
        s = VoiceStage(pace=0.25)
        await s.start()
        s.room.set_listening(s.ana.id, listening)
        await s.bot_says(line)
        floor = s.bots[0]._floor  # pyright: ignore[reportPrivateUsage]
        turns.append(floor._turns[s.ana.id].read_at - s.clock())  # pyright: ignore[reportPrivateUsage]
    assert turns[0] < 4
    assert turns[1] > 10  # a pace for quick readers does not make speech any faster


def test_listening_is_refused_without_voices_and_forgotten_on_another_connection(
    room: Room,
) -> None:
    ana = room.join("Ana", FakeOutbox())
    room.set_listening(ana.id, True)
    assert not ana.listening
    room.can_listen = True
    room.set_listening(ana.id, True)
    assert ana.listening
    again = FakeOutbox()
    room.join("Ana", again, ana.resume_token)
    assert again.of_type(WelcomeMsg)[0].can_listen
    assert not ana.listening


# ---------------------------------------------------------------------- speech service


async def test_a_late_listener_gets_the_whole_line_and_old_lines_go_away(
    clock: FakeClock,
) -> None:
    service = SpeechService(FakeSynthesizer(), clock)
    voices = CastVoices(service, "en", random.Random(1))
    first = voices.say("b1", "", "One.")
    await settle()
    assert await read(service.get(first)) == await read(service.get(first)) != b""
    clock.advance(KEEP_S + 1)
    assert service.get(first) is None
    await service.aclose()


async def test_the_voice_list_is_asked_for_again_after_a_failure(clock: FakeClock) -> None:
    synthesizer = FakeSynthesizer()
    synthesizer.error = VoiceError("down")
    service = SpeechService(synthesizer, clock)
    assert await service.voices() == [] == await service.voices()
    assert synthesizer.asked_voices == 1  # not on every line
    synthesizer.error = None
    clock.advance(60)
    assert await service.voices() == synthesizer.known == await service.voices()
    assert synthesizer.asked_voices == 2


async def test_bots_keep_a_voice_that_fits_and_differ_while_they_can(clock: FakeClock) -> None:
    synthesizer = FakeSynthesizer()
    voices = CastVoices(SpeechService(synthesizer, clock), "en", random.Random(1))
    for bot, gender in [("b1", "female"), ("b2", "male"), ("b3", "female"), ("b1", "female")]:
        voices.say(bot, gender, bot)
        await settle()
    # b3 would rather have an accent than sound like b1
    assert [v for _, v in synthesizer.spoken] == ["anna", "bert", "chloe", "anna"]


async def test_a_voice_that_is_refused_is_replaced_and_never_tried_again(
    clock: FakeClock,
) -> None:
    synthesizer = FakeSynthesizer()
    synthesizer.refused = {"anna"}
    service = SpeechService(synthesizer, clock)
    voices = CastVoices(service, "en", random.Random(1))
    first = voices.say("b1", "female", "One.")
    await settle()
    assert await read(service.get(first)) != b""
    voices.say("b1", "female", "Two.")
    await settle()
    CastVoices(service, "en", random.Random(1)).say("b9", "female", "Three.")  # next round
    await settle()
    assert synthesizer.spoken == [
        ("One.", "anna"),
        ("One.", "chloe"),
        ("Two.", "chloe"),
        ("Three.", "chloe"),
    ]
    synthesizer.refused = {"anna", "bert", "chloe"}
    silent = voices.say("b1", "female", "Four.")
    await settle()
    assert await read(service.get(silent)) == b""


async def test_the_model_picks_a_kind_of_voice_but_a_bad_one_costs_nothing() -> None:
    llm = ScriptedLLM()
    llm.cast = cast_call(
        character(1, "Al", voice="male"), character(2, "Bo", voice="robot"), character(3, "Cy")
    )
    cast = await invent_cast(
        LLMScheduler(llm, 1, 5), SECRETS, GameSettings(), RoomTheme(), "", random.Random(1)
    )
    assert cast.invented == 3
    assert [p.voice for p in cast.personalities] == ["male", "", ""]


# ---------------------------------------------------------------------- talking


class Mic:
    def __init__(
        self, room: Room, transcriber: FakeTranscriber, budget: TalkBudget | None = None
    ) -> None:
        self.room, self.out = room, FakeOutbox()
        self.player = room.join("Ana", self.out)
        self.talk = Talk(room, self.player, transcriber, budget or TalkBudget(600, room.clock))

    def speak(self, seconds: float) -> None:
        for _ in range(round(seconds * 10)):
            self.room.clock.advance(0.1)  # pyright: ignore
            self.talk.feed(b"\x01\x00" * (BYTES_PER_S // 20))

    @property
    def captions(self) -> list[tuple[int, str]]:
        captions = [(m.talk_id, m.state) for m in self.out.of_type(CaptionMsg)]
        return list(dict.fromkeys(captions))

    @property
    def said(self) -> list[str]:
        return [m.text for m in self.out.of_type(ChatMsg)]


async def test_speech_becomes_a_chat_message_and_bots_wait_meanwhile(
    room: Room, clock: FakeClock
) -> None:
    transcriber = FakeTranscriber("Where is\nthe lamp?")
    mic = Mic(room, transcriber)
    ben = FakeOutbox()
    room.join("Ben", ben)
    mic.talk.start(7)
    mic.speak(1)
    await settle()
    assert mic.player.typing_until > clock()
    assert mic.captions == [(7, "live")] and mic.said == []
    mic.talk.stop()
    await settle()
    assert mic.captions == [(7, "live"), (7, "said")]
    assert mic.said == [m.text for m in ben.of_type(ChatMsg)] == ["Where is the lamp?"]
    assert ben.of_type(CaptionMsg) == []
    assert mic.player.typing_until <= clock()
    assert len(transcriber.heard) == BYTES_PER_S
    assert transcriber.words == ["Ben"]


async def test_a_key_pressed_by_mistake_says_nothing(room: Room, clock: FakeClock) -> None:
    mic = Mic(room, FakeTranscriber())
    mic.talk.start(1)
    mic.speak(0.1)
    mic.talk.stop()
    await settle()
    assert mic.captions[-1] == (1, "nothing") and mic.said == []
    assert mic.player.typing_until <= clock()


async def test_failure_and_silence_are_told_and_the_next_try_works(room: Room) -> None:
    transcriber = FakeTranscriber("")
    mic = Mic(room, transcriber)
    mic.talk.start(1)
    mic.speak(1)
    mic.talk.stop()
    await settle()
    transcriber.error = VoiceError("no quota")
    mic.talk.start(2)
    mic.speak(1)
    mic.talk.stop()
    await settle()
    transcriber.error, transcriber.text = None, "Hello."
    mic.talk.start(3)
    mic.speak(1)
    mic.talk.stop()
    await settle()
    ends = [c for c in mic.captions if c[1] != "live"]
    assert ends == [(1, "nothing"), (2, "failed"), (3, "said")]
    assert mic.said == ["Hello."]


async def test_audio_is_bounded_in_length_and_in_speed(room: Room) -> None:
    transcriber = FakeTranscriber()
    mic = Mic(room, transcriber)
    mic.talk.feed(b"\x01\x00" * 100)  # before any start: ignored
    mic.talk.start(1)
    for _ in range(100):  # 10 s of audio at once
        mic.talk.feed(b"\x01\x00" * (BYTES_PER_S // 20))
    await settle()
    assert len(transcriber.heard) <= 2 * BYTES_PER_S
    mic.speak(MAX_TALK_S + 5)
    await settle()
    assert len(transcriber.heard) <= (MAX_TALK_S + 0.1) * BYTES_PER_S
    assert mic.said == ["Where is the lamp?"]  # what they said so far


async def test_talking_again_before_the_last_words_are_ready_keeps_both(room: Room) -> None:
    transcriber = FakeTranscriber()
    transcriber.hold = asyncio.Event()
    mic = Mic(room, transcriber)
    for talk_id in (1, 2, 3):
        mic.talk.start(talk_id)
        mic.speak(1)
        mic.talk.stop()
        await settle()
    assert mic.captions[-1] == (3, "failed")  # two at once is enough
    transcriber.hold.set()
    await settle()
    assert len(mic.said) == 2


def _answers(transcriber: FakeTranscriber, count: int) -> list[asyncio.Future[str]]:
    futures = [asyncio.get_running_loop().create_future() for _ in range(count)]
    transcriber.answers = list(futures)
    return futures


async def test_sentences_are_sent_in_the_order_they_were_said(room: Room) -> None:
    transcriber = FakeTranscriber()
    first, second = _answers(transcriber, 2)
    mic = Mic(room, transcriber)
    for talk_id in (1, 2):
        mic.talk.start(talk_id)
        mic.speak(1)
        mic.talk.stop()
        await settle()
    second.set_result("Second.")
    await settle()
    assert mic.said == []
    first.set_result("First.")
    await settle()
    assert mic.said == ["First.", "Second."]


@pytest.mark.parametrize("result", ["First.", "", None])
async def test_bots_wait_for_what_is_said_now_when_the_last_sentence_ends(
    room: Room, clock: FakeClock, result: str | None
) -> None:
    transcriber = FakeTranscriber()
    first, second = _answers(transcriber, 2)
    mic = Mic(room, transcriber)
    mic.talk.start(1)
    mic.speak(1)
    mic.talk.start(2)
    mic.speak(1)
    await settle()
    if result is None:
        first.set_exception(VoiceError("down"))
    else:
        first.set_result(result)
    await settle()
    assert mic.player.typing_until > clock()
    mic.talk.stop()
    second.set_result("Second.")
    await settle()
    assert mic.said[-1] == "Second."
    assert mic.player.typing_until <= clock()


async def test_keys_pressed_by_mistake_do_not_use_up_the_microphone(room: Room) -> None:
    mic = Mic(room, FakeTranscriber())
    for talk_id in range(MAX_PARALLEL + 1):  # at once: their tasks never get to run
        mic.talk.start(talk_id)
        mic.talk.stop()
    mic.talk.start(99)
    mic.speak(1)
    mic.talk.stop()
    await settle()
    assert mic.said == ["Where is the lamp?"]


async def test_tiny_frames_do_not_pile_up(room: Room) -> None:
    pieces: list[int] = []

    class Counting(FakeTranscriber):
        async def transcribe(
            self,
            audio: AsyncIterator[bytes],
            language: str,
            words: Sequence[str],
            on_text: Callable[[str], None],
        ) -> str:
            pieces.extend([len(chunk) async for chunk in audio])
            return "Hello."

    mic = Mic(room, Counting())
    mic.talk.start(1)
    for _ in range(1000):
        mic.talk.feed(b"")
        mic.talk.feed(b"\x01")
    await settle()
    assert pieces == []
    for n in range(BYTES_PER_S // 2):
        mic.talk.feed(b"\x01\x00")
        if n % 50 == 0:
            await asyncio.sleep(0)
    mic.talk.stop()
    await settle()
    assert sum(pieces) == BYTES_PER_S
    assert len(pieces) <= 21


async def test_talking_is_limited_for_a_room_and_for_all_together(clock: FakeClock) -> None:
    def new_room(name: str) -> Room:
        room = Stage().room
        room.id, room.clock = name, clock
        return room

    budget = TalkBudget(minutes_per_hour=4, clock=clock)  # a minute at once, half for one room
    transcriber = FakeTranscriber()

    async def sentences(room: Room) -> int:
        mic = Mic(room, transcriber, budget)
        for talk_id in range(20):
            mic.talk.start(talk_id)
            mic.speak(4)
            mic.talk.stop()
            await settle()
            if mic.captions[-1] == (talk_id, "failed"):
                return talk_id
        raise AssertionError("no limit")

    rooms = [new_room(name) for name in "abc"]
    said = [await sentences(room) for room in rooms]
    assert said[0] in (6, 7, 8)
    assert said[1] in (6, 7, 8), "one room does not use up what others need"
    assert said[2] <= 3, "but opening rooms does not add to the whole"
    clock.advance(1800)
    assert await sentences(new_room("a")) >= 6


async def test_only_so_many_can_be_written_down_at_once(room: Room) -> None:
    budget = TalkBudget(600, room.clock)
    assert all(budget.open(room.id) for _ in range(MAX_PARALLEL))
    assert not budget.open(room.id)
    budget.close()
    assert budget.open(room.id)


async def test_leaving_in_the_middle_gives_the_slot_back(room: Room) -> None:
    budget = TalkBudget(600, room.clock)
    mic = Mic(room, FakeTranscriber(), budget)
    mic.talk.start(1)
    mic.talk.close()  # before its task has run at all
    await settle()
    assert all(budget.open(room.id) for _ in range(MAX_PARALLEL))


async def test_who_left_says_nothing(room: Room) -> None:
    transcriber = FakeTranscriber()
    transcriber.hold = asyncio.Event()
    mic = Mic(room, transcriber)
    mic.talk.start(1)
    mic.speak(1)
    mic.talk.stop()
    await settle()
    room.leave(mic.player.id, mic.out)
    transcriber.hold.set()
    await settle()
    assert mic.said == []
    mic.talk.close()


# ---------------------------------------------------------------------- over the network


def _until(ws: WebSocketTestSession, type_: str) -> dict[str, Any]:
    for _ in range(400):
        msg = ws.receive_json()
        if msg["type"] == type_ and msg.get("state") != "live":
            return msg
    raise AssertionError(f"no {type_}")


def test_talking_over_the_websocket(settings: Settings) -> None:
    with TestClient(create_app(settings, transcriber=FakeTranscriber())) as client:
        room_id = client.post("/api/rooms").json()["room_id"]
        with client.websocket_connect(f"/ws/rooms/{room_id}") as ws:
            ws.send_json({"type": "join", "name": "Ana"})
            welcome = _until(ws, "welcome")
            assert (welcome["can_talk"], welcome["can_listen"]) == (True, False)
            ws.send_json({"type": "talk", "action": "start", "talk_id": 1})
            for _ in range(5):
                ws.send_bytes(b"\x01\x00" * 1600)
            ws.send_json({"type": "talk", "action": "stop", "talk_id": 1})
            assert _until(ws, "caption")["state"] == "said"
            assert _until(ws, "chat")["text"] == "Where is the lamp?"


def test_without_a_key_everything_works_in_text(client: TestClient) -> None:
    room_id = client.post("/api/rooms").json()["room_id"]
    with client.websocket_connect(f"/ws/rooms/{room_id}") as ws:
        ws.send_json({"type": "join", "name": "Ana"})
        welcome = _until(ws, "welcome")
        assert (welcome["can_talk"], welcome["can_listen"]) == (False, False)
        ws.send_bytes(b"\x00\x00")
        ws.send_json({"type": "listen", "active": True})
        ws.send_json({"type": "talk", "action": "start", "talk_id": 1})
        assert _until(ws, "caption")["state"] == "failed"
        ws.send_json({"type": "say", "text": "Hello"})
        assert _until(ws, "chat")["speech_id"] is None
    assert client.get("/api/speech/nope").status_code == 404


async def test_speech_is_served_while_it_is_spoken(settings: Settings, tmp_path: Path) -> None:
    synthesizer = FakeSynthesizer()
    synthesizer.hold = asyncio.Event()
    app = create_app(settings, ScriptedLLM(), synthesizer)
    async with app.router.lifespan_context(app):
        service: SpeechService = app.state.speech
        speech_id = CastVoices(service, "en", random.Random(1)).say("b1", "", "Hi.")
        sent: list[Any] = []

        async def receive() -> dict[str, Any]:
            await asyncio.Event().wait()  # the listener stays
            raise AssertionError

        async def send(message: Any) -> None:
            sent.append(message)

        path = f"/api/speech/{speech_id}"
        scope: dict[str, Any] = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [],
        }
        # The test client would only hand over the complete answer.
        request = asyncio.create_task(app(scope, receive, send))
        await settle()
        assert (b"cache-control", b"no-store") in sent[0]["headers"]
        assert [m["body"] for m in sent[1:]] == [b"\x01\x00"], "the first piece does not wait"
        synthesizer.hold.set()
        await request
        assert b"".join(m["body"] for m in sent[1:]) == b"\x01\x00\x02\x00"


@pytest.mark.parametrize(
    "llm_url, own, expected",
    [
        ("https://api.mistral.ai/v1", "", "llm"),
        ("https://api.mistral.ai/v1/", "own", "own"),
        ("http://localhost:11434/v1", "", ""),
        ("http://localhost:11434/v1", "own", "own"),
    ],
)
def test_the_bots_key_only_goes_to_where_it_is_from(llm_url: str, own: str, expected: str) -> None:
    settings = Settings(
        llm=LLMSettings(api_key=SecretStr("llm"), base_url=llm_url),
        voice=VoiceSettings(api_key=SecretStr(own)),
    )
    assert settings.voice_key == expected


# ---------------------------------------------------------------------- Mistral


def _mistral(handler: Callable[[httpx2.Request], httpx2.Response]) -> MistralSynthesizer:
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return MistralSynthesizer(VoiceSettings(), "key", http)


def _delta(audio: bytes) -> str:
    data = {"type": "speech.audio.delta", "audio_data": base64.b64encode(audio).decode()}
    return f"event: speech.audio.delta\ndata: {json.dumps(data)}\n\n"


DONE = 'event: speech.audio.done\ndata: {"type":"speech.audio.done","usage":{}}\n\n'


def test_float_samples_become_16_bit_wherever_they_are_cut() -> None:
    audio = struct.pack("<4f", 0.0, 0.5, -1.0, 3.0)
    samples = FloatSamples()
    out = b"".join(samples.to_int16(part) for part in (audio[:3], audio[3:9], audio[9:]))
    assert struct.unpack("<4h", out) == (0, 16384, -32767, 32767)


async def test_mistral_speaks() -> None:
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(200, text=_delta(struct.pack("<2f", 0.0, 1.0)) + DONE)

    audio = [c async for c in _mistral(handler).speak("Hello.", ANNA)]
    assert b"".join(audio) == struct.pack("<2h", 0, 32767)
    assert str(requests[0].url) == "https://api.mistral.ai/v1/audio/speech"
    assert requests[0].headers["authorization"] == "Bearer key"
    assert json.loads(requests[0].content) == {
        "model": "voxtral-mini-tts-3-0",
        "input": "Hello.",
        "voice_id": "anna",
        "response_format": "pcm",
        "stream": True,
    }


@pytest.mark.parametrize(
    "status, text",
    [(429, "slow down"), (200, _delta(b"\0" * 8)), (200, "data: {oops\n\n")],
)
async def test_mistral_speech_that_goes_wrong(status: int, text: str) -> None:
    synthesizer = _mistral(lambda _: httpx2.Response(status, text=text))
    with pytest.raises(VoiceError):
        _ = [c async for c in synthesizer.speak("Hello.", ANNA)]


@pytest.mark.parametrize(
    "status, message, refused",
    [
        (400, "The requested voice is not available for this model.", True),
        (404, "Voice not found", True),
        (400, "Input is too long", False),
        (429, "slow down", False),
    ],
)
async def test_mistral_refuses_a_voice(status: int, message: str, refused: bool) -> None:
    answer = httpx2.Response(status, json={"object": "error", "message": message, "code": "3051"})
    with pytest.raises(VoiceError) as e:
        _ = [c async for c in _mistral(lambda _: answer).speak("Hello.", ANNA)]
    assert isinstance(e.value, VoiceRefusedError) is refused


async def test_mistral_voices_come_in_pages_and_without_their_moods() -> None:
    def entry(id_: str, slug: str | None, language: str) -> dict[str, Any]:
        return {"id": id_, "slug": slug, "languages": [language], "gender": "female"}

    pages: dict[str | None, dict[str, Any]] = {
        None: {"data": [entry("1", None, "nl-BE")], "next_page_token": "p2"},
        "p2": {
            "data": [entry("2", "gb_jane_neutral", "en_gb"), entry("3", "gb_jane_sad", "en_gb")],
            "next_page_token": None,
        },
    }

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/v2/audio/voices"
        return httpx2.Response(200, json=pages[request.url.params.get("page_token")])

    assert await _mistral(handler).voices() == [
        Voice("1", frozenset({"nl"}), "female"),
        Voice("2", frozenset({"en"}), "female"),
    ]
    with pytest.raises(VoiceError):
        await _mistral(lambda _: httpx2.Response(200, json={"oops": 1})).voices()


async def _chunks() -> AsyncGenerator[bytes]:
    yield b"\x01\x00"
    yield b"\x02\x00"


async def test_mistral_listens() -> None:
    got: list[dict[str, Any]] = []
    asked: list[tuple[str, str | None]] = []

    async def server(ws: ServerConnection) -> None:
        assert ws.request is not None
        asked.append((ws.request.path, ws.request.headers.get("Authorization")))
        await ws.send('{"type":"session.created","session":{}}')
        while not got or got[-1]["type"] != "input_audio.end":
            got.append(json.loads(await ws.recv()))
        for text in ("Where ", "is it?"):
            await ws.send(json.dumps({"type": "transcription.text.delta", "text": text}))
        await ws.send('{"type":"transcription.done","text":"Where is it?"}')

    texts: list[str] = []
    async with serve(server, "127.0.0.1", 0) as s:
        port = s.sockets[0].getsockname()[1]
        transcriber = MistralTranscriber(
            VoiceSettings(base_url=f"http://127.0.0.1:{port}/v1"), "key"
        )
        text = await transcriber.transcribe(_chunks(), "fr", ["Mara"], texts.append)
    assert text == "Where is it?" and texts == ["Where ", "Where is it?"]
    path = "/v1/audio/transcriptions/realtime?model=voxtral-mini-transcribe-realtime-3"
    assert asked == [(path, "Bearer key")]
    assert got[0]["session"] == {
        "audio_format": {"encoding": "pcm_s16le", "sample_rate": 16000},
        "language": "fr",
        "context_bias": ["Mara"],
    }
    assert [m["type"] for m in got[1:]] == [
        "input_audio.append",
        "input_audio.append",
        "input_audio.flush",
        "input_audio.end",
    ]


@pytest.mark.parametrize("answer", ['{"type":"error","error":{"code":1}}', "not json", None])
async def test_mistral_listening_that_goes_wrong(answer: str | None) -> None:
    async def server(ws: ServerConnection) -> None:
        if answer is not None:
            await ws.send(answer)

    async with serve(server, "127.0.0.1", 0) as s:
        port = s.sockets[0].getsockname()[1]
        transcriber = MistralTranscriber(
            VoiceSettings(base_url=f"http://127.0.0.1:{port}/v1"), "key"
        )
        with pytest.raises(VoiceError):
            await transcriber.transcribe(_chunks(), "en", [], lambda _: None)
    with pytest.raises(VoiceError):  # nobody there any more
        await transcriber.transcribe(_chunks(), "en", [], lambda _: None)


async def test_mistral_may_be_silent_while_somebody_pauses_but_not_for_ever() -> None:
    async def server(ws: ServerConnection) -> None:
        async for _ in ws:
            pass  # and never an answer

    paused = asyncio.Event()

    async def audio() -> AsyncGenerator[bytes]:
        yield b"\x01\x00"
        await asyncio.sleep(0.4)  # longer than the timeout
        paused.set()
        yield b"\x01\x00"

    async with serve(server, "127.0.0.1", 0) as s:
        port = s.sockets[0].getsockname()[1]
        transcriber = MistralTranscriber(
            VoiceSettings(base_url=f"http://127.0.0.1:{port}/v1", timeout_s=0.2), "key"
        )
        async with asyncio.timeout(5):
            with pytest.raises(VoiceError, match="TimeoutError"):
                await transcriber.transcribe(audio(), "en", [], lambda _: None)
    assert paused.is_set()
