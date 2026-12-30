import * as THREE from "three";
import { SampleReader, SPEECH_HZ } from "./pcm";

/** Head start on the network, so that a hiccup is not heard. */
const BUFFER_S = 0.15;
const FADE_S = 0.05;
/** How loud bots stay while the player talks: the microphone must not pick them up. */
const DUCKED = 0.15;
/** Full volume up to here, then fading; a chat message carries 10 m. */
const NEAR_M = 2.5;

interface Line {
  readonly abort: AbortController;
  readonly gain: GainNode;
  readonly panner: PannerNode;
  readonly at: THREE.Object3D;
}

/** Plays what bots say from where they stand. Each bot says one line at a time. */
export class Speaker {
  private readonly context = new AudioContext({ sampleRate: SPEECH_HZ });
  private readonly output = this.context.createGain();
  private readonly lines = new Map<string, Line>();
  private readonly point = new THREE.Vector3();
  private readonly unlock = new AbortController();

  constructor() {
    this.output.connect(this.context.destination);
    // Browsers keep a page silent until the player does something in it.
    const { signal } = this.unlock;
    for (const type of ["pointerdown", "keydown"]) {
      window.addEventListener(type, () => void this.context.resume(), { signal });
    }
    void this.context.resume();
  }

  /** A new line cuts off the bot's last one: it only speaks up early when somebody interrupted it. */
  say(speakerId: string, url: string, at: THREE.Object3D): void {
    this.hush(speakerId);
    const { context } = this;
    // Time stands still until the browser allows sound: these lines would all play at once then.
    if (context.state !== "running") return;
    const gain = context.createGain();
    const panner = new PannerNode(context, { panningModel: "HRTF", refDistance: NEAR_M, rolloffFactor: 0.8 });
    gain.connect(panner).connect(this.output);
    const line: Line = { abort: new AbortController(), gain, panner, at };
    this.place(line);
    this.lines.set(speakerId, line);
    this.play(line, url)
      .catch((e: unknown) => {
        if (!line.abort.signal.aborted) console.warn("could not play a line", e); // its text is there
      })
      .finally(() => {
        panner.disconnect();
        if (this.lines.get(speakerId) === line) this.lines.delete(speakerId);
      });
  }

  hush(speakerId: string): void {
    const line = this.lines.get(speakerId);
    if (!line) return;
    this.lines.delete(speakerId);
    line.gain.gain.setTargetAtTime(0, this.context.currentTime, FADE_S / 3); // a hard cut clicks
    setTimeout(() => line.abort.abort(), FADE_S * 1000);
  }

  duck(ducked: boolean): void {
    this.output.gain.setTargetAtTime(ducked ? DUCKED : 1, this.context.currentTime, 0.05);
  }

  /** On every frame: the player hears from where their avatar stands, facing where they look. */
  update(ears: THREE.Vector3, camera: THREE.Camera): void {
    const { listener } = this.context;
    camera.getWorldDirection(this.point);
    const { x, y, z } = this.point;
    if (listener.positionX) {
      listener.positionX.value = ears.x;
      listener.positionY.value = ears.y;
      listener.positionZ.value = ears.z;
      listener.forwardX.value = x;
      listener.forwardY.value = y;
      listener.forwardZ.value = z;
    } else {
      // Firefox only has the old way.
      listener.setPosition(ears.x, ears.y, ears.z);
      listener.setOrientation(x, y, z, 0, 1, 0);
    }
    for (const line of this.lines.values()) this.place(line);
  }

  dispose(): void {
    this.unlock.abort();
    for (const line of this.lines.values()) line.abort.abort();
    this.lines.clear();
    void this.context.close();
  }

  private place({ panner, at }: Line): void {
    at.getWorldPosition(this.point);
    panner.positionX.value = this.point.x;
    panner.positionY.value = this.point.y;
    panner.positionZ.value = this.point.z;
  }

  /** Play audio as it comes in. Resolves when the last of it has been heard. */
  private async play({ abort, gain }: Line, url: string): Promise<void> {
    const { signal } = abort;
    const response = await fetch(url, { signal });
    if (!response.ok || !response.body) throw new Error(`${url}: HTTP ${response.status}`);
    const { context } = this;
    const samples = new SampleReader();
    const reader = response.body.getReader();
    const playing = new Set<AudioBufferSourceNode>();
    signal.addEventListener("abort", () => playing.forEach((source) => source.stop()));
    let next = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      const piece = samples.read(value);
      if (piece.length === 0) continue;
      const buffer = context.createBuffer(1, piece.length, SPEECH_HZ);
      buffer.copyToChannel(piece, 0);
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(gain);
      if (next < context.currentTime) next = context.currentTime + BUFFER_S;
      source.start(next);
      next += buffer.duration;
      playing.add(source);
      source.addEventListener("ended", () => playing.delete(source));
    }
    await new Promise<void>((resolve) => {
      const last = [...playing].at(-1);
      if (!last || signal.aborted) return resolve();
      last.addEventListener("ended", () => resolve());
    });
  }
}
