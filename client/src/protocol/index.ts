// Hand-written entry point over the generated types (types.ts), so imports stay stable.
import type { Protocol } from "./types";

export type * from "./types";
export type ClientMessage = Protocol["client"];
export type ServerMessage = Protocol["server"];
export type Vec3 = [number, number, number];
