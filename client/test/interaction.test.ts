import { describe, expect, it } from "vitest";
import { nearestTarget, offers, promptLines, type Target, type Thing } from "../src/game/interaction";

const key: Target = { id: "obj_key", kind: "object", label: "a key", x: 1, z: 0, range: 2 };
const ben: Target = { id: "p2", kind: "player", label: "Ben", x: 0, z: 0.5, range: 2 };
const well: Target = { id: "place_well", kind: "place", label: "the well", x: 0, z: 0, range: 5 };
const lamp: Thing = { id: "obj_lamp", label: "a lamp" };
const owl: Thing = { id: "obj_owl", label: "an owl" };
const door: Target = { id: "fix_door", kind: "door", label: "the door", x: 0, z: 0, range: 2, status: "closed" };
const chest: Target = { ...door, id: "fix_chest", kind: "container", label: "the chest" };
const strongbox: Target = {
  ...chest,
  id: "fix_strongbox",
  label: "the strongbox",
  status: "locked",
  key: { id: "obj_key", label: "a key" },
  forcedBy: { id: "obj_axe", label: "an axe" },
};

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
    const full = { ...chest, status: "open", content: owl, x: 1.5 } as const;
    expect(nearestTarget(0, 0, [ben, full], { kind: "object", label: "an owl" })).toBe(full);
  });

  it("leaves closing things for when there is nothing else to do", () => {
    const open = { ...door, status: "open" } as const;
    expect(nearestTarget(0, 0, [open, key])).toBe(key);
    expect(nearestTarget(0, 0, [open, well])).toBe(open);
    expect(nearestTarget(0, 0, [door, key])).toBe(door);
    const empty = { ...chest, status: "open" } as const;
    expect(nearestTarget(0, 0, [empty, key])).toBe(key);
    expect(nearestTarget(0, 0, [empty, key], undefined, lamp)).toBe(empty);
  });
});

/** What is on screen, standing at the only thing around. */
function prompt(target: Target | undefined, carrying?: Thing): string[] {
  return promptLines(target, offers(0, 0, target ? [target] : [], target, carrying), carrying);
}

describe("promptLines", () => {
  it("describes what each key does", () => {
    expect(prompt(undefined)).toEqual([]);
    expect(prompt(key)).toEqual(["E: pick up a key"]);
    expect(prompt(key, lamp)).toEqual(["E: swap for a key", "F: drop a lamp"]);
    expect(prompt(ben)).toEqual(["E: interact with Ben"]);
    expect(prompt(ben, lamp)).toEqual(["E: give a lamp to Ben", "F: drop a lamp"]);
    expect(prompt(well)).toEqual(["E: inspect the well"]);
    expect(prompt(door)).toEqual(["E: open the door"]);
    expect(prompt({ ...door, status: "open" }, lamp)).toEqual(["E: close the door", "F: drop a lamp"]);
  });

  it("offers what a container is good for", () => {
    const open = { ...chest, status: "open" } as const;
    expect(prompt(chest, lamp)).toEqual(["E: open the chest", "F: drop a lamp"]);
    expect(prompt(open)).toEqual(["E: close the chest"]);
    expect(prompt(open, lamp)).toEqual(["E: put a lamp in the chest", "Shift+E: close the chest", "F: drop a lamp"]);
    const full = { ...open, content: owl };
    expect(prompt(full)).toEqual(["E: take an owl from the chest", "Shift+E: close the chest"]);
    expect(prompt(full, lamp)[0]).toBe("E: put a lamp in the chest and take an owl");
  });

  it("says what a lock takes", () => {
    expect(prompt(strongbox)).toEqual(["The strongbox is locked. It takes a key, or an axe."]);
    expect(prompt(strongbox, { id: "obj_key", label: "a key" })).toEqual([
      "The strongbox is locked.",
      "R: unlock the strongbox with a key",
      "F: drop a key",
    ]);
    expect(prompt(strongbox, { id: "obj_axe", label: "an axe" })[1]).toBe("R: break open the strongbox with an axe");
    expect(prompt(strongbox, lamp)).toEqual(["The strongbox is locked. It takes a key, or an axe.", "F: drop a lamp"]);
  });
});

describe("offers", () => {
  it("tells the server what the prompt said", () => {
    const full = { ...chest, status: "open", content: owl } as const;
    expect(offers(0, 0, [full], full, undefined).map((o) => [o.key, o.action, o.targetId])).toEqual([
      ["E", "take", "obj_owl"],
      ["Shift+E", "close", "fix_chest"],
    ]);
    expect(offers(0, 0, [strongbox], strongbox, key).map((o) => [o.key, o.action])).toEqual([
      ["E", "open"],
      ["R", "use"],
    ]);
  });

  it("closes what E is about before the door beside it", () => {
    const full = { ...chest, status: "open", content: owl, x: 1 } as const;
    const open = { ...door, status: "open" } as const;
    expect(offers(0, 0, [open, full], full, undefined)[1]?.targetId).toBe("fix_chest");
  });

  it("closes the open door beside what E is about", () => {
    const open = { ...door, status: "open" } as const;
    expect(offers(0, 0, [open, key], key, undefined).map((o) => o.targetId)).toEqual(["obj_key", "fix_door"]);
  });
});
