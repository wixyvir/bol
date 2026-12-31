import { Vector3 } from "three";
import { Connection, type CloseInfo } from "../net/connection";
import { resumeToken, saveResumeToken } from "../net/resume";
import type {
  FixtureState,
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
import {
  capital,
  fireHint,
  lockHint,
  nearestTarget,
  type Offer,
  offers,
  promptLines,
  type Target,
  type Thing,
  type Wanted,
} from "./interaction";
import { PoseBuffer, ServerClock } from "./interpolation";
import { type SceneManifest, WalkGrid } from "./walkgrid";
import { World } from "./world";

/** Below the server's 6 m/s limit, so honest clients are never corrected. */
const WALK_SPEED = 4.5;
/** How far in the past remote players are drawn; about two snapshots at 20 Hz. */
const INTERP_DELAY_S = 0.1;
/** Name tags fade out beyond this, so finding a player takes some looking around. */
const NAME_TAG_RANGE = 15;
/** Things in a container are drawn smaller, so that they fit in and the lid can close. */
const INSIDE_SCALE = 0.62;
/** Does not compile when the server's is another one. */
const PROTOCOL_VERSION: WelcomeMsg["protocol_version"] = 9;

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
  /** Sight as if every door stood open, to tell whether a door itself is in reach. */
  private walls: WalkGrid | undefined;
  /** What your goal is, until you have found it. */
  private wanted: Wanted | undefined;
  private disposed = false;
  /** The server speaks another version of the protocol: nothing it says can be trusted. */
  private outdated = false;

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
  /** Names of objects and of whatever stays in place. */
  private readonly names = new Map<string, string>();
  private readonly statuses = new Map<string, FixtureState["status"]>();
  private objects: ObjectState[] = [];
  /** What the action keys do right now. */
  private offers: Offer[] = [];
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
    const [loaded] = await Promise.all([
      fetchJson<SceneManifest>(`/scene.json?language=${this.language}`),
      this.world.loadScene("/scene.glb"),
    ]);
    if (this.disposed) return; // the player navigated away while the scene was loading
    // An older server's scene has none; the page must live until it can say so.
    const manifest = { ...loaded, fixtures: loaded.fixtures ?? [] };
    this.grid = new WalkGrid(manifest.grid);
    if (manifest.sight) {
      this.sight = new WalkGrid(manifest.sight);
      this.walls = new WalkGrid(manifest.sight);
    }
    this.manifest = manifest;
    for (const o of [...manifest.objects, ...manifest.fixtures]) this.names.set(o.id, o.description || o.id);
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
    if (this.outdated) return; // the socket closes, but what was on its way still comes in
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
        this.setFixtures(msg.fixtures);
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
      this.outdated = true;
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
    const object = this.names.get(msg.object_id ?? "") ?? "it";
    const thing = this.names.get(msg.target_id) ?? "it";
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
      case "locked": {
        const fixture = this.fixture(msg.target_id);
        this.hud.toast(`${capital(thing)} is locked. ${fixture ? lockHint(fixture) : ""}`.trim());
        break;
      }
      case "forcing":
        this.hud.toast(`You start on ${thing}. Stay close, this takes a few seconds.`);
        break;
      case "interrupted":
        this.hud.toast(`You stopped before ${thing} gave way.`);
        break;
      case "unlocked":
        this.hud.toast(`You unlocked ${thing}.`);
        break;
      case "forced":
        this.hud.toast(`You broke ${thing} open.`);
        break;
      case "doorway_blocked":
        this.hud.toast("Somebody is standing in the doorway.");
        break;
      case "cannot_use":
        this.hud.toast(`That is of no use on ${thing}.`);
        break;
      case "lit":
        this.hud.toast(`You lit ${thing}.`);
        break;
      case "lit_carried":
        this.hud.toast(`You lit ${object}.`);
        break;
      case "put_out":
        this.hud.toast(`You put out ${thing}.`);
        break;
      case "filled":
        this.hud.toast(`You filled ${object}.`);
        break;
      case "already_burning": // someone was faster
        this.hud.toast(`${capital(thing)} is burning already.`);
        break;
      case "not_burning":
        this.hud.toast(`${capital(thing)} is not burning.`);
        break;
      case "empty":
        this.hud.toast(`${capital(object)} is empty.`);
        break;
      case "opened": // visible on screen, like the next ones
      case "closed":
      case "put_in":
      case "already_open": // someone was faster, and it is as you wanted it
      case "already_closed":
      case "not_open":
      case "goal_completed": // shown by the goal message
      case "picked_up": // visible on screen
      case "unknown_target":
        break;
    }
  }

  private nameOf(playerId: string): string | undefined {
    return playerId === this.selfId ? this.selfInfo?.name : this.remotes.get(playerId)?.info.name;
  }

  /** Do what a key offers; with ``only``, nothing else than that. */
  private act(key: Offer["key"], only?: Offer["action"]): void {
    const offer = this.offers.find((o) => o.key === key);
    if (!offer || (only && offer.action !== only)) return;
    this.conn?.send({ type: "interact", action: offer.action, target_id: offer.targetId });
  }

  private setFixtures(states: FixtureState[]): void {
    for (const { id, status } of states) {
      this.statuses.set(id, status);
      this.world.setStatus(id, status);
    }
    const shut = (this.manifest?.fixtures ?? []).filter((f) => this.statuses.get(f.id) !== "open").flatMap((f) => f.cells);
    this.grid?.block(shut);
    this.sight?.block(shut);
  }

  private onAction(action: Action): void {
    switch (action) {
      case "interact":
        this.act("E");
        break;
      case "close":
        this.act(this.offers.some((o) => o.key === "Shift+E") ? "Shift+E" : "E", "close");
        break;
      case "use":
        this.act("R");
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

  /**
   * Objects lie where the server says, or ride along at their holder's side. The ones it says
   * nothing about are out of sight or shut away: they are not drawn.
   */
  private placeObjects(): void {
    const known = new Set(this.objects.map((o) => o.id));
    for (const [id, node] of this.world.objects) node.visible = known.has(id);
    for (const o of this.objects) {
      const node = this.world.objects.get(o.id);
      if (!node) continue;
      node.scale.setScalar(o.inside ? INSIDE_SCALE : 1);
      this.world.setCondition(o.id, o.condition);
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
    const carrying = carried && this.thing(carried.id);
    const watching = this.onlyWatching && this.round?.state === "playing";
    const [x, , z] = this.pos;
    const targets = watching ? [] : [...this.targets()];
    const target = nearestTarget(x, z, targets, this.wanted, carrying);
    this.offers = offers(x, z, targets, target, carrying, this.wanted);
    const fire = targets.find((t) => t.kind === "fire");
    this.hud.setPrompt(promptLines(target, this.offers, carrying, fire && fireHint(fire, this.offers, this.wanted)));
  }

  private thing(id: string): Thing {
    const role = this.manifest?.objects.find((o) => o.id === id)?.role ?? null;
    const condition = this.objects.find((o) => o.id === id)?.condition ?? null;
    return { id, label: this.names.get(id) ?? id, role, condition };
  }

  /** Something that stays in place as a target. */
  private fixture(id: string): Target | undefined {
    const found = this.manifest?.fixtures.find((f) => f.id === id);
    if (!found) return undefined;
    const content = this.objects.find((o) => o.inside === id);
    return {
      ...this.thing(id),
      kind: found.kind,
      x: found.position[0],
      z: found.position[2],
      range: found.radius ?? this.interactRange,
      task: found.task,
      litBy: found.kind === "fire" ? this.lighters : [],
      status: this.statuses.get(id) ?? "closed",
      content: content && this.thing(content.id),
      key: found.key ? this.thing(found.key) : undefined,
      forcedBy: found.forced_by ? this.thing(found.forced_by) : undefined,
    };
  }

  /** What lights a fire: the tinderbox first. */
  private get lighters(): Thing[] {
    const objects = this.manifest?.objects ?? [];
    return (["tinder", "light"] as const).flatMap((role) => objects.filter((o) => o.role === role)).map((o) => this.thing(o.id));
  }

  /** Nothing can be done through a wall or a closed door, except with the door itself. */
  private reachable({ kind, x, z }: Target): boolean {
    const view = kind === "door" ? this.walls : this.sight;
    return kind === "place" || (view?.segmentWalkable(this.pos[0], this.pos[2], x, z) ?? true);
  }

  private *targets(): Generator<Target> {
    for (const target of this.everything()) {
      const near = Math.hypot(target.x - this.pos[0], target.z - this.pos[2]) <= target.range;
      if (near && this.reachable(target)) yield target;
    }
  }

  private *everything(): Generator<Target> {
    const range = this.interactRange;
    for (const { id, position, held_by, inside } of this.objects) {
      if (held_by !== null || inside !== null) continue; // a container stands for what is in it
      yield { ...this.thing(id), kind: "object", x: position[0], z: position[2], range };
    }
    for (const { id } of this.manifest?.fixtures ?? []) {
      const fixture = this.fixture(id);
      if (fixture) yield fixture;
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
