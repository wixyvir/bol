import { expect, it } from "vitest";
import { isSoftware, SlowFrames } from "../src/game/graphics";

it("tells drawing in software from a graphics card", () => {
  const software = [
    "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero) (0x0000C0DE)), SwiftShader driver)",
    "Apple Software Renderer",
    "llvmpipe (LLVM 15.0.7, 256 bits)",
    "ANGLE (Microsoft, Microsoft Basic Render Driver Direct3D11 vs_5_0 ps_5_0, D3D11)",
  ];
  const cards = ["ANGLE (Intel, Mesa Intel(R) UHD Graphics 620, OpenGL 4.6)", "Apple M2", "WebKit WebGL"];
  expect(software.map(isSoftware)).toEqual([true, true, true, true]);
  expect(cards.map(isSoftware)).toEqual([false, false, false]);
});

it("waits for 20 slow frames in a row", () => {
  const frames = new SlowFrames();
  for (let n = 0; n < 19; n++) expect(frames.add(0.06)).toBe(false);
  expect(frames.add(0.016)).toBe(false); // one good frame starts the count again
  for (let n = 0; n < 19; n++) expect(frames.add(0.06)).toBe(false);
  expect(frames.add(0.06)).toBe(true);
});
