/** What the action keys would do right now. Pure logic: the server has the final say. */

import type { InteractMsg } from "../protocol";

export type TargetKind = "object" | "player" | "place" | "door" | "container";
export type InteractAction = InteractMsg["action"];

/** Something with an id and a name to show. */
export interface Thing {
  id: string;
  label: string;
}

export interface Target extends Thing {
  kind: TargetKind;
  x: number;
  z: number;
  /** How close you must be, in metres. */
  range: number;
  /** Doors and containers only. */
  status?: "open" | "closed" | "locked";
  /** What lies in an open container. */
  content?: Thing | undefined;
  /** What opens a lock: the key works at once, the other tool breaks it. */
  key?: Thing | undefined;
  forcedBy?: Thing | undefined;
}

/** What you are looking for. */
export type Wanted = Pick<Target, "kind" | "label">;

/** What a key does, and how to say so. */
export interface Offer {
  key: "E" | "Shift+E" | "R";
  action: InteractAction;
  targetId: string;
  text: string;
}

/**
 * Nearest target in range. What only can be closed counts when nothing else is in reach, or the
 * open door you stand in would hide everything else; and places after that: their radius is
 * large, so an object lying by the well must win over the well itself. What you are looking for
 * (``wanted``) wins over everything: nothing lying around may be in the way of finding it.
 */
export function nearestTarget(
  x: number,
  z: number,
  targets: Iterable<Target>,
  wanted?: Wanted,
  carrying?: Thing,
): Target | undefined {
  let best: Target | undefined;
  let bestScore = Infinity;
  for (const t of targets) {
    const distance = Math.hypot(t.x - x, t.z - z);
    if (distance > t.range) continue;
    if (t.kind === wanted?.kind && t.label === wanted.label) return t;
    if (t.content && wanted?.kind === "object" && t.content.label === wanted.label) return t;
    const onlyCloses = t.status === "open" && !t.content && !(t.kind === "container" && carrying);
    const score = distance + (t.kind === "place" ? 1000 : onlyCloses ? 500 : 0);
    if (score < bestScore) {
      best = t;
      bestScore = score;
    }
  }
  return best;
}

/** What each key does, given the targets around and the one that E is about. */
export function offers(
  x: number,
  z: number,
  targets: readonly Target[],
  target: Target | undefined,
  carrying: Thing | undefined,
): Offer[] {
  const found: Offer[] = [];
  const main = target && primary(target, carrying);
  if (main) found.push(main);
  const near = targets
    .filter((t) => t.status !== undefined && Math.hypot(t.x - x, t.z - z) <= t.range)
    .sort((a, b) => Math.hypot(a.x - x, a.z - z) - Math.hypot(b.x - x, b.z - z));
  const open = target?.status === "open" ? target : near.find((t) => t.status === "open");
  if (open && main?.action !== "close") {
    found.push({ key: "Shift+E", action: "close", targetId: open.id, text: `close ${open.label}` });
  }
  const lock = near.find((t) => t.status === "locked" && carrying && [t.key?.id, t.forcedBy?.id].includes(carrying.id));
  if (lock && carrying) {
    const how = carrying.id === lock.key?.id ? "unlock" : "break open";
    found.push({ key: "R", action: "use", targetId: lock.id, text: `${how} ${lock.label} with ${carrying.label}` });
  }
  return found;
}

function primary(target: Target, carrying: Thing | undefined): Offer {
  const offer = (action: InteractAction, text: string, targetId = target.id): Offer => ({
    key: "E",
    action,
    targetId,
    text,
  });
  const { label, content } = target;
  switch (target.kind) {
    case "object":
      return offer("take", `${carrying ? "swap for" : "pick up"} ${label}`);
    case "player":
      return carrying ? offer("give", `give ${carrying.label} to ${label}`) : offer("find", `interact with ${label}`);
    case "place":
      return offer("find", `inspect ${label}`);
    case "container":
      if (target.status === "open") {
        if (carrying) {
          const swap = content ? ` and take ${content.label}` : "";
          return offer("put_in", `put ${carrying.label} in ${label}${swap}`);
        }
        if (content) return offer("take", `take ${content.label} from ${label}`, content.id);
      }
      break;
    case "door":
      break;
  }
  return target.status === "open" ? offer("close", `close ${label}`) : offer("open", `open ${label}`);
}

/** "It takes a heavy iron key, or a rusty axe." */
export function lockHint({ key, forcedBy }: Target): string {
  const tools = [key, forcedBy].flatMap((t) => (t ? [t.label] : []));
  return tools.length ? `It takes ${tools.join(", or ")}.` : "";
}

/** Prompt lines shown above the controls help, e.g. "E: pick up a heavy iron key". */
export function promptLines(target: Target | undefined, found: readonly Offer[], carrying: Thing | undefined): string[] {
  const useful = target?.status === "locked" ? found.filter((o) => o.key !== "E") : found;
  const lines = useful.map((o) => `${o.key}: ${o.text}`);
  if (target?.status === "locked") {
    lines.unshift(`${capital(target.label)} is locked.${useful.length ? "" : ` ${lockHint(target)}`}`);
  }
  if (carrying) lines.push(`F: drop ${carrying.label}`);
  return lines;
}

export function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
