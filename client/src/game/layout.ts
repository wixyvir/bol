/** Where speech bubbles go on the screen: pure geometry, in pixels from the top left corner. */

export interface Size {
  width: number;
  height: number;
}

export interface Rect extends Size {
  left: number;
  top: number;
}

/** The point above a head, as the camera sees it. */
export interface Anchor {
  x: number;
  y: number;
  /** False behind the camera, where only the side ``x`` lies on means something. */
  inFront: boolean;
}

export interface Placement extends Rect {
  /** The side to turn to, for a speaker who is out of view there. */
  away: "left" | "right" | undefined;
  /** Whether the bubble is so far from the speaker that it no longer shows who speaks. */
  moved: boolean;
}

const MARGIN = 8;
/** Between bubbles; also holds the name of a speaker who is not right below. */
const GAP = 16;
/** Going down covers faces, so it has to be that much closer to be worth it. */
const DOWN_COST = 2;
const FAR = 40;
const NEAR_X = 110;
const NEAR_Y = 90;

/**
 * A place for a bubble: above the speaker if possible, always inside the view, and clear of
 * ``taken`` (other bubbles, panels) as long as there is room.
 */
export function placeBubble(anchor: Anchor, size: Size, view: Size, taken: readonly Rect[]): Placement {
  const { width, height } = size;
  const right = anchor.x > view.width / 2;
  const outside = !anchor.inFront || anchor.x < 0 || anchor.x > view.width;
  const x = anchor.inFront ? anchor.x : right ? view.width : 0;
  const y = anchor.inFront ? anchor.y : view.height / 2;
  const wanted = {
    left: clamp(x - width / 2, MARGIN, view.width - width - MARGIN),
    top: clamp(y - height, MARGIN, view.height - height - MARGIN),
  };

  let best = { ...wanted, width, height };
  if (taken.some((t) => overlaps(best, t))) {
    let bestCost = Infinity;
    const columns = [wanted.left, ...taken.flatMap((t) => [t.left - GAP - width, t.left + t.width + GAP])];
    for (const left of columns) {
      if (left < MARGIN || left + width > view.width - MARGIN) continue;
      for (const down of [false, true]) {
        const top = slide({ ...best, left, top: wanted.top }, view, taken, down);
        if (top === undefined) continue;
        const cost = Math.abs(left - wanted.left) + Math.abs(top - wanted.top) * (down ? DOWN_COST : 1);
        if (cost < bestCost) [best, bestCost] = [{ left, top, width, height }, cost];
      }
    }
  }
  return {
    ...best,
    away: outside ? (right ? "right" : "left") : undefined,
    moved: Math.abs(best.left + width / 2 - x) > width / 2 || Math.abs(best.top + height - y) > FAR,
  };
}

/** Whether two heads are so close on screen that a bubble could belong to either. */
export function isNear(a: Anchor, b: Anchor): boolean {
  return a.inFront && b.inFront && Math.abs(a.x - b.x) < NEAR_X && Math.abs(a.y - b.y) < NEAR_Y;
}

/** Move up or down past everything in the way; undefined when that leaves the view. */
function slide(from: Rect, view: Size, taken: readonly Rect[], down: boolean): number | undefined {
  const rect = { ...from };
  // Each step passes one rectangle for good, so this ends.
  for (let blocker = taken.find((t) => overlaps(rect, t)); blocker; blocker = taken.find((t) => overlaps(rect, t))) {
    rect.top = down ? blocker.top + blocker.height + GAP : blocker.top - GAP - rect.height;
    if (rect.top < MARGIN || rect.top + rect.height > view.height - MARGIN) return undefined;
  }
  return rect.top;
}

/** Closer than the gap counts, less a pixel for rounding. */
function overlaps(a: Rect, b: Rect): boolean {
  const gap = GAP - 1;
  return (
    a.left < b.left + b.width + gap &&
    b.left < a.left + a.width + gap &&
    a.top < b.top + b.height + gap &&
    b.top < a.top + a.height + gap
  );
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(value, max));
}
