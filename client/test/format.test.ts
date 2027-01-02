import { expect, it } from "vitest";
import { clockText, goalToast, ordinal, standingText } from "../src/ui/format";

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

it("tells what people did, found, or did not", () => {
  const ana = { player_id: "a", name: "Ana", rank: 1, time_s: 75, goal: "a key", goal_kind: "object" } as const;
  const lost = { rank: null, time_s: null };
  expect(standingText(ana)).toBe("found a key in 1:15");
  expect(standingText({ ...ana, ...lost })).toBe("was looking for a key");
  const light = { ...ana, goal: "Light the campfire", goal_kind: "action" } as const;
  expect(standingText(light)).toBe("did this in 1:15: Light the campfire");
  expect(standingText({ ...light, ...lost })).toBe("had to do this: Light the campfire");
  const goal = { kind: "action", description: "Light the campfire", completed: true } as const;
  expect(goalToast({ type: "goal", reason: "completed", goal })).toBe("You did it!");
});
