# BOL

A browser multiplayer 3D exploration game where up to 5 humans and 10 AI bots share one
low-poly scene. Humans chase secret goals; bots with LLM-generated personalities help, hide,
mislead or lie.

- Product requirements: [docs/prd.md](docs/prd.md)
- Technical architecture and milestones: [docs/architecture.md](docs/architecture.md)

**Status: milestone 1, walking skeleton.** Players create a room, share the link, join with a
display name and see each other walk around the scene in real time. Goals, chat, objects and
bots come in milestones 2 to 4.

## Layout

```
server/          Python 3.12, FastAPI + asyncio: rooms, game logic (later: bots)
  src/bol/net/     WebSocket endpoint, HTTP API, protocol models (Pydantic)
  src/bol/game/    rooms, room registry, round states
  src/bol/world/   scene manifest and walkable grid
  tests/
client/          TypeScript + Three.js, built with Vite
  src/protocol/    types generated from the server's Pydantic models
assets/          scene.glb (rendered) and scene.json (manifest read by server and client)
tools/           scene build scripts, protocol schema export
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

Open http://localhost:5173, click **Create a room**, then open the room link in a second
browser window (or send it to a friend on your network) to see two players move.

To run everything from the Python server alone, as in production, build the client once with
`npm run build`: the server then serves `client/dist` on http://localhost:8000.

### Docker

```bash
docker build -t bol .
docker run --rm -p 8000:8000 bol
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
npm run e2e   # two players in headless Chromium against the built client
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

## How the walking skeleton works

- `POST /api/rooms` creates an in-memory room with a short id; the share link is `/r/{id}`.
- The browser opens `WS /ws/rooms/{id}` and sends `join`; the server answers `welcome`
  (your id, spawn point, players) and tells the others `player_joined`.
- Each client moves its own avatar locally for instant feel and sends `move` at 20 Hz.
  The server checks every move against a movement budget (max speed, with a small bounded
  allowance for network jitter) and against every walkable-grid cell the move crosses, and
  sends a `correction` when a move is rejected.
- Each room ticks at 20 Hz and broadcasts a `snapshot` of every player; clients draw others
  about 100 ms in the past and interpolate between snapshots for smooth motion.
- Empty rooms survive 2 minutes (so a refresh keeps the room), then are closed.
