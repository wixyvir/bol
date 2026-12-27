import { expect, it } from "vitest";
import { clockText, goalToast, ordinal } from "../src/ui/format";

it("formats the round clock", () => {
  expect([600, 59.2, 0.4, 0, -3].map(clockText)).toEqual(["10:00", "1:00", "0:01", "0:00", "0:00"]);
});

it("formats ranks", () => {
  expect([1, 2, 3, 4, 11, 12, 21].map(ordinal)).toEqual(["1st", "2nd", "3rd", "4th", "11th", "12th", "21st"]);
});

it("announces a new goal only when there is one", () => {
  const goal = { kind: "object", description: "a key", completed: false } as const;
  expect(goalToast({ type: "goal", reason: "replaced", goal })).toContain("new goal");
  expect(goalToast({ type: "goal", reason: "replaced", goal: null })).toContain("nothing else is left");
  expect(goalToast({ type: "goal", reason: "assigned", goal })).toBeUndefined();
});
