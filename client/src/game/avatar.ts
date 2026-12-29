import * as THREE from "three";
import { CSS2DObject } from "three/examples/jsm/renderers/CSS2DRenderer.js";

/** Stable pastel colour per player id, so everyone sees the same colours. */
function colorFor(id: string): THREE.Color {
  let h = 0;
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return new THREE.Color().setHSL((h % 360) / 360, 0.55, 0.55);
}

/** Bubbles stay long enough to be read: a base time plus some for every character. */
const BUBBLE_MS = 4000;
const BUBBLE_MS_PER_CHAR = 80;

/** Low-poly avatar: body, head, a nose showing which way it faces, and a name tag. */
export class Avatar {
  readonly root = new THREE.Group();
  private readonly label: HTMLDivElement;
  private readonly tag: CSS2DObject;
  private readonly bubble = document.createElement("div");
  private thinking = false;
  private bubbleTimer: ReturnType<typeof setTimeout> | undefined;

  constructor(id: string, name: string, opts: { isSelf?: boolean; isBot?: boolean } = {}) {
    const mat = new THREE.MeshStandardMaterial({ color: colorFor(id), flatShading: true });
    const body = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.38, 1.1, 7), mat);
    body.position.y = 0.55;
    const head = new THREE.Mesh(new THREE.IcosahedronGeometry(0.28, 0), mat);
    head.position.y = 1.4;
    const nose = new THREE.Mesh(
      new THREE.ConeGeometry(0.08, 0.25, 5),
      new THREE.MeshStandardMaterial({ color: 0x333333, flatShading: true }),
    );
    nose.rotation.x = Math.PI / 2;
    nose.position.set(0, 1.4, 0.3);
    for (const m of [body, head, nose]) {
      m.castShadow = true;
      this.root.add(m);
    }

    this.label = document.createElement("div");
    this.label.className = "nametag" + (opts.isSelf ? " self" : "");
    this.setName(name, opts.isBot ?? false);
    this.tag = new CSS2DObject(this.label);
    this.tag.position.y = 1.95;
    this.root.add(this.tag);

    // The renderer owns the outer element's display, so the bubble itself is a child.
    this.bubble.className = "bubble";
    this.bubble.hidden = true;
    const anchor = document.createElement("div");
    anchor.append(this.bubble);
    const bubbleTag = new CSS2DObject(anchor);
    bubbleTag.position.y = 2.2;
    bubbleTag.center.set(0.5, 1); // grows upwards from just above the name tag
    this.root.add(bubbleTag);
  }

  setName(name: string, isBot: boolean): void {
    this.label.textContent = name; // textContent, never innerHTML: names are user input
    if (isBot) {
      const badge = document.createElement("span");
      badge.className = "bot";
      badge.textContent = "BOT";
      this.label.append(" ", badge);
    }
  }

  say(text: string): void {
    this.bubble.textContent = text;
    this.bubble.classList.remove("thinking");
    this.bubble.hidden = false;
    clearTimeout(this.bubbleTimer);
    this.bubbleTimer = setTimeout(() => (this.bubble.hidden = true), BUBBLE_MS + text.length * BUBBLE_MS_PER_CHAR);
  }

  /** Dots while a bot works out its answer, replaced by what it says. */
  setThinking(thinking: boolean): void {
    if (thinking === this.thinking) return; // called on every snapshot
    this.thinking = thinking;
    if (thinking) {
      clearTimeout(this.bubbleTimer);
      this.bubble.textContent = "…";
      this.bubble.classList.add("thinking");
      this.bubble.hidden = false;
    } else if (this.bubble.classList.contains("thinking")) {
      this.bubble.hidden = true;
    }
  }

  setNameVisible(visible: boolean): void {
    this.tag.visible = visible;
  }

  setPose(position: readonly [number, number, number], rotation: number): void {
    this.root.position.set(position[0], position[1], position[2]);
    this.root.rotation.y = rotation;
  }

  dispose(): void {
    clearTimeout(this.bubbleTimer);
    this.root.removeFromParent();
    this.label.remove();
    this.bubble.parentElement?.remove();
    this.root.traverse((o) => {
      if (o instanceof THREE.Mesh) {
        o.geometry.dispose();
        (o.material as THREE.Material).dispose();
      }
    });
  }
}
