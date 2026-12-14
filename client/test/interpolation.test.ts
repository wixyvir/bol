import { describe, expect, it } from "vitest";
import { lerpAngle, PoseBuffer, ServerClock } from "../src/game/interpolation";

const pose = (x: number, rotation = 0) => ({ position: [x, 0, 0] as [number, number, number], rotation });

describe("PoseBuffer", () => {
  it("is empty until the first sample", () => {
    expect(new PoseBuffer().sample(1)).toBeUndefined();
  });

  it("blends between the two surrounding samples", () => {
    const b = new PoseBuffer();
    b.push(1.0, pose(0));
    b.push(1.1, pose(1));
    b.push(1.2, pose(3));
    expect(b.sample(1.05)?.position[0]).toBeCloseTo(0.5);
    expect(b.sample(1.15)?.position[0]).toBeCloseTo(2);
  });

  it("clamps outside the buffered range", () => {
    const b = new PoseBuffer();
    b.push(1.0, pose(0));
    b.push(1.1, pose(1));
    expect(b.sample(0.5)?.position[0]).toBe(0);
    expect(b.sample(9)?.position[0]).toBe(1);
  });

  it("ignores out-of-order samples", () => {
    const b = new PoseBuffer();
    b.push(1.1, pose(1));
    b.push(1.0, pose(99));
    expect(b.sample(1.0)?.position[0]).toBe(1);
  });
});

describe("ServerClock", () => {
  it("keeps the fastest observed offset", () => {
    const c = new ServerClock();
    c.observe(100, 5.2); // 0.2 s of latency
    c.observe(101, 6.05); // 0.05 s of latency wins
    expect(c.toServer(6.05)).toBeCloseTo(101);
  });
});

describe("lerpAngle", () => {
  it("turns the short way round", () => {
    const a = (350 * Math.PI) / 180;
    const b = (10 * Math.PI) / 180;
    const mid = lerpAngle(a, b, 0.5);
    expect(Math.cos(mid)).toBeCloseTo(1);
  });
});
