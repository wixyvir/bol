# BOL prototype PRD

Dec 13, 2026 · @Cyprien

## Overview

BOL is a browser-based multiplayer 3D exploration game where up to 5 humans and 10 AI bots share one scene, and every round plays differently because bot personalities and goals are regenerated each game.

**Vision.** Humans chase personal goals (find a player, an object or a place) while AI bots with their own personalities and counter-goals help, hide, mislead or lie. Bots run on an OpenAI-compatible API (Mistral Large 4 for the prototype).

**Prototype goals**

- Prove that a small group can join from a link and play a full round in the browser.
- Prove that bots feel alive: they move, talk to each other, react to players, and behave differently every game.
- Keep content fixed (one scene) so all variety comes from bots and goal assignment.

**Success criterion.** 3 friends join from a shared link, play a complete round of about 10 minutes, and come away saying the bots felt alive and the round was different from the last one.

## Game loop

Each human gets one secret goal per round, completes it by interacting with the right object, player or place, and the round ends when 3 humans have finished.

**Round flow**

1. Host opens a room and shares the link; humans join (up to 5).
2. Server fills the room with bots (up to 10), generates their personalities and assigns all goals.
3. Each human sees their own goal privately; bots get matching counter-goals.
4. Free exploration with proximity chat; humans and bots move, talk, pick up and move objects.
5. A human completes their goal by interacting with the target (object, player or place).
6. The round ends when 3 humans have finished, every human has finished, or the round timer runs out; a podium shows the finishers in order and everyone else has lost.

**Human goal types**

| Goal type | Example | Completed by |
| --- | --- | --- |
| Find a player | Find the player named Mara | Interacting with that player |
| Find an object | Find the brass lantern | Interacting with the object |
| Find a place | Find the old well | Interacting with the place marker |

**Bot counter-goals** are linked to human goals without the bot knowing which human holds them, for example: hide the brass lantern, avoid being found by strangers, or give wrong directions to the old well.

**Rules**

- Humans know which players are bots (shown on name tags) for this prototype.
- Bots are not told any player's goal; they only know their own goal and what they observe or hear.
- Objects can be picked up, carried and dropped by both humans and bots, so a hidden object can really move.

## World

The prototype ships one fixed, low-poly scene with a fixed set of objects and places, modeled in Forma and loaded in the browser.

- **Scene:** one hand-built map, exported as glTF/GLB (the standard web 3D format).
- **Objects:** a fixed set of interactable props that can be picked up, carried, dropped and handed over.
- **Places:** named locations (marker zones) that goals can target.
- **Naming convention:** objects and places carry stable ids in the scene file (e.g. `obj_lantern`, `place_well`) plus a short description, so the game and the bots can reference them.
- **Scene description:** a short text description of the scene and its mood, used as context for bot personality generation and bot reasoning.

More scenes and object sets come after the prototype.

## Players and chat

Humans join a room from a shared link with no account, move freely in 3D, and talk by typed proximity chat that bots also use.

**Joining and room**

- One room = one game, joined from a link; the player picks a display name.
- Capacity: 5 humans and 10 bots maximum per room.
- Desktop browser only for v1.

**Movement and interaction**

- Free 3D movement (keyboard and mouse) with a visible avatar and name tag; bots are visibly tagged as bots.
- An interact action on a nearby object, player or place picks up, drops, hands over, or completes a goal.

**Proximity chat**

- Typed messages are heard only by players within a set radius, shown as speech bubbles and in a local chat log.
- Bot-to-bot and bot-to-human messages follow the same rule, so nearby humans can overhear them.
- A human can interrupt a bot at any time with a typed question; the bot stops, faces them and answers.
- A bot can ask questions to humans or other bots in the same way.

## AI bots

Each bot gets a fresh personality and a counter-goal every game, acts on its own in the world, and decides whether to follow its goal based on that personality.

**Personality sources**

1. **Pre-written list (optional):** the host can supply base personalities; the LLM enhances and varies them each game.
2. **Generated:** with no list, the LLM generates personalities from the scene description and the game settings.

**Game settings** set the tone for generation, as tags such as "scary", "fun" or "violent" (list to be extended).

**A personality includes**

- Name, short backstory and role in the scene
- Traits that shape behavior (honest or deceitful, talkative or quiet, helpful or hostile)
- Speaking style
- Its counter-goal for the round

**Behavior**

- Bots act autonomously: they wander, talk to each other, approach players and move objects.
- Bots follow their counter-goal only as far as their personality allows; an honest bot may refuse to lie or drop hints.
- Bots know their own goal and what they see and hear nearby; they never see players' goals.
- When interrupted by a human, a bot pauses its current action and answers in character.
- Each game starts clean: no memory carries over between games.

**LLM provider:** Mistral Large 4 through its OpenAI-compatible endpoint. No cost cap for the prototype; response latency is the main constraint with up to 10 bots.

## Room settings

When creating a room, the host picks a language and writes a free-text Context; both apply to the whole round.

- **Language:** chosen from a fixed list at room creation. All bot speech, generated personalities and UI goal text use it. The list is limited to languages that both Mistral speech-to-text and text-to-speech support, so voice works in every room.
- **Context:** a short text written by the host (for example “A fishing village the night after a storm; everyone is on edge”). It is shown to every human on the join screen and in the HUD, and added to every bot prompt and to personality generation, next to the scene description and tone tags.

## Voice

Bots speak out loud with their own voice, and humans can answer by voice or keyboard; text stays the source of truth.

- **Bot speech:** every bot line is spoken with a voice picked for its personality and the room language, played as positional audio from the bot’s position, and still shown as a speech bubble and in the chat log.
- **Human voice input:** push-to-talk; the speech is transcribed and sent as a normal proximity chat message, so it follows the same range and interrupt rules as typed text.
- **Keyboard stays first-class:** typing works at any time, and a player can mute bot voices.
- **Proximity:** only players in hearing range get a bot’s audio, matching the chat rule.
- **Provider:** Mistral Voxtral speech-to-text (realtime) and Voxtral text-to-speech.

## Scope and next steps

**Out of scope for v1**

- Accounts, profiles and persistence between games
- Multiple scenes or user-made content
- Mobile and touch controls
- Voice chat between humans, and voice cloning for bots
- Hidden-bot mode (humans not knowing who is a bot)
- Bot memory across games

**Decisions and open questions**

- Decided: the round timer is 10 minutes.
- Decided: every goal is unique per round; two humans never share a target.
- Decided: bots cannot win; only humans are ranked.
- Decided: the room host sets the game settings and bot count before the round starts.
- Decided: no moderation of bot messages for the prototype.
- Decided: bots keep acting when no human is nearby, but think and act less often.

**Plan**

1. **Finalize this PRD:** set the round timer length and lock v1 scope.
2. **Tech architecture:** client 3D engine, real-time multiplayer server, bot agent loop and LLM integration, scene pipeline from Forma.
3. **Vertical slice:** one scene, 2 humans and 3 bots, one goal type, proximity chat, end-to-end round.
4. **Full prototype and playtest:** all goal types, 5 humans and 10 bots, personality generation, room language and Context, then a playtest with 3 friends against the success criterion.
5. **Voice:** bots speak with their own voices and humans answer by push-to-talk or keyboard.
6. **Richer world:** a larger low-poly scene (a cabin in the woods, a campfire, a waterfall, a forest) with more objects, and new actions such as open, unlock and light. See the [specification](milestone-6.md).
