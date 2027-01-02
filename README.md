# BOL

A browser multiplayer 3D exploration game where up to 5 humans and 10 AI bots share one
low-poly scene. Humans chase secret goals; bots with LLM-generated personalities help, hide,
mislead or lie.

- Product requirements: [docs/prd.md](docs/prd.md)
- Technical architecture and milestones: [docs/architecture.md](docs/architecture.md)

**Status: milestone 6, a richer world, all three steps built.** Players join from a shared link, get a secret goal each,
open doors and containers, light the campfire, carry objects around, talk to whoever is nearby and race for the podium in a 10 minute round.
Up to 10 bots live in the scene, a cabin in the woods, each with a secret of its own. The AI invents new ones for every
round, from the room's story and the mood the host picks. Each player can turn on voice, to hear
the bots, to talk instead of typing, or both.

## Layout

```
server/          Python 3.12, FastAPI + asyncio: rooms, game logic, bots
  src/bol/net/     WebSocket endpoint, HTTP API, protocol models (Pydantic)
  src/bol/game/    rooms, room registry, rounds, goals
  src/bol/world/   scene manifest, walkable grid, pathfinding
  src/bol/bots/    bots: body, mind, senses, secrets, casting, prompts
  src/bol/llm/     OpenAI-compatible client, call scheduler, call log
  src/bol/voice/   optional voice: bots speak, players talk
  tests/
client/          TypeScript + Three.js, built with Vite
  src/protocol/    types generated from the server's Pydantic models
assets/          scene.glb (rendered), scene.json (manifest read by server and client),
                 scene.md (description for the bots) and names.json (translations)
tools/           scene build scripts, protocol schema export, fake language model
                 and voices, voice check, round simulation, call log report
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
| E | The obvious thing with what is nearest, as the screen says: open, take, put in, pick up, hand over, or complete your goal |
| Shift+E | Close the door or container next to you |
| R | Use what you carry: a key or an axe on a lock, a tinderbox on the campfire or the lantern, a bucket at the waterfall or on the fire |
| F | Drop what you carry |
| Enter | Chat with players nearby; bots wait while you type |
| 1 to 3 | Pick a reply suggested by a bot (or click it) |
| V (hold) | Talk, once "Talk" is turned on |

To run everything from the Python server alone, as in production, build the client once with
`npm run build`: the server then serves `client/dist` on http://localhost:8000.

### Bots

Bots need a language model behind an OpenAI-compatible API; without `LLM_API_KEY`, rounds are
played without bots. Put the key in `server/.env` (never commit it):

```bash
LLM_API_KEY=your-mistral-key
```

The default is Mistral 5 Flash with low reasoning effort. For another provider or a local model,
also set `LLM_BASE_URL` and `LLM_MODEL`, and `LLM_REASONING_EFFORT=` (empty) if it does not know
that parameter. Expect 10 to 25 calls a minute, with 3 bots or 10: `tools/simulate_round.py`
measures it on a simulated round with the stand-in below. `BOL_BOT_COUNT` is what the host starts
from, 3 by default. If new characters take longer than `BOL_BOT_CASTING_TIMEOUT_S` (120), written
ones play instead.

No key at hand? A stand-in that answers by dice roll shows bots moving and talking, without sense:

```bash
uv run --project server python tools/fake_llm.py
# in another terminal, from server/
LLM_BASE_URL=http://127.0.0.1:8009/v1 LLM_API_KEY=fake \
  VOICE_BASE_URL=http://127.0.0.1:8009/v1 VOICE_API_KEY=fake uv run bol-server
```

It also stands in for voice: bots hum, and what you say becomes "I can hear you, for 3 seconds."

If bots are too hasty or too slow for your group, `BOL_BOT_PACE` stretches their pauses: 2 is twice
as calm, 0.5 twice as lively.

To tune bots, `BOL_BOT_DEBUG=true` shows what each one hides, plans and thinks on every player's
screen, and `LLM_LOG_PATH=bots.sqlite` records every prompt, answer, latency and token count, and the
model. The log contains what players say near bots, so tell them, and delete it when you are done: nothing
expires on its own. Only the account running the server can read it. After a playtest,
`uv run --project server python tools/report_calls.py bots.sqlite` sums it up, including what bots
chose to do and how often that failed. Prompts, moods and
inspirations are in `server/src/bol/bots/prompts/`, the written stand-in characters in
`server/src/bol/bots/personalities.json`.

### Voice

Voice is optional twice over: under the chat, each player turns on **Hear bots** and **Talk**
separately. Both are off at first, and the browser remembers the choice. Text always works and
always shows, before any sound.

It runs on Mistral only. With a Mistral key in `LLM_API_KEY` there is nothing to set up; if your
bots use another provider, put a Mistral key in `VOICE_API_KEY`. Set `VOICE_TTS_MODEL=` or
`VOICE_STT_MODEL=` (empty) to take one half away from everyone. Check that your key works, for well
under a cent:

```bash
cd server && uv run python ../tools/check_voice.py    # or "check_voice.py fr"
```

- **Microphones need HTTPS**, or `localhost`: that is a rule of browsers. Friends who join over plain
  HTTP on your network can hear bots and type, but not talk.
- **Cost:** bot speech is paid by the character, and only when somebody within earshot listens;
  players' speech is paid by the minute, only while they hold the key. In late 2026 that was about
  $13 per million characters and $0.008 per minute.
- **Privacy:** what players say goes to Mistral to be written down. The game server does not store
  the audio. The text is a chat message like any other, so it can end up in the bots' call log.

### Docker

```bash
docker build -t bol .
docker run --rm -p 8000:8000 bol                          # without bots
docker run --rm -p 8000:8000 --env-file server/.env bol   # with bots
docker run --rm -p 8000:8000 --env-file server/.env \
  -v bol-data:/data -e LLM_LOG_PATH=/data/bots.sqlite bol  # and with their call log
```

CI publishes the production image (linux/amd64) to the GitHub Container Registry once every check passes:

```bash
docker run --rm -p 8000:8000 --env-file server/.env ghcr.io/wixyvir/bol:latest
```

| Tag | Published when |
|---|---|
| `latest` | `main` changes |
| `sha-<full commit>` | `main` changes or a version is tagged; use it to pin a deployment or roll back |
| `1.2.3`, `1.2` | the Git tag `v1.2.3` is pushed |

In production put the container behind a TLS proxy; see [Caddyfile.example](Caddyfile.example).
Settings are environment variables prefixed with `BOL_` (see [.env.example](.env.example)).

### Password for creating rooms

Anyone who can reach the server can create rooms, and bots and voice are paid by whoever runs it. On a
public address, set one password for the whole server and give it to the people who may host:

```bash
BOL_ROOM_PASSWORD=a-long-random-password
```

The landing page then asks for it. Joining never does: the room link is enough. Leave it empty, the
default, to turn it off. Changing it takes a restart. The password travels as typed, so use HTTPS, and
make it long (`openssl rand -base64 18`): the server does not limit how often somebody can guess.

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

`tools/make_scene.py` generates the scene, a cabin in the woods, from low-poly shapes and a fixed
random seed: to move the well or plant more trees, change the script, not the GLB. The
[map](docs/milestone-6-map.svg) shows what is where. Node names in the GLB decide what each node is:

| Prefix    | Meaning                                                | glTF extras                 |
|-----------|--------------------------------------------------------|-----------------------------|
| `walk_*`  | where one can walk; never drawn                        |                             |
| `wall_*`  | blocks sight                                           |                             |
| `roof_*`  | hidden while your own avatar is under it               |                             |
| `flow_*`  | falls and starts again                                 | `fall` (m)                  |
| `obj_*`   | interactable object                                    | `description`, `tool` if it is used for something, and `role` if that is fire or water: `tinder`, `light` or `vessel` |
| `fix_*`   | door, container, fire or water; each child turns by its own `turn` (radians) when it opens | `kind`, `description`, `key` and `forced_by` for a lock, `radius` (m) if one need not stand next to it, `task` if doing it can be a goal |
| child of `obj_*` or `fix_*` | shown only in one state, if it has `when` | `when`: `burning`, `lit` or `full` |
| `spot_*`  | where an object can start a round (empty node)         | `inside`: the container it is in |
| `place_*` | named place (empty node); `goal` is false for landmarks | `description`, `radius` (m), `goal` |
| `spawn_*` | spawn point (empty node)                               |                             |
| other     | decoration                                             |                             |

After a change, make the scene and its manifest again (a test fails if you forget the second):

```bash
uv run --project server --group tools python tools/make_scene.py
uv run --project server --group tools python tools/build_scene.py
```

The second one refuses a scene where something cannot be reached on foot. Then translate the new descriptions in `assets/names.json` (a test lists what is missing).

## How it works

- `POST /api/rooms` creates an in-memory room with a short id; the share link is `/r/{id}`. With
  `BOL_ROOM_PASSWORD` set it wants that `password`; `GET /api/config` tells the landing page to ask.
- The browser opens `WS /ws/rooms/{id}` and sends `join`; the server answers `welcome`
  (your id, spawn point, players) and tells the others `player_joined`.
- Each client moves its own avatar locally for instant feel and sends `move` at 20 Hz.
  The server checks every move against a movement budget (max speed, with a small bounded
  allowance for network jitter) and against every walkable-grid cell the move crosses, and
  sends a `correction` when a move is rejected.
- Each room ticks at 20 Hz and broadcasts a `snapshot` of every player; clients draw others
  about 100 ms in the past and interpolate between snapshots for smooth motion.
- Doors, containers, the fire and objects go in a `world` message of their own, sent when you join and
  whenever it changes. Each player gets only the objects they can see within 30 m or have seen,
  where they last saw them, never what is in a closed container, and what somebody carries only
  while they see them: a modified client knows no
  more than its player.
- Closed doors block the way and the view. The strongbox takes the key, or the axe and five
  seconds. A container holds one object, so putting one in takes the other out.
- The tinderbox lights the campfire, for 2 minutes, and the lantern, until the round ends. Each of those two can
  light the other. A bucket filled at the waterfall puts the fire out.
- Walls block sight, for bots and for name tags alike. In the browser, whatever stands between the
  camera and your avatar opens up, and roofs disappear while you are inside. Without a
  graphics card there are no shadows and fewer pixels; a slow one loses the shadows too.
- The host starts the round. The server puts everyone back at the campfire, deals the objects to
  random spots, three of them in containers, and gives each human a secret goal (an object, a place, something to do such as lighting the campfire or, from three players up, another player). Two
  humans never share a target, and goals are only sent to their owner until the podium.
- `interact` says what you do and with what: take, give, find, open, close, put in or use. The
  server checks range, walls, ownership, locks and goals. Being handed the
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
  starts. Each guards a secret: something a human is looking for or has to do, a decoy, or,
  for about half of them, an aim of its own. They are never told what players look for.
- Only some bots lie. One in three is honest, one in three evasive (it dodges, but does not lie) and
  one in three deceitful. The server draws this, and the model writes each character to fit. Only
  characters the host describes are as honest as the model finds fitting.
- A bot's body follows its plan on every tick (walk, follow, fetch, give...); its mind asks the
  model only when something happens. A human who talks to a bot stops it and goes before every
  other call. You talk to a bot by standing next to it or saying its name.
- Bots take turns. One that wants to speak waits until the player it talks to (or everyone near, if
  it talks to nobody in particular) has had time to read the last line, is not typing, and is not
  talking with another bot. It drops the line after 30 seconds, unless it is an answer: those skip
  the queue and are always said. A bot that talks to you stays put, with time for you to read and reply.
- When a bot speaks and somebody in earshot listens, the server asks for the audio and sends the text
  at once. Listeners get an unguessable id with it and stream the audio from `/api/speech/{id}`, so
  sound never delays the game's WebSocket. It plays from where the bot stands. Bots leave listeners
  time to hear a line out, and a line cut short by a new one fades.
- A player who talks sends 16 kHz audio over the WebSocket, at most 20 seconds at a time. The server
  streams it to the transcriber, shows the player their words, and turns the result into a normal
  chat message. Bots wait meanwhile, as they do for typing.
- Bots suggest up to 3 replies with what they say. They come from the same model call and only go
  to the player concerned.
- Bots avoid repeating their last lines, do what they agree to (follow, lead the way, hand over an
  object), and have one quiet spot where they hide things, until somebody comes near it.
- Bots see 15 m and remember where they last saw things; they know where objects lie at the start,
  but only two of them know about each one in a container. They walk slower than players, open
  doors on their way, and must put an object down after 45 seconds, since nobody can take it from
  them; it may take three times as long when they are bringing it somewhere.
- Empty rooms survive 2 minutes (so a refresh keeps the room), then are closed.
