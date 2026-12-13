import { describe, expect, it } from "vitest";
import { WalkGrid } from "../src/game/walkgrid";

// 3 x 3 cells of 1 m with the centre cell blocked.
const grid = new WalkGrid({ origin: [0, 0], cell_size: 1, width: 3, height: 3, rows: ["###", "#.#", "###"] });

describe("WalkGrid", () => {
  it("matches the server's cell lookup", () => {
    expect(grid.isWalkable(0.5, 0.5)).toBe(true);
    expect(grid.isWalkable(1.5, 1.5)).toBe(false);
    expect(grid.isWalkable(-0.01, 0.5)).toBe(false);
    expect(grid.isWalkable(3, 0.5)).toBe(false);
  });

  it("slides along a blocked cell", () => {
    // Moving diagonally towards the hole from (0.9, 0.5): the diagonal is blocked, x alone is free.
    expect(grid.slide(0.9, 0.5, 0.5, 0.5)).toEqual([1.4, 0.5]);
    expect(grid.slide(0.5, 0.5, 1, 1)).toEqual([1.5, 0.5]);
  });

  it("stays put when every direction is blocked", () => {
    expect(grid.slide(0.5, 0.5, -1, -1)).toEqual([0.5, 0.5]);
  });
});
