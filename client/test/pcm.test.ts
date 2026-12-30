import { describe, expect, it } from "vitest";
import { MIC_FRAME_BYTES, MicEncoder, SampleReader } from "../src/voice/pcm";

const bytesOf = (...values: number[]) => new Uint8Array(new Int16Array(values).buffer);

describe("SampleReader", () => {
  it("reads samples wherever the stream is cut", () => {
    const bytes = bytesOf(0, 16384, -32768, 8192);
    const reader = new SampleReader();
    const out = [bytes.slice(0, 1), bytes.slice(1, 4), bytes.slice(4, 7), bytes.slice(7)].flatMap((part) => [
      ...reader.read(part),
    ]);
    expect(out).toEqual([0, 0.5, -1, 0.25]);
  });
});

describe("MicEncoder", () => {
  const samples = (frames: ArrayBuffer[]) => frames.flatMap((f) => [...new Int16Array(f)]);

  it.each([16_000, 44_100, 48_000])("keeps the length and the pitch from %i Hz", (rate) => {
    const encoder = new MicEncoder(rate);
    const tone = Float32Array.from({ length: rate }, (_, n) => 0.5 * Math.sin((2 * Math.PI * 200 * n) / rate));
    const frames: ArrayBuffer[] = [];
    for (let i = 0; i < tone.length; i += 1024) frames.push(...encoder.encode(tone.subarray(i, i + 1024)));
    frames.push(...encoder.flush());
    expect(Math.max(...frames.map((f) => f.byteLength))).toBe(MIC_FRAME_BYTES);
    const out = samples(frames);
    expect(Math.abs(out.length - 16_000)).toBeLessThanOrEqual(1);
    const rises = out.filter((v, i) => i > 0 && out[i - 1]! < 0 && v >= 0).length;
    expect(Math.abs(rises - 200)).toBeLessThanOrEqual(1);
    expect(Math.max(...out)).toBeGreaterThan(16_000);
  });

  it("clips instead of wrapping around, and has nothing left after a flush", () => {
    const encoder = new MicEncoder(16_000);
    expect(encoder.encode(Float32Array.of(2, -2))).toEqual([]);
    expect(samples(encoder.flush())).toEqual([32767, -32767]);
    expect(encoder.flush()).toEqual([]);
  });
});
