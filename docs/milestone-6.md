# Milestone 6: richer world

Status: built, in three pull requests: the place, then doors and containers, then fire, water and light. The
measures over real rounds are still to be taken (see [Checks](#checks)). It extends the [PRD](prd.md) and the
[architecture](architecture.md), and starts once the open work on voice (milestone 5)
and on the bots' cast and model is merged.

## Goal

Replace the meadow with a cabin in the woods that players and bots can act on: open, hide things
in, unlock, light and fill, instead of only carry.

A bot never sees the scene. It reads a text about it and picks from a list of tools, so better
scenery alone would change nothing for bots. Every addition below therefore comes with a
description, and most with something to do.

**It is a success when**

- players spend a round exploring and talking, and want to see what is behind the next tree;
- bots use the new actions on their own, for reasons that fit their secret;
- a round still runs smoothly with 5 humans and 10 bots.

**Settled**

- One fixed scene for every room. The room's Context still changes the story told in it.
- Everything is low-poly, with flat colours and no textures, like today.

## What bots see and do today

Checked in the code on 2026-12-30.

| | Today | Consequence for this milestone |
| --- | --- | --- |
| Scene | The text of `scene.md`, in every prompt | Rewrite it for the new scene |
| Objects and places | **All** of them are listed in every prompt, with distance and nearest landmark, not only the nearby ones | The list grows from 5 entries to 29, so it must be kept short |
| Sight | 15 m in every direction, **through walls**; there are no walls yet | A cabin hides nothing until sight is blocked |
| Where objects start | Known to every bot, and the same every round | Regular players learn it by heart |
| Hearing | 10 m, for players and bots alike | Unchanged |
| Actions | `say`, `move_to`, `follow`, `pick_up`, `drop`, `give`, `wait` | Four new ones |
| State | An object is somewhere or in someone's hands, nothing else | Doors, containers, fire and light need states |

## The scene

![Map of the scene](milestone-6-map.svg)

The map is 80 by 80 m, against 40 by 40 m today, with about 3.6 times the walkable ground. The
number of bots does not change: 3 unless the host chooses otherwise, 10 at most. Every named area is a walk of 21 to 50 m from the start, which takes a player 5 to 11
seconds and a bot 10 to 25. Paths form loops, so nobody has to walk back the way they came.

X grows to the east and Z to the south, in metres, with (0, 0) at the centre.

### Areas

| Id | Description (English) | Position | Radius | Can be a goal |
| --- | --- | --- | --- | --- |
| `place_campfire` | the campfire | 0, 4 | 3 | no |
| `place_cabin` | the log cabin | -18, -16 | 4.5 | no |
| `place_waterfall` | the waterfall | 22, -26.5 | 6.5 | no |
| `place_footbridge` | the wooden footbridge | 23.5, 0 | 2.5 | no |
| `place_cave` | the cave behind the waterfall | 21.5, -36.5 | 2.5 | yes |
| `place_stones` | the circle of standing stones | 33, 12 | 3.5 | yes |
| `place_oak` | the hollow oak | -30, 28 | 2.5 | yes |
| `place_well` | the dry well | -31, 1 | 2.5 | yes |
| `place_trunk` | the fallen giant trunk | 4, 32 | 3 | yes |

The first four are landmarks: they are seen or found at once, so looking for them would be no
search. Everybody needs them to give directions. The other five can be goals, one for each human.

- **Cabin:** 10 by 8 m, a main room and a storeroom behind it. Both doors start closed.
- **Waterfall and cave:** water falls from the northern cliff into a pool. The way into the cave
  starts on the west bank and turns behind the water, so it cannot be seen from the front.
- **Stream:** it cuts off the east bank, which can be reached by the footbridge, by stepping
  stones in the south. The ledge behind the waterfall is a third way across, for those who know it.
- **Forest:** about 270 trees, thinner along the paths. Only trunks block the way.
- **Campfire:** everybody starts in a ring around it, at 15 spawn points for 5 humans and 10 bots.

**The ground stays flat.** The server ignores height, and slopes would touch movement checks,
bot walking and interpolation for little gain. The cliff, the bridge and the water are only drawn
higher or lower. Objects can lie on a table, since their height is already part of their position.

### Things that stay in place

A new kind of entity, the **fixture**, has a state and cannot be carried.

| Id | Description (English) | Kind | Position | At the start |
| --- | --- | --- | --- | --- |
| `fix_cabin_door` | the cabin door | door | -16, -12 | closed |
| `fix_storeroom_door` | the storeroom door | door | -19.75, -16 | closed |
| `fix_cupboard` | the kitchen cupboard | container | -13.8, -17 | closed |
| `fix_strongbox` | the iron strongbox | container | -22.2, -18.5 | locked |
| `fix_barrel` | the rain barrel | container | -28.5, 3.5 | closed |
| `fix_fishing_chest` | the fishing chest | container | 15, -24 | closed |
| `fix_campfire` | the campfire | fire | 0, 4 | out |
| `fix_waterfall` | the waterfall | water | 22, -26.5, radius 7 | always there |

### Things to carry

Twelve objects instead of three. Four are tools, and the lantern can be lit.

| Id | Description (English) | Used for |
| --- | --- | --- |
| `obj_key` | a heavy iron key | unlocks the strongbox |
| `obj_axe` | a rusty axe | forces the strongbox open |
| `obj_tinderbox` | a tin tinderbox | lights the campfire and the lantern |
| `obj_bucket` | a wooden bucket | carries water, puts out the campfire |
| `obj_lantern` | a dented brass lantern | gives light |
| `obj_book` | a red leather book | |
| `obj_fiddle` | an old fiddle | |
| `obj_owl` | a carved wooden owl | |
| `obj_mug` | a chipped blue mug | |
| `obj_blanket` | a patched wool blanket | |
| `obj_basket` | a basket of mushrooms | |
| `obj_watch` | a stopped pocket watch | |

**Start spots are shuffled every round.** The scene has about 20 open spots (a table, a stump, the
foot of a stone), two or more near each area, and the server deals the objects among them. Three
of the twelve start inside containers: one always in the strongbox, two in other containers. The fourth
container is empty, so there is somewhere to hide things. The key, the axe, the tinderbox and the
bucket never start in the strongbox.

This makes bots worth asking. They live here, so each one knows where the objects in the open
lie, as today. What starts inside a closed container is only known to two bots drawn at random,
and always to the bot that guards the object.

### Text for bots

`scene.md` becomes:

> A clearing deep in an old pine forest, with a campfire ring in the middle. To the northwest stands a log cabin with a storeroom at
> the back. To the northeast a waterfall drops from a cliff into a pool, and its stream runs south,
> crossed by a wooden footbridge and by stepping stones. Beyond the stream is a circle of standing
> stones. A dry well and a hollow oak stand in the western woods, a fallen giant trunk lies in the
> south. Those who live here also know the cave behind the waterfall. It is late afternoon, the light
> is golden, and the place feels lived in, as if everyone had just stepped out.

It has to stay under 150 words, because every call carries it.

## Actions

### Rules

| Action | On | Needs | Effect |
| --- | --- | --- | --- |
| Open | a door or a container | not locked | Everyone nearby can pass, or see and take what is inside |
| Close | a door or a container | nobody in the doorway | Blocks the way and the view, or hides the contents |
| Unlock | the strongbox | the key in hand | Opens it. It stays unlocked for the rest of the round |
| Force | the strongbox | the axe in hand, 5 s next to it | Same as unlocking |
| Put in | an open container | an object in hand | The object goes inside; if there was one, they are swapped |
| Take | an object in an open container | | Same as picking up from the ground |
| Light | the campfire | the tinderbox, or the lit lantern | It burns for 2 minutes, then goes out |
| Light | the lantern, on the ground | the tinderbox | It stays lit until the round ends |
| Light | the lantern, in hand | a burning campfire | Same |
| Fill | the waterfall | the bucket | The bucket is full. A full one can be filled again |
| Put out | the campfire | the full bucket | The fire is out and the bucket empty |

- **A container holds one object.** Like carrying one object at a time, it needs no inventory
  screen, and one key press is enough.
- **Doors have no lock,** so nobody can be shut in or out.
- **The strongbox can always be opened.** There are two tools for it, bots must put either one
  down after 45 seconds, and once open it cannot be locked again.
- **Everything is reset** when a round starts.
- **Reach** is 2 m as for objects, or the fixture's own radius if it has one.

### For players

| Key | Does |
| --- | --- |
| E | The obvious thing with what is nearest: take, open, close, put in, give, or complete a goal |
| R | Use what you carry on what is nearest: unlock, force, light, fill, put out |
| F | Drop, as today |

The prompt at the bottom of the screen names each action that is possible, for example
`E: open the kitchen cupboard` or `R: unlock the iron strongbox with a heavy iron key`. A locked
strongbox says that it is locked. On an open container, E takes what is inside, puts in what you
carry, or closes it when both are empty; Shift+E always closes. V stays push-to-talk.

### For bots

Four tools are added to the seven. Each keeps its private `thought`.

| Tool | Description for the model |
| --- | --- |
| `open(target_id)` | Walk to a door or a container and open it. A locked one needs its key or the axe in your hands. |
| `close(target_id)` | Walk to a door or a container and close it. Nobody sees what is in a closed container. |
| `put_in(container_id)` | Walk to a container and put the object you carry inside. |
| `use(target_id)` | Walk to something and use the object you carry on it, such as a tinderbox on a campfire. |

The body does what goes without saying, so the model needs fewer steps:

- a closed door on the way is opened in passing;
- `pick_up` opens the container first when the bot knows that the object is inside;
- `put_in` opens the container first, and leaves it open. Closing it is a choice, and one that
  others can see.

A failure tells the bot why, as today: "the iron strongbox is locked: it takes a key, or an axe".

## What bots perceive

**Sight stops at walls, cliffs and closed doors.** It stays 15 m in the open. Tree trunks do not
block it. The same rule applies to name tags on the players' screens, which would otherwise show
through the cabin walls. Voices still carry through walls.

**What is inside a container** is seen when it is open and at most 4 m away, and remembered
afterwards.

**The description of the surroundings** gets a section for fixtures. States and possible actions
are spelled out, because small models act on what they read:

```
Things here:
- the kitchen cupboard (fix_cupboard): 3 m away, open, a carved wooden owl inside
- the iron strongbox (fix_strongbox): 9 m away, at the log cabin, locked, you do not know what is inside
- the campfire (fix_campfire): 24 m away, out when you last saw it. Your tinderbox can light it
```

To keep prompts short, each entry is one line, places come without their distance unless they are
within 15 m, and objects the bot does not know the place of are left out. Prompts may grow by 40% at most.

**New events:** a bot notices when somebody in sight opens, closes, unlocks, forces, lights or
puts out something, or puts an object away. It thinks about it at once only when it concerns its
secret; otherwise it only remembers it.

## Goals

### For humans: a fourth kind

| Goal | Completed by |
| --- | --- |
| Light the campfire | lighting it |
| See what is in the iron strongbox | opening it, or standing at it when it is already open and pressing E |
| Fill the wooden bucket at the waterfall | filling it |

**Nobody can use up someone else's goal.** The fire goes out by itself, a full bucket can be filled
again, and an open strongbox can still be looked into. Goals stay unique, and the fourth kind is
drawn as often as the others.

If the goal is an object that lies in the strongbox, it completes when the object is taken, as
today. No goal mentions where to look.

### For bots

- **Hide an object:** the secret now says that containers exist, and that a closed one is safer
  than a spot in the grass.
- **Guard an action (new):** one for each new goal: "You do not want a fire here tonight",
  "Nobody should look into the strongbox", "You do not want anybody to carry water". They also serve
  as decoys, so guarding one still proves nothing.
- `hiding_spot` stays, for objects and for bots that want to be alone.

The system prompt gets one more rule, to make them live in the place: open things, light the
fire, tidy up, and wonder aloud about what has changed.

## Technical design

### Scene file

The scene is generated by a script, `tools/make_scene.py`, which grows out of
`make_placeholder_scene.py`. It replaces the scene that was planned in Forma. A
script gives one consistent style, can be reviewed in a pull request and needs no licence. It may
drive Blender through its Python API where plain shapes are not enough; the GLB is committed, so
neither the server nor CI needs Blender.

| Prefix | Meaning | glTF extras |
| --- | --- | --- |
| `fix_*` | fixture | `kind`, `description`, `radius`, `key` and `forced_by` for a lock |
| `spot_*` | where an object can start (empty node) | `inside`: the id of a container, if any |
| `wall_*` | blocks sight | |
| `roof_*` | hidden while your own avatar is under it | |
| `place_*` | as today | adds `goal`: false for landmarks |

- `scene.json` goes to version 2. It adds the fixtures, the spots and a second grid for what blocks
  sight, with the same cells as the walkable one. `build_scene.py` works out a door's cells from its mesh.
- The build fails if a spot, a fixture or a place cannot be reached from the spawn points.
- `names.json` needs all 29 descriptions in the 6 other languages. A test already checks this.
- The meadow is gone: tests use a scene of 10 by 10 m made in code, or the real one.

### Server

- `world/fixtures.py`: kinds, states and the rules table above, in pure Python without networking.
- **Doors and movement:** the walkable grid ignores doors. The room keeps the set of cells blocked by
  closed doors and checks moves against both. Clients do the same with the door states they receive.
- **Doors and bots:** the navigator also ignores doors, so all rooms can still share it. The body opens
  the door when its next steps cross one.
- **Pathfinding:** a search on a mock-up of this map took 4 ms at the median and 37 ms at
  worst, up from 1 and 6 ms on the meadow. A tick lasts 50 ms. A search for a spot that cannot be
  reached took 92 ms. As built, the search is four times as fast: 1 ms at the median and 11 ms at
  worst on the real map, for paths about 3% longer than the shortest. What cannot be reached is known
  at once. With 10 bots the longest tick took 7 ms, so searches need no queue.

### Protocol

The version goes up by one from milestone 5 (6 to 7).

| Direction | Type | Change |
| --- | --- | --- |
| Client → server | `interact` | Adds `action`: `take`, `give`, `find`, `open`, `close`, `put_in` or `use`. `find` is for goals that only need you to be there. The client says what the prompt showed, so a door that someone just opened is not closed by mistake |
| Server → client | `world` (new) | Every fixture and object with its state, sent on joining, when a round starts and on every change |
| Server → client | `snapshot` | No longer carries objects |
| Server → client | `interaction` | New outcomes such as `opened`, `locked`, `lit`, `filled`, `doorway_blocked`, `cannot_use` |

- **Each player only gets the objects they can see or have seen**, from the second pull request on.
  The first one still sends every position to everyone, as before, so a modified client could go
  straight to its goal.
- **What is in a closed container is not sent**, not even its position. Clients hide any object that
  `world` does not list. Otherwise a modified client would see through every lid.
- With 15 players, a snapshot is about 1.8 KB today. Twelve objects in it would make 2.4 KB, 20 times
  a second. Moving objects to `world` brings it down to 1.6 KB.

### Client

- **Indoors:** the roof disappears when you walk in, and walls between the camera and your avatar
  turn see-through. The camera sits 7 m behind the avatar, so without this it would film the
  outside of the cabin. The cave works the same way.
- **Shadows** follow the player. They go off by themselves below 20 frames a second,
  and are never on without a graphics card.
- **The E key** puts your own goal first when it is in reach, or an object lying at the foot of the oak
  would be in the way of finding the oak.
- **Fog** starts further away, so that the cliff can be seen from the campfire.
- **Light:** late afternoon. The fire and the lit lantern are the only other lights, without shadows.
- **Movement:** doors swing, water and flames move with simple animated meshes.
- **Budget:** at most 150,000 triangles, 150 draw calls and 3 MB for the GLB; 60 frames a second on a
  laptop with integrated graphics. Trees are drawn as instances of 3 or 4 models.

## Build order

Three pull requests, each one playable. Bots only get new actions in the second, so problems
with the map and with the model do not mix.

1. **The place:** scene script, map, 12 objects, shuffled spots, blocked sight, camera, shadows and
   the `world` message. Doors stand open and containers are only decoration, so nothing starts inside
   them. Bots use today's actions.
2. **Doors and containers:** fixtures, the E key, `open`, `close` and `put_in`, unlocking and forcing,
   what bots perceive. **Stop here and check the call log** of a few real rounds before going on: do
   bots use the actions, and for good reasons? If not, fix descriptions and prompts first.
3. **Fire, water, light and new goals:** the remaining uses, the new goals and the secrets that go
   with them, then a playtest.

`use` and the R key arrive with the second one for the strongbox, and get their other uses in the
third.

## Checks

**Automated**

- Every row of the rules table, with its refusals: wrong tool, out of reach, blocked doorway.
- For 1,000 random rounds: every goal can be completed, and the strongbox holds something at the start.
- Nobody walks through a closed door, and nobody is told what is in a closed container.
- Bots do not see through walls, open doors on their way, and find again what they put away.
- In the browser: open the cupboard and take what is inside; unlock the strongbox; light the fire
  and see the goal completed.
- `simulate_round.py` with 10 bots: no tick over 50 ms at the 99th percentile, and no more than 25
  model calls a minute (22 today).

**In real rounds**, from the call log. `report_calls.py` gets a count of actions by name and of refusals.

| Measure, over 3 rounds with 5 bots | Target |
| --- | --- |
| New actions that bots took on their own | at least 1 per bot and round |
| Tool calls refused or failed | under 10% |
| Median answer time to a player | no more than 20% slower than before |
| Median time for a player to finish | between 3 and 8 minutes |

The targets are first guesses, to be adjusted after the first pull request.

## Risks

| Risk | Mitigation |
| --- | --- |
| Bots ignore the new actions, or use them at random | States and possible actions are in the text; check after the second pull request |
| Longer prompts slow down answers | One line per entry, 40% limit, measured in the call log |
| Eleven tools confuse a small model. The switch to Mistral 5 Flash has not been tested in real rounds yet | Test it on today's game first; if needed, only offer tools that can do something right now |
| The map feels empty with 2 humans and 3 bots | Everybody starts at the campfire; idle bots stroll along the paths and back to where people are; the lobby suggests more bots; measured in the first pull request |
| Someone keeps the key and the axe away from others | Bots put things down after 45 s, and a player can only carry one of the two |
| Conflicts with open work on voice and on the cast | Start after both are merged |

## Not in this milestone

- Several scenes, or a scene that depends on the Context
- Day and night, weather, darkness that hides things
- Slopes, swimming, climbing, jumping
- Inventories, crafting, breaking things other than the strongbox
- Sounds of water and fire, which would fit well with voice later

## Decisions

Confirmed on 2026-12-30:

1. A Python script makes the scene, with Blender if needed.
2. The map is 80 by 80 m, with 3 bots by default and 10 at most, as today.
3. Humans can get the new kind of goal.
4. Objects start in different spots each round.

## As built

**The place.** Bots are told the distance to a place
only within 15 m, and they start within 25 m of the campfire so that nobody begins alone.

**Doors and containers.** Where the result differs from the text above, or fills a gap in it:

- Players are told about objects they can see within 30 m, against 15 m for bots, so that things do
  not pop up on screen.
- Nothing can be taken, given or opened through a wall or a closed door.
- Shift+E closes the open door or container that E is about, or else the nearest one. An open door
  comes last for E, or it would get in the way of everything lying near it.
- Pressing R with the axe starts the five seconds; walking off or dropping the axe stops them.
- Bots notice when something is not where they last saw it, and then no longer list it.
- A bot that strolls about without a plan does not open doors.
- Two changes come from the logs of real rounds. Going to the hiding spot now puts down what the bot
  carries, and its arms get tired three times later when it is bringing something somewhere. And only
  about half of the bots guard something, with places and people among the decoys, instead of nearly
  all of them hiding an object.
- In the simulated round, the player now walks up to a bot before asking. Standing still in the
  middle of this larger map, few bots were near enough to hear the question.

**Fire, water, light and the new goals.** Likewise:

- The version of the protocol is 9. `world` says of a fire that it is `out` or `burning`, and of an
  object that it is `lit` or `full`. What a goal asks for is written in the scene, as the `task` of a fixture.
- Lighting the carried lantern at the campfire is `use` on the campfire, so R does it. Nothing puts the
  lantern out, and only water puts out the fire.
- The screen says what a fire or the waterfall takes when you come with empty hands or the wrong thing,
  such as "The campfire is out. It takes a tin tinderbox, or a dented brass lantern that is lit."
- "See what is in the iron strongbox" also completes for whoever forces or unlocks it, and with E for whoever finds
  it open. If somebody closed it again, opening it is enough: it never locks twice.
- In the second step, a bot swapped two objects in a chest over and over. So that fire and water do not
  start the same, a bot is told what its action changed and what it still carries, filling a full bucket is refused,
  and it is not offered to put out the fire it lit, or to light again the one it put out. It still can, when
  somebody asks.
- A campfire is a place as well as a fixture, and so is the waterfall. A name that fits both means one or the other,
  depending on what the bot wants to do.
- Flames, the glow of the lantern and the water in the bucket are parts of the scene file that show only in
  that state. The two lights are always in the scene and dark when off, since adding one freezes the screen for
  a moment. Without a graphics card there are flames, but no light from them.
