/** Raw audio, as the server and Mistral want it: 16-bit little-endian mono. */

export const SPEECH_HZ = 24_000;
export const MIC_HZ = 16_000;
/** 100 ms, well within the size of a WebSocket frame the server accepts. */
export const MIC_FRAME_BYTES = (MIC_HZ / 10) * 2;

/** Turns pieces of a byte stream into samples for Web Audio. A piece may end mid-sample. */
export class SampleReader {
  private odd: number | undefined;

  read(bytes: Uint8Array): Float32Array<ArrayBuffer> {
    let data = bytes;
    if (this.odd !== undefined) {
      data = new Uint8Array(bytes.length + 1);
      data[0] = this.odd;
      data.set(bytes, 1);
    }
    this.odd = data.length % 2 ? data[data.length - 1] : undefined;
    const view = new DataView(data.buffer, data.byteOffset, data.byteLength);
    const samples = new Float32Array(data.length >> 1);
    for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768;
    return samples;
  }
}

/**
 * Turns what the microphone gives, at whatever rate it runs, into frames for the server. Each
 * output sample is the average of the input it covers, which is plenty for speech.
 */
export class MicEncoder {
  private readonly step: number;
  private frame = new DataView(new ArrayBuffer(MIC_FRAME_BYTES));
  private filled = 0;
  private sum = 0;
  private weight = 0;

  constructor(rate: number) {
    this.step = rate / MIC_HZ; // input samples for one output sample
  }

  /** The frames that are complete with these samples. */
  encode(samples: Float32Array): ArrayBuffer[] {
    const frames: ArrayBuffer[] = [];
    for (const sample of samples) {
      let left = 1; // the share of this sample that is still to be used
      while (this.weight + left >= this.step - 1e-9) {
        const share = this.step - this.weight;
        this.put((this.sum + sample * share) / this.step);
        if (this.filled === MIC_FRAME_BYTES) frames.push(this.take());
        left -= share;
        this.sum = this.weight = 0;
      }
      if (left > 0) {
        this.sum += sample * left;
        this.weight += left;
      }
    }
    return frames;
  }

  /** What is left when the player stops talking. */
  flush(): ArrayBuffer[] {
    return this.filled ? [this.take()] : [];
  }

  private put(value: number): void {
    this.frame.setInt16(this.filled, Math.round(Math.max(-1, Math.min(1, value)) * 32767), true);
    this.filled += 2;
  }

  private take(): ArrayBuffer {
    const done = this.frame.buffer.slice(0, this.filled) as ArrayBuffer;
    this.filled = 0;
    return done;
  }
}
