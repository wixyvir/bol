/* Generated from the server's Pydantic models by npm run gen:protocol. Do not edit. */

/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "RoundState".
 */
export type RoundState = "lobby" | "generating" | "playing" | "ended";

/**
 * BOL WebSocket protocol v1. Generated, do not edit.
 */
export interface Protocol {
  client: JoinMsg | MoveMsg;
  server: WelcomeMsg | PlayerJoinedMsg | PlayerLeftMsg | SnapshotMsg | CorrectionMsg | ErrorMsg;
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
 * Sent once after a successful ``join``.
 *
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "WelcomeMsg".
 */
export interface WelcomeMsg {
  type: "welcome";
  protocol_version: number;
  room_id: string;
  player_id: string;
  tick_hz: number;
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
 * Authoritative poses of every entity, broadcast every tick.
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
 * The server rejected a ``move``; the client must snap back to this pose.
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
  reason: "too_fast" | "not_walkable";
}
/**
 * This interface was referenced by `Protocol`'s JSON-Schema
 * via the `definition` "ErrorMsg".
 */
export interface ErrorMsg {
  type: "error";
  code: "room_not_found" | "room_full" | "bad_message" | "not_joined" | "already_joined";
  message: string;
}
