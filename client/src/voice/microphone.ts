import workletUrl from "./mic.worklet.js?url&no-inline";
import { MicEncoder } from "./pcm";

/** People let go of the key while they finish the last word. */
const TAIL_MS = 250;
/** The server stops listening after this long too. */
const MAX_TALK_MS = 20_000;

export type MicProblem = "insecure" | "denied" | "missing";

export class MicError extends Error {
  constructor(readonly problem: MicProblem) {
    super(`microphone ${problem}`);
  }
}

export interface MicHandlers {
  onStart(talkId: number): void;
  onAudio(frame: ArrayBuffer): void;
  onStop(talkId: number): void;
}

/**
 * Push-to-talk. The microphone stays open while this exists, so that no first word is lost, but
 * nothing leaves the page unless the player is talking.
 */
export class Microphone {
  /** Shared by all microphones of the page: the last one's words may still be on their way. */
  private static talks = 0;
  private encoder: MicEncoder | undefined;
  private talkId = 0;
  private tail: ReturnType<typeof setTimeout> | undefined;
  private limit: ReturnType<typeof setTimeout> | undefined;

  private constructor(
    private readonly stream: MediaStream,
    private readonly context: AudioContext,
    private readonly handlers: MicHandlers,
  ) {}

  /** Asks the player for permission. Throws a ``MicError``. */
  static async open(handlers: MicHandlers): Promise<Microphone> {
    // Browsers hide the microphone from pages that are neither HTTPS nor on this computer.
    if (!window.isSecureContext || !navigator.mediaDevices) throw new MicError("insecure");
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
    } catch (e) {
      throw new MicError(e instanceof DOMException && e.name === "NotAllowedError" ? "denied" : "missing");
    }
    let context: AudioContext;
    try {
      context = new AudioContext();
    } catch (e) {
      for (const track of stream.getTracks()) track.stop(); // or it goes on recording
      throw e;
    }
    const mic = new Microphone(stream, context, handlers);
    try {
      await context.audioWorklet.addModule(workletUrl);
      const tap = new AudioWorkletNode(context, "mic-tap", { numberOfOutputs: 0 });
      tap.port.onmessage = ({ data }: MessageEvent<Float32Array>) => mic.heard(data);
      context.createMediaStreamSource(stream).connect(tap);
    } catch (e) {
      mic.close();
      throw e;
    }
    return mic;
  }

  /** The player pulled the plug or took the permission back. */
  onLost(callback: () => void): void {
    this.stream.getAudioTracks()[0]?.addEventListener("ended", callback);
  }

  /** Returns the id of what is being said now. */
  start(): number {
    if (this.encoder) this.finish(); // still in the tail of the last one
    void this.context.resume();
    this.encoder = new MicEncoder(this.context.sampleRate);
    this.talkId = ++Microphone.talks;
    this.handlers.onStart(this.talkId);
    this.limit = setTimeout(() => this.finish(), MAX_TALK_MS);
    return this.talkId;
  }

  stop(): void {
    if (this.encoder && this.tail === undefined) this.tail = setTimeout(() => this.finish(), TAIL_MS);
  }

  close(): void {
    this.finish();
    for (const track of this.stream.getTracks()) track.stop();
    void this.context.close();
  }

  private heard(samples: Float32Array): void {
    for (const frame of this.encoder?.encode(samples) ?? []) this.handlers.onAudio(frame);
  }

  private finish(): void {
    clearTimeout(this.tail);
    clearTimeout(this.limit);
    this.tail = undefined;
    if (!this.encoder) return;
    for (const frame of this.encoder.flush()) this.handlers.onAudio(frame);
    this.encoder = undefined;
    this.handlers.onStop(this.talkId);
  }
}
