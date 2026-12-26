import { expect, it } from "vitest";
import { clockText, ordinal } from "../src/ui/format";

it("formats the round clock", () => {
  expect([600, 59.2, 0.4, 0, -3].map(clockText)).toEqual(["10:00", "1:00", "0:01", "0:00", "0:00"]);
});

it("formats ranks", () => {
  expect([1, 2, 3, 4, 11, 12, 21].map(ordinal)).toEqual(["1st", "2nd", "3rd", "4th", "11th", "12th", "21st"]);
});
