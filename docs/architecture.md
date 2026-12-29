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

LLM settings live in environment variables (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`), never in code. Mistral supports function calling, which the bots use to choose actions ([Mistral docs](https://docs.mistral.ai/capabilities/function_calling)). Mistral Large 4 always reasons and defaults to high effort, so calls ask for low effort ([release note](https://docs.mistral.ai/resources/release-notes/2026-10-29-mistral-large-4-reasoning-effort-update)).

## Game server

The server is the single source of truth for who is where, who holds what, who hears whom and who has finished; clients only send intentions and render what the server says.

**Rooms**

- A room is an in-memory object keyed by a short id in the share link (`/r/{room_id}`).
- Each room runs its own asyncio task with a fixed tick of 20 Hz for simulation and bots.
- Round state machine: `LOBBY` (host sets tone tags and bot count) → `GENERATING` (personalities and goals) → `PLAYING` (10 minute timer) → `ENDED` (podium).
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
| Client → server | `start` | none (host only) |
| Client → server | `interact` | target id |
| Client → server | `drop` | none |
| Client → server | `say` | text, optional target player id |
| Client → server | `typing` | whether the player is writing; repeated, expires after 6 s |
| Server → client | `snapshot` | positions of all entities, held objects |
| Server → client | `interaction` | what your `interact` did |
| Server → client | `chat` | speaker, text, addressed to, suggested replies |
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
three answers the player can pick instead of typing.

**LLM scheduler**

- One shared async client, a concurrency limit (start at about 5 parallel calls), timeouts and retry with backoff.
- At most one in-flight call per bot; a newer, higher-priority event cancels or supersedes a stale one.
- Human interruptions jump the queue so humans never wait behind bot small talk.

**Personality generation (during `GENERATING`)**

- One LLM call returns all bot personalities at once as a JSON list validated by Pydantic, which keeps them distinct from each other.
- Inputs: scene description, host tone tags, the optional pre-written base list, and the counter-goals already assigned.
- Output per bot: name, backstory, traits (including honesty), speaking style, and its counter-goal phrased in character.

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
- HTML overlay for the private goal card, round timer, proximity chat log, speech bubbles above heads, a bot tag on name plates, and the end podium.
- A debug overlay (dev only) that shows each bot's current plan and last LLM reasoning, which is the fastest way to tune personalities.

## Build plan

The build goes in four milestones, each one ending in something you can play, so bot quality can be tuned early rather than at the end.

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
4. **Full prototype:** personality generation from tone tags, 10 bots, LLM scheduler tuning, playtest with 3 friends.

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
