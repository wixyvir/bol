import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { CSS2DRenderer } from "three/examples/jsm/renderers/CSS2DRenderer.js";
import type { Avatar } from "./avatar";
import { BubbleLayer } from "./bubbles";

/** Renderer, camera, lights and the static scene loaded from the GLB. */
export class World {
  readonly scene = new THREE.Scene();
  readonly camera = new THREE.PerspectiveCamera(60, 1, 0.1, 500);
  readonly renderer: THREE.WebGLRenderer;
  /** ``obj_*`` nodes by id: live entities, positioned from server snapshots. */
  readonly objects = new Map<string, THREE.Object3D>();
  private readonly labels = new CSS2DRenderer();
  private readonly bubbles: BubbleLayer;
  private readonly abort = new AbortController();

  /** ``findPanels`` returns the elements over the scene that speech bubbles must avoid. */
  constructor(
    private readonly container: HTMLElement,
    findPanels: () => Iterable<Element>,
  ) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.shadowMap.enabled = true;
    container.append(this.renderer.domElement);

    this.labels.domElement.className = "labels";
    container.append(this.labels.domElement);
    this.bubbles = new BubbleLayer(findPanels);
    container.append(this.bubbles.root);

    const sky = new THREE.Color(0xa9d3f0);
    this.scene.background = sky;
    this.scene.fog = new THREE.Fog(sky, 30, 90);

    this.scene.add(new THREE.HemisphereLight(0xdfefff, 0x5a7040, 1.6));
    const sun = new THREE.DirectionalLight(0xfff2d6, 2.2);
    sun.position.set(15, 30, 10);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    Object.assign(sun.shadow.camera, { left: -25, right: 25, top: 25, bottom: -25 });
    this.scene.add(sun);

    this.resize();
    window.addEventListener("resize", () => this.resize(), { signal: this.abort.signal });
  }

  /** Stop rendering and free GPU resources; the world cannot be used afterwards. */
  dispose(): void {
    this.abort.abort();
    this.renderer.setAnimationLoop(null);
    this.scene.traverse((node) => {
      if (node instanceof THREE.Mesh) {
        node.geometry.dispose();
        for (const m of [node.material].flat() as THREE.Material[]) m.dispose();
      }
    });
    this.renderer.dispose();
    this.renderer.domElement.remove();
    this.labels.domElement.remove();
    this.bubbles.root.remove();
  }

  addAvatar(avatar: Avatar): void {
    this.scene.add(avatar.root);
    this.bubbles.add(avatar.bubble, avatar.bubbleAnchor);
  }

  removeAvatar(avatar: Avatar): void {
    this.bubbles.remove(avatar.bubble);
    avatar.dispose();
  }

  async loadScene(url: string): Promise<void> {
    const gltf = await new GLTFLoader().loadAsync(url);
    gltf.scene.traverse((node) => {
      // Markers are gameplay data, not visuals.
      if (node.name.startsWith("place_") || node.name.startsWith("spawn_")) node.visible = false;
      if (node.name.startsWith("obj_")) this.objects.set(node.name, node);
      if (node instanceof THREE.Mesh) {
        node.castShadow = !node.name.startsWith("walk_");
        node.receiveShadow = true;
      }
    });
    this.scene.add(gltf.scene);
    // Objects move in world space, wherever the scene file nests them.
    for (const node of this.objects.values()) this.scene.attach(node);
  }

  render(): void {
    this.renderer.render(this.scene, this.camera);
    this.labels.render(this.scene, this.camera);
    this.bubbles.render(this.camera, this.labels.getSize());
  }

  private resize(): void {
    const { clientWidth: w, clientHeight: h } = this.container;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
    this.labels.setSize(w, h);
  }
}
