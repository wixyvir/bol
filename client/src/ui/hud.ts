import type { ChatMsg, GoalMsg, PlayerInfo, RoundMsg, SettingsMsg, Standing } from "../protocol";
import { ChatBox } from "./chat";
import { BotDebugPanel } from "./debug";
import { el } from "./dom";
import { clockText, endReasonText, ordinal, standingText } from "./format";
import { SuggestedReplies } from "./replies";
import { messageScreen } from "./screens";
import { type RoundSettings, SettingsPanel } from "./settings";
import { VoicePanel } from "./voice";
import { GOAL_TEXTS, type Language, LANGUAGES } from "./texts";

const TOAST_MS = 4000;

export interface HudActions {
  onStart(): void;
  onConfigure(settings: RoundSettings): void;
  onSay(text: string, to: string | null): void;
  onTyping(active: boolean): void;
  onChatDone(sent: boolean): void;
}

/** In-game overlay: invite link, players, round and goal, chat, prompts and the podium. */
export class Hud {
  readonly root: HTMLElement;
  private readonly players = el("ul", { className: "players" });
  private readonly status = el("span", { className: "status", text: "connecting…" });
  private readonly context = el("p", { className: "context", attrs: { hidden: "" } });
  private readonly language = el("span", { className: "tag" });
  private readonly round = el("div", { className: "card round", attrs: { hidden: "" } });
  /** The changing part of the round card; the settings next to it stay put, or they lose focus. */
  private readonly roundBody = el("div");
  private readonly settings: SettingsPanel;
  private readonly timer = el("span", { className: "timer" });
  private readonly prompt = el("div", { className: "prompt" });
  private readonly toasts = el("div", { className: "toasts", attrs: { role: "status" } });
  private readonly chat: ChatBox;
  readonly voice = new VoicePanel();
  readonly debug = new BotDebugPanel();
  readonly replies: SuggestedReplies;
  private podium: HTMLElement | undefined;
  private fatalShown = false;

  private roundMsg: RoundMsg | undefined;
  private goalMsg: GoalMsg | undefined;
  private isHost = false;
  private promptText = "";
  private spoken: Language = "en";

  constructor(
    roomId: string,
    private readonly actions: HudActions,
  ) {
    const copy = el("button", { text: "Copy invite link", attrs: { type: "button" } });
    copy.addEventListener("click", () => {
      copyText(location.href).then(
        () => {
          copy.textContent = "Link copied";
          setTimeout(() => (copy.textContent = "Copy invite link"), 1500);
        },
        // No clipboard (plain HTTP on a LAN, permission denied): let the player copy by hand.
        () => window.prompt("Copy this invite link:", location.href),
      );
      copy.blur(); // or the next Enter would press the button instead of opening the chat
    });
    this.chat = new ChatBox({
      onSay: (text) => actions.onSay(text, null),
      onTyping: actions.onTyping,
      onDone: actions.onChatDone,
    });
    this.chat.root.append(this.voice.root);
    this.replies = new SuggestedReplies(actions.onSay);
    this.settings = new SettingsPanel(actions.onConfigure);
    this.round.append(this.settings.root, this.roundBody);
    this.root = el("div", { className: "hud" }, [
      el("div", { className: "card room" }, [
        el("div", {}, [el("strong", { text: `Room ${roomId}` }), " ", this.status, this.language]),
        this.context,
        copy,
        this.players,
      ]),
      this.round,
      this.toasts,
      el("div", { className: "talk" }, [this.replies.root, this.chat.root]),
      this.debug.root,
      el("div", { className: "bottom" }, [
        this.prompt,
        el("div", {
          className: "card help",
          text: "WASD or arrows to move · click to look around · E to interact · R to use what you carry · F to drop · Enter to chat with anyone nearby · 1 to 3 to pick a reply · Esc to free the mouse",
        }),
      ]),
    ]);
  }

  /** What covers the scene, for speech bubbles to keep clear of. */
  panels(): Iterable<Element> {
    return this.root.querySelectorAll(".card, .replies");
  }

  setStatus(status: "connected" | "disconnected"): void {
    this.status.textContent = status;
    this.status.dataset.state = status;
  }

  setPlayers(players: PlayerInfo[], selfId: string): void {
    this.players.classList.toggle("many", players.length > 6);
    this.players.replaceChildren(
      ...players.map((p) => {
        const li = el("li", { text: p.name });
        if (p.id === selfId) li.append(el("span", { className: "tag", text: "you" }));
        if (p.is_host) li.append(el("span", { className: "tag", text: "host" }));
        if (p.kind === "bot") li.append(el("span", { className: "tag bot", text: "bot" }));
        return li;
      }),
    );
    const isHost = players.some((p) => p.id === selfId && p.is_host);
    if (isHost === this.isHost) return;
    this.isHost = isHost; // the host left and handed over: the start button moves to us
    this.settings.setHost(isHost);
    this.renderRound();
    if (this.podium) this.showPodium();
  }

  setSettings(msg: SettingsMsg): void {
    this.spoken = msg.language;
    this.language.textContent = LANGUAGES[msg.language];
    this.context.textContent = msg.context;
    this.context.hidden = !msg.context;
    this.settings.update(msg);
  }

  // ---------------------------------------------------------------- round

  setRound(msg: RoundMsg): void {
    const ended = msg.state === "ended" && this.roundMsg?.state !== "ended";
    if (msg.state !== "ended" && this.roundMsg?.state === "ended") this.hidePodium();
    this.roundMsg = msg;
    if (msg.state !== "playing") this.replies.clear();
    this.renderRound();
    if (ended) this.showPodium();
  }

  setGoal(msg: GoalMsg): void {
    this.goalMsg = msg;
    this.renderRound();
  }

  setTimer(seconds: number): void {
    const text = clockText(seconds);
    if (this.timer.textContent === text) return; // called every frame, changes once a second
    this.timer.textContent = text;
    this.timer.classList.toggle("urgent", seconds <= 60);
  }

  private renderRound(): void {
    const msg = this.roundMsg;
    if (!msg) return;
    this.round.hidden = false;
    this.round.dataset.state = msg.state;
    const texts = GOAL_TEXTS[this.spoken];
    if (msg.state === "playing") {
      const goal = this.goalMsg?.goal;
      const [before, after] = goal?.kind === "action" ? [texts.act, texts.done] : [texts.find, texts.found];
      this.roundBody.replaceChildren(
        el("div", { className: "round-top" }, [
          this.timer,
          el("span", { className: "found", text: `${msg.standings.length}/${msg.podium_size} on the podium` }),
        ]),
        goal
          ? el("div", { className: "goal" + (goal.completed ? " done" : "") }, [
              `${goal.completed ? after : before} `,
              el("strong", { text: goal.description }),
            ])
          : el("div", { className: "goal", text: texts.nothing }),
      );
    } else if (msg.state === "generating") {
      this.roundBody.replaceChildren(el("div", { className: "generating", text: "The AI is inventing this round's characters…" }));
    } else {
      const ended = msg.state === "ended";
      this.roundBody.replaceChildren(this.startControl(ended ? "Play again" : "Start the round"));
      if (ended) this.roundBody.append(" ", this.podiumButton());
    }
  }

  private startControl(label: string): HTMLElement {
    if (!this.isHost) return el("span", { text: "Waiting for the host to start the round…" });
    const button = el("button", { text: label, attrs: { type: "button" } });
    button.addEventListener("click", () => {
      button.blur();
      this.actions.onStart();
    });
    return button;
  }

  private podiumButton(): HTMLElement {
    const button = el("button", { className: "secondary", text: "Show podium", attrs: { type: "button" } });
    button.addEventListener("click", () => this.showPodium());
    return button;
  }

  private showPodium(): void {
    const msg = this.roundMsg;
    if (!msg) return;
    this.hidePodium();
    const close = el("button", { className: "secondary", text: "Look around", attrs: { type: "button" } });
    close.addEventListener("click", () => this.hidePodium());
    const winners = msg.standings.filter((s) => s.rank !== null);
    const losers = msg.standings.filter((s) => s.rank === null);
    this.podium = el("div", { className: "screen" }, [
      el("div", { className: "panel podium", attrs: { role: "dialog", "aria-label": "Podium" } }, [
        el("h1", { text: "Podium" }),
        el("p", { text: endReasonText(msg.end_reason) }),
        winners.length
          ? el("ol", { className: "winners" }, winners.map(winnerRow))
          : el("p", { text: "Nobody found their goal this time." }),
        ...(losers.length
          ? [el("h2", { text: "Did not finish" }), el("ul", { className: "losers" }, losers.map(loserRow))]
          : []),
        el("div", { className: "actions" }, [this.startControl("Play again"), close]),
      ]),
    ]);
    this.root.append(this.podium);
  }

  private hidePodium(): void {
    this.podium?.remove();
    this.podium = undefined;
  }

  // ---------------------------------------------------------------- chat, prompt, toasts

  openChat(): void {
    this.chat.open();
  }

  addChat(msg: ChatMsg, selfId: string, addressee: string | undefined): void {
    this.chat.add(msg, selfId, addressee);
    if (msg.speaker_id === selfId) this.replies.clear();
    else if (msg.suggestions.length) this.replies.show(msg);
  }

  setPrompt(lines: string[]): void {
    const text = lines.join("\n");
    if (text === this.promptText) return; // called every frame
    this.promptText = text;
    this.prompt.replaceChildren(...lines.map((line) => el("div", { className: "prompt-line", text: line })));
  }

  toast(text: string): void {
    const node = el("div", { className: "toast", text });
    this.toasts.append(node);
    setTimeout(() => node.remove(), TOAST_MS);
  }

  /** Show the disconnect screen. Only the first call counts, so it never stacks up. */
  showFatal(text: string): void {
    if (this.fatalShown) return;
    this.fatalShown = true;
    this.hidePodium();
    this.root.append(messageScreen("Disconnected", text, { label: "Rejoin", href: location.pathname }));
  }
}

function winnerRow(s: Standing): HTMLElement {
  return el("li", {}, [
    el("span", { className: "rank", text: ordinal(s.rank ?? 0) }),
    el("strong", { text: s.name }),
    el("span", { className: "detail", text: standingText(s) }),
  ]);
}

function loserRow(s: Standing): HTMLElement {
  return el("li", {}, [
    el("strong", { text: s.name }),
    el("span", { className: "detail", text: standingText(s) }),
  ]);
}

async function copyText(text: string): Promise<void> {
  if (!navigator.clipboard?.writeText) throw new Error("clipboard unavailable");
  await navigator.clipboard.writeText(text);
}
