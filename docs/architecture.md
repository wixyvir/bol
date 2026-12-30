# BOL prototype tech architecture

Dec 13, 2026 · @Cyprien

## At a glance

BOL runs as one Python server that owns every room, the game rules and all bots, with browsers rendering the scene and a Mistral endpoint doing the bots' thinking.

```mermaid
flowchart LR
  subgraph Browser["Browser (TypeScript + Three.js)"]
    R[Renderer + GLB scene]
    U[HTML overlay: chat, goal, podium]
  end
  subgraph Server["Python server (FastAPI + asyncio, one process)"]
    WS[WebSocket handlers]
    G[Rooms, round state machine, goals, chat routing]
    B[Bots: body every tick, mind on events]
    S[LLM scheduler]
  end
  L[(Mistral, OpenAI-compatible API)]
  Browser <-- "WebSocket, JSON" --> WS
  WS --> G
  G <--> B
  B --> S
  S <--> L
```

Bots never call the LLM on a timer per tick: the body moves them every tick, and the mind asks the LLM only on events, through one scheduler that caps and prioritizes calls.

## Stack

One Python process (FastAPI, asyncio) runs rooms, game logic and bots in memory; a TypeScript + Three.js client renders the scene and talks to it over WebSockets.

| Layer | Choice | Why |
| --- | --- | --- |
| 3D client | TypeScript, Three.js, Vite | Most mature web 3D library, native glTF loader, fast dev server |
| Client UI | Plain HTML/CSS overlay (chat, goal, podium) | Enough for a prototype; React or Svelte can come later |
| Transport | WebSocket, JSON messages | Bidirectional, low latency, built into FastAPI; switch to MessagePack only if bandwidth matters |
| Game server | Python 3.12+, FastAPI, Uvicorn, asyncio | Async fits a tick loop plus many concurrent LLM calls in one process |
| Data models | Pydantic v2 | Validates every client message and every LLM output; exports JSON Schema for the client |
| LLM client | `openai` Python SDK (`AsyncOpenAI`) with `base_url` pointed at Mistral | Keeps the backend provider-agnostic: any OpenAI-compatible endpoint works |
| Pathfinding | Walkable grid + A\* (in Python) | Simple and enough for one scene; move to a navmesh later if needed |
| Scene tooling | glTF/GLB export from Forma, Python build script (`pygltflib` or `trimesh`) | Extracts objects, places and a walkable grid into a JSON scene manifest |
| Storage | None for game state; SQLite for playtest logs | Rounds are ephemeral; logs of bot thoughts and chats are key for tuning |
| Tooling | uv, ruff, pyright, pytest + pytest-asyncio | Fast installs, lint, type checks, async tests with a mocked LLM |
| Deployment | One Docker container behind Caddy (TLS) | One process holds all state, so no scaling layer is needed for 5 humans + 10 bots |

LLM settings live in environment variables (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`), never in code. Mistral supports function calling, which the bots use to choose actions ([Mistral docs](https://docs.mistral.ai/capabilities/function_calling)). The default model is Mistral 5 Flash, in public preview ([model page](https://docs.mistral.ai/models/mistral-5-flash)). It always reasons and defaults to high effort, so calls ask for low effort; it also takes `high` and `max`, but not `medium` ([model card](https://huggingface.co/mistralai/NemoChonk-Flash-422B-A24B-Preview)).

## Game server

The server is the single source of truth for who is where, who holds what, who hears whom and who has finished; clients only send intentions and render what the server says.

**Rooms**

- A room is an in-memory object keyed by a short id in the share link (`/r/{room_id}`).
- Each room runs its own asyncio task with a fixed tick of 20 Hz for simulation and bots.
- Round state machine: `LOBBY` (host sets tone tags, bot count and character ideas) → `GENERATING` (personalities and goals) → `PLAYING` (10 minute timer) → `ENDED` (podium).
- End conditions are checked every tick: 3 finishers, every human finished, or timer expired.

**Movement model (pragmatic authority)**

- Clients move their own avatar locally for instant feel and send position updates at 20 Hz.
- The server checks each update against a max speed and the walkable grid, and snaps the player back if it fails.
- The server broadcasts snapshots at 10 to 20 Hz; clients interpolate other players and bots for smooth motion.
- Everything that changes the game (pick up, drop, give, goal completion) is decided only by the server.

**Goals**

- Assigned in pure Python at round start, not by the LLM: unique targets per human, plus a matching counter-goal for one or more bots.
- A goal completes when the server sees a valid `interact` on the target within range.

**Proximity chat**

- The server computes recipients by distance (radius set in config) and sends each message only to those in range, so the client cannot eavesdrop.
- The same function routes bot speech and feeds what each bot hears into its perception.

**Message protocol (examples)**

| Direction | Type | Payload |
| --- | --- | --- |
| Client → server | `join` | display name |
| Client → server | `move` | position, rotation |
| Client → server | `configure` | tone tags, bot count, character ideas (host only, between rounds) |
| Client → server | `start` | none (host only) |
| Client → server | `interact` | target id |
| Client → server | `drop` | none |
| Client → server | `say` | text, optional target player id |
| Client → server | `listen` | whether the player wants to hear bots |
| Client → server | `talk` | start or stop of push-to-talk; binary audio frames in between |
| Client → server | `typing` | whether the player is writing, until a 5 s pause; an open chat box alone does not count. Repeated, expires after 6 s |
| Server → client | `snapshot` | positions of all entities, held objects |
| Server → client | `interaction` | what your `interact` did |
| Server → client | `chat` | speaker, text, addressed to, suggested replies, speech id for who listens |
| Server → client | `caption` | your own words while you talk, and what became of them |
| Server → client | `settings` | language, context, tone tags, bot count; character ideas for the host only |
| Server → client | `goal` | your private goal |
| Server → client | `round` | state, timer, finishers, podium |

All messages are Pydantic models on the server; JSON Schema exported from them generates the TypeScript types, so the protocol never drifts between client and server.

## Bot runtime

Each bot is split into a fast deterministic **body** that runs every tick without the LLM, and a slow **mind** that calls the LLM only when something worth thinking about happens.

**Body (every tick, no LLM)**

- Executes the current plan: walk to a target with A\*, follow a player, wander, face a speaker, pick up, drop, give.
- Plays filler behavior while the mind is thinking (stop, turn to the speaker, "thinking" indicator), so LLM latency reads as a natural pause.

**Mind (event-driven LLM calls)**

The mind wakes on events, in priority order:

1. A human interrupts or addresses the bot (highest priority, preempts anything else).
2. The bot hears speech nearby, or another bot addresses it.
3. The body finished its plan or failed (arrived, object gone).
4. Something goal-relevant is seen (its hidden object is picked up, a stranger approaches).
5. Idle timer: every few seconds near humans, much less often when no human is nearby.

**Each LLM call contains**

- System prompt: the personality, the counter-goal, the game rules, and how much the personality allows lying.
- Scene context: short scene description plus the ids and descriptions of nearby objects, places and players.
- Memory: a rolling log of recent observations and conversations, plus a short running summary to keep prompts small.
- Tools the model can call: `say(text, to)`, `move_to(target_id)`, `follow(player_id)`, `pick_up(object_id)`, `drop()`, `give(player_id)`, `wait(seconds)`.

Tool calls are validated with Pydantic and checked against the world (target exists, in range) before the body runs them; invalid calls are ignored and logged.

As built in milestone 3, each tool also takes an optional private `thought` (shown in the debug
overlay), and `move_to` accepts `hiding_spot`, a quiet place the server picks. A bot must put an
object down after 45 seconds, because objects cannot be taken from their holder. Chatter between
bots is remembered but only wakes the bot it is addressed to, a few times in a row at most.

After the first playtest, bots were slowed down to human speed (`bots/floor.py`): they take turns,
leave time to read and reply, and wait for a player who is typing. `say` also takes `replies`, up to
three answers the player can pick instead of typing. A line only waits for the player it is for, so
two conversations side by side do not silence each other, and an answer to a player is never dropped.

The call log of the first milestone 4 rounds led to these changes. A bot is shown its own last
lines, and a line it volunteers is dropped when it is nearly the same as one of them. When it is
spoken to, it is asked to do what it agrees to in the same answer, and then only leaves time to read
before it sets off. `hiding_spot` stays the same place while nobody is near it, a bot lies low there
for 15 seconds, and it knows which objects it hid. Memory is summed up in the room's language, beside
the bot's other thoughts (so a bot can have a summary running next to its one thought), because a
busy bot was always interrupted; a failed or empty summary is tried again after 30 seconds.

**LLM scheduler**

- One shared async client, a concurrency limit (start at about 5 parallel calls), timeouts and retry with backoff.
- At most one in-flight call per bot; a newer, higher-priority event cancels or supersedes a stale one.
- Human interruptions jump the queue so humans never wait behind bot small talk.

**Personality generation (during `GENERATING`)**

- One LLM call returns all bot personalities at once as a JSON list validated by Pydantic, which keeps them distinct from each other.
- Inputs: scene description, host tone tags, the optional pre-written base list, and the counter-goals already assigned.
- Output per bot: name, backstory, traits (including honesty), speaking style, and its counter-goal phrased in character.

As built in milestone 4 (`bots/casting.py`): goals are dealt when the host starts, characters are
written for the counter-goals, then the bots join and the timer starts. The call first writes a
shared story that every bot knows: what this place is, one concrete event that left traces, what
is at stake, what divides people. It grows
out of the room's Context, or out of random words when there is none; the scene is only its stage
and the moods its tone. Each character then gets a part in it and a tie to another one, and
both are told their side of it. The server
draws each bot's honesty, except for ideas from the host, which decide it themselves, and lists the room's earlier stories and characters as ones to avoid,
because a model left alone keeps writing the same few. A character that fails validation or has a player's name is
replaced by a hand-written one; if the whole call fails or takes over 120 s, waiting for a free slot included, the round starts with a
hand-written cast. Bots with nothing to guard get an aim of their own, such as gossiping or bringing
people together. Goals dealt during the wait, to someone who joins or whose target leaves, are not
guarded by any bot, as when someone joins mid-round: starting over would let every arrival delay
the round.

With more than 4 bots, each one takes initiatives less often in proportion, only the two nearest
bots consider a line said to nobody in particular, and bots leave players alone who are already
talking to another bot. In simulation, 10 bots ask the model about 22 times a minute, half as often
as before, and answers to players are not slowed down.

The model reasons before it writes the cast, sometimes at length, and reasoning counts towards the
token limit. That limit is therefore far above what a cast needs, and the timeout bounds the wait. An
answer that still runs out is logged as cut short.

## Client and scene pipeline

The scene is built once in Forma, exported as GLB, and a build script turns it into a JSON manifest that both the client and the server read, so ids and positions always match.

**Scene pipeline**

1. Model the scene in Forma and export it as glTF/GLB.
2. Name nodes by convention: `obj_*` for interactable objects, `place_*` for goal places (an invisible marker volume), `spawn_*` for spawn points, `walk_*` for walkable floor meshes.
3. Store descriptions as custom properties on nodes (glTF "extras"), e.g. `description: "a dented brass lantern"`.
4. A Python script reads the GLB and writes `scene.json`: entity ids, types, positions, descriptions, plus a walkable grid rasterized from the `walk_*` meshes.
5. The scene description for the LLM lives next to it in `scene.md`, written by hand.

**Client**

- Loads the GLB with Three.js `GLTFLoader` and maps `obj_*` nodes to live entities driven by server snapshots.
- Third-person camera, WASD movement, and one interact key that targets the nearest entity in range.
- HTML overlay for the private goal card, round timer, proximity chat log, speech bubbles above heads (kept on screen and apart; at the edge, with a name, for a speaker out of view), a bot tag on name plates, and the end podium.
- A debug overlay (dev only) that shows each bot's current plan and last LLM reasoning, which is the fastest way to tune personalities.

## Room settings and voice

Language and Context are chosen when the room is created; voice (milestone 5) adds two streaming paths through the game server, which keeps the Mistral API key off the browser.

**Room settings**

- `language` (ISO code) and `context` (free text, capped at a few hundred characters) are part of the room, set by `POST /api/rooms` and fixed after that.
- Both go into the personality generation call and every bot system prompt; `context` is sent to clients for the join screen and HUD.
- The language list is the intersection of what realtime speech-to-text and text-to-speech support. Start with English, French, German, Spanish, Italian, Portuguese and Dutch, and check the realtime STT language list before adding more.

As built in milestone 4: goals and object names use the room's language too, from hand-written
translations in `assets/names.json` that the server applies to the scene manifest. The rest of the
interface is in English.

**Human voice in (speech-to-text)**

1. Push-to-talk in the client captures the mic (`getUserMedia` + an AudioWorklet) and sends 16 kHz 16-bit mono PCM as binary frames on the existing game WebSocket.
2. The server opens a Mistral realtime transcription WebSocket for that speaker (`voxtral-mini-transcribe-realtime-3`), forwards the audio and streams text deltas back to the speaker as a live caption.
3. On release the server ends the session; the final transcript becomes a normal `say` message, so proximity, interrupts and bot perception work exactly as for typed text.

**Bot voice out (text-to-speech)**

1. When the mind calls `say`, the text goes to chat at once, and the server requests speech with `stream: true` and `response_format: pcm` (time to first audio is about 0.8 s for PCM versus about 3 s for MP3).
2. Audio chunks arrive as server-sent events and are forwarded only to clients in hearing range, tagged with the bot id.
3. The client plays them as Three.js `PositionalAudio` on the bot’s avatar; the body plays a talking state and the bot does not start a new line until playback ends.

**Voices**

- The server loads Mistral’s preset voice list at startup; during `GENERATING` each bot gets a voice that fits its personality and the room language.
- Voice cloning is out of scope.

As built in milestone 5 (`bol/voice/`), voice is optional both ways: each player turns hearing and
talking on separately, and both start off. Other differences from the plan above:

- Bot audio does not use the game WebSocket. A `chat` message carries a speech id to those who
  listen, and the browser streams `/api/speech/{id}` over HTTP. Half a megabyte of audio would
  otherwise hold back snapshots on a slow connection.
- Speech is only requested when somebody within earshot listens, so text-only games cost nothing.
- Mistral streams 32-bit float samples at 24 kHz; the server forwards 16-bit ones, half the traffic.
- The server does not wait for playback to end. `floor.py` estimates how long a line takes to hear.
- The client plays audio with Web Audio panners at the bot's head. The listener is the avatar, not
  the camera behind it.
- The voice list loads when the first line is spoken. The casting call picks "female" or "male" for
  each character; the server then prefers a voice nobody has, then a native one. Several room
  languages have only one or two native voices, so other bots speak with an accent.
- Speech requests leave out the language, which Mistral then takes from the text: the API refused
  French when it was named, although the docs list it.
- Mistral lists voices that its model refuses (2 of 7 French ones on 2026-12-30). A bot that gets one
  is given another, and the server does not try the refused one again until it restarts.
- Anybody with the address can open a room, so transcription has a budget for the whole server
  (`VOICE_TALK_MINUTES_PER_HOUR`, 120 by default). One room can use half of it, a quarter of it can be
  used in a burst, and 20 people can talk at once. Beyond that, players are asked to type.
- Names of players and bots are given to the transcriber, because saying a name is how to call a bot.
- Limits: 20 s per talk, audio no faster than real time, 400 characters.

**Later optimization:** Mistral also offers a realtime TTS WebSocket that takes text in pieces, so the bot can start speaking while the LLM is still generating its reply.

**Facts checked on 2026-12-29** ([audio docs](https://docs.mistral.ai/studio/audio), [languages](https://docs.mistral.ai/studio/audio/specs-and-limits/languages), [realtime STT](https://docs.mistral.ai/studio/audio/speech-to-text/transcribe-in-realtime), [streaming TTS](https://docs.mistral.ai/studio/audio/text-to-speech/stream-speech), [Voxtral TTS launch](https://mistral.ai/news/voxtral-tts/))

| Item | Speech-to-text (realtime) | Text-to-speech |
| --- | --- | --- |
| Model | `voxtral-mini-transcribe-realtime-3` | `voxtral-mini-tts-3-0` |
| Transport | WebSocket, PCM 16 kHz in, text deltas out | HTTPS, server-sent audio chunks (`stream: true`) |
| Languages | 46 languages and dialects | 39 languages |
| Latency | Streaming delay set from 80 to 1,200 ms (default 480 ms) | About 0.8 s to first audio with PCM |
| Price | $0.008 per minute | $13 per million characters |

Prices were checked on 2026-12-30 with third parties ([realtime STT](https://openrouter.ai/mistralai/voxtral-mini-transcribe-realtime-3), [TTS](https://www.digitalapplied.com/blog/voxtral-3-transcription-tts-models-price-preview)) that quote Mistral. The models are in public preview, so they may change.

## Build plan

The build goes in six milestones, each one ending in something you can play, so bot quality can be tuned early rather than at the end.

**Repo layout (monorepo)**

```
bol/
  server/          Python: FastAPI app, rooms, game logic
    bol/net/       WebSocket handlers, protocol models
    bol/game/      room, round state machine, goals, chat routing
    bol/world/     scene manifest, walkable grid, A*
    bol/bots/      body, mind, scheduler, prompts, personality gen
    bol/llm/       OpenAI-compatible client wrapper
    tests/
  client/          TypeScript + Three.js (Vite)
  assets/          scene.glb, scene.md
  tools/           build_scene.py, schema export
```

**Milestones**

1. **Walking skeleton:** FastAPI WebSocket server, Three.js client loads the GLB, 2 humans join by link and see each other move.
2. **Game loop:** interactions, pick up and drop, goals, proximity chat, 10 minute round, podium.
3. **First bots:** body and mind for 3 bots with hand-written personalities, tool calling, interrupts, debug overlay.
4. **Full prototype:** personality generation from tone tags, room language and Context, 10 bots, LLM scheduler tuning, playtest with 3 friends.
5. **Voice:** push-to-talk speech-to-text, streamed bot speech with per-bot voices and positional audio, mute toggle.
6. **Richer world:** a cabin in the woods with a campfire, a waterfall and a forest, more objects, and new actions for players and bots. Specified in [milestone-6.md](milestone-6.md).

**Best practices**

- Keep the LLM behind one small interface and fake it in tests, so game logic is tested without network calls.
- Log every LLM prompt, response, latency and token count per round to SQLite; replaying them is how you improve bots.
- Version prompts as files in the repo, not strings scattered in code.
- Never trust the client for anything that decides the game: goal completion, object ownership, chat range.
- Keep secrets in environment variables and out of the client bundle; the browser never calls the LLM directly.

**Risks**

| Risk | Mitigation |
| --- | --- |
| LLM latency of several seconds makes bots feel slow | Event-driven mind, filler behavior while thinking, human interrupts first, short prompts |
| 10 bots chatting create a burst of calls | Concurrency cap, slower idle timers away from humans, one in-flight call per bot |
| Players talk bots into revealing secrets | Partly a feature; honesty traits in the system prompt decide how easily a bot gives in |
| Bots call invalid actions | Pydantic validation and world checks before execution |
| One process holds all state, so a crash ends all rounds | Acceptable for a prototype; Redis-backed state is the path to multiple servers later |
| Voice adds delay on top of the LLM: transcript, reply, then first audio | Show text before audio, stream PCM, keep bot lines short, move to realtime TTS later |
