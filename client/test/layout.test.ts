import { describe, expect, it } from "vitest";
import { isNear, placeBubble, type Rect } from "../src/game/layout";

const view = { width: 1000, height: 600 };
const size = { width: 200, height: 60 };
const at = (x: number, y: number, inFront = true) => ({ x, y, inFront });

function inView({ left, top, width, height }: Rect): boolean {
  return left >= 0 && top >= 0 && left + width <= view.width && top + height <= view.height;
}

function apart(a: Rect, b: Rect): boolean {
  return a.left + a.width <= b.left || b.left + b.width <= a.left || a.top + a.height <= b.top || b.top + b.height <= a.top;
}

describe("placeBubble", () => {
  it("sits right above the speaker", () => {
    expect(placeBubble(at(500, 300), size, view, [])).toEqual({
      left: 400, top: 240, ...size, away: undefined, moved: false,
    });
  });

  it.each([
    ["left", at(-300, 300)],
    ["right", at(1400, 300)],
    ["left", at(0, 0, false)],
    ["right", at(1000, 9999, false)],
  ])("stays in view and points %s for a speaker out of view", (away, anchor) => {
    const place = placeBubble(anchor, size, view, []);
    expect(place.away).toBe(away);
    expect(inView(place)).toBe(true);
  });

  it("stays whole for a speaker near the border", () => {
    const place = placeBubble(at(990, 20), size, view, []);
    expect(inView(place)).toBe(true);
    expect(place).toMatchObject({ away: undefined, moved: true });
  });

  it("keeps a crowd's bubbles apart, and off the panels", () => {
    const panels = [
      { left: 12, top: 12, width: 220, height: 200 },
      { left: 12, top: 380, width: 320, height: 150 },
    ];
    const taken: Rect[] = [...panels];
    for (let n = 0; n < 8; n++) {
      const place = placeBubble(at(n % 2 ? 500 + n : -50, 300), size, view, taken);
      expect(inView(place)).toBe(true);
      for (const other of taken) expect(apart(place, other)).toBe(true);
      taken.push(place);
    }
  });

  it("says who speaks when it had to move far", () => {
    const first = placeBubble(at(500, 300), size, view, []);
    expect(placeBubble(at(510, 300), size, view, [first]).moved).toBe(true);
  });

  it("overlaps rather than vanishes when there is no room at all", () => {
    const place = placeBubble(at(500, 300), size, view, [{ left: 0, top: 0, ...view }]);
    expect(place).toMatchObject({ left: 400, top: 240 });
  });
});

describe("isNear", () => {
  it("tells when a bubble could belong to someone else", () => {
    expect(isNear(at(500, 300), at(520, 290))).toBe(true);
    expect(isNear(at(500, 300), at(700, 300))).toBe(false);
    expect(isNear(at(500, 300), at(500, 300, false))).toBe(false);
  });
});
