import { readFileSync } from "node:fs";
import { expect, type Browser, type Page } from "@playwright/test";
import type { ClientMessage, ServerMessage, SnapshotMsg } from "../src/protocol";
import { WalkGrid, type SceneManifest } from "../src/game/walkgrid";

type Point = [number, number];

const scene = JSON.parse(readFileSync(new URL("../../assets/scene.json", import.meta.url), "utf8")) as SceneManifest;
const grid = new WalkGrid(scene.grid);

/** A player in their own browser, plus what the server told them. */
export class Player {
  readonly messages: ServerMessage[] = [];
  /** What the client sent, moves left out. */
  readonly sent: ClientMessage[] = [];
  /** Pieces of what the player said into the microphone. */
  audioFrames = 0;
  private snapshot: SnapshotMsg | undefined;
  private id = "";

  private constructor(readonly page: Page) {
    page.on("websocket", (ws) => {
      ws.on("framesent", ({ payload }) => {
        if (typeof payload !== "string") return void this.audioFrames++;
        const msg = JSON.parse(payload) as ClientMessage;
        if (msg.type !== "move") this.sent.push(msg);
      });
      ws.on("framereceived", ({ payload }) => {
        const msg = JSON.parse(String(payload)) as ServerMessage;
        if (msg.type === "snapshot") this.snapshot = msg;
        else this.messages.push(msg);
        if (msg.type === "welcome") this.id = msg.player_id;
      });
    });
  }

  static async join(browser: Browser, url: string, name: string): Promise<Player> {
    const player = new Player(await (await browser.newContext({ viewport: { width: 960, height: 600 } })).newPage());
    await player.page.goto(url);
    await player.page.getByPlaceholder("Your name").fill(name);
    await player.enter();
    return player;
  }

  /** Refresh the page and join again; the name is remembered. */
  async reload(): Promise<void> {
    this.snapshot = undefined;
    await this.page.reload();
    await this.enter();
  }

  private async enter(): Promise<void> {
    await this.page.getByRole("button", { name: "Join" }).click();
    await expect(this.page.locator(".status")).toHaveText("connected");
    await expect.poll(() => this.snapshot?.entities.some((e) => e.id === this.id)).toBe(true);
  }

  /** Where the server last said a player is. */
  whereIs(playerId: string): Point | undefined {
    const found = this.snapshot?.entities.find((e) => e.id === playerId);
    return found && [found.position[0], found.position[2]];
  }

  /** Where the server last said an object is; every round starts with them somewhere else. */
  objectAt(id: string): Point {
    const world = this.messages.filter((m) => m.type === "world").at(-1);
    const found = world?.objects.find((o) => o.id === id);
    if (!found) throw new Error(`nobody said where ${id} is`);
    return [found.position[0], found.position[2]];
  }

  position(): Point {
    const me = this.snapshot?.entities.find((e) => e.id === this.id);
    if (!me) throw new Error("no snapshot yet");
    return [me.position[0], me.position[2]];
  }

  /** Walk with the real keys along a path on the walkable grid, until ``range`` from the goal. */
  async walkTo(goal: Point, range: number): Promise<void> {
    const held = new Set<string>();
    const deadline = Date.now() + 90_000;
    while (distance(this.position(), goal) > range) {
      if (Date.now() > deadline) throw new Error(`stuck at ${this.position()} on the way to ${goal}`);
      // Plan again from where we are: software rendering runs at a few frames per second, so
      // steps are long and overshoot any fixed list of waypoints.
      const here = this.position();
      const path = findPath(here, goal, range);
      const ahead = path.slice(1, 4).filter(([x, z]) => grid.segmentWalkable(...here, x, z));
      const [tx, tz] = ahead.at(-1) ?? path[1] ?? goal;
      const [dx, dz] = [tx - here[0], tz - here[1]];
      // The camera starts looking towards +Z, so W is +Z and A is +X.
      const wanted = { KeyW: dz > 0.2, KeyS: dz < -0.2, KeyA: dx > 0.2, KeyD: dx < -0.2 };
      for (const [key, down] of Object.entries(wanted)) {
        if (down === held.has(key)) continue;
        await this.page.keyboard[down ? "down" : "up"](key);
        if (down) held.add(key);
        else held.delete(key);
      }
      await this.page.waitForTimeout(20);
    }
    for (const key of held) await this.page.keyboard.up(key);
  }

  /** Read the goal card, walk to the target and press E. */
  async completeGoal(): Promise<void> {
    const wanted = await this.page.locator(".goal strong").innerText();
    const object = scene.objects.find((o) => o.description === wanted);
    const place = scene.places.find((p) => p.description === wanted);
    if (object) await this.walkTo(this.objectAt(object.id), 1);
    else if (place) await this.walkTo([place.position[0], place.position[2]], place.radius - 0.5);
    else throw new Error(`unknown goal ${wanted}`);
    await expect(this.page.locator(".prompt")).toContainText(`${wanted}`);
    await this.page.keyboard.press("KeyE");
  }
}

function distance(a: Point, b: Point): number {
  return Math.hypot(a[0] - b[0], a[1] - b[1]);
}

/** Breadth-first search over cell centres, four neighbours. */
function findPath(from: Point, goal: Point, range: number): Point[] {
  const { origin, cell_size: cs } = scene.grid;
  const cell = ([x, z]: Point): Point => [Math.floor((x - origin[0]) / cs), Math.floor((z - origin[1]) / cs)];
  const centre = ([i, j]: Point): Point => [origin[0] + (i + 0.5) * cs, origin[1] + (j + 0.5) * cs];
  const start = cell(from);
  const cameFrom = new Map<string, Point | null>([[String(start), null]]);
  const queue: Point[] = [start];
  for (const current of queue) {
    const [x, z] = centre(current);
    if (distance([x, z], goal) <= range) {
      const path: Point[] = [];
      for (let c: Point | null = current; c; c = cameFrom.get(String(c)) ?? null) path.unshift(centre(c));
      return path;
    }
    for (const [di, dj] of [[1, 0], [-1, 0], [0, 1], [0, -1]] as Point[]) {
      const next: Point = [current[0] + di, current[1] + dj];
      if (cameFrom.has(String(next)) || !grid.isWalkable(...centre(next))) continue;
      cameFrom.set(String(next), current);
      queue.push(next);
    }
  }
  throw new Error(`no path to ${goal}`);
}
