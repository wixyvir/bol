/** What the interact key would do right now. Pure logic: the server has the final say. */

export type TargetKind = "object" | "player" | "place";

export interface Target {
  id: string;
  kind: TargetKind;
  label: string;
  x: number;
  z: number;
  /** How close you must be, in metres. */
  range: number;
}

/**
 * Nearest target in range. Places only count when nothing else is in reach: their radius is
 * large, so an object lying by the well must win over the well itself. What you are looking for
 * (``wanted``) wins over everything: nothing lying around may be in the way of finding it.
 */
export function nearestTarget(
  x: number,
  z: number,
  targets: Iterable<Target>,
  wanted?: Pick<Target, "kind" | "label">,
): Target | undefined {
  let best: Target | undefined;
  let bestScore = Infinity;
  for (const t of targets) {
    const distance = Math.hypot(t.x - x, t.z - z);
    if (distance > t.range) continue;
    if (t.kind === wanted?.kind && t.label === wanted.label) return t;
    const score = distance + (t.kind === "place" ? 1000 : 0);
    if (score < bestScore) {
      best = t;
      bestScore = score;
    }
  }
  return best;
}

/** Prompt lines shown above the controls help, e.g. "E: pick up a heavy iron key". */
export function promptLines(target: Target | undefined, carrying: string | undefined): string[] {
  const lines: string[] = [];
  if (target?.kind === "object") {
    lines.push(carrying ? `E: swap for ${target.label}` : `E: pick up ${target.label}`);
  } else if (target?.kind === "player") {
    lines.push(carrying ? `E: give ${carrying} to ${target.label}` : `E: interact with ${target.label}`);
  } else if (target) {
    lines.push(`E: inspect ${target.label}`);
  }
  if (carrying) lines.push(`F: drop ${carrying}`);
  return lines;
}
