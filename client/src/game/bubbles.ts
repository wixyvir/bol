import * as THREE from "three";
import { type Anchor, isNear, placeBubble, type Rect, type Size } from "./layout";

/**
 * How long a line stays: time to notice it and to think of an answer, plus reading time. Bots
 * leave each other about as long (see ``floor.py``), so a question stays up until it is answered.
 */
const LINE_MS = 12_000;
const LINE_MS_PER_CHAR = 80;
/** Panels rarely move, and measuring them costs a layout. */
const PANELS_EVERY_MS = 250;

/** What someone says, and dots while a bot works out an answer. Dots never replace words. */
export class Bubble {
  readonly root = document.createElement("div");
  /** Of the last line, to tell which one is newer. */
  spokenAt = 0;
  private thinking = false;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private measured: Size | undefined;

  constructor(name: string) {
    this.root.className = "bubble";
    this.root.hidden = true;
    this.root.dataset.who = name; // shown by the style sheet when the speaker is not right below
  }

  get hasText(): boolean {
    return this.root.textContent !== "";
  }

  get empty(): boolean {
    return !this.hasText && !this.thinking;
  }

  say(text: string): void {
    this.setText(text);
    this.spokenAt = performance.now();
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.setText(""), LINE_MS + text.length * LINE_MS_PER_CHAR);
  }

  setThinking(thinking: boolean): void {
    if (thinking === this.thinking) return; // called on every snapshot
    this.thinking = thinking;
    this.root.classList.toggle("thinking", thinking);
    this.measured = undefined;
  }

  /** Only while it is shown. */
  get size(): Size {
    this.measured ??= { width: this.root.offsetWidth, height: this.root.offsetHeight };
    return this.measured;
  }

  dispose(): void {
    clearTimeout(this.timer);
    this.root.remove();
  }

  private setText(text: string): void {
    this.root.textContent = text; // textContent, never innerHTML: chat is user input
    this.measured = undefined;
  }
}

/** Lays out every bubble on each frame, so that none is off screen or hidden by another. */
export class BubbleLayer {
  readonly root = document.createElement("div");
  private readonly speakers = new Map<Bubble, THREE.Object3D>();
  private readonly point = new THREE.Vector3();
  private panels: Rect[] = [];
  private panelsAt = -Infinity;

  /** ``findPanels`` returns what lies over the scene and would cover bubbles. */
  constructor(private readonly findPanels: () => Iterable<Element>) {
    this.root.className = "bubbles";
  }

  /** ``anchor`` is where the bubble's bottom belongs, in the scene. */
  add(bubble: Bubble, anchor: THREE.Object3D): void {
    this.speakers.set(bubble, anchor);
    this.root.append(bubble.root);
  }

  remove(bubble: Bubble): void {
    this.speakers.delete(bubble);
    bubble.dispose();
  }

  render(camera: THREE.Camera, view: Size): void {
    const shown = [...this.speakers].filter(([bubble, anchor]) => {
      bubble.root.hidden = bubble.empty || !anchor.parent?.visible;
      return !bubble.root.hidden;
    });
    if (shown.length === 0) return;
    const heads = new Map([...this.speakers].map(([b, anchor]) => [b, this.project(anchor, camera, view)]));
    const taken = [...this.measurePanels()];
    shown.sort(([a], [b]) => b.spokenAt - a.spokenAt); // the newest line gets the best place
    for (const [bubble] of shown) {
      const head = heads.get(bubble)!;
      const place = placeBubble(head, bubble.size, view, taken);
      const { root } = bubble;
      if (place.away && !bubble.hasText) {
        root.hidden = true; // dots alone are not worth a place at the edge
        continue;
      }
      taken.push(place);
      root.style.transform = `translate(${Math.round(place.left)}px, ${Math.round(place.top)}px)`;
      const crowded = [...heads].some(([other, h]) => other !== bubble && isNear(h, head));
      root.dataset.show = place.away ?? (place.moved || crowded ? "name" : "");
    }
  }

  private project(anchor: THREE.Object3D, camera: THREE.Camera, view: Size): Anchor {
    if (!anchor.parent?.visible) return { x: 0, y: 0, inFront: false };
    const at = this.point.setFromMatrixPosition(anchor.matrixWorld).applyMatrix4(camera.matrixWorldInverse);
    const inFront = at.z < -0.1;
    const side = at.x;
    at.applyMatrix4(camera.projectionMatrix);
    const x = inFront ? ((at.x + 1) / 2) * view.width : side < 0 ? 0 : view.width;
    return { x, y: ((1 - at.y) / 2) * view.height, inFront };
  }

  private measurePanels(): Rect[] {
    const now = performance.now();
    if (now - this.panelsAt > PANELS_EVERY_MS) {
      this.panelsAt = now;
      this.panels = [...this.findPanels()].map((p) => p.getBoundingClientRect()).filter((r) => r.width > 0);
    }
    return this.panels;
  }
}
