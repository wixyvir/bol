import { Vector3 } from "three";
import { Connection, type CloseInfo } from "../net/connection";
import { resumeToken, saveResumeToken } from "../net/resume";
import type {
  GoalMsg,
  InteractionMsg,
  ObjectState,
  PlayerInfo,
  RoundMsg,
  ServerMessage,
  SnapshotMsg,
  Vec3,
  WelcomeMsg,
} from "../protocol";
import { goalToast, ordinal } from "../ui/format";
import { Hud } from "../ui/hud";
import type { Language } from "../ui/texts";
import { Voice } from "../voice/voice";
import { Avatar } from "./avatar";
import { type Action, Controls } from "./controls";
import { nearestTarget, promptLines, type Target } from "./interaction";
import { PoseBuffer, ServerClock } from "./interpolation";
import { type SceneManifest, WalkGrid } from "./walkgrid";
import { World } from "./world";

/** Below the server's 6 m/s limit, so honest clients are never corrected. */
const WALK_SPEED = 4.5;
/** How far in the past remote players are drawn; about two snapshots at 20 Hz. */
const INTERP_DELAY_S = 0.1;
/** Name tags fade out beyond this, so finding a player takes some looking around. */
const NAME_TAG_RANGE = 15;
/** Does not compile when the server's is another one. */
const PROTOCOL_VERSION: WelcomeMsg["protocol_version"] = 7;

interface Remote {
  info: PlayerInfo;
  avatar: Avatar;
  poses: PoseBuffer;
}

/** One joined room: owns the world, the local player and every remote player. */
export class Game {
  readonly hud: Hud;
  private readonly world: World;
  private readonly controls: Controls;
  private readonly voice: Voice;
  private readonly clock = new ServerClock();
  private readonly remotes = new Map<string, Remote>();
  private conn: Connection | undefined;
  private grid: WalkGrid | undefined;
  private sight: WalkGrid | undefined;
  /** What your goal is, until you have found it. */
  private wanted: Pick<Target, "kind" | "label"> | undefined;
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
  private interactRange = 0;
  private manifest: SceneManifest | undefined;
  private readonly objectNames = new Map<string, string>();
  private objects: ObjectState[] = [];
  private target: Target | undefined;
  private round: RoundMsg | undefined;
  /** Local time (ms) when the round timer runs out. */
  private roundEndsAt = 0;
  private relockAfterChat = false;
  private onlyWatching = false;
  private readonly ears = new Vector3();
  private lastFrame = performance.now();

  constructor(
    container: HTMLElement,
    private readonly roomId: string,
    private readonly language: Language,
  ) {
    this.world = new World(container, () => this.hud.panels());
    this.controls = new Controls(
      this.world.renderer.domElement,
      (action) => this.onAction(action),
      (down) => this.voice.key(down),
    );
    this.hud = new Hud(roomId, {
      onStart: () => this.conn?.send({ type: "start" }),
      onConfigure: (settings) => this.conn?.send({ type: "configure", ...settings }),
      onSay: (text, to) => this.conn?.send({ type: "say", text, to }),
      onTyping: (active) => this.conn?.send({ type: "typing", active }),
      onChatDone: (sent) => {
        if (sent && this.relockAfterChat) this.controls.captureMouse();
      },
    });
    this.voice = new Voice(this.hud.voice, {
      send: (msg) => this.conn?.send(msg),
      sendAudio: (frame) => this.conn?.sendAudio(frame),
      toast: (text) => this.hud.toast(text),
    });
  }

  async start(name: string): Promise<void> {
    const [manifest] = await Promise.all([
      fetchJson<SceneManifest>(`/scene.json?language=${this.language}`),
      this.world.loadScene("/scene.glb"),
    ]);
    if (this.disposed) return; // the player navigated away while the scene was loading
    this.grid = new WalkGrid(manifest.grid);
    if (manifest.sight) this.sight = new WalkGrid(manifest.sight);
    this.manifest = manifest;
    for (const o of manifest.objects) this.objectNames.set(o.id, o.description || o.id);
    this.conn = new Connection(this.roomId, name, resumeToken(this.roomId), {
      onMessage: (msg) => this.onMessage(msg),
      onClose: (info) => this.onClose(info),
    });
    this.world.renderer.setAnimationLoop(() => this.frame());
  }

  /** Leave the room and release everything: socket, render loop, listeners, GPU memory. */
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.voice.dispose();
    this.conn?.close();
    for (const r of this.remotes.values()) this.world.removeAvatar(r.avatar);
    this.remotes.clear();
    if (this.self) this.world.removeAvatar(this.self);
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
        this.voice.hush(msg.player_id);
        this.removeRemote(msg.player_id);
        this.hud.debug.remove(msg.player_id);
        this.hud.replies.speakerLeft(msg.player_id);
        this.hostChanged(msg.new_host_id);
        break;
      case "snapshot":
        this.onSnapshot(msg);
        break;
      case "world":
        this.objects = msg.objects;
        break;
      case "correction":
        // A correction for an older move is stale: a newer move is already in flight and the
        // server answers it with its own correction if it is rejected too.
        if (msg.reason !== "respawn" && msg.seq !== this.seq) break;
        this.pos = msg.position;
        this.rot = msg.rotation;
        console.debug(`move ${msg.seq} corrected: ${msg.reason}`);
        break;
      case "settings":
        this.hud.setSettings(msg);
        break;
      case "round":
        this.onRound(msg);
        break;
      case "goal":
        this.onGoal(msg);
        break;
      case "interaction":
        this.onInteraction(msg);
        break;
      case "chat": {
        this.hud.addChat(msg, this.selfId, msg.to ? this.nameOf(msg.to) : undefined);
        const avatar = msg.speaker_id === this.selfId ? this.self : this.remotes.get(msg.speaker_id)?.avatar;
        avatar?.bubble.say(msg.text);
        if (msg.speech_id && avatar) this.voice.say(msg.speaker_id, msg.speech_id, avatar.mouth);
        break;
      }
      case "caption":
        this.voice.caption(msg);
        break;
      case "bot_debug":
        this.hud.debug.update(msg);
        break;
      case "error":
        console.warn(`server error: ${msg.code}: ${msg.message}`);
        if (msg.code === "rate_limited") this.hud.toast("Slow down, nobody can read that fast.");
        if (msg.code === "no_goals") this.hud.toast("This scene has nothing to find.");
        if (msg.code === "no_new_characters") {
          this.hud.toast("The AI could not invent new characters, so familiar ones step in.");
        }
        // Fatal errors are followed by a close with a matching code; onClose shows the screen.
        break;
    }
  }

  private onWelcome(msg: WelcomeMsg): void {
    if (msg.protocol_version !== PROTOCOL_VERSION) {
      this.conn?.close();
      this.hud.showFatal("This page and the server are not the same version. Reload, or restart the server.");
      return;
    }
    this.selfId = msg.player_id;
    saveResumeToken(this.roomId, msg.resume_token);
    this.sendInterval = 1 / msg.tick_hz;
    this.interactRange = msg.interact_range;
    this.pos = msg.spawn.position;
    this.rot = msg.spawn.rotation;
    const me = msg.players.find((p) => p.id === msg.player_id);
    this.self = new Avatar(msg.player_id, me?.name ?? "you", { isSelf: true });
    this.world.addAvatar(this.self);
    for (const p of msg.players) if (p.id !== this.selfId) this.addRemote(p);
    this.selfInfo = me;
    this.hud.setPlayers(this.playerList(), this.selfId);
    this.hud.setStatus("connected");
    this.voice.welcome(msg);
  }

  private onSnapshot(msg: SnapshotMsg): void {
    this.clock.observe(msg.server_time, performance.now() / 1000);
    for (const e of msg.entities) {
      const remote = this.remotes.get(e.id);
      remote?.poses.push(msg.server_time, e);
      remote?.avatar.bubble.setThinking(e.thinking);
    }
  }

  private onRound(msg: RoundMsg): void {
    const previous = this.round;
    this.round = msg;
    if (msg.remaining_s !== null) this.roundEndsAt = performance.now() + msg.remaining_s * 1000;
    this.hud.setRound(msg);
    if (previous?.state === "playing") {
      for (const s of msg.standings.slice(previous.standings.length)) {
        if (s.rank !== null && s.player_id !== this.selfId) this.hud.toast(`${s.name} finished ${ordinal(s.rank)}!`);
      }
    }
    // Free the mouse for the podium buttons, and keep it free if they were typing a message.
    if (msg.state === "ended" && previous?.state === "playing") this.freeMouse();
  }

  private freeMouse(): void {
    this.relockAfterChat = false;
    this.controls.releaseMouse();
  }

  private onGoal(msg: GoalMsg): void {
    this.onlyWatching = msg.goal === null;
    const goal = msg.goal?.completed ? null : msg.goal;
    this.wanted = goal ? { kind: goal.kind, label: goal.description } : undefined;
    this.hud.setGoal(msg);
    const toast = goalToast(msg);
    if (toast) this.hud.toast(toast);
  }

  private onInteraction(msg: InteractionMsg): void {
    const object = (msg.object_id && this.objectNames.get(msg.object_id)) ?? "it";
    const other = this.nameOf(msg.target_id) ?? "They";
    switch (msg.outcome) {
      case "gave":
        this.hud.toast(`You gave ${object} to ${other}.`);
        break;
      case "received":
        this.hud.toast(`${other} gave you ${object}.`);
        break;
      case "hands_full":
        this.hud.toast(`${other} is already carrying something.`);
        break;
      case "only_watching": // us: no prompt offers it; so it is about the other player
        this.hud.toast(`${other} is only watching this round.`);
        break;
      case "nothing":
        this.hud.toast("Nothing happens.");
        break;
      case "out_of_range":
      case "already_held": // someone was faster
        this.hud.toast("Out of reach.");
        break;
      case "goal_completed": // shown by the goal message
      case "picked_up": // visible on screen
      case "unknown_target":
        break;
    }
  }

  private nameOf(playerId: string): string | undefined {
    return playerId === this.selfId ? this.selfInfo?.name : this.remotes.get(playerId)?.info.name;
  }

  private onAction(action: Action): void {
    switch (action) {
      case "interact":
        if (this.target) this.conn?.send({ type: "interact", target_id: this.target.id });
        break;
      case "drop":
        this.conn?.send({ type: "drop" });
        break;
      case "reply1":
        this.hud.replies.pick(0);
        break;
      case "reply2":
        this.hud.replies.pick(1);
        break;
      case "reply3":
        this.hud.replies.pick(2);
        break;
      case "chat":
        this.relockAfterChat = this.controls.releaseMouse();
        this.hud.openChat();
        break;
    }
  }

  private onClose(info: CloseInfo): void {
    if (this.disposed) return;
    this.world.renderer.setAnimationLoop(null);
    this.voice.dispose();
    this.freeMouse();
    this.hud.setStatus("disconnected");
    if (info.code !== 1000) this.hud.showFatal(closeMessage(info));
  }

  private addRemote(info: PlayerInfo): void {
    if (this.remotes.has(info.id)) return;
    const avatar = new Avatar(info.id, info.name, { isBot: info.kind === "bot" });
    avatar.root.visible = false; // until its first snapshot arrives
    this.world.addAvatar(avatar);
    this.remotes.set(info.id, { info, avatar, poses: new PoseBuffer() });
  }

  private removeRemote(id: string): void {
    const remote = this.remotes.get(id);
    if (remote) this.world.removeAvatar(remote.avatar);
    this.remotes.delete(id);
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
      const { x, z } = r.avatar.root.position;
      r.avatar.setNameVisible(this.sees(x, z));
    }
    this.placeObjects();
    this.updateTarget();
    if (this.round?.state === "playing") this.hud.setTimer((this.roundEndsAt - now) / 1000);

    this.updateCamera();
    this.world.follow(this.pos[0], this.pos[2], this.controls.distance, dt);
    this.world.render();
    this.voice.update(this.ears.set(this.pos[0], this.pos[1] + 1.4, this.pos[2]), this.world.camera);
  }

  /** Close enough to read a name, and no wall in between: the same rule as for bots. */
  private sees(x: number, z: number): boolean {
    const [mx, , mz] = this.pos;
    if (Math.hypot(x - mx, z - mz) > NAME_TAG_RANGE) return false;
    return this.sight?.segmentWalkable(mx, mz, x, z) ?? true;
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

  /** Objects lie where the server says, or ride along at their holder's side. */
  private placeObjects(): void {
    for (const o of this.objects) {
      const node = this.world.objects.get(o.id);
      if (!node) continue;
      const holder = o.held_by === this.selfId ? this.self : this.remotes.get(o.held_by ?? "")?.avatar;
      if (holder) {
        node.position.set(0.5, 0.8, 0.25);
        holder.root.localToWorld(node.position);
      } else {
        node.position.set(...o.position);
      }
    }
  }

  private updateTarget(): void {
    const carried = this.objects.find((o) => o.held_by === this.selfId);
    const watching = this.onlyWatching && this.round?.state === "playing";
    this.target = watching ? undefined : nearestTarget(this.pos[0], this.pos[2], this.targets(), this.wanted);
    this.hud.setPrompt(promptLines(this.target, carried && this.objectNames.get(carried.id)));
  }

  private *targets(): Generator<Target> {
    const range = this.interactRange;
    for (const { id, position, held_by } of this.objects) {
      const label = this.objectNames.get(id) ?? id;
      if (held_by === null) yield { id, kind: "object", label, x: position[0], z: position[2], range };
    }
    for (const [id, { info, avatar }] of this.remotes) {
      const { x, z } = avatar.root.position;
      if (avatar.root.visible) yield { id, kind: "player", label: info.name, x, z, range };
    }
    for (const { id, description, position, radius } of this.manifest?.places ?? []) {
      yield { id, kind: "place", label: description || id, x: position[0], z: position[2], range: radius };
    }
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
    case 4410:
      return "You joined this room again from another tab.";
    case 4008:
      return "Your connection was too slow to keep up.";
    default:
      return "Connection to the server was lost.";
  }
}
