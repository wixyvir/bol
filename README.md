# BOL

A browser multiplayer 3D exploration game where up to 5 humans and 10 AI bots share one
low-poly scene. Humans chase secret goals; bots with LLM-generated personalities help, hide,
mislead or lie.

- Product requirements: [docs/prd.md](docs/prd.md)
- Technical architecture and milestones: [docs/architecture.md](docs/architecture.md)

**Status: milestone 4, full prototype.** Players join from a shared link, get a secret goal each,
carry objects around, talk to whoever is nearby and race for the podium in a 10 minute round.
Up to 10 bots live in the scene, each with a secret of its own. The AI invents new ones for every
round, from the room's story and the mood the host picks. Voice comes in milestone 5.

## Layout

```
server/          Python 3.12, FastAPI + asyncio: rooms, game logic, bots
  src/bol/net/     WebSocket endpoint, HTTP API, protocol models (Pydantic)
  src/bol/game/    rooms, room registry, rounds, goals
  src/bol/world/   scene manifest, walkable grid, pathfinding
  src/bol/bots/    bots: body, mind, senses, secrets, casting, prompts
  src/bol/llm/     OpenAI-compatible client, call scheduler, call log
  tests/
client/          TypeScript + Three.js, built with Vite
  src/protocol/    types generated from the server's Pydantic models
assets/          scene.glb (rendered), scene.json (manifest read by server and client),
                 scene.md (description for the bots) and names.json (translations)
tools/           scene build scripts, protocol schema export, fake language model,
                 round simulation, call log report
docs/            PRD and architecture
```

## Run it locally

Prerequisites: [uv](https://docs.astral.sh/uv/) and Node.js 22+.

```bash
# Terminal 1: the game server on :8000
cd server
uv sync
uv run bol-server

# Terminal 2: the client dev server on :5173 (proxies /api, /ws and the scene to :8000)
cd client
npm install
npm run dev
```

Open http://localhost:5173, pick the language the characters speak, write a context if you like
(the story of your game: players read it, bots live in it) and click **Create a room**. Then open
the room link in a second browser window, or send it to a friend on your network.

Before each round, the host picks up to 3 moods, the number of bots, and optionally ideas for
characters. The AI then takes a moment to invent them. The language and the context stay with the
room.

| Key | Action |
|---|---|
| WASD or arrows | Move (by key position, so ZQSD on AZERTY) |
| Mouse | Look around, after a click on the scene; Esc frees it, the wheel zooms |
| E | Interact: pick up, hand over, or complete your goal |
| F | Drop what you carry |
| Enter | Chat with players nearby; bots wait while you type |
| 1 to 3 | Pick a reply suggested by a bot (or click it) |

To run everything from the Python server alone, as in production, build the client once with
`npm run build`: the server then serves `client/dist` on http://localhost:8000.

### Bots

Bots need a language model behind an OpenAI-compatible API; without `LLM_API_KEY`, rounds are
played without bots. Put the key in `server/.env` (never commit it):

```bash
LLM_API_KEY=your-mistral-key
```

The default is Mistral Large 4 with low reasoning effort. For another provider or a local model,
also set `LLM_BASE_URL` and `LLM_MODEL`, and `LLM_REASONING_EFFORT=` (empty) if it does not know
that parameter. Expect 10 to 25 calls a minute, with 3 bots or 10: `tools/simulate_round.py`
measures it on a simulated round with the stand-in below. `BOL_BOT_COUNT` is what the host starts
from, 3 by default. If new characters take longer than `BOL_BOT_CASTING_TIMEOUT_S` (120), written
ones play instead.

No key at hand? A stand-in that answers by dice roll shows bots moving and talking, without sense:

```bash
uv run --project server python tools/fake_llm.py
# in another terminal, from server/
LLM_BASE_URL=http://127.0.0.1:8009/v1 LLM_API_KEY=fake uv run bol-server
```

If bots are too hasty or too slow for your group, `BOL_BOT_PACE` stretches their pauses: 2 is twice
as calm, 0.5 twice as lively.

To tune bots, `BOL_BOT_DEBUG=true` shows what each one hides, plans and thinks on every player's
screen, and `LLM_LOG_PATH=bots.sqlite` records every prompt, answer, latency and token count. The
log contains what players say near bots, so tell them, and delete it when you are done: nothing
expires on its own. Only the account running the server can read it. After a playtest,
`uv run --project server python tools/report_calls.py bots.sqlite` sums it up. Prompts, moods and
inspirations are in `server/src/bol/bots/prompts/`, the written stand-in characters in
`server/src/bol/bots/personalities.json`.

### Docker

```bash
docker build -t bol .
docker run --rm -p 8000:8000 bol                          # without bots
docker run --rm -p 8000:8000 --env-file server/.env bol   # with bots
docker run --rm -p 8000:8000 --env-file server/.env \
  -v bol-data:/data -e LLM_LOG_PATH=/data/bots.sqlite bol  # and with their call log
```

In production put the container behind a TLS proxy; see [Caddyfile.example](Caddyfile.example).
Settings are environment variables prefixed with `BOL_` (see [.env.example](.env.example)).

## Development

```bash
cd server
uv sync --all-groups
uv run ruff format src tests ../tools && uv run ruff check src tests ../tools
uv run pyright
uv run pytest

cd ../client
npm run typecheck && npm test && npm run build
npm run e2e   # full rounds in headless Chromium against the built client, bots on a fake model
```

CI runs all of the above on every pull request.

### Protocol changes

The WebSocket messages are defined once, as Pydantic models in
`server/src/bol/net/protocol.py`. After changing them, regenerate the client types:

```bash
cd client && npm run gen:protocol
```

CI fails if the committed types are out of date.

### Scene pipeline

The real scene will be modelled in Forma. Until then `tools/make_placeholder_scene.py`
generates a small meadow that follows the same conventions. Node names in the GLB decide what
each node is:

| Prefix    | Meaning                              | glTF extras                 |
|-----------|--------------------------------------|-----------------------------|
| `walk_*`  | walkable floor mesh                  |                             |
| `obj_*`   | interactable object                  | `description`               |
| `place_*` | goal place (empty marker node)       | `description`, `radius` (m) |
| `spawn_*` | spawn point (empty node)             |                             |
| other     | decoration                           |                             |

After replacing `assets/scene.glb`, rebuild the manifest (a test fails if you forget):

```bash
uv run --project server --group tools python tools/build_scene.py
```

Then translate the new descriptions in `assets/names.json` (a test lists what is missing).

## How it works

- `POST /api/rooms` creates an in-memory room with a short id; the share link is `/r/{id}`.
- The browser opens `WS /ws/rooms/{id}` and sends `join`; the server answers `welcome`
  (your id, spawn point, players) and tells the others `player_joined`.
- Each client moves its own avatar locally for instant feel and sends `move` at 20 Hz.
  The server checks every move against a movement budget (max speed, with a small bounded
  allowance for network jitter) and against every walkable-grid cell the move crosses, and
  sends a `correction` when a move is rejected.
- Each room ticks at 20 Hz and broadcasts a `snapshot` of every player; clients draw others
  about 100 ms in the past and interpolate between snapshots for smooth motion.
- The host starts the round. The server puts everyone and every object back in place and deals
  each human a secret goal (an object, a place or, from three players up, another player). Two
  humans never share a target, and goals are only sent to their owner until the podium.
- `interact` is the one action for everything: it picks up an object, hands the carried one to a
  player, or completes your goal. The server checks range, ownership and goals. Being handed the
  object you were looking for counts as finding it.
- The round ends with 3 finishers, when every human has finished, or after 10 minutes. The host
  can then play again.
- Chat messages only go to players within 10 m, so nobody can eavesdrop from a modified client.
- Leaving drops what you carry. Refreshing the page mid-round gives you back the same goal:
  the tab keeps a secret token from `welcome` and sends it in `join`. The round waits 30 seconds
  for a searcher who left before it can end without them. If the player you were looking for
  leaves, you get a new goal.
- When the host starts, goals are dealt and one model call invents a story from the context, then
  characters who each have a part in it and a tie to another, which both know about; then the bots join and the timer
  starts. Each guards a secret: something a human is looking for, a decoy, or
  an aim of its own. They are never told what players look for.
- A bot's body follows its plan on every tick (walk, follow, fetch, give...); its mind asks the
  model only when something happens. A human who talks to a bot stops it and goes before every
  other call. You talk to a bot by standing next to it or saying its name.
- Bots take turns. One that wants to speak waits until the player it talks to (or everyone near, if
  it talks to nobody in particular) has had time to read the last line, is not typing, and is not
  talking with another bot. It drops the line after 30 seconds, unless it is an answer: those skip
  the queue and are always said. A bot that talks to you stays put, with time for you to read and reply.
- Bots suggest up to 3 replies with what they say. They come from the same model call and only go
  to the player concerned.
- Bots avoid repeating their last lines, do what they agree to (follow, lead the way, hand over an
  object), and have one quiet spot where they hide things, until somebody comes near it.
- Bots see 15 m and remember where they last saw things; they know where objects lie at the start.
  They walk slower than players, and must put an object down after 45 seconds, since
  nobody can take it from them.
- Empty rooms survive 2 minutes (so a refresh keeps the room), then are closed.
