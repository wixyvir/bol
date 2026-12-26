import { Connection, type CloseInfo } from "../net/connection";
import type { PlayerInfo, ServerMessage, SnapshotMsg, Vec3, WelcomeMsg } from "../protocol";
import type { Hud } from "../ui/hud";
import { Avatar } from "./avatar";
import { Controls } from "./controls";
import { PoseBuffer, ServerClock } from "./interpolation";
import { type SceneManifest, WalkGrid } from "./walkgrid";
import { World } from "./world";

/** Below the server's 6 m/s limit, so honest clients are never corrected. */
const WALK_SPEED = 4.5;
/** How far in the past remote players are drawn; about two snapshots at 20 Hz. */
const INTERP_DELAY_S = 0.1;

interface Remote {
  info: PlayerInfo;
  avatar: Avatar;
  poses: PoseBuffer;
}

/** One joined room: owns the world, the local player and every remote player. */
export class Game {
  private readonly world: World;
  private readonly controls: Controls;
  private readonly clock = new ServerClock();
  private readonly remotes = new Map<string, Remote>();
  private conn: Connection | undefined;
  private grid: WalkGrid | undefined;
  private disposed = false;

  private selfId = "";
  private self: Avatar | undefined;
  private selfInfo: PlayerInfo | undefined;
  private pos: Vec3 = [0, 0, 0];
  private rot = 0;
  private seq = 0;
  private sendInterval = 0.05;
  private sinceSend = 0;
  private dirty = false;
  private lastFrame = performance.now();

  constructor(
    container: HTMLElement,
    private readonly hud: Hud,
  ) {
    this.world = new World(container);
    this.controls = new Controls(this.world.renderer.domElement);
  }

  async start(roomId: string, name: string): Promise<void> {
    const [manifest] = await Promise.all([
      fetchJson<SceneManifest>("/scene.json"),
      this.world.loadScene("/scene.glb"),
    ]);
    if (this.disposed) return; // the player navigated away while the scene was loading
    this.grid = new WalkGrid(manifest.grid);
    this.conn = new Connection(roomId, name, {
      onMessage: (msg) => this.onMessage(msg),
      onClose: (info) => this.onClose(info),
    });
    this.world.renderer.setAnimationLoop(() => this.frame());
  }

  /** Leave the room and release everything: socket, render loop, listeners, GPU memory. */
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.conn?.close();
    for (const r of this.remotes.values()) r.avatar.dispose();
    this.remotes.clear();
    this.self?.dispose();
    this.controls.dispose();
    this.world.dispose();
  }

  // ---------------------------------------------------------------- network

  private onMessage(msg: ServerMessage): void {
    switch (msg.type) {
      case "welcome":
        this.onWelcome(msg);
        break;
      case "player_joined":
        this.addRemote(msg.player);
        this.hud.setPlayers(this.playerList(), this.selfId);
        break;
      case "player_left":
        this.remotes.get(msg.player_id)?.avatar.dispose();
        this.remotes.delete(msg.player_id);
        this.hostChanged(msg.new_host_id);
        break;
      case "snapshot":
        this.onSnapshot(msg);
        break;
      case "correction":
        // A correction for an older move is stale: a newer move is already in flight and the
        // server answers it with its own correction if it is rejected too.
        if (msg.seq !== this.seq) break;
        this.pos = msg.position;
        this.rot = msg.rotation;
        console.debug(`move ${msg.seq} corrected: ${msg.reason}`);
        break;
      case "error":
        console.warn(`server error: ${msg.code}: ${msg.message}`);
        // Fatal errors are followed by a close with a matching code; onClose shows the screen.
        break;
    }
  }

  private onWelcome(msg: WelcomeMsg): void {
    this.selfId = msg.player_id;
    this.sendInterval = 1 / msg.tick_hz;
    this.pos = msg.spawn.position;
    this.rot = msg.spawn.rotation;
    const me = msg.players.find((p) => p.id === msg.player_id);
    this.self = new Avatar(msg.player_id, me?.name ?? "you", { isSelf: true });
    this.world.scene.add(this.self.root);
    for (const p of msg.players) if (p.id !== this.selfId) this.addRemote(p);
    this.selfInfo = me;
    this.hud.setPlayers(this.playerList(), this.selfId);
    this.hud.setStatus("connected");
  }

  private onSnapshot(msg: SnapshotMsg): void {
    this.clock.observe(msg.server_time, performance.now() / 1000);
    for (const e of msg.entities) {
      this.remotes.get(e.id)?.poses.push(msg.server_time, e);
    }
  }

  private onClose(info: CloseInfo): void {
    if (this.disposed) return;
    this.world.renderer.setAnimationLoop(null);
    if (document.pointerLockElement) void document.exitPointerLock();
    this.hud.setStatus("disconnected");
    if (info.code !== 1000) this.hud.showFatal(closeMessage(info));
  }

  private addRemote(info: PlayerInfo): void {
    if (this.remotes.has(info.id)) return;
    const avatar = new Avatar(info.id, info.name, { isBot: info.kind === "bot" });
    avatar.root.visible = false; // until its first snapshot arrives
    this.world.scene.add(avatar.root);
    this.remotes.set(info.id, { info, avatar, poses: new PoseBuffer() });
  }

  private hostChanged(hostId: string | null): void {
    for (const r of this.remotes.values()) r.info = { ...r.info, is_host: r.info.id === hostId };
    if (this.selfInfo) this.selfInfo = { ...this.selfInfo, is_host: this.selfId === hostId };
    this.hud.setPlayers(this.playerList(), this.selfId);
  }

  private playerList(): PlayerInfo[] {
    const others = [...this.remotes.values()].map((r) => r.info);
    return this.selfInfo ? [this.selfInfo, ...others] : others;
  }

  // ---------------------------------------------------------------- frame loop

  private frame(): void {
    const now = performance.now();
    const dt = Math.min((now - this.lastFrame) / 1000, 0.1); // clamp after a background tab
    this.lastFrame = now;

    this.moveSelf(dt);
    this.sendPose(dt);

    const renderAt = this.clock.toServer(now / 1000) - INTERP_DELAY_S;
    for (const r of this.remotes.values()) {
      const pose = r.poses.sample(renderAt);
      if (!pose) continue;
      r.avatar.setPose(pose.position, pose.rotation);
      r.avatar.root.visible = true;
    }

    this.updateCamera();
    this.world.render();
  }

  private moveSelf(dt: number): void {
    if (!this.self || !this.grid) return;
    const [dx, dz] = this.controls.moveDirection();
    if (dx !== 0 || dz !== 0) {
      const [x, z] = this.grid.slide(this.pos[0], this.pos[2], dx * WALK_SPEED * dt, dz * WALK_SPEED * dt);
      if (x !== this.pos[0] || z !== this.pos[2]) {
        this.pos = [x, this.pos[1], z];
        this.rot = Math.atan2(dx, dz);
        this.dirty = true;
      }
    }
    this.self.setPose(this.pos, this.rot);
  }

  private sendPose(dt: number): void {
    this.sinceSend += dt;
    if (!this.dirty || this.sinceSend < this.sendInterval) return;
    this.sinceSend = 0;
    this.dirty = false;
    this.conn?.send({ type: "move", position: this.pos, rotation: this.rot, seq: ++this.seq });
  }

  private updateCamera(): void {
    const { yaw, pitch, distance } = this.controls;
    const [x, y, z] = this.pos;
    const cam = this.world.camera;
    cam.position.set(
      x + Math.sin(yaw) * Math.cos(pitch) * distance,
      y + 1.4 + Math.sin(pitch) * distance,
      z + Math.cos(yaw) * Math.cos(pitch) * distance,
    );
    cam.lookAt(x, y + 1.4, z);
  }
}

async function fetchJson<T>(url: string): Promise<T> {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`${url}: HTTP ${resp.status}`);
  return (await resp.json()) as T;
}

function closeMessage({ code }: CloseInfo): string {
  switch (code) {
    case 4404:
      return "This room does not exist any more.";
    case 4409:
      return "This room is full.";
    case 4008:
      return "Your connection was too slow to keep up.";
    default:
      return "Connection to the server was lost.";
  }
}
