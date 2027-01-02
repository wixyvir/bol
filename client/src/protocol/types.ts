/* Generated from the server's Pydantic models by npm run gen:protocol. Do not edit. */

/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "RoundState".
 */
export type RoundState = "lobby" | "generating" | "playing" | "ended";

/**
 * BOL WebSocket protocol v9. Generated, do not edit.
 */
export interface Protocol {
  client:
    JoinMsg | MoveMsg | ConfigureMsg | StartMsg | InteractMsg | DropMsg | SayMsg | TypingMsg | ListenMsg | TalkMsg;
  server:
    | WelcomeMsg
    | PlayerJoinedMsg
    | PlayerLeftMsg
    | SnapshotMsg
    | WorldMsg
    | CorrectionMsg
    | SettingsMsg
    | RoundMsg
    | GoalMsg
    | InteractionMsg
    | ChatMsg
    | CaptionMsg
    | BotDebugMsg
    | ErrorMsg;
}
/**
 * First message on a new connection.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "JoinMsg".
 */
export interface JoinMsg {
  type: "join";
  name: string;
  /**
   * From an earlier ``welcome`` in this room: come back as the same player
   */
  resume_token: string | null;
}
/**
 * The client's own avatar pose, sent at up to ``tick_hz``.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "MoveMsg".
 */
export interface MoveMsg {
  type: "move";
  /**
   * World position [x, y, z] in metres
   *
   * @minItems 3
   * @maxItems 3
   */
  position: [number, number, number];
  /**
   * Yaw in radians
   */
  rotation: number;
  /**
   * Monotonic counter, echoed back in corrections
   */
  seq: number;
}
/**
 * The host sets up the next round, any time none is running.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "ConfigureMsg".
 */
export interface ConfigureMsg {
  type: "configure";
  tones: ("fun" | "scary" | "mysterious" | "absurd" | "dramatic" | "romantic" | "melancholic" | "violent")[];
  bot_count: number;
  /**
   * Ideas for characters; the others are invented
   */
  characters: string[];
}
/**
 * The host starts a round, from the lobby or again after the podium.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "StartMsg".
 */
export interface StartMsg {
  type: "start";
}
/**
 * Do something with an object, player, place or fixture in range. ``find`` is for goals that
 * only need you to be there. ``use`` is about what you carry. The client says what it offered to
 * the player, so that a door somebody just opened is not closed by mistake.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "InteractMsg".
 */
export interface InteractMsg {
  type: "interact";
  action: "take" | "give" | "find" | "open" | "close" | "put_in" | "use";
  target_id: string;
}
/**
 * Put down the carried object.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "DropMsg".
 */
export interface DropMsg {
  type: "drop";
}
/**
 * Proximity chat: only players within ``chat_radius`` receive it.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "SayMsg".
 */
export interface SayMsg {
  type: "say";
  text: string;
  /**
   * Player this is addressed to; others still hear
   */
  to: string | null;
}
/**
 * The player is writing a chat message. Repeated every few seconds while they are, since it
 * expires on its own; bots nearby wait for them.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "TypingMsg".
 */
export interface TypingMsg {
  type: "typing";
  active: boolean;
}
/**
 * Whether the player wants to hear bots. Off until they say so.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "ListenMsg".
 */
export interface ListenMsg {
  type: "listen";
  active: boolean;
}
/**
 * Push-to-talk. Between ``start`` and ``stop``, the client sends binary frames of 16 kHz
 * 16-bit little-endian mono audio, each within ``max_message_bytes``. The words then arrive like a
 * typed ``say``.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "TalkMsg".
 */
export interface TalkMsg {
  type: "talk";
  action: "start" | "stop";
  /**
   * Chosen by the client, echoed back in captions
   */
  talk_id: number;
}
/**
 * Sent once after a successful ``join``.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "WelcomeMsg".
 */
export interface WelcomeMsg {
  type: "welcome";
  protocol_version: 9;
  room_id: string;
  player_id: string;
  /**
   * Secret. Send it in ``join`` to come back as this player after a refresh
   */
  resume_token: string;
  tick_hz: number;
  /**
   * Reach for objects and players, in metres
   */
  interact_range: number;
  /**
   * How far a chat message carries, in metres
   */
  chat_radius: number;
  /**
   * Bots can speak out loud on this server
   */
  can_listen: boolean;
  /**
   * Players can talk instead of typing on this server
   */
  can_talk: boolean;
  round_state: RoundState;
  spawn: EntityState;
  players: PlayerInfo[];
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "EntityState".
 */
export interface EntityState {
  id: string;
  /**
   * World position [x, y, z] in metres
   *
   * @minItems 3
   * @maxItems 3
   */
  position: [number, number, number];
  rotation: number;
  /**
   * A bot working out an answer to a human
   */
  thinking: boolean;
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "PlayerInfo".
 */
export interface PlayerInfo {
  id: string;
  name: string;
  kind: "human" | "bot";
  is_host: boolean;
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "PlayerJoinedMsg".
 */
export interface PlayerJoinedMsg {
  type: "player_joined";
  player: PlayerInfo;
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "PlayerLeftMsg".
 */
export interface PlayerLeftMsg {
  type: "player_left";
  player_id: string;
  new_host_id: string | null;
}
/**
 * Authoritative poses of every player, broadcast every tick.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "SnapshotMsg".
 */
export interface SnapshotMsg {
  type: "snapshot";
  tick: number;
  /**
   * Server clock in seconds, for client interpolation
   */
  server_time: number;
  entities: EntityState[];
}
/**
 * Doors, containers, fires and objects, sent on joining and on every change. Each player gets
 * their own: only objects they can see or have seen, as they last saw them. Never what is in a
 * closed container. A client must not show any other object.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "WorldMsg".
 */
export interface WorldMsg {
  type: "world";
  fixtures: FixtureState[];
  objects: ObjectState[];
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "FixtureState".
 */
export interface FixtureState {
  id: string;
  status: "open" | "closed" | "locked" | "out" | "burning" | "flowing";
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "ObjectState".
 */
export interface ObjectState {
  id: string;
  /**
   * Where it lies, or was picked up when somebody carries it
   *
   * @minItems 3
   * @maxItems 3
   */
  position: [number, number, number];
  /**
   * Id of the player carrying it
   */
  held_by: string | null;
  /**
   * Id of the open container it lies in
   */
  inside: string | null;
  /**
   * A lantern that is lit, a bucket that is full
   */
  condition: ("lit" | "full") | null;
}
/**
 * The client must snap to this pose: its ``move`` was rejected, or a round starts.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "CorrectionMsg".
 */
export interface CorrectionMsg {
  type: "correction";
  seq: number;
  /**
   * World position [x, y, z] in metres
   *
   * @minItems 3
   * @maxItems 3
   */
  position: [number, number, number];
  rotation: number;
  reason: "too_fast" | "not_walkable" | "respawn";
}
/**
 * What the room and its next round are about, sent on joining and on every change.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "SettingsMsg".
 */
export interface SettingsMsg {
  type: "settings";
  /**
   * What the bots speak
   */
  language: "en" | "fr" | "es" | "de" | "it" | "pt" | "nl";
  /**
   * The story of the room; empty for none
   */
  context: string;
  tones: ("fun" | "scary" | "mysterious" | "absurd" | "dramatic" | "romantic" | "melancholic" | "violent")[];
  bot_count: number;
  /**
   * 0 when this server has no bots
   */
  max_bots: number;
  /**
   * The host's ideas. Empty for everyone else
   */
  characters: string[];
}
/**
 * Round state, sent on joining and on every change.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "RoundMsg".
 */
export interface RoundMsg {
  type: "round";
  state: RoundState;
  /**
   * Time left when sent; null unless playing
   */
  remaining_s: number | null;
  podium_size: number;
  /**
   * Finishers in order; once ended, followed by everyone who lost
   */
  standings: Standing[];
  end_reason: ("podium_full" | "all_finished" | "nobody_searching" | "time_up") | null;
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "Standing".
 */
export interface Standing {
  player_id: string;
  name: string;
  /**
   * 1 is the winner; null for players who lost
   */
  rank: number | null;
  /**
   * Seconds from round start to completion
   */
  time_s: number | null;
  /**
   * What they had to find; null until the round ends
   */
  goal: string | null;
  /**
   * Null until the round ends
   */
  goal_kind: ("player" | "object" | "place" | "action") | null;
}
/**
 * Your own secret goal. Never sent to anyone else.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "GoalMsg".
 */
export interface GoalMsg {
  type: "goal";
  /**
   * Null when no target was left: you only watch
   */
  goal: GoalInfo | null;
  reason: "assigned" | "replaced" | "completed";
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "GoalInfo".
 */
export interface GoalInfo {
  kind: "player" | "object" | "place" | "action";
  /**
   * What to find; for an ``action``, what to do
   */
  description: string;
  completed: boolean;
}
/**
 * What an ``interact`` did, told to the player who did it (or who received an object).
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "InteractionMsg".
 */
export interface InteractionMsg {
  type: "interaction";
  /**
   * The interact target; for ``received``, the giver
   */
  target_id: string;
  outcome:
    | "goal_completed"
    | "picked_up"
    | "gave"
    | "received"
    | "nothing"
    | "out_of_range"
    | "already_held"
    | "hands_full"
    | "only_watching"
    | "unknown_target"
    | "opened"
    | "closed"
    | "unlocked"
    | "forcing"
    | "forced"
    | "interrupted"
    | "put_in"
    | "already_open"
    | "already_closed"
    | "not_open"
    | "locked"
    | "doorway_blocked"
    | "cannot_use"
    | "lit"
    | "lit_carried"
    | "put_out"
    | "filled"
    | "already_burning"
    | "not_burning"
    | "empty";
  /**
   * The object that changed hands, or that you carry and that changed, if any
   */
  object_id: string | null;
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "ChatMsg".
 */
export interface ChatMsg {
  type: "chat";
  speaker_id: string;
  speaker_name: string;
  text: string;
  to: string | null;
  /**
   * Replies to offer. Only sent to the player a bot talks to
   */
  suggestions: string[];
  /**
   * The line out loud, at ``/api/speech/{speech_id}``. Only sent to who listens
   */
  speech_id: string | null;
}
/**
 * How writing down what you say is going. Only sent to you; everyone in earshot gets the
 * words as ``chat`` once they are ``said``.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "CaptionMsg".
 */
export interface CaptionMsg {
  type: "caption";
  talk_id: number;
  state: "live" | "said" | "nothing" | "failed";
  /**
   * The words so far, while ``live``
   */
  text: string;
}
/**
 * A bot's mind laid bare, twice a second. Only sent when the server runs with
 * ``BOL_BOT_DEBUG``, because it gives secrets away.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "BotDebugMsg".
 */
export interface BotDebugMsg {
  type: "bot_debug";
  bot_id: string;
  name: string;
  secret: string;
  plan: string;
  thinking: boolean;
  /**
   * What the last thought was about
   */
  trigger: string;
  thought: string;
  /**
   * Tool calls of the last thought, one per line
   */
  actions: string;
  /**
   * How long the last thought took
   */
  latency_s: number;
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "ErrorMsg".
 */
export interface ErrorMsg {
  type: "error";
  code:
    | "room_not_found"
    | "room_full"
    | "bad_message"
    | "not_joined"
    | "already_joined"
    | "not_host"
    | "round_running"
    | "no_goals"
    | "rate_limited"
    | "no_new_characters";
  message: string;
}
