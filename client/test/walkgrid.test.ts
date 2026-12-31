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

  it("lets doors open and close", () => {
    const hall = new WalkGrid({ origin: [0, 0], cell_size: 1, width: 3, height: 1, rows: ["###"] });
    hall.block([[1, 0]]);
    expect(hall.segmentWalkable(0.5, 0.5, 2.5, 0.5)).toBe(false);
    expect(hall.slide(0.5, 0.5, 1, 0)).toEqual([0.5, 0.5]);
    hall.block([]);
    expect(hall.segmentWalkable(0.5, 0.5, 2.5, 0.5)).toBe(true);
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

describe("WalkGrid.segmentWalkable (same cases as the server tests)", () => {
  // 10 x 10 cells of 1 m with a 2 x 2 hole at cells (6..7, 6..7), like server/tests/conftest.py.
  const rows = Array.from({ length: 10 }, (_, j) => (j === 6 || j === 7 ? "######..##" : "##########"));
  const tiny = new WalkGrid({ origin: [0, 0], cell_size: 1, width: 10, height: 10, rows });

  it.each([
    [[0.5, 0.5], [5.5, 0.5], true],
    [[5.5, 6.5], [8.5, 6.5], false],
    [[5.5, 5.5], [8.5, 8.5], false],
    [[5.5, 6.5], [5.9, 6.5], true],
    [[8.5, 5.5], [5.5, 5.5], true],
    [[5.5, 8.5], [5.5, 8.5], true],
  ] as const)("%j -> %j is %s", (a, b, ok) => {
    expect(tiny.segmentWalkable(a[0], a[1], b[0], b[1])).toBe(ok);
  });

  it("refuses to squeeze between two diagonal obstacles", () => {
    const g = new WalkGrid({ origin: [0, 0], cell_size: 1, width: 2, height: 2, rows: ["#.", ".#"] });
    expect(g.segmentWalkable(0.5, 0.5, 1.5, 1.5)).toBe(false);
  });

  it("does not let slide() jump a thin wall", () => {
    const g = new WalkGrid({ origin: [0, 0], cell_size: 0.5, width: 3, height: 1, rows: ["#.#"] });
    expect(g.slide(0.4, 0.25, 0.8, 0)).toEqual([0.4, 0.25]);
  });
});

it("walks straight past an obstacle on either side", () => {
  // Moves exactly along an axis never cross a corner, so the side cells must not matter.
  const grid = new WalkGrid({ origin: [0, 0], cell_size: 1, width: 3, height: 3, rows: ["###", ".#.", "###"] });
  expect(grid.segmentWalkable(1.5, 0.5, 1.5, 2.5)).toBe(true);
  expect(grid.segmentWalkable(1.5, 2.5, 1.5, 0.5)).toBe(true);
  const turned = new WalkGrid({ origin: [0, 0], cell_size: 1, width: 3, height: 3, rows: ["#.#", "###", "#.#"] });
  expect(turned.segmentWalkable(0.5, 1.5, 2.5, 1.5)).toBe(true);
  expect(turned.segmentWalkable(2.5, 1.5, 0.5, 1.5)).toBe(true);
});
