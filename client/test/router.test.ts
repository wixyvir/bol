import { describe, expect, it } from "vitest";
import { NavigationGuard, parseRoute } from "../src/router";

describe("parseRoute", () => {
  it.each([
    ["/", { kind: "landing" }],
    ["/r/abcd234567", { kind: "room", roomId: "abcd234567" }],
    ["/r/abcd234567/", { kind: "room", roomId: "abcd234567" }],
    ["/r/AB", { kind: "landing" }],
    ["/r/../etc", { kind: "landing" }],
    ["/elsewhere", { kind: "landing" }],
  ])("%s", (path, expected) => {
    expect(parseRoute(path)).toEqual(expected);
  });
});

describe("NavigationGuard", () => {
  it("invalidates older navigations", () => {
    const nav = new NavigationGuard();
    const first = nav.begin();
    expect(nav.isCurrent(first)).toBe(true);
    const second = nav.begin();
    expect(nav.isCurrent(first)).toBe(false);
    expect(nav.isCurrent(second)).toBe(true);
  });
});
