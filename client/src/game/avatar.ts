import * as THREE from "three";
import { CSS2DObject } from "three/examples/jsm/renderers/CSS2DRenderer.js";
import { Bubble } from "./bubbles";

/** Stable pastel colour per player id, so everyone sees the same colours. */
function colorFor(id: string): THREE.Color {
  let h = 0;
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return new THREE.Color().setHSL((h % 360) / 360, 0.55, 0.55);
}

/** Low-poly avatar: body, head, a nose showing which way it faces, and a name tag. */
export class Avatar {
  readonly root = new THREE.Group();
  private readonly label: HTMLDivElement;
  private readonly tag: CSS2DObject;
  readonly bubble: Bubble;
  /** Where the voice comes from. */
  readonly mouth: THREE.Object3D;
  /** Just above the name tag. */
  readonly bubbleAnchor = new THREE.Object3D();

  constructor(id: string, name: string, opts: { isSelf?: boolean; isBot?: boolean } = {}) {
    const mat = new THREE.MeshStandardMaterial({ color: colorFor(id), flatShading: true });
    const body = new THREE.Mesh(new THREE.CylinderGeometry(0.3, 0.38, 1.1, 7), mat);
    body.position.y = 0.55;
    const head = new THREE.Mesh(new THREE.IcosahedronGeometry(0.28, 0), mat);
    head.position.y = 1.4;
    this.mouth = head;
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

    this.bubble = new Bubble(name);
    this.bubbleAnchor.position.y = 2.2;
    this.root.add(this.bubbleAnchor);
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

  setNameVisible(visible: boolean): void {
    this.tag.visible = visible;
  }

  setPose(position: readonly [number, number, number], rotation: number): void {
    this.root.position.set(position[0], position[1], position[2]);
    this.root.rotation.y = rotation;
  }

  dispose(): void {
    this.root.removeFromParent();
    this.label.remove();
    this.root.traverse((o) => {
      if (o instanceof THREE.Mesh) {
        o.geometry.dispose();
        (o.material as THREE.Material).dispose();
      }
    });
  }
}
