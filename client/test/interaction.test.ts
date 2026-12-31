import { describe, expect, it } from "vitest";
import { nearestTarget, promptLines, type Target } from "../src/game/interaction";

const key: Target = { id: "obj_key", kind: "object", label: "a key", x: 1, z: 0, range: 2 };
const ben: Target = { id: "p2", kind: "player", label: "Ben", x: 0, z: 0.5, range: 2 };
const well: Target = { id: "place_well", kind: "place", label: "the well", x: 0, z: 0, range: 5 };

describe("nearestTarget", () => {
  it("picks the nearest target in range", () => {
    expect(nearestTarget(0, 0, [key, ben])).toBe(ben);
    expect(nearestTarget(0, 9, [key, ben, well])).toBeUndefined();
  });

  it("prefers anything over the place it lies in", () => {
    expect(nearestTarget(0, 0, [well, key])).toBe(key);
    expect(nearestTarget(-3, 0, [well, key])).toBe(well);
  });

  it("puts what you are looking for first, when it is in reach", () => {
    const wanted = { kind: "place", label: "the well" } as const;
    expect(nearestTarget(0, 0, [key, ben, well], wanted)).toBe(well);
    expect(nearestTarget(0, 9, [key, ben, well], wanted)).toBeUndefined();
    expect(nearestTarget(0, 0, [key, ben, well], { kind: "place", label: "the oak" })).toBe(ben);
    const impostor = { ...ben, label: "the well" }; // players choose their names
    expect(nearestTarget(0, 0, [impostor, key, well], wanted)).toBe(well);
  });
});

describe("promptLines", () => {
  it("describes what each key does", () => {
    expect(promptLines(undefined, undefined)).toEqual([]);
    expect(promptLines(key, undefined)).toEqual(["E: pick up a key"]);
    expect(promptLines(key, "a lamp")).toEqual(["E: swap for a key", "F: drop a lamp"]);
    expect(promptLines(ben, "a lamp")).toEqual(["E: give a lamp to Ben", "F: drop a lamp"]);
    expect(promptLines(well, undefined)).toEqual(["E: inspect the well"]);
  });
});
