/** What the action keys would do right now. Pure logic: the server has the final say. */

import type { FixtureState, GoalMsg, InteractMsg, ObjectState } from "../protocol";
import type { SceneManifest } from "./walkgrid";

export type TargetKind = "object" | "player" | "place" | "door" | "container" | "fire" | "water";
export type InteractAction = InteractMsg["action"];

/** Something with an id and a name to show. */
export interface Thing {
  id: string;
  label: string;
  /** Objects only: what they do with fire and water, and whether they are lit or full. */
  role?: SceneManifest["objects"][number]["role"];
  condition?: ObjectState["condition"];
}

export interface Target extends Thing {
  kind: TargetKind;
  x: number;
  z: number;
  /** How close you must be, in metres. */
  range: number;
  /** Whatever stays in place: doors, containers, fire and water. */
  status?: FixtureState["status"];
  /** What a goal may ask to do with it. */
  task?: string;
  /** What lies in an open container. */
  content?: Thing | undefined;
  /** What opens a lock: the key works at once, the other tool breaks it. */
  key?: Thing | undefined;
  forcedBy?: Thing | undefined;
  /** What a fire can be lit with. */
  litBy?: Thing[];
}

/** What you are looking for. */
export type Wanted = Pick<NonNullable<GoalMsg["goal"]>, "kind"> & { label: string };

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
 * (``wanted``) wins over everything: nothing lying around may be in the way of finding it. Fire
 * and water are for what you carry only.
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
    if (distance > t.range || t.kind === "fire" || t.kind === "water") continue;
    if (wanted && hasToDo(t, wanted)) return t;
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

function hasToDo(target: Target, wanted: Wanted | undefined): boolean {
  return wanted?.kind === "action" && target.task === wanted.label;
}

/** What each key does, given the targets around and the one that E is about. */
export function offers(
  x: number,
  z: number,
  targets: readonly Target[],
  target: Target | undefined,
  carrying: Thing | undefined,
  wanted?: Wanted,
): Offer[] {
  const found: Offer[] = [];
  const main = target && primary(target, carrying, wanted);
  if (main) found.push(main);
  const near = targets
    .filter((t) => Math.hypot(t.x - x, t.z - z) <= t.range)
    .sort((a, b) => Math.hypot(a.x - x, a.z - z) - Math.hypot(b.x - x, b.z - z));
  const open = target?.status === "open" ? target : near.find((t) => t.status === "open");
  if (open && main?.action !== "close") {
    found.push({ key: "Shift+E", action: "close", targetId: open.id, text: `close ${open.label}` });
  }
  for (const t of near) {
    const text = carrying && use(t, carrying);
    if (!text) continue;
    found.push({ key: "R", action: "use", targetId: t.id, text });
    break;
  }
  return found;
}

/** What comes of using what you carry on something, if anything does. */
function use(target: Target, carrying: Thing): string | undefined {
  const { kind, label, status } = target;
  const { role, condition } = carrying;
  const passesFlame = role === "tinder" || (role === "light" && condition === "lit");
  if (status === "locked") {
    if (carrying.id === target.key?.id) return `unlock ${label} with ${carrying.label}`;
    if (carrying.id === target.forcedBy?.id) return `break open ${label} with ${carrying.label}`;
  }
  if (kind === "water" && role === "vessel") return `fill ${carrying.label} at ${label}`;
  if (kind === "fire" && status === "out" && passesFlame) return `light ${label} with ${carrying.label}`;
  if (kind === "fire" && status === "burning") {
    if (role === "light" && condition !== "lit") return `light ${carrying.label} at ${label}`;
    if (role === "vessel" && condition === "full") return `put out ${label} with ${carrying.label}`;
  }
  if (kind === "object" && target.role === "light" && target.condition !== "lit" && role === "tinder") {
    return `light ${label} with ${carrying.label}`;
  }
  return undefined;
}

function primary(target: Target, carrying: Thing | undefined, wanted: Wanted | undefined): Offer {
  const offer = (action: InteractAction, text: string, targetId = target.id): Offer => ({
    key: "E",
    action,
    targetId,
    text,
  });
  const { label, content } = target;
  switch (target.kind) {
    case "object":
      return offer("take", `${carrying ? "swap for" : "pick up"} ${detailed(target)}`);
    case "player":
      return carrying ? offer("give", `give ${carrying.label} to ${label}`) : offer("find", `interact with ${label}`);
    case "place":
      return offer("find", `inspect ${label}`);
    case "container":
      if (target.status === "open") {
        if (hasToDo(target, wanted)) return offer("find", `look into ${label}`);
        if (carrying) {
          const swap = content ? ` and take ${content.label}` : "";
          return offer("put_in", `put ${carrying.label} in ${label}${swap}`);
        }
        if (content) return offer("take", `take ${content.label} from ${label}`, content.id);
      }
      break;
    case "door":
    case "fire":
    case "water": // nearestTarget() leaves these two to the R key
      break;
  }
  return target.status === "open" ? offer("close", `close ${label}`) : offer("open", `open ${label}`);
}

/** "It takes a heavy iron key, or a rusty axe." */
export function lockHint({ key, forcedBy }: Target): string {
  const tools = [key, forcedBy].flatMap((t) => (t ? [t.label] : []));
  return tools.length ? `It takes ${tools.join(", or ")}.` : "";
}

/** What to know about a fire that you can do nothing with right now. */
export function fireHint(fire: Target, found: readonly Offer[], wanted: Wanted | undefined): string | undefined {
  if (found.some((o) => o.targetId === fire.id)) return undefined;
  const name = capital(fire.label);
  if (fire.status === "burning") {
    return hasToDo(fire, wanted) ? `${name} is burning already. Wait until it goes out, or pour water on it.` : undefined;
  }
  const takes = (fire.litBy ?? []).map((t) => (t.role === "light" ? `${t.label} that is lit` : t.label));
  return `${name} is out.${takes.length ? ` It takes ${takes.join(", or ")}.` : ""}`;
}

/** The name of an object, and whether it is lit or full. */
function detailed({ label, condition }: Thing): string {
  return condition ? `${label} (${condition})` : label;
}

/** Prompt lines shown above the controls help, e.g. "E: pick up a heavy iron key". */
export function promptLines(
  target: Target | undefined,
  found: readonly Offer[],
  carrying: Thing | undefined,
  hint?: string,
): string[] {
  const useful = target?.status === "locked" ? found.filter((o) => o.key !== "E") : found;
  const lines = useful.map((o) => `${o.key}: ${o.text}`);
  if (target?.status === "locked") {
    lines.unshift(`${capital(target.label)} is locked.${useful.length ? "" : ` ${lockHint(target)}`}`);
  }
  if (hint) lines.unshift(hint);
  if (carrying) lines.push(`F: drop ${detailed(carrying)}`);
  return lines;
}

export function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
