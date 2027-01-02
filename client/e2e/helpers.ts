import { readFileSync } from "node:fs";
import { type APIRequestContext, expect, type Browser, type Page } from "@playwright/test";
import type { ClientMessage, ServerMessage, SnapshotMsg, WorldMsg } from "../src/protocol";
import { WalkGrid, type SceneManifest } from "../src/game/walkgrid";

type Point = [number, number];

const scene = JSON.parse(readFileSync(new URL("../../assets/scene.json", import.meta.url), "utf8")) as SceneManifest;
const grid = new WalkGrid(scene.grid);
const sight = new WalkGrid(scene.sight!);

export function nameOf(objectId: string): string {
  return scene.objects.find((o) => o.id === objectId)?.description ?? objectId;
}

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

  /** Open the page as somebody who is in the room already. */
  static async takeOver(browser: Browser, { path, name, token }: Seat): Promise<Player> {
    const context = await browser.newContext({ viewport: { width: 960, height: 600 } });
    const key = `bol.resume.${path.split("/").at(-1)}`;
    await context.addInitScript(([k, v]) => sessionStorage.setItem(k!, v!), [key, token]);
    const player = new Player(await context.newPage());
    await player.page.goto(path);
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

  private get world(): WorldMsg | undefined {
    return this.messages.filter((m) => m.type === "world").at(-1);
  }

  /** Objects this player knows of, other than in containers. Every round deals them anew. */
  knownObjects(): string[] {
    return (this.world?.objects ?? []).filter((o) => o.inside === null && o.held_by === null).map((o) => o.id);
  }

  /** The object that makes for the shortest walk from here to a door or container. */
  objectOnTheWayTo(fixtureId: string): string {
    const end = this.fixtureAt(fixtureId);
    const way = (id: string) => distance(this.position(), this.objectAt(id)) + distance(this.objectAt(id), end);
    const [first] = this.knownObjects().sort((a, b) => way(a) - way(b));
    if (!first) throw new Error("no object in sight");
    return first;
  }

  /** Whether the server tells this player anything about an object. */
  knows(id: string): boolean {
    return this.world?.objects.some((o) => o.id === id) ?? false;
  }

  status(fixtureId: string): string | undefined {
    return this.world?.fixtures.find((f) => f.id === fixtureId)?.status;
  }

  /** Where the server last said an object is. */
  objectAt(id: string): Point {
    const found = this.world?.objects.find((o) => o.id === id);
    if (!found) throw new Error(`nobody said where ${id} is`);
    return [found.position[0], found.position[2]];
  }

  /** The object or place this player has to find, if they can go there right away. */
  async knownGoal(): Promise<{ at: Point; range: number } | undefined> {
    const wanted = await this.page.locator(".goal strong").innerText();
    const place = scene.places.find((p) => p.description === wanted);
    if (place) return { at: [place.position[0], place.position[2]], range: place.radius - 0.5 };
    const object = scene.objects.find((o) => o.description === wanted);
    if (object && this.knownObjects().includes(object.id)) return { at: this.objectAt(object.id), range: 1 };
    return undefined;
  }

  position(): Point {
    const me = this.snapshot?.entities.find((e) => e.id === this.id);
    if (!me) throw new Error("no snapshot yet");
    return [me.position[0], me.position[2]];
  }

  /** Walk with the real keys along a path on the walkable grid, until ``range`` from the goal. */
  async walkTo(goal: Point, range: number): Promise<void> {
    const held = new Set<string>();
    // A long way takes minutes at a few frames per second: only standing still means stuck.
    let [last, since] = [this.position(), Date.now()];
    for (;;) {
      if (isAt(this.position(), goal, range)) {
        await this.stop(held); // a slow page lets go of the keys late, and walks on meanwhile
        if (isAt(this.position(), goal, range)) return;
      }
      if (distance(this.position(), last) > 0.5) [last, since] = [this.position(), Date.now()];
      if (Date.now() - since > 20_000) throw new Error(`stuck at ${last} on the way to ${goal}`);
      // Plan again from where we are: software rendering runs at a few frames per second, so
      // steps are long and overshoot any fixed list of waypoints.
      const here = this.position();
      await this.openDoorAt(here, held);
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
  }

  /** Let go of the keys and wait until the server sees us stand still. */
  private async stop(held: Set<string>): Promise<void> {
    for (const key of held) await this.page.keyboard.up(key);
    held.clear();
    for (let last: Point | undefined; !last || distance(last, this.position()) > 0.01; ) {
      last = this.position();
      await this.page.waitForTimeout(300);
    }
  }

  /** Open a closed door that is in reach, as every way through one leads there on purpose. */
  private async openDoorAt(here: Point, held: Set<string>): Promise<void> {
    const door = scene.fixtures.find(
      (f) => f.kind === "door" && this.status(f.id) === "closed" && distance(here, at(f.position)) < 1.6,
    );
    if (!door) return;
    await this.stop(held);
    if (distance(this.position(), at(door.position)) >= 1.6) return; // walked past it: come back
    await expect(this.page.locator(".prompt")).toContainText(`E: open ${door.description}`);
    await this.page.keyboard.press("KeyE");
    await expect.poll(() => this.status(door.id)).toBe("open");
  }

  /** Walk up to a door or container. */
  async walkToFixture(id: string, range = 1.4): Promise<void> {
    await this.walkTo(this.fixtureAt(id), range);
  }

  private fixtureAt(id: string): Point {
    const found = scene.fixtures.find((f) => f.id === id);
    if (!found) throw new Error(`no ${id} in the scene`);
    return at(found.position);
  }

  /** Read the goal card, walk to the target and press E. */
  async completeGoal(): Promise<void> {
    const wanted = await this.page.locator(".goal strong").innerText();
    const goal = await this.knownGoal();
    if (!goal) throw new Error(`nobody said where ${wanted} is`);
    await this.walkTo(goal.at, goal.range);
    await expect(this.page.locator(".prompt")).toContainText(`${wanted}`);
    await this.page.keyboard.press("KeyE");
  }
}

/** A player in a round that has started, whom a page can take over from. */
export interface Seat {
  path: string;
  name: string;
  token: string;
  /** What they have to find or do. */
  goal: string;
  /** The objects they can see lying somewhere. */
  objects: string[];
}

/** Start rounds without a browser, which takes no time, until one deals what the test needs. */
export async function luckyRound(
  request: APIRequestContext,
  baseURL: string,
  names: string[],
  lucky: (seats: Seat[]) => boolean,
): Promise<Seat[]> {
  for (let n = 0; n < 150; n++) {
    const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
    const seats = await deal(`${baseURL.replace("http", "ws")}/ws/rooms/${path.split("/").at(-1)}`, path, names);
    if (lucky(seats)) return seats;
  }
  throw new Error("no round had what the test needs");
}

/** Whether a walk is all it takes to reach their goal. */
export function isEasy({ goal, objects }: Seat): boolean {
  return scene.places.some((p) => p.description === goal) || objects.some((id) => nameOf(id) === goal);
}

async function deal(url: string, path: string, names: string[]): Promise<Seat[]> {
  const sockets: WebSocket[] = [];
  const dealt: Promise<Seat>[] = [];
  for (const name of names) {
    const ws = new WebSocket(url);
    sockets.push(ws);
    const seat: Seat = { path, name, token: "", goal: "", objects: [] };
    await new Promise<void>((joined, failed) => {
      ws.onopen = () => ws.send(JSON.stringify({ type: "join", name }));
      ws.onerror = () => failed(new Error(`cannot reach ${url}`));
      dealt.push(
        new Promise((done) => {
          ws.onmessage = ({ data }) => {
            const msg = JSON.parse(String(data)) as ServerMessage;
            if (msg.type === "welcome") {
              seat.token = msg.resume_token;
              joined();
            } else if (msg.type === "goal") seat.goal = msg.goal?.description ?? "";
            else if (msg.type === "world") seat.objects = msg.objects.filter((o) => o.inside === null).map((o) => o.id);
            else if (msg.type === "snapshot" && seat.goal) done(seat); // the new world came before it
          };
        }),
      );
    });
  }
  sockets[0]!.send(JSON.stringify({ type: "start" }));
  const seats = await Promise.all(dealt);
  for (const ws of sockets) ws.close();
  return seats;
}

/** Rooms are dealt at random: make new ones until ``prepare`` finds what the test needs. */
export async function luckyRoom<T>(
  request: APIRequestContext,
  prepare: (path: string) => Promise<T | undefined>,
): Promise<T> {
  for (let n = 0; n < 15; n++) {
    const { path } = (await (await request.post("/api/rooms")).json()) as { path: string };
    const found = await prepare(path);
    if (found) return found;
  }
  throw new Error("no room had what the test needs");
}

function at([x, , z]: [number, number, number]): Point {
  return [x, z];
}

/** Close enough, and not on the other side of a wall. */
function isAt(here: Point, goal: Point, range: number): boolean {
  return distance(here, goal) <= range && sight.segmentWalkable(...here, ...goal);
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
    if (isAt([x, z], goal, range)) {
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
