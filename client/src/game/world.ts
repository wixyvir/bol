import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { CSS2DRenderer } from "three/examples/jsm/renderers/CSS2DRenderer.js";
import type { Avatar } from "./avatar";
import { BubbleLayer } from "./bubbles";
import type { FixtureState, ObjectState } from "../protocol";
import { drawsInSoftware, SlowFrames } from "./graphics";
import { SeeThrough } from "./seethrough";

/** Half the width of the square around the player where things cast shadows. */
const SHADOWS_M = 32;
/** The shadows move with the player in steps, or their edges would crawl with every pixel. */
const SHADOW_STEP_M = 4;
const SUN = new THREE.Vector3(-34, 30, 22);
const FALL_SPEED = 5;
/** How long a door takes to swing open. */
const SWING_S = 0.5;
const FIRELIGHT = 0xff9440;
/** Brightness of the light, and how far it reaches in metres. */
const LIGHTS = { burning: { power: 20, reach: 16, height: 1.2 }, lit: { power: 3, reach: 8, height: 0.35 } };
/** Fewer pixels when the processor has to draw them. */
const SOFTWARE_PIXEL_RATIO = 0.75;

/** Part of a waterfall: it goes down, then starts again at the top. */
interface Flow {
  node: THREE.Object3D;
  top: number;
  fall: number;
}

/** A door, a lid: its parts turn around their own origin, by ``turn`` radians when it is open. */
interface Fixture {
  parts: { node: THREE.Object3D; turn: THREE.Vector3 }[];
  open: boolean;
  /** 0 is closed, 1 is open. */
  amount: number;
}

/** Part of a fixture or object that is only there in some state, such as the flames of a fire. */
interface Extra {
  node: THREE.Object3D;
  /** The fixture or object it belongs to. */
  owner: string;
  when: string;
  /** Always in the scene, dark when it is off: a changing number of lights means new shaders, and
   * a frozen screen meanwhile. */
  light: THREE.PointLight | undefined;
}

/** Renderer, camera, lights and the static scene loaded from the GLB. */
export class World {
  readonly scene = new THREE.Scene();
  readonly camera = new THREE.PerspectiveCamera(60, 1, 0.1, 500);
  readonly renderer: THREE.WebGLRenderer;
  /** ``obj_*`` nodes by id: live entities, positioned by the server. */
  readonly objects = new Map<string, THREE.Object3D>();
  private readonly sun = new THREE.DirectionalLight(0xffdca8, 2.6);
  private readonly seeThrough = new SeeThrough();
  private readonly roofs: { node: THREE.Object3D; box: THREE.Box3 }[] = [];
  private readonly flows: Flow[] = [];
  private readonly fixtures = new Map<string, Fixture>();
  private readonly extras: Extra[] = [];
  /** Status of fixtures and condition of objects, by id. */
  private readonly states = new Map<string, string | null>();
  private time = 0;
  private readonly slowFrames = new SlowFrames();
  private readonly labels = new CSS2DRenderer();
  private readonly bubbles: BubbleLayer;
  private readonly slow: boolean;
  private readonly abort = new AbortController();

  /** ``findPanels`` returns the elements over the scene that speech bubbles must avoid. */
  constructor(
    private readonly container: HTMLElement,
    findPanels: () => Iterable<Element>,
  ) {
    const slow = drawsInSoftware();
    this.slow = slow;
    this.renderer = new THREE.WebGLRenderer({ antialias: !slow });
    this.renderer.setPixelRatio(slow ? SOFTWARE_PIXEL_RATIO : Math.min(window.devicePixelRatio, 2));
    this.renderer.shadowMap.enabled = true;
    container.append(this.renderer.domElement);

    this.labels.domElement.className = "labels";
    container.append(this.labels.domElement);
    this.bubbles = new BubbleLayer(findPanels);
    container.append(this.bubbles.root);

    const sky = new THREE.Color(0xf3dcb8); // late afternoon
    this.scene.background = sky;
    this.scene.fog = new THREE.Fog(sky, 45, 120);

    this.scene.add(new THREE.HemisphereLight(0xdfe8ff, 0x6a7040, 1.7));
    const { sun } = this;
    sun.castShadow = !slow;
    sun.shadow.mapSize.set(2048, 2048);
    sun.shadow.normalBias = 0.05;
    const [near, far] = [1, 2 * SUN.length()];
    Object.assign(sun.shadow.camera, { left: -SHADOWS_M, right: SHADOWS_M, top: SHADOWS_M, bottom: -SHADOWS_M, near, far });
    this.scene.add(sun, sun.target);
    this.moveSun(0, 0);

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
    // Browsers reuse the file for days without asking: after an update that is the old scene.
    const resp = await fetch(url, { cache: "no-cache" });
    if (!resp.ok) throw new Error(`${url}: HTTP ${resp.status}`);
    const gltf = await new GLTFLoader().parseAsync(await resp.arrayBuffer(), "");
    gltf.scene.updateMatrixWorld(true);
    gltf.scene.traverse((node) => {
      const kind = node.name.split("_")[0]!;
      // Where one can walk is gameplay data, not something to look at.
      if (kind === "walk") node.visible = false;
      if (kind === "obj") {
        this.objects.set(node.name, node);
        node.visible = false; // until the server says where it is
      }
      if (kind === "fix") {
        const parts = node.children.map((part) => ({
          node: part,
          turn: new THREE.Vector3(...((part.userData.turn as [number, number, number] | undefined) ?? [0, 0, 0])),
        }));
        this.fixtures.set(node.name, { parts, open: false, amount: 0 });
      }
      if (kind === "roof") this.roofs.push({ node, box: new THREE.Box3().setFromObject(node) });
      if (kind === "flow") {
        const fall = Number(node.userData.fall);
        this.flows.push({ node, top: node.position.y, fall });
        node.position.y -= (this.flows.length * 0.37 * fall) % fall;
      }
      const when = node.userData.when as string | undefined;
      if (when) {
        node.visible = false;
        this.extras.push({ node, owner: node.parent?.name ?? "", when, light: undefined });
      }
      if (when && when !== "full" && node instanceof THREE.Mesh) {
        // Flames shine by themselves, and nothing about them is lit from outside.
        node.material = new THREE.MeshBasicMaterial({ vertexColors: true, fog: false });
      } else if (node instanceof THREE.Mesh) {
        node.castShadow = kind !== "ground" && kind !== "far" && kind !== "flow";
        node.receiveShadow = true;
        const matte = this.matte(node.material as THREE.MeshStandardMaterial);
        // What people carry stays whole: it is what you came to see.
        if (kind !== "obj" && kind !== "ground" && !when) this.seeThrough.apply(matte);
        node.material = matte;
        // Drawn last, the ground costs nothing where a tree already hides it.
        if (kind === "ground") node.renderOrder = 1;
      }
    });
    this.scene.add(gltf.scene);
    // Objects move in world space, wherever the scene file nests them.
    for (const node of this.objects.values()) this.scene.attach(node);
    if (!this.slow) this.addFirelight();
  }

  /** One light for each fire and lantern, at its first part. Without shadows: the sun's are enough. */
  private addFirelight(): void {
    const lit = new Set<string>();
    for (const extra of this.extras) {
      const look = LIGHTS[extra.when as keyof typeof LIGHTS] as (typeof LIGHTS)["lit"] | undefined;
      if (!look || lit.has(extra.owner)) continue;
      lit.add(extra.owner);
      extra.light = new THREE.PointLight(FIRELIGHT, 0, look.reach);
      this.scene.add(extra.light);
    }
  }

  setStatus(id: string, status: FixtureState["status"]): void {
    this.states.set(id, status);
    const fixture = this.fixtures.get(id);
    if (fixture) fixture.open = status === "open";
  }

  setCondition(id: string, condition: ObjectState["condition"]): void {
    this.states.set(id, condition);
  }

  /** Show what burns or is full, and make flames flicker. */
  private burn(dt: number): void {
    this.time += dt;
    for (const [n, { node, owner, when, light }] of this.extras.entries()) {
      node.visible = this.states.get(owner) === when;
      const flicker = Math.sin(this.time * 11 + n * 2.1) * 0.5 + Math.sin(this.time * 17.3 + n * 4.7) * 0.5;
      if (when === "burning") {
        node.scale.set(1 - flicker * 0.08, 1 + flicker * 0.22, 1 - flicker * 0.08);
        node.rotation.y = Math.sin(this.time * 1.7 + n) * 0.6;
      }
      if (!light) continue;
      const { power, height } = LIGHTS[when as keyof typeof LIGHTS];
      light.intensity = node.visible && node.parent?.visible ? power * (1 + flicker * 0.12) : 0;
      node.getWorldPosition(light.position).y += height;
    }
  }

  private swing(dt: number): void {
    for (const fixture of this.fixtures.values()) {
      const goal = Number(fixture.open);
      if (fixture.amount === goal) continue;
      const step = dt / SWING_S;
      fixture.amount = Math.min(1, Math.max(0, fixture.amount + (goal ? step : -step)));
      const eased = fixture.amount ** 2 * (3 - 2 * fixture.amount);
      for (const { node, turn } of fixture.parts) node.rotation.set(turn.x * eased, turn.y * eased, turn.z * eased);
    }
  }

  /** Your avatar is here now, seen from ``distance`` away: move the sun and lift the roof. */
  follow(x: number, z: number, distance: number, dt: number): void {
    this.keepUp(dt);
    this.swing(dt);
    this.burn(dt);
    this.moveSun(x, z);
    let indoors = false;
    for (const { node, box } of this.roofs) {
      const under = x > box.min.x && x < box.max.x && z > box.min.z && z < box.max.z;
      node.visible = !under;
      indoors ||= under;
    }
    this.seeThrough.update(distance, indoors);
    for (const { node, top, fall } of this.flows) {
      node.position.y -= FALL_SPEED * dt;
      if (node.position.y < top - fall) node.position.y += fall;
    }
  }

  /** The same material without gloss: nothing here shines, and it is much cheaper to draw. */
  private matte({ color, vertexColors, side }: THREE.MeshStandardMaterial): THREE.MeshLambertMaterial {
    return new THREE.MeshLambertMaterial({ color, vertexColors, side, flatShading: true });
  }

  /** Shadows cost half of the frames on a weak graphics card: moving smoothly matters more. */
  private keepUp(dt: number): void {
    if (!this.sun.castShadow || !this.slowFrames.add(dt)) return;
    console.info("slow graphics: shadows are off");
    this.sun.castShadow = false;
    this.renderer.setPixelRatio(1);
  }

  private moveSun(x: number, z: number): void {
    const [sx, sz] = [x, z].map((v) => Math.round(v / SHADOW_STEP_M) * SHADOW_STEP_M) as [number, number];
    this.sun.target.position.set(sx, 0, sz);
    this.sun.position.copy(this.sun.target.position).add(SUN);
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
